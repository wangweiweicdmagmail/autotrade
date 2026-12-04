"""One stock, multiple lots: reuse real isolated cancellation and exit state machines."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock

import pytest
from fastapi import HTTPException

from console.services.trading import TradingService
from execution.state_store import PersistenceError
from .test_order_lot import FakeGW, FakeTrade, mk_mgr, mk_lot, attach, alive_trail, cancel_watchers
from .conftest import run


def make_case(tmp_path):
    gw = FakeGW(fills={}, positions={'AMD': 100, 'NVDA': 10})
    mgr = mk_mgr(gw, tmp_path, 'symbol-close')
    events = Mock()
    service = TradingService(SimpleNamespace(order_mgr=mgr,
        collector=SimpleNamespace(latest=lambda: {}),
        monitoring=SimpleNamespace(_scan_alerts={'AMD': 'notice'}), events=SimpleNamespace(record_event=events)))
    return service, mgr, gw, events


def held(mgr, key, qty=50, symbol='NASDAQ:AMD', state='ACTIVE'):
    lot = mk_lot(lot_id=key, state=state, qty=qty, sym=symbol)
    lot.entry_order_id = 100 + len(mgr._lots)*2
    lot.trail_order_id = lot.entry_order_id + 1
    lot.filled_qty = qty if state == 'ACTIVE' else 0
    lot.avg_fill = lot.last_px = 100
    return attach(mgr, lot, trail=alive_trail(lot))


def test_same_stock_aliases_close_each_remainder_once_and_preserve_other_stock_external_and_history(tmp_path):
    async def go():
        service, mgr, gw, events = make_case(tmp_path)
        a = held(mgr, 'a', 60); b = held(mgr, 'b', 40, symbol='BATS:AMD')
        other = held(mgr, 'other', 10, symbol='NASDAQ:NVDA')
        external = held(mgr, 'external', 9); external.external_account = 'isolated-member'
        old = held(mgr, 'old', 100, state='CLOSED'); old.filled_qty = 100
        result = await service.api_close_position('amd', trader='alice')
        assert result['ok'] and not result['completed'] and result['qty'] == 100
        assert {r['lot_id'] for r in result['results']} == {'a','b'}
        assert [x[2] for x in gw.close_calls] == [60,40]
        assert all(x[4].order.orderType == 'MKT' for x in gw.close_calls)
        assert a.state == b.state == 'CLOSING'
        assert other.state == external.state == 'ACTIVE' and old.state == 'CLOSED'
        assert a.close_reason == b.close_reason == 'manual_symbol_close'
        assert not service.context.monitoring._scan_alerts
        assert events.call_args.kwargs['trader'] == 'alice'
        cancel_watchers(mgr)
    run(go())


@pytest.mark.parametrize('filled', [0,40,100])
def test_pending_cancel_then_close_only_final_actual_fill(tmp_path, filled):
    async def go():
        service, mgr, gw, _ = make_case(tmp_path)
        lot = held(mgr, 'pending', 100, state='PENDING')
        lot.entry_trade = FakeTrade(lot.entry_order_id, qty=100, filled=filled, avg=100,
            status='Filled' if filled==100 else 'Submitted')
        result = await service.api_close_position('NASDAQ:AMD')
        assert result['ok'], result
        if filled:
            assert lot.state == 'CLOSING'
            assert [call[2] for call in gw.close_calls] == [filled]
            assert result['results'][0]['steps'] == ['cancel','close']
        else:
            assert lot.state == 'CANCELLED' and result['completed']
            assert not gw.close_calls
        cancel_watchers(mgr)
    run(go())


def test_duplicate_parallel_requests_do_not_resend_closing_batches(tmp_path):
    async def go():
        service, mgr, gw, _ = make_case(tmp_path)
        held(mgr, 'a', 60); held(mgr, 'b', 40)
        results = await asyncio.gather(service.api_close_position('AMD'), service.api_close_position('NASDAQ:AMD'))
        assert all(r['ok'] and not r['completed'] for r in results)
        assert len(gw.close_calls) == 2
        assert all(row['action']=='wait' for row in results[1]['results'])
        cancel_watchers(mgr)
    run(go())


def test_unconfirmed_cancel_leaves_pending_protected_but_processes_other_lots(tmp_path):
    async def go():
        service, mgr, gw, _ = make_case(tmp_path)
        pending = held(mgr, 'pending', 100, state='PENDING')
        pending.entry_trade = FakeTrade(pending.entry_order_id, qty=100, filled=40, avg=100)
        active = held(mgr, 'active', 20)
        real = mgr._cancel_trade_and_wait
        async def cancel(trade):
            return False if trade is pending.entry_trade else await real(trade)
        mgr._cancel_trade_and_wait = cancel
        result = await service.api_close_position('AMD')
        assert not result['ok'] and result['errors']
        assert pending.state == 'PENDING' and not pending.trail_trade.isDone()
        assert active.state == 'CLOSING' and [r[2] for r in gw.close_calls] == [20]
        cancel_watchers(mgr)
    run(go())


def test_unknown_entry_and_partial_exit_require_reconciliation_without_duplicate_orders(tmp_path):
    async def go():
        service, mgr, gw, events = make_case(tmp_path)
        unknown = held(mgr, 'unknown', 0, state='PENDING'); unknown.entry_submission_pending = True
        partial = held(mgr, 'partial', 30); partial.partial_exit = {'ref': 'unconfirmed-exit'}
        result = await service.api_close_position('AMD')
        assert not result['ok'] and len(result['errors']) == 2
        assert not gw.close_calls and not gw.cancel_calls
        assert events.call_args.kwargs['ok'] is False
        cancel_watchers(mgr)
    run(go())


def test_stop_fill_during_cancellation_does_not_add_a_second_exit(tmp_path):
    async def go():
        service, mgr, gw, _ = make_case(tmp_path)
        lot = held(mgr, 'a', 60)
        def filled_stop(trade):
            trade.orderStatus.status = 'Filled'; trade.orderStatus.filled = 60; trade.orderStatus.avgFillPrice = 95
        gw.cancel_order = filled_stop
        result = await service.api_close_position('AMD')
        assert not result['ok'] and not gw.close_calls
        assert lot.close_order_id is None
        cancel_watchers(mgr)
    run(go())


def test_gateway_unknown_result_stays_closing_and_is_not_retried(tmp_path):
    async def go():
        service, mgr, gw, _ = make_case(tmp_path)
        lot = held(mgr, 'a', 60)
        gw.place_close = AsyncMock(return_value={'ok':False,'error':'timeout','order_id':None})
        first = await service.api_close_position('AMD')
        second = await service.api_close_position('AMD')
        assert not first['ok'] and not second['ok'] and not second['completed']
        assert lot.state == 'CLOSING' and gw.place_close.await_count == 1
        assert not gw.stop_only_calls
        cancel_watchers(mgr)
    run(go())


def test_storage_failure_does_not_continue_to_other_orders(tmp_path):
    async def go():
        service, mgr, gw, events = make_case(tmp_path)
        held(mgr, 'a', 60); other = held(mgr, 'b', 40)
        mgr._save = Mock(side_effect=PersistenceError('disk error'))
        with pytest.raises(PersistenceError): await service.api_close_position('AMD')
        assert other.state == 'ACTIVE' and not gw.close_calls and not gw.cancel_calls
        assert events.call_args.args[0] == 'position_close_failed'
    run(go())


def test_empty_symbol_or_no_owned_open_lots_never_touch_broker(tmp_path):
    async def go():
        service, mgr, gw, _ = make_case(tmp_path)
        held(mgr, 'a', 50, state='CLOSED')
        ext = held(mgr, 'external', 10); ext.external_account = 'isolated-member'
        for symbol in ('', 'AMD', 'NVDA'):
            with pytest.raises(HTTPException): await service.api_close_position(symbol)
        assert not gw.close_calls and not gw.cancel_calls
    run(go())
