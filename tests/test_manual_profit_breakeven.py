"""1R protection uses actual fills and post-entry quotes, not earlier candle extremes."""
from copy import deepcopy
import asyncio
from unittest.mock import AsyncMock

import pytest

from execution.manual_entry import PROFIT_BREAKEVEN_KEY, profit_breakeven_due
from .conftest import run

NOW = 1795619705.0
BAR = int(NOW // 300) * 300


def fixture(side='long'):
    lot = {'lot_id': 'manual', 'symbol': 'NASDAQ:MSFT', 'state': 'ACTIVE', 'side': side,
        'avg_fill': 101 if side == 'long' else 99, 'init_entry_px': 100,
        'init_stop_px': 98 if side == 'long' else 102, 'filled_qty': 10, 'entry_time': NOW - 10,
        'signal_snapshot': {PROFIT_BREAKEVEN_KEY: {'version': 1, 'trigger_r': 1}}}
    data = {'bar': {'time': BAR, 'close': 104 if side == 'long' else 96, 'high': 110, 'low': 90},
            'price_observed_at': NOW}
    return lot, data


@pytest.mark.parametrize('side', ['long', 'short'])
def test_exact_one_r_uses_actual_fill_to_initial_stop(side):
    lot, data = fixture(side)
    due = profit_breakeven_due(lot, data, NOW)
    assert due['unrealized_r'] == 1
    assert due['new_stop'] == lot['avg_fill']
    data['bar']['close'] += -.01 if side == 'long' else .01
    assert profit_breakeven_due(lot, data, NOW) is None


@pytest.mark.parametrize('fault', ['wick_only', 'stale', 'pre_entry_quote', 'pending', 'closing',
    'no_fill', 'no_average', 'no_initial_stop', 'already', 'external', 'no_policy', 'old_policy'])
def test_ineligible_or_unreliable_observations_cannot_move_a_stop(fault):
    lot, data = fixture()
    if fault == 'wick_only': data['bar']['close'] = 101
    elif fault == 'stale': data['price_observed_at'] = NOW - 46
    elif fault == 'pre_entry_quote': data['price_observed_at'] = NOW - 11
    elif fault in ('pending', 'closing'): lot['state'] = fault.upper()
    elif fault == 'no_fill': lot['filled_qty'] = 0
    elif fault == 'no_average': lot['avg_fill'] = 0
    elif fault == 'no_initial_stop': lot['init_stop_px'] = 0
    elif fault == 'already': lot['breakeven_reached'] = True
    elif fault == 'external': lot['external_managed'] = True
    elif fault == 'no_policy': lot['signal_snapshot'] = {}
    else: lot['signal_snapshot'][PROFIT_BREAKEVEN_KEY]['version'] = 2
    assert profit_breakeven_due(lot, data, NOW) is None


@pytest.mark.parametrize('global_stale', [False, True])
def test_one_r_runs_with_candidate_timer_off_and_deduplicates_after_success(console_app, monkeypatch, global_stale):
    from console.services import monitoring
    c = console_app
    lot, data = fixture()
    lot['signal_snapshot']['candidate_order_policy'] = {'version': 1, 'timed_breakeven_enabled': False,
        'breakeven_minutes': 5, 'trailing_enabled': False, 'trailing_source': 'ema9_5m', 'vwap_outside_only': False}
    c.gateway._connected = True
    monkeypatch.setattr(c.system, '_is_trading_hours', lambda: True)
    monkeypatch.setattr(c.collector, 'data_health', lambda: {'stale': global_stale})
    monkeypatch.setattr(c.collector, 'latest', lambda: {lot['symbol']: data})
    monkeypatch.setattr(c.order_mgr, 'list_lots', lambda **k: [deepcopy(lot)])
    async def apply(lot_id):
        lot['breakeven_reached'] = True
        return True, ''
    protect = AsyncMock(side_effect=apply)
    monkeypatch.setattr(c.order_mgr, 'breakeven', protect)
    monkeypatch.setattr(c.order_mgr, 'protect_candidate_order', AsyncMock(return_value={'ok': True, 'action': 'waiting'}))
    events = []
    monkeypatch.setattr(c.events, 'record_event', lambda *a, **k: events.append((a, k)))
    monkeypatch.setattr(monitoring.time, 'time', lambda: NOW)
    ticks = []
    async def tick(*args):
        if len(ticks) == 2: raise asyncio.CancelledError
        ticks.append(True)
    monkeypatch.setattr(monitoring.asyncio, 'sleep', tick)
    with pytest.raises(asyncio.CancelledError): run(c.monitoring._auto_breakeven_loop())
    protect.assert_awaited_once_with(lot['lot_id'])
    assert events[0][0] == ('auto_breakeven',)
    assert events[0][1]['trigger'] == 'manual_profit_1r'


def test_authorized_exit_has_priority_over_one_r(console_app, monkeypatch):
    from console.services import monitoring
    c = console_app
    lot, data = fixture()
    c.gateway._connected = True
    c.settings._settings['intelligent_exit'] = {'version': 1, 'enabled': True, 'breakeven_minutes': 5}
    monkeypatch.setattr(c.system, '_is_trading_hours', lambda: True)
    monkeypatch.setattr(c.collector, 'data_health', lambda: {'stale': False})
    monkeypatch.setattr(c.collector, 'latest', lambda: {lot['symbol']: data})
    monkeypatch.setattr(c.order_mgr, 'list_lots', lambda **k: [lot])
    monkeypatch.setattr(c.order_mgr, 'protect_intelligent_exit', AsyncMock(return_value={'ok': True, 'action': 'close_submitted'}))
    protect = AsyncMock()
    monkeypatch.setattr(c.order_mgr, 'breakeven', protect)
    monkeypatch.setattr(monitoring.time, 'time', lambda: NOW)
    ticks = []
    async def tick(*args):
        if ticks: raise asyncio.CancelledError
        ticks.append(True)
    monkeypatch.setattr(monitoring.asyncio, 'sleep', tick)
    with pytest.raises(asyncio.CancelledError): run(c.monitoring._auto_breakeven_loop())
    protect.assert_not_awaited()


def test_failed_one_r_does_not_fall_through_to_a_second_stop_action(console_app, monkeypatch):
    from console.services import monitoring
    c = console_app
    lot, data = fixture()
    lot['signal_snapshot']['candidate_order_policy'] = {'version': 1}
    c.gateway._connected = True
    monkeypatch.setattr(c.system, '_is_trading_hours', lambda: True)
    monkeypatch.setattr(c.collector, 'data_health', lambda: {'stale': False})
    monkeypatch.setattr(c.collector, 'latest', lambda: {lot['symbol']: data})
    monkeypatch.setattr(c.order_mgr, 'list_lots', lambda **k: [lot])
    move = AsyncMock(return_value=(False, '修改结果待核对'))
    other = AsyncMock()
    monkeypatch.setattr(c.order_mgr, 'breakeven', move)
    monkeypatch.setattr(c.order_mgr, 'protect_candidate_order', other)
    ticks = []
    monkeypatch.setattr(monitoring.time, 'time', lambda: NOW + len(ticks))
    async def tick(*args):
        if len(ticks) == 2: raise asyncio.CancelledError
        ticks.append(True)
    monkeypatch.setattr(monitoring.asyncio, 'sleep', tick)
    with pytest.raises(asyncio.CancelledError): run(c.monitoring._auto_breakeven_loop())
    move.assert_awaited_once()
    other.assert_not_awaited()
    assert not lot.get('breakeven_reached')
