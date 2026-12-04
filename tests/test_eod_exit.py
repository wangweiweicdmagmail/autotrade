"""EOD scheduling and durable reasons with isolated lots and broker callbacks."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock

import pytest

from console.services.monitoring import MonitoringService
from execution.order_lot import OrderManager
from .test_order_lot import FakeGW, FakeTrade, mk_mgr, mk_lot, attach, alive_trail, cancel_watchers
from .conftest import run


def at(value='2026-12-03T15:58:00-05:00'):
    return datetime.fromisoformat(value)


def make_case(tmp_path):
    gw = FakeGW(fills={}, positions={'TSM': 100})
    mgr = mk_mgr(gw,tmp_path,'eod')
    events = Mock()
    service = MonitoringService(SimpleNamespace(order_mgr=mgr,events=SimpleNamespace(record_event=events)))
    return service,mgr,gw,events


def add_lot(mgr,key='a',state='ACTIVE',qty=100):
    lot = mk_lot(lot_id=key,state=state,qty=qty,sym='NYSE:TSM')
    lot.entry_order_id = 100+len(mgr._lots)*2
    lot.trail_order_id = lot.entry_order_id+1
    lot.filled_qty = qty if state=='ACTIVE' else 0
    lot.avg_fill = lot.last_px = 100
    return attach(mgr,lot,trail=alive_trail(lot))


@pytest.mark.parametrize('stamp,due',[
    ('2026-12-03T15:45:00-05:00',False),('2026-12-03T15:57:59-05:00',False),
    ('2026-12-03T15:58:00-05:00',True),('2026-12-03T15:59:59-05:00',True),
    ('2026-12-03T16:00:00-05:00',False),('2026-12-03T16:01:00-05:00',False),
    ('2026-12-05T15:58:00-05:00',False),('2026-12-06T15:58:00-05:00',False),
    ('2026-12-04T04:58:00+08:00',True),('2026-07-01T15:58:00-04:00',True),
])
def test_last_two_minutes_use_eastern_time_and_no_longer_close_at_1545(tmp_path,stamp,due):
    async def go():
        service,mgr,gw,_ = make_case(tmp_path);lot = add_lot(mgr)
        result = await service._eod_force_close_once(at(stamp))
        assert bool(gw.close_calls) is due
        assert bool(result) is due
        assert lot.close_reason == ('eod' if due else '')
        cancel_watchers(mgr)
    run(go())


def test_eod_reason_survives_submission_fill_and_ledger_reload(tmp_path):
    async def go():
        service,mgr,gw,events = make_case(tmp_path);lot = add_lot(mgr)
        await service._eod_force_close_once(at())
        assert lot.state=='CLOSING' and lot.close_reason=='eod'
        assert events.call_args.kwargs['exit_reason']=='eod'
        assert events.call_args_list[0].args[0]=='eod_order_requested'
        assert events.call_args_list[0].kwargs['exit_reason']=='eod'
        restored = OrderManager(FakeGW(),object(),mgr._state_path)
        assert restored.get(lot.lot_id).close_reason=='eod'
        lot.close_trade.orderStatus.status='Filled'
        lot.close_trade.orderStatus.filled=100
        lot.close_trade.orderStatus.avgFillPrice=101
        assert await mgr._handle_close_terminal(lot)=='closed'
        mgr._save()
        restored = OrderManager(FakeGW(),object(),mgr._state_path)
        assert restored.get(lot.lot_id).state=='CLOSED'
        assert restored.get(lot.lot_id).exit_reason=='eod'
        cancel_watchers(mgr)
    run(go())


def test_later_position_inside_same_window_is_not_skipped_or_prior_exit_resent(tmp_path):
    async def go():
        service,mgr,gw,_ = make_case(tmp_path)
        assert await service._eod_force_close_once(at()) == []
        first = add_lot(mgr,'first',qty=60)
        await service._eod_force_close_once(at('2026-12-03T15:58:30-05:00'))
        second = add_lot(mgr,'second',qty=40)
        await service._eod_force_close_once(at('2026-12-03T15:59:00-05:00'))
        await service._eod_force_close_once(at('2026-12-03T15:59:30-05:00'))
        assert [r[2] for r in gw.close_calls] == [60,40]
        assert first.state == second.state == 'CLOSING'
        cancel_watchers(mgr)
    run(go())


@pytest.mark.parametrize('filled',[0,40,100])
def test_eod_cancels_pending_then_closes_any_fill_with_correct_reason(tmp_path,filled):
    async def go():
        service,mgr,gw,_ = make_case(tmp_path);lot = add_lot(mgr,state='PENDING')
        lot.entry_trade = FakeTrade(lot.entry_order_id,status='Filled' if filled==100 else 'Submitted',
            qty=100,filled=filled,avg=100)
        await service._eod_force_close_once(at())
        if filled:
            assert lot.state=='CLOSING' and lot.close_reason=='eod'
            assert [r[2] for r in gw.close_calls] == [filled]
        else:
            assert lot.state=='CANCELLED' and lot.exit_reason=='eod_cancel'
            assert not gw.close_calls
            restored = OrderManager(FakeGW(),object(),mgr._state_path)
            assert restored.get(lot.lot_id).exit_reason=='eod_cancel'
        cancel_watchers(mgr)
    run(go())


def test_pending_unknown_and_external_lots_are_not_traded(tmp_path):
    async def go():
        service,mgr,gw,_ = make_case(tmp_path)
        lot = add_lot(mgr,'unknown',state='PENDING');lot.entry_submission_pending=True
        external = add_lot(mgr,'external');external.external_account='isolated-member'
        result = await service._eod_force_close_once(at())
        assert not result[0]['ok'] and result[0]['action']=='wait'
        assert not gw.close_calls and not gw.cancel_calls
    run(go())


def test_unknown_exit_acceptance_never_reissues_on_next_poll(tmp_path):
    async def go():
        service,mgr,gw,_ = make_case(tmp_path);lot=add_lot(mgr)
        gw.place_close=AsyncMock(return_value={'ok':False,'error':'timeout','order_id':None})
        first=await service._eod_force_close_once(at())
        assert not first[0]['ok'] and lot.state=='CLOSING' and lot.close_reason=='eod'
        assert await service._eod_force_close_once(at('2026-12-03T15:59:00-05:00')) == []
        assert gw.place_close.await_count==1 and not gw.stop_only_calls
        cancel_watchers(mgr)
    run(go())
