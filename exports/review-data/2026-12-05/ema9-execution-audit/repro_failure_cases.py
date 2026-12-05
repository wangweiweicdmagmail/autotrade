"""Audit fault injections: assertions document the CURRENT failures, not fixes."""
from types import SimpleNamespace
import pytest
from engine.brokers import LiveBroker
from engine.pine_execution import PineExecutionEngine
from engine.pine_models import PineModelRegistry
from tests.conftest import run
from tests.test_ema9_pullback import SYMBOL, output
from tests.test_pine_market_entry import manager_at
from tests.test_order_lot import FakeGW, mk_mgr, mk_lot, attach, cancel_watchers

@pytest.mark.parametrize('side', ['long','short'])
def test_missing_stop_handle_never_sets_recovery_flag(tmp_path, side):
    sign=1 if side=='long' else -1
    gw=FakeGW(fills={}, positions={'QCOM':sign*10})
    mgr=mk_mgr(gw,tmp_path,'audit-missing-stop')
    mgr.external_adoption_enabled=False
    lot=mk_lot(qty=10,side=side,stop_px=98 if sign==1 else 102)
    lot.limit_type='auto_ema9_pullback';lot.signal_snapshot={'strategy_id':'ema9_pullback'}
    lot.filled_qty=lot.entry_cumulative_qty=10;lot.avg_fill=100;lot.trail_order_id=None
    attach(mgr,lot)
    async def scenario():
        try:
            ok=await mgr._activate_filled_entry(lot,'Filled')
            assert ok is False and lot.state=='ACTIVE'
            assert lot.protection_restore_needed is False # actual defect
            assert any('保护止损' in issue['reason'] for issue in mgr.recovery_status()['issues'])
            await mgr._reconcile_once();await mgr._reconcile_once()
            assert gw.stop_only_calls==[] # actual defect: no recovery scheduled
            # The existing safe recovery path works if the missing flag is set.
            lot.protection_restore_needed=True
            await mgr._reconcile_once()
            assert len(gw.stop_only_calls)==1
        finally:cancel_watchers(mgr)
    run(scenario())

@pytest.mark.parametrize('resolved', ['ACTIVE','FAILED'])
def test_unknown_submission_final_result_is_never_announced(tmp_path,resolved):
    mgr,gw=manager_at(tmp_path);events=[]
    async def uncertain(*args,**kwargs):
        gw.calls.append(args)
        return {'ok':False,'entry_order_id':11,'stop_order_id':12,'error':'timeout; acceptance unknown'}
    gw.place_market_with_stop=uncertain
    engine=PineExecutionEngine(LiveBroker(mgr),model=PineModelRegistry.load().get('ema9_pullback'),
        emit=lambda event,**payload:events.append((event,payload)))
    engine.start([SYMBOL],800,{SYMBOL:1})
    run(engine.on_price(SYMBOL,100,output(1),600))
    assert len(gw.calls)==1
    assert any(n=='pyramid_order_failed' for n,_ in events)
    assert not engine.get_instance(SYMBOL).lot_ids
    lot=mgr.get(mgr.list_lots()[0]['lot_id'])
    lot.state=resolved;lot.entry_submission_pending=False
    if resolved=='ACTIVE':lot.filled_qty=lot.entry_cumulative_qty=lot.qty;lot.avg_fill=100.05
    else:lot.note='broker definitively rejected'
    run(engine.adopt_manual_lots(mgr.list_lots(active_only=True)))
    run(engine.on_price(SYMBOL,100,output(1,stamp=1300,signal=0),605))
    result=[n for n,_ in events if n in ('pyramid_entry_filled','pyramid_entry_ended')]
    assert result==[] # actual defect: reconciled result is silent
    assert len([n for n,_ in events if n=='pyramid_order_failed'])==1
    run(engine.on_price(SYMBOL,100,output(1,stamp=1600),610))
    assert len(gw.calls)==1 # no duplicate parent order despite unknown result
