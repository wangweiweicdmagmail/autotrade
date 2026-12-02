"""Manual pricing fallback and fill calibration; temporary state and broker doubles only."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from execution.entry_price import reference, state, pricing_view, CALIBRATION
from engine.quote_feed import QuoteFeed
from console.schemas import LimitStopOrderRequest
from .test_confirmed_minute_quotes import market_data, STAMP, NOW
from .confirmed_minute_helpers import minute_data
from .test_manual_market_direction import manual_market
from .test_order_lot import FakeGW, FakeTrade, mk_mgr, mk_lot, alive_trail, attach, cancel_watchers
from .conftest import run

SYMBOL = 'NASDAQ:NVDA'


def minute_quote(at=NOW, **changes):
    return dict(type='minute_price',contract=1,source='tv_1m_update',symbol=SYMBOL,
                time=int(at//60)*60,open=100,high=102,low=99,close=101,volume=100,
                observed_at=at,**changes)


def test_recent_minute_is_accepted_without_quote_and_without_renewing_its_time():
    data=market_data();data['quote']=None;data['minute_price']=minute_quote()
    ref=reference(data,SYMBOL,NOW+60)
    assert ref['ready'] and ref['source']=='minute_update' and ref['price']==101 and ref['at']==NOW
    assert not reference(data,SYMBOL,NOW+60.001)['ready']
    assert state(data,SYMBOL,NOW+20)['quote_ready']
    original=deepcopy(data)
    view=pricing_view(data,SYMBOL,NOW+20)
    assert view['bar']['close']==101 and view['price_observed_at']==NOW
    assert data==original


def test_confirmed_minute_close_and_older_quote_have_the_same_sixty_second_manual_limit():
    data=market_data();data['quote']=None
    data['market_1m']={'bar_c':{'time':STAMP-60,'open':99,'high':101,'low':98,'close':100}}
    assert reference(data,SYMBOL,STAMP+60)['source']=='minute_close'
    assert not reference(data,SYMBOL,STAMP+60.001)['ready']
    data.pop('market_1m');data['quote_display']={'contract':1,'symbol':SYMBOL,
        'last_price':101,'last_price_time':NOW-50,'observed_at':NOW,'bid':100}
    assert reference(data,SYMBOL,NOW)['price']==101
    assert not reference(data,SYMBOL,NOW+11)['ready']


@pytest.mark.parametrize('fault',['wrong_symbol','future','closed_history','zero','delayed','heartbeat_only'])
def test_invalid_or_unrelated_updates_cannot_become_manual_references(fault):
    data=market_data();data['quote']=None
    if fault=='delayed':data['quote']=dict(contract=1,symbol=SYMBOL,price=100,price_time=NOW,observed_at=NOW,update_mode='delayed_streaming_900')
    elif fault=='heartbeat_only':data.update(price_observed_at=NOW)
    else:
        data['minute_price']=minute_quote()
        if fault=='wrong_symbol':data['minute_price']['symbol']='NASDAQ:OTHER'
        elif fault=='future':data['minute_price']['observed_at']=NOW+1
        elif fault=='closed_history':data['minute_price']['time']-=86400
        else:data['minute_price']['close']=0
    assert not reference(data,SYMBOL,NOW)['ready']


def test_minute_push_is_kept_separate_from_quote_and_indicators_and_rejects_replay():
    collector=SimpleNamespace(symbols=[SYMBOL],_send_control=lambda _:None)
    feed=QuoteFeed(collector)
    assert feed.accept_minute_price(minute_quote(),NOW)
    assert not feed.accept_minute_price(minute_quote(),NOW)
    old=minute_quote();old['time']-=60
    assert not feed.accept_minute_price(old,NOW)
    raw={SYMBOL:{'data_mode':'closed_minute_v1','bar':{'close':90},'e9pb':{'ema_9':91}}}
    out=feed.overlay(raw,NOW)[SYMBOL]
    assert out['quote'] is None and feed.fresh(SYMBOL,NOW) is None
    assert out['bar']['close']==90 and out['e9pb']['ema_9']==91
    assert out['entry_reference']['price']==101
    feed.clear();assert not feed.minute_prices


def test_manual_api_uses_minute_and_does_not_wait_for_quote(manual_market,monkeypatch):
    c=manual_market;at=c.data['bar']['time']
    c.data.update(data_mode='closed_minute_v1',minute_confirmed_at=at,quote=None,
        **minute_data(at,1,vwap=99))
    c.data['market_1m']['bar_c'].update(open=99,high=101,low=98,close=100)
    c.app.order_mgr.manual_entry_admission=c.app.research.check_manual_entry
    wait=AsyncMock(side_effect=AssertionError('manual entry must not wait for Quote'))
    monkeypatch.setattr(c.app.collector,'ensure_quote',wait)
    request=LimitStopOrderRequest(symbol=SYMBOL,side='long',limit_type='market',entry_mode='rhythm_atr',limit_px=1,stop_px=1)
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    wait.assert_not_awaited()
    sent=c.place.await_args.kwargs
    assert sent['entry_order_type']=='MKT' and sent['manual_entry']
    policy=sent['signal_snapshot'][CALIBRATION]
    assert policy['risk_distance']==pytest.approx(sent['risk_ref_px']-sent['stop_px'])
    assert sent['signal_snapshot']['manual_entry_reference']['source']=='minute_close'
    assert sent['qty']*policy['risk_distance']<=800


@pytest.mark.parametrize('side,cost,target',[('long',101,96),('short',99,104),('long',99,95),('short',101,105)])
def test_fill_stop_calibration_reanchors_adverse_slippage_and_never_widens(side,cost,target,tmp_path):
    async def go():
        gw=FakeGW();mgr=mk_mgr(gw,tmp_path,'calibration');lot=mk_lot(state='ACTIVE',limit_type='market',side=side,stop_px=95 if side=='long' else 105)
        lot.entry_order_type='MKT';lot.avg_fill=cost;lot.filled_qty=100;lot.entry_cumulative_qty=100
        lot.signal_snapshot[CALIBRATION]={'version':1,'state':'planned','risk_distance':5}
        attach(mgr,lot,trail=alive_trail(lot))
        await mgr._calibrate_manual_fill_unlocked(lot)
        assert lot.stop_px==target and lot.init_entry_px==cost and lot.init_stop_px==target
        assert lot.init_risk_usd<=500
        assert lot.signal_snapshot[CALIBRATION]['state']=='calibrated'
        before=len(gw.stop_px_calls);await mgr._calibrate_manual_fill_unlocked(lot)
        assert len(gw.stop_px_calls)==before
        assert not gw.cancel_calls and not gw.close_calls and not gw.stop_only_calls
    run(go())


def test_partial_fill_average_is_recalibrated_and_unknown_result_is_only_reconciled(tmp_path):
    async def go():
        gw=FakeGW();mgr=mk_mgr(gw,tmp_path,'partial');lot=mk_lot(state='PENDING',limit_type='market')
        lot.entry_order_type='MKT';lot.avg_fill=101;lot.filled_qty=30;lot.entry_cumulative_qty=30
        lot.signal_snapshot[CALIBRATION]={'version':1,'state':'planned','risk_distance':5}
        attach(mgr,lot,trail=alive_trail(lot))
        await mgr._calibrate_manual_fill_unlocked(lot)
        lot.avg_fill=102;lot.filled_qty=100;lot.entry_cumulative_qty=100
        await mgr._calibrate_manual_fill_unlocked(lot)
        assert gw.stop_px_calls==[96,97]
        lot.avg_fill=103
        gw.modify_stop=AsyncMock(return_value=False)
        await mgr._calibrate_manual_fill_unlocked(lot)
        await mgr._calibrate_manual_fill_unlocked(lot)
        assert gw.modify_stop.await_count==1 and lot.signal_snapshot[CALIBRATION]['state']=='unconfirmed'
        lot.trail_trade.order.auxPrice=98
        await mgr._calibrate_manual_fill_unlocked(lot,reconciled=True)
        assert lot.stop_px==98 and lot.signal_snapshot[CALIBRATION]['state']=='calibrated'
        assert gw.modify_stop.await_count==1
    run(go())


def test_unknown_calibration_survives_reload_and_does_not_consume_a_newer_fill(tmp_path):
    async def go():
        gw=FakeGW();mgr=mk_mgr(gw,tmp_path,'reload');lot=mk_lot(state='PENDING',limit_type='market')
        lot.entry_order_type='MKT';lot.avg_fill=101;lot.filled_qty=30;lot.entry_cumulative_qty=30
        lot.signal_snapshot[CALIBRATION]={'version':1,'state':'planned','risk_distance':5}
        attach(mgr,lot,trail=alive_trail(lot))
        gw.modify_stop=AsyncMock(return_value=False)
        await mgr._calibrate_manual_fill_unlocked(lot)
        restored=mk_mgr(gw,tmp_path,'reload');copy=restored._lots[lot.lot_id]
        copy.avg_fill=103;copy.filled_qty=100;copy.entry_cumulative_qty=100
        copy.trail_trade=alive_trail(copy,aux=96)
        await restored._calibrate_manual_fill_unlocked(copy)
        assert gw.modify_stop.await_count==1
        await restored._calibrate_manual_fill_unlocked(copy,reconciled=True)
        assert copy.signal_snapshot[CALIBRATION]['last_fill']==[30,101]
        async def confirmed(unit,target):
            unit.trail_trade.order.auxPrice=target
            return True
        gw.modify_stop=AsyncMock(side_effect=confirmed)
        await restored._calibrate_manual_fill_unlocked(copy,reconciled=True)
        assert copy.stop_px==98 and gw.modify_stop.await_count==1
    run(go())


def test_calibration_distinguishes_unsent_cooldown_from_unknown_exception(tmp_path):
    import time
    async def go():
        gw=FakeGW();mgr=mk_mgr(gw,tmp_path,'cooldown');lot=mk_lot(state='ACTIVE',limit_type='market')
        lot.entry_order_type='MKT';lot.avg_fill=101;lot.filled_qty=100
        lot.signal_snapshot[CALIBRATION]={'version':1,'state':'planned','risk_distance':5}
        attach(mgr,lot,trail=alive_trail(lot))
        lot.trail_modify_blocked_until=time.time()+60
        await mgr._calibrate_manual_fill_unlocked(lot)
        assert lot.signal_snapshot[CALIBRATION]['state']=='planned' and not gw.stop_px_calls
        lot.trail_modify_blocked_until=0
        gw.modify_stop=AsyncMock(side_effect=TimeoutError('unknown broker result'))
        await mgr._calibrate_manual_fill_unlocked(lot)
        await mgr._calibrate_manual_fill_unlocked(lot)
        assert gw.modify_stop.await_count==1 and lot.signal_snapshot[CALIBRATION]['state']=='unconfirmed'
    run(go())


@pytest.mark.parametrize('status,qty',[('Filled',100),('Cancelled',30)])
def test_real_entry_transition_calibrates_the_same_protection(status,qty,tmp_path):
    async def go():
        gw=FakeGW();mgr=mk_mgr(gw,tmp_path,'terminal');lot=mk_lot(limit_type='market')
        lot.entry_order_type='MKT'
        lot.signal_snapshot[CALIBRATION]={'version':1,'state':'planned','risk_distance':5}
        entry=FakeTrade(lot.entry_order_id,status=status,filled=qty,avg=101,qty=100,order_type='MKT')
        trail=alive_trail(lot);trail_id=trail.order.orderId
        attach(mgr,lot,entry=entry,trail=trail)
        try:
            assert await mgr._handle_entry_terminal(lot)
            assert lot.state=='ACTIVE' and lot.filled_qty==qty and lot.stop_px==96
            assert lot.trail_trade.order.orderId==trail_id
            assert not gw.stop_only_calls and not gw.close_calls and not gw.cancel_calls
        finally:cancel_watchers(mgr)
    run(go())


def test_recent_manual_price_bypasses_unrelated_pool_health_but_not_final_admission(tmp_path):
    from .test_risk_exposure import make_mgr
    from execution.entry_price import POLICY
    async def go():
        mgr=make_mgr(tmp_path)
        mgr.market_health=lambda:{'trade_allowed':False,'reason':'unrelated stock recovery'}
        mgr._gw.place_market_with_stop=AsyncMock(return_value={'ok':True,'dry_run':True,'entry_order_id':1,'stop_order_id':2})
        evidence={'entry_reference':{'ready':True,'policy':POLICY},'entry_policy':'stock_vwap_side_v1'}
        mgr.manual_entry_admission=lambda *a,**kw:{'ok':True,'evidence':evidence}
        lot,error=await mgr.place_limit_stop_lot('NASDAQ:AAA','long',10,100,95,manual_entry=True,limit_type='market',entry_order_type='MKT')
        assert lot is not None,error
        mgr.manual_entry_admission=lambda *a,**kw:{'ok':False,'reason':'expired stock price'}
        lot,error=await mgr.place_limit_stop_lot('NASDAQ:BBB','long',10,100,95,manual_entry=True,limit_type='market',entry_order_type='MKT')
        assert lot is None and error=='expired stock price'
        lot,error=await mgr.place_limit_stop_lot('NASDAQ:CCC','long',10,100,95,limit_type='auto_fixture',entry_order_type='MKT')
        assert lot is None and '行情数据陈旧' in error
        assert mgr._gw.place_market_with_stop.await_count==1
    run(go())


@pytest.mark.parametrize('fault',['closing','old_order','strategy','external','already_protected'])
def test_calibration_never_changes_other_orders_or_overrides_exit(fault,tmp_path):
    async def go():
        gw=FakeGW();mgr=mk_mgr(gw,tmp_path,fault);lot=mk_lot(state='ACTIVE',limit_type='market')
        lot.entry_order_type='MKT';lot.avg_fill=101;lot.filled_qty=100
        lot.signal_snapshot[CALIBRATION]={'version':1,'state':'planned','risk_distance':5}
        attach(mgr,lot,trail=alive_trail(lot))
        if fault=='closing':lot.state='CLOSING'
        elif fault=='old_order':lot.signal_snapshot.clear()
        elif fault=='strategy':lot.signal_snapshot['strategy_id']='ema9'
        elif fault=='external':lot.external_account='test-account'
        else:lot.breakeven_reached=True
        await mgr._calibrate_manual_fill_unlocked(lot)
        assert not gw.stop_px_calls
    run(go())
