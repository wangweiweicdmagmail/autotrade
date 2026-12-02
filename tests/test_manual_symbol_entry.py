"""All-symbol manual cards retain direction, timing, risk and send-time checks."""
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from console.schemas import LimitStopOrderRequest, CandidateOrderOptions
from execution.entry_admission import manual_snapshot, check_manual_entry, MANUAL_SCOPE
from .confirmed_minute_helpers import minute_data
from .conftest import run
from .test_candidate_entry_admission import NOW, SYM, market
from .test_manual_market_direction import manual_market
from .test_risk_exposure import make_mgr


@pytest.mark.parametrize('sign', [1, -1])
def test_manual_admission_uses_symbol_facts_without_a_ranking(sign):
    snapshot = manual_snapshot(market(sign), NOW)
    result = check_manual_entry(snapshot, SYM, 'long' if sign == 1 else 'short')
    assert result['ok'], result
    assert result['evidence']['entry_scope'] == MANUAL_SCOPE
    assert result['evidence']['rank'] is None
    assert result['evidence']['ranking_evidence'] == {}
    assert snapshot['ranking_snapshot'] is None
    assert not check_manual_entry(snapshot, SYM, 'short' if sign == 1 else 'long')['ok']
    assert not check_manual_entry(snapshot, 'NASDAQ:UNKNOWN', 'long')['ok']


@pytest.mark.parametrize('fault', ['stale_quote', 'missing_vwap', 'old_bar', 'zero_direction', 'scope'])
def test_manual_scope_does_not_bypass_invalid_symbol_data(fault):
    prices = market()
    if fault == 'stale_quote': prices[SYM]['price_observed_at'] = NOW - 46
    elif fault == 'missing_vwap': prices[SYM]['rhythm_confirmed_1m']['vwap'] = None
    elif fault == 'old_bar': prices[SYM]['rhythm_confirmed_1m']['time'] -= 60
    elif fault == 'zero_direction': prices[SYM]['rhythm_confirmed_1m']['vwap'] = 100
    snapshot = manual_snapshot(prices, NOW)
    if fault == 'scope': snapshot['entry_scope'] = 'unknown'
    assert not check_manual_entry(snapshot, SYM, 'long')['ok']


@pytest.mark.parametrize('time,allowed', [
    ('2026-11-19T09:44:59-05:00', True), ('2026-11-19T09:45:00-05:00', True),
    ('2026-11-19T16:00:00-05:00', False), ('2026-11-21T10:00:00-05:00', False),
])
def test_manual_scope_allows_opening_fifteen_minutes_but_keeps_regular_session_gate(time, allowed):
    now = datetime.fromisoformat(time).timestamp()
    assert manual_snapshot(market(now=now), now)['ready'] is allowed


@pytest.mark.parametrize('side,kind,level', [
    ('long', 'market', 'vwap'), ('short', 'market', 'vwap'),
    ('long', 'vwap_limit', 'upper'), ('short', 'vwap_limit', 'lower'),
])
@pytest.mark.parametrize('stop_mode', ['atr_1', 'vwap_sigma'])
def test_http_prices_off_board_manual_orders_without_reading_the_board(manual_market, monkeypatch, side, kind, level, stop_mode):
    c = manual_market
    now = c.data['bar']['time'] + 5
    c.data.update(price_observed_at=now, **minute_data(now - 5, 1 if side == 'long' else -1,
                       vwap=99 if side == 'long' else 101))
    c.app.order_mgr.manual_entry_admission = c.app.research.check_manual_entry
    c.app.order_mgr.entry_admission = lambda *a, **k: pytest.fail('Manual card must not check top-ten membership')
    monkeypatch.setattr(c.app.research._market_rhythm, 'read', lambda *a, **k: pytest.fail('Manual pricing must not read rankings'))
    request = LimitStopOrderRequest(symbol=SYM, side=side, limit_type=kind, entry_mode='rhythm_atr',
        vwap_limit_level=level, manual_stop_mode=stop_mode, limit_px=999, stop_px=1,
        candidate_view='short' if side == 'long' else 'long', candidate_order=CandidateOrderOptions())
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    sent = c.place.await_args.kwargs
    assert sent['entry_order_type'] == ('MKT' if kind == 'market' else 'LMT')
    assert sent['signal_snapshot']['candidate_admission']['entry_scope'] == MANUAL_SCOPE
    assert sent['signal_snapshot']['candidate_admission']['rank'] is None
    assert sent['signal_snapshot']['rhythm_entry']['ranking_snapshot'] is None
    assert sent['signal_snapshot']['candidate_order_policy']['vwap_outside_only'] is False
    assert sent['qty'] > 0 and sent['limit_px'] != 999
    assert sent['stop_px'] < sent['limit_px'] if side == 'long' else sent['stop_px'] > sent['limit_px']


@pytest.mark.parametrize('manual,metadata,allowed', [
    (True, {}, True), (False, {}, False), (False, {'entry_scope': MANUAL_SCOPE}, False),
    (True, {'strategy_id': 'golden_strategy'}, False),
    (True, {'opening_breakout_id': 'signal'}, False),
])
def test_only_ordinary_manual_orders_can_use_the_scope(tmp_path, monkeypatch, manual, metadata, allowed):
    mgr = make_mgr(tmp_path, dry_run=False)
    mgr.entry_admission = lambda *a, **k: {'ok': False, 'reason': 'outside automatic top ten'}
    mgr.manual_entry_admission = lambda symbol, side, now: check_manual_entry(manual_snapshot(market(), NOW), symbol, side)
    mgr._gw.place_market_with_stop = AsyncMock(return_value={'ok': True, 'entry_order_id': 11, 'stop_order_id': 12})
    # An incomplete signal adapter is rejected by its own guard before admission.
    if metadata.get('opening_breakout_id'):
        metadata = {**metadata, 'breakout_signal_bar_time': NOW - 300}
        monkeypatch.setattr('execution.order_lot.entry_window', lambda now: True)
    lot, reason = run(mgr.place_limit_stop_lot(SYM, 'long', 10, 100, 98,
        entry_order_type='MKT', limit_type='market', manual_entry=manual, signal_snapshot=metadata))
    assert (lot is not None) is allowed, reason
    assert mgr._gw.place_market_with_stop.await_count == int(allowed)


@pytest.mark.parametrize('stage', ['risk_wait', 'after_intent'])
def test_manual_orders_recheck_vwap_direction_before_send(tmp_path, stage):
    mgr = make_mgr(tmp_path, dry_run=False)
    prices = market()
    mgr.entry_admission = lambda *a, **k: {'ok': False, 'reason': 'not in top ten'}
    mgr.manual_entry_admission = lambda symbol, side, now: check_manual_entry(manual_snapshot(prices, NOW), symbol, side)
    mgr._gw.place_market_with_stop = AsyncMock()
    def turn(): prices[SYM]['rhythm_confirmed_1m']['vwap'] = 101
    if stage == 'risk_wait':
        async def pnl(): turn(); return 0
        from dataclasses import replace as _replace_risk
        mgr._risk.cfg = _replace_risk(mgr._risk.cfg, daily_loss_halt_enabled=True)
        mgr._gw.realized_pnl = pnl
    else:
        save = mgr._save
        def changed(): save(); turn()
        mgr._save = changed
    lot, reason = run(mgr.place_limit_stop_lot(SYM, 'long', 10, 100, 98,
        entry_order_type='MKT', limit_type='market', manual_entry=True))
    assert lot is None and 'VWAP' in reason
    mgr._gw.place_market_with_stop.assert_not_awaited()
    assert all(not row.entry_submission_pending for row in mgr._lots.values())


def test_manual_scope_keeps_total_risk_limits(tmp_path):
    mgr = make_mgr(tmp_path, max_total=10, dry_run=False)
    mgr.entry_admission = lambda *a, **k: {'ok': False, 'reason': 'outside ranking'}
    mgr.manual_entry_admission = lambda symbol, side, now: check_manual_entry(manual_snapshot(market(), NOW), symbol, side)
    mgr._gw.place_market_with_stop = AsyncMock()
    lot, reason = run(mgr.place_limit_stop_lot(SYM, 'long', 10, 100, 98,
        entry_order_type='MKT', limit_type='market', manual_entry=True))
    assert lot is None and '风险' in reason
    mgr._gw.place_market_with_stop.assert_not_awaited()


def test_runtime_shares_confirmed_manual_facts_but_keeps_ranked_automatic_admission(tmp_path):
    from console.runtime.bootstrap import build_services, RuntimePaths
    app = build_services(RuntimePaths(tmp_path))
    try:
        app.collector._snapshot = market()
        assert app.order_mgr.manual_entry_admission.__self__ is app.research
        assert app.order_mgr.manual_entry_admission(SYM, 'long', NOW)['ok']
        assert not app.order_mgr.entry_admission(SYM, 'long', NOW)['ok']
        snapshots = app.research.entry_candidate_snapshots(NOW)
        manual = next(row for row in snapshots['manual']['rows'] if row['symbol'] == SYM)
        assert manual['direction_fact'] == snapshots['confirmed_vwap']['rows'][SYM]
        assert snapshots['manual']['ready']
        assert not snapshots['trend']['ready']
    finally:
        app.close_log_handler()


def test_reference_indices_remain_observation_only():
    snapshot = manual_snapshot(market(), NOW)
    assert all(not row['symbol'].startswith('CAPITALCOM:') for row in snapshot['rows'])
    assert not check_manual_entry(snapshot, 'CAPITALCOM:NAS100', 'long')['ok']
