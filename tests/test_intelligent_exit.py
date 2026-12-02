"""Intelligent breakeven v2; all broker/state effects are isolated."""
import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from console.schemas import IntelligentExitOptions, SettingsRequest
from execution.intelligent_exit import STATE_KEY, plan_exit
from execution.order_lot import ACTIVE, CLOSING, CLOSED
from .conftest import run
from .test_candidate_order_policy import NOW, policy
from .test_order_lot import FakeGW, FakeTrade, mk_mgr, mk_lot, alive_trail, attach


def case(tmp_path, side='long', price=102, count=-3, live=True):
    gw = FakeGW(fills={}, positions={'QCOM': 10 if side == 'long' else -10})
    gw.enabled = live
    mgr = mk_mgr(gw, tmp_path, 'smart')
    lot = mk_lot(state=ACTIVE, side=side, qty=10, stop_px=95 if side == 'long' else 105)
    lot.avg_fill = 100
    lot.filled_qty = 10
    lot.entry_time = NOW-100
    attach(mgr, lot, trail=alive_trail(lot))
    options = IntelligentExitOptions(enabled=True).dict()
    mgr.intelligent_exit_options = lambda: dict(options)
    mgr._start_close_watch = lambda *args: None
    mgr._start_partial_watch = lambda *args: None
    mgr._start_exit_watch = lambda *args: None
    data = {'bar': {'time': int(NOW)//300*300, 'close': price}, 'price_observed_at': NOW,
            'market_1m': {'bar_c': {'time': int(NOW)//60*60-60}},
            'td_exit_1m_c': {'version': 1, 'time': int(NOW)//60*60-60, 'count': count,
                            'interval_seconds': 60, 'comparison_bars': 4, 'session': 'regular'}}
    return mgr, lot, gw, data, options


def quote(data, price, now):
    data['bar']={'time': int(now)//300*300, 'close': price, 'high': 500, 'low': 1}
    data['price_observed_at']=now
    data['market_1m']={'bar_c': {'time': int(now)//60*60-60}}


@pytest.mark.parametrize('side,prices,stops', [
    ('long',[100,99,103,102,104,105,108],[95,95,98,98,99,100,100]),
    ('short',[100,101,97,98,96,95,92],[105,105,102,102,101,100,100])])
def test_initial_distance_trail_only_reduces_risk_and_stops_permanently_at_cost(tmp_path, side, prices, stops):
    mgr,lot,gw,data,options=case(tmp_path,side)
    options['timed_breakeven_enabled']=False
    for i,(price,stop) in enumerate(zip(prices,stops)):
        quote(data,price,NOW+i)
        result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+i))
        assert result['ok'] and lot.stop_px==stop
    assert gw.stop_px_calls==([98,99,100] if side=='long' else [102,101,100])
    assert lot.signal_snapshot[STATE_KEY]['breakeven_completed']
    assert not gw.close_calls


def test_user_example_500_risk_plus_300_mfe_leaves_200_planned_risk(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=103)
    lot.qty=lot.filled_qty=100;lot.trail_trade.order.totalQuantity=100
    options['timed_breakeven_enabled']=False
    outcome=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    assert outcome['action']=='stop_updated' and lot.stop_px==98
    assert (lot.avg_fill-lot.init_stop_px)*100==500
    assert (103-lot.avg_fill)*100==300
    assert (lot.avg_fill-lot.stop_px)*100==200
    quote(data,102,NOW+1)
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))['action']=='waiting'
    assert lot.stop_px==98


@pytest.mark.parametrize('side', ['long','short'])
def test_distance_is_frozen_actual_average_to_initial_stop_not_current_stop_or_remaining_qty(tmp_path,side):
    mgr,lot,gw,data,options=case(tmp_path,side,104 if side=='long' else 96)
    lot.avg_fill=101 if side=='long' else 99
    lot.stop_px=98 if side=='long' else 102
    lot.filled_qty=2
    lot.trail_trade.order.totalQuantity=2
    result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    assert result['action']=='waiting'  # 104-6 == 98, 96+6 == 102
    assert lot.signal_snapshot[STATE_KEY]['trailing_basis']['distance']==6
    quote(data,105 if side=='long' else 95,NOW+1)
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))['action']=='stop_updated'
    assert lot.stop_px==(99 if side=='long' else 101)


@pytest.mark.parametrize('count',[-9,-4,-3,0,3,4,9])
def test_td_no_longer_causes_any_exit_or_half(tmp_path,count):
    mgr,lot,gw,data,options=case(tmp_path,price=99,count=count)
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='waiting'
    assert not gw.close_calls and not gw.stop_qty_calls


@pytest.mark.parametrize('reason',['off','external','pending','closing','zero','partial','submission_unknown','stale','offline'])
def test_ineligible_positions_never_change_orders(tmp_path,reason):
    mgr,lot,gw,data,options=case(tmp_path)
    if reason=='off':options['enabled']=False
    elif reason=='external':lot.external_account='TEST-ACCOUNT'
    elif reason=='pending':lot.state='PENDING'
    elif reason=='closing':lot.state='CLOSING'
    elif reason=='zero':lot.filled_qty=0
    elif reason=='partial':lot.partial_exit={'state':'unknown'}
    elif reason=='submission_unknown':lot.entry_submission_pending=True
    elif reason=='stale':mgr.market_health=lambda:{'stale':True}
    else:gw._connected=False
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='waiting'
    assert not gw.close_calls and not gw.stop_px_calls


@pytest.mark.parametrize('fault',['stale','future','pre_entry','wick_only','nan','wrong_bar','no_cost','no_initial','parent_open'])
def test_trail_only_uses_fresh_post_entry_observed_close(tmp_path,fault):
    mgr,lot,gw,data,options=case(tmp_path)
    if fault=='stale':data['price_observed_at']=NOW-46
    elif fault=='future':data['price_observed_at']=NOW+1
    elif fault=='pre_entry':lot.entry_time=NOW-1;data['price_observed_at']=NOW-2
    elif fault=='wick_only':data['bar'].update(close=99,high=110)
    elif fault=='nan':data['bar']['close']=float('nan')
    elif fault=='wrong_bar':data['bar']['time']-=300
    elif fault=='no_cost':lot.avg_fill=0
    elif fault=='no_initial':lot.init_stop_px=0
    else:lot.entry_trade=FakeTrade(8801,status='Submitted',filled=10,avg=100,qty=20)
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='waiting'
    assert not gw.stop_px_calls and not gw.close_calls


@pytest.mark.parametrize('side',['long','short'])
def test_five_full_minute_timer_is_independent_of_trailing_and_td(tmp_path,side):
    mgr,lot,gw,data,options=case(tmp_path,side,103 if side=='long' else 97)
    options['trailing_enabled']=False
    lot.entry_time=NOW-300
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='waiting'
    quote(data,103 if side=='long' else 97,NOW+55);data.pop('td_exit_1m_c')
    outcome=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+55))
    assert outcome['action']=='stop_updated' and lot.stop_px==100
    assert lot.signal_snapshot[STATE_KEY]['breakeven_completed']
    assert lot.signal_snapshot[STATE_KEY]['timed_breakeven_done']


@pytest.mark.parametrize('side,price',[('long',99),('long',100),('short',101),('short',100)])
def test_losing_or_at_cost_timer_uses_market_exit_not_an_illegal_stop(tmp_path,side,price):
    mgr,lot,gw,data,options=case(tmp_path,side,price,live=False)
    lot.entry_time=NOW-365
    result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    assert result['action']=='close_submitted' and lot.state==CLOSED
    assert lot.exit_reason=='intelligent_timed_breakeven' and not gw.stop_px_calls


@pytest.mark.parametrize('side',['long','short'])
@pytest.mark.parametrize('price_offset',[-1,0,1])
def test_exact_ten_minute_deadline_forces_cost_even_with_both_optional_rules_off(tmp_path,side,price_offset):
    price=100+price_offset*(1 if side=='long' else -1)
    mgr,lot,gw,data,options=case(tmp_path,side,price,live=False)
    options.update(timed_breakeven_enabled=False,trailing_enabled=False)
    lot.entry_time=NOW-600
    data.pop('market_1m')  # hard deadline does not wait for a closed-minute worker
    result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    assert result['forced'] and result['exit_reason']=='intelligent_ten_minute_breakeven'
    if price_offset>0:
        assert result['action']=='stop_updated' and lot.stop_px==100
    else:
        assert result['action']=='close_submitted' and lot.state==CLOSED


def test_before_deadline_does_not_force_and_after_deadline_cannot_lock_further_profit(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=103)
    options.update(timed_breakeven_enabled=False,trailing_enabled=False)
    lot.entry_time=NOW-599.9
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='waiting'
    quote(data,103,NOW+1)
    result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))
    assert result['action']=='stop_updated' and lot.stop_px==100
    quote(data,115,NOW+20)
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+20))['action']=='waiting'
    assert gw.stop_px_calls==[100]


def test_late_parent_average_or_corrupt_basis_cannot_invent_a_new_distance(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=102)
    run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    lot.avg_fill=101
    quote(data,110,NOW+1)
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))['action']=='waiting'
    assert gw.stop_px_calls==[97]
    # Hard deadline still uses the corrected actual cost.
    quote(data,110,NOW+600)
    result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+600))
    assert result['action']=='stop_updated' and lot.stop_px==101


@pytest.mark.parametrize('side,avg,expected',[('long',100.003,100.01),('short',99.997,99.99)])
def test_cost_cap_uses_legal_cent_without_leaving_residual_risk(tmp_path,side,avg,expected):
    mgr,lot,gw,data,options=case(tmp_path,side,110 if side=='long' else 90)
    lot.avg_fill=avg
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='stop_updated'
    assert lot.stop_px==expected and lot.signal_snapshot[STATE_KEY]['breakeven_completed']


def test_restart_restores_peak_fixed_distance_and_completion(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=103)
    run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    restored=mk_mgr(gw,tmp_path,'smart');restored.intelligent_exit_options=lambda:options
    live=restored._lots[lot.lot_id];live.trail_trade=alive_trail(live)
    quote(data,102,NOW+1)
    assert run(restored.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))['action']=='waiting'
    assert live.stop_px==98 and live.signal_snapshot[STATE_KEY]['favorable_price']==103
    quote(data,106,NOW+2)
    run(restored.protect_intelligent_exit(lot.lot_id,data,now=NOW+2))
    again=mk_mgr(gw,tmp_path,'smart');again.intelligent_exit_options=lambda:options
    assert run(again.protect_intelligent_exit(lot.lot_id,data,now=NOW+3))['action']=='waiting'
    assert gw.stop_px_calls==[98,100]


def test_failed_stop_preserves_peak_and_crossed_target_uses_coordinated_close(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=104)
    options['timed_breakeven_enabled']=False
    async def reject(*args):return False
    gw.modify_stop=reject
    assert not run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['ok']
    assert lot.stop_px==95 and lot.signal_snapshot[STATE_KEY]['favorable_price']==104
    quote(data,98,NOW+1)
    result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))
    assert result['action']=='close_submitted' and lot.state==CLOSING
    assert gw.close_calls[0][-1].order.orderType=='MKT' and len(gw.close_calls)==1


def test_unknown_full_exit_stays_closing_and_never_resends_or_adds_protection(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=99)
    lot.entry_time=NOW-600
    async def unknown(*args,**kwargs):
        gw.close_calls.append(args);return {'ok':False,'error':'timeout'}
    gw.place_close=unknown
    assert not run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['ok']
    assert lot.state==CLOSING
    run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))
    assert len(gw.close_calls)==1 and not gw.stop_only_calls


def test_concurrent_calls_and_disable_before_market_submission(tmp_path):
    async def go():
        mgr,lot,gw,data,options=case(tmp_path,price=103)
        results=await asyncio.gather(*(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW) for _ in range(3)))
        assert sum(r['action']=='stop_updated' for r in results)==1
        assert gw.stop_px_calls==[98]
    run(go())
    mgr,lot,gw,data,options=case(tmp_path/'off',price=99)
    lot.entry_time=NOW-600
    original=mgr.close_lot
    async def disable(*args,**kwargs):
        options['enabled']=False
        return await original(*args,**kwargs)
    mgr.close_lot=disable
    assert not run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['ok']
    assert not gw.close_calls and lot.state==ACTIVE


def test_stop_that_fills_before_amendment_is_left_to_reconciliation(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=103)
    lot.trail_trade.orderStatus.filled=1
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='waiting'
    assert not gw.stop_px_calls and not gw.close_calls


@pytest.mark.parametrize('source',[{}, {'strategy_id':'ema7_autotrade_v2'}, {'opening_breakout_id':'sample'},
                                 {'golden_signal_id':'sample'}, {'candidate_order_policy':policy()}])
def test_all_console_strategies_are_in_scope_without_candidate_membership(tmp_path,source):
    mgr,lot,gw,data,options=case(tmp_path,price=103)
    lot.signal_snapshot=source
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='stop_updated'


def test_global_module_owns_candidate_timer_but_indicator_trail_remains_independent(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path)
    lot.signal_snapshot['candidate_order_policy']=policy(trailing_enabled=True)
    mgr.candidate_protection_options=lambda:policy(trailing_enabled=True)
    effective=mgr._effective_candidate_policy(lot.signal_snapshot['candidate_order_policy'])
    assert not effective['timed_breakeven_enabled'] and effective['trailing_enabled']


def test_settings_migrate_legacy_without_rewriting_disk_and_rollback_failed_save(console_app,monkeypatch):
    c=console_app
    assert c.settings._intelligent_exit()==IntelligentExitOptions().dict()
    c.settings._settings['intelligent_exit']={'version':1,'enabled':True,'breakeven_minutes':120}
    migrated=c.settings._intelligent_exit()
    assert migrated==IntelligentExitOptions(enabled=True,breakeven_minutes=10).dict()
    assert c.settings._settings['intelligent_exit']['version']==1
    result=run(c.settings.api_update_settings(SettingsRequest(intelligent_exit=IntelligentExitOptions(enabled=True))))
    assert result['intelligent_exit']==IntelligentExitOptions(enabled=True).dict()
    before=deepcopy(c.settings._intelligent_exit())
    monkeypatch.setattr(c.settings,'_save_settings',lambda:False)
    with pytest.raises(HTTPException,match='保存失败'):
        run(c.settings.api_update_settings(SettingsRequest(intelligent_exit=IntelligentExitOptions())))
    assert c.settings._intelligent_exit()==before


@pytest.mark.parametrize('changes',[{'enabled':'true'},{'breakeven_minutes':0},{'breakeven_minutes':11},
                                    {'breakeven_minutes':1.5},{'trailing_enabled':'true'},{'version':1},{'unexpected':True}])
def test_invalid_and_old_client_settings_rejected(changes):
    with pytest.raises(ValidationError):IntelligentExitOptions(**changes)


def test_monitor_calls_global_protection_before_skipping_pyramid_and_signal_profiles(console_app,monkeypatch):
    from console.services import monitoring
    c=console_app;c.gateway._connected=True
    c.settings._settings['intelligent_exit']=IntelligentExitOptions(enabled=True).dict()
    monkeypatch.setattr(c.system,'_is_trading_hours',lambda:True)
    monkeypatch.setattr(c.collector,'data_health',lambda:{'stale':False})
    monkeypatch.setattr(c.collector,'latest',lambda:{})
    monkeypatch.setattr(c.monitoring,'_is_pyramid_lot',lambda lot:True)
    monkeypatch.setattr(c.order_mgr,'list_lots',lambda **kwargs:[{'lot_id':'pyramid','state':'ACTIVE','symbol':'TEST','side':'long'}])
    protect=AsyncMock(return_value={'ok':True,'action':'waiting'})
    monkeypatch.setattr(c.order_mgr,'protect_intelligent_exit',protect)
    ticks=[]
    async def tick(*args):
        if ticks:raise asyncio.CancelledError
        ticks.append(True)
    monkeypatch.setattr(monitoring.asyncio,'sleep',tick)
    with pytest.raises(asyncio.CancelledError):run(c.monitoring._auto_breakeven_loop())
    protect.assert_awaited_once()


def test_multiple_lots_keep_independent_distances_and_existing_other_stops(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=103)
    second=mk_lot(lot_id='second',state=ACTIVE,qty=10,stop_px=90)
    second.avg_fill=100;second.filled_qty=10;second.entry_time=NOW-100
    attach(mgr,second,trail=alive_trail(second))
    run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    assert second.stop_px==90
    run(mgr.protect_intelligent_exit(second.lot_id,data,now=NOW))
    assert lot.stop_px==98 and second.stop_px==93
    assert lot.signal_snapshot[STATE_KEY]['trailing_basis']['distance']==5
    assert second.signal_snapshot[STATE_KEY]['trailing_basis']['distance']==10


def test_deadline_closes_only_actual_remainder_after_an_earlier_reduction(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=99)
    lot.entry_time=NOW-600;lot.filled_qty=4;lot.close_filled_qty=6
    lot.trail_trade.order.totalQuantity=4;gw._pos={'QCOM':4}
    result=run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    assert result['action']=='close_submitted' and gw.close_calls[0][2]==4
    assert lot.close_requested_qty==4


def test_already_profitable_stop_completes_without_loosen_or_extra_orders(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=105)
    lot.stop_px=101
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))['action']=='waiting'
    assert lot.signal_snapshot[STATE_KEY]['breakeven_completed']
    assert lot.stop_px==101 and not gw.stop_px_calls and not gw.close_calls


def test_failed_and_out_of_order_quotes_do_not_erase_the_persisted_peak(tmp_path):
    mgr,lot,gw,data,options=case(tmp_path,price=104)
    run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW))
    data['price_observed_at']=NOW-1;data['bar']['close']=108
    assert run(mgr.protect_intelligent_exit(lot.lot_id,data,now=NOW+1))['action']=='waiting'
    assert lot.signal_snapshot[STATE_KEY]['favorable_price']==104 and gw.stop_px_calls==[99]
