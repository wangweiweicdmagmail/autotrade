"""Synthetic read-only broker proof and temporary ledgers, with no live connections."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import time
import pytest
from starlette.testclient import TestClient
from execution.order_lot import OrderLot
from execution.record_cleanup import build_plans
from execution.state_store import ExecutionStateStore
from .test_risk_exposure import make_mgr
from .conftest import run


def row(symbol='NYSE:TEST', lot_id='lot-fixture'):
    return OrderLot(lot_id=lot_id,symbol=symbol,side='long',qty=10,entry_px=100,stop_px=99,trail_amount=0,
        state='ACTIVE',filled_qty=10,avg_fill=100,entry_order_id=11,entry_cumulative_qty=10,
        entry_time=time.time()-100,entry_broker_time=time.time()-100,init_risk_usd=10)


def facts(lot=None):
    lot=lot or row();now=time.time();symbol=lot.symbol.split(':')[-1]
    return {'version':1,'source':'ibkr_record_cleanup_v1','checked_at':now,'accounts':['A'],
        'master_account':'F','fa_group':'group','positions':[{'symbol':symbol,'account':'A','qty':0}],
        'orders':[],'unstable_symbols':[],
        'fills':[{'symbol':symbol,'account':'F','exec_id':'entry-1','order_id':11,'perm_id':111,
                  'ref':f'autotrade:{lot.lot_id}:entry','side':'BOT','qty':10,'price':100,'at':now-100},
                 {'symbol':symbol,'account':'F','exec_id':'exit-1','order_id':-3,'perm_id':112,
                  'ref':'ActivityMonitor','side':'SLD','qty':4,'price':101,'at':now-50},
                 {'symbol':symbol,'account':'F','exec_id':'exit-2','order_id':-3,'perm_id':112,
                  'ref':'ActivityMonitor','side':'SLD','qty':6,'price':102,'at':now-49}],
        'completed':[{'symbol':symbol,'account':'F','fa_group':'group','ref':f'autotrade:{lot.lot_id}:entry',
                      'perm_id':111,'status':'Filled','filled_quantity':10},
                     {'symbol':symbol,'account':'F','fa_group':'group','ref':'ActivityMonitor',
                      'perm_id':112,'status':'Filled','filled_quantity':10}]}


def manager(tmp_path):
    m=make_mgr(tmp_path);lot=row();m._lots[lot.lot_id]=lot;m._save()
    snapshot=facts(lot);m._gw.record_cleanup_snapshot=AsyncMock(return_value=snapshot)
    m._gw.place_limit_with_stop=AsyncMock(side_effect=AssertionError('No broker writes allowed'))
    return m,lot,snapshot


def test_preview_and_confirm_preserve_history_and_atomic_archive(tmp_path):
    m,lot,snapshot=manager(tmp_path)
    async def scenario():
        before=lot.to_dict()
        p=await m.preview_record_cleanup()
        assert len(p['candidates'])==1 and not p['blocked']
        assert lot.to_dict()==before and 'replacement' not in p['candidates'][0]
        lot.mfe=55;lot.last_px=103  # Marks do not invalidate identity or get overwritten.
        result=await m.cleanup_records(p['candidates'],'trader-one')
        assert result['ok'];actual=m.get(lot.lot_id)
        assert actual.state=='CLOSED' and actual.filled_qty==actual.close_filled_qty==10
        assert actual.avg_fill==100 and actual.exit_px==101.6 and actual.realized_pnl==16
        assert actual.mfe==55 and actual.last_px==103
        assert actual.closed_at==snapshot['fills'][-1]['at']
        assert actual.signal_snapshot['record_cleanup']['trader']=='trader-one'
        loaded=ExecutionStateStore(m._state_path);state=loaded.load()
        assert state['lots'][0]['state']=='CLOSED'
        assert len(loaded.archive_records())==1
        with pytest.raises(ValueError):await m.cleanup_records(p['candidates'],'trader-one')
        assert len(loaded.archive_records())==1
        m._gw.place_limit_with_stop.assert_not_awaited()
    run(scenario())


@pytest.mark.parametrize('fault',['position','hedged_accounts','order','scope','entry_ref','entry_id',
 'entry_price','missing_fill','foreign_fa','extra_entry','partial','unknown','multiple','unstable','stale'])
def test_uncertain_or_existing_orders_are_preserved(fault):
    lot=row();s=facts(lot);lots=[lot.to_dict()]
    if fault=='position':s['positions'][0]['qty']=10
    elif fault=='hedged_accounts':s['positions']=[{'symbol':'TEST','account':'A','qty':10},{'symbol':'TEST','account':'B','qty':-10}]
    elif fault=='order':s['orders']=[{'symbol':'TEST'}]
    elif fault=='scope':s['accounts']=[]
    elif fault=='entry_ref':s['fills'][0]['ref']='autotrade:another:entry'
    elif fault=='entry_id':s['fills'][0]['order_id']=44
    elif fault=='entry_price':s['fills'][0]['price']=110
    elif fault=='missing_fill':s['fills'].pop()
    elif fault=='foreign_fa':s['completed'][-1]['fa_group']='other'
    elif fault=='extra_entry':s['fills'].append({**s['fills'][0],'exec_id':'another-entry','ref':'another'})
    elif fault=='partial':lots[0]['partial_exit']={'pending':True}
    elif fault=='unknown':lots[0]['entry_submission_pending']=True
    elif fault=='multiple':lots.append({**lots[0],'lot_id':'sibling'})
    elif fault=='unstable':s['unstable_symbols']=['TEST']
    elif fault=='stale':s['checked_at']-=31
    original=deepcopy(lots)
    if fault in ('scope','stale'):
        with pytest.raises(ValueError):build_plans(lots,s,time.time())
    else:
        p=build_plans(lots,s,time.time());assert not p['candidates'] and p['blocked']
    assert lots==original


def test_allocated_member_fills_are_not_counted_a_second_time():
    lot=row();s=facts(lot)
    s['fills'] += [{**f,'account':'A','exec_id':f['exec_id']+'-allocation'} for f in s['fills']]
    p=build_plans([lot.to_dict()],s,time.time())
    assert len(p['candidates'])==1 and p['candidates'][0]['qty']==10


@pytest.mark.parametrize('short', [False, True])
def test_later_round_trips_do_not_change_first_closed_episode_or_plan_id(short):
    lot=row();s=facts(lot)
    if short:
        lot.side='short'
        for f in s['fills']:f['side']='SLD' if f['side']=='BOT' else 'BOT'
    baseline=build_plans([lot.to_dict()],s,time.time())['candidates'][0]
    boundary=s['fills'][-1]['at']
    s['fills'] += [
        {**s['fills'][0], 'exec_id':'later-entry','order_id':22,'perm_id':222,
         'ref':'another-round','qty':50,'price':120,'at':boundary+10},
        {**s['fills'][-1], 'exec_id':'later-exit','order_id':23,'perm_id':223,
         'qty':50,'price':121,'at':boundary+20}]
    s['fills'].reverse()  # Broker response order is not a timeline.
    plan=build_plans([lot.to_dict()],s,time.time())['candidates'][0]
    assert plan['plan_id']==baseline['plan_id']
    assert plan['closed_at']==boundary and plan['exit_px']==101.6
    assert {f['exec_id'] for f in plan['replacement']['signal_snapshot']['record_cleanup']['proof']['exit_fills']}=={'exit-1','exit-2'}
    assert plan['replacement']['realized_pnl']==(-16 if short else 16)


@pytest.mark.parametrize('when', ['before_exit','at_exit'])
def test_other_entry_before_or_at_final_exit_remains_ambiguous(when):
    lot=row();s=facts(lot);boundary=s['fills'][-1]['at']
    s['fills'].append({**s['fills'][0],'exec_id':'other-entry','ref':'other',
                       'at':boundary-(1 if when=='before_exit' else 0)})
    p=build_plans([lot.to_dict()],s,time.time())
    assert not p['candidates'] and '无法唯一归因' in p['blocked'][0]['reason']


def test_over_exit_is_not_sliced_to_make_a_flat_episode():
    lot=row();s=facts(lot);s['fills'][-1]['qty']=7
    p=build_plans([lot.to_dict()],s,time.time())
    assert not p['candidates'] and '退出数量超过' in p['blocked'][0]['reason']


def test_duplicate_exit_exec_ids_are_not_counted_as_distinct_fills():
    lot=row();s=facts(lot)
    s['fills'][-1].update(exec_id='exit-1')
    p=build_plans([lot.to_dict()],s,time.time())
    assert not p['candidates'] and '成交身份重复' in p['blocked'][0]['reason']


def test_apply_with_later_trades_only_archives_target_batch(tmp_path):
    m,lot,s=manager(tmp_path)
    async def scenario():
        p=await m.preview_record_cleanup()
        sibling=row(lot_id='later-closed');sibling.state='CLOSED';sibling.avg_fill=130
        m._lots[sibling.lot_id]=sibling
        boundary=s['fills'][-1]['at']
        s['fills'] += [
            {**s['fills'][0],'exec_id':'later-buy','ref':'later','at':boundary+1},
            {**s['fills'][-1],'exec_id':'later-sell','qty':10,'at':boundary+2}]
        await m.cleanup_records(p['candidates'],'trader-one')
        assert m.get(lot.lot_id).state=='CLOSED'
        assert m.get(sibling.lot_id) is sibling and sibling.avg_fill==130
        assert len(m._store.archive_records())==1
        m._gw.place_limit_with_stop.assert_not_awaited()
    run(scenario())


def test_recovery_names_flat_broker_discrepancy_without_closing_local_lot(tmp_path):
    m,lot,_=manager(tmp_path)
    m._position_differences=[{'symbol':'TEST','local_qty':10,'broker_qty':0}]
    status=m.recovery_status()
    issue=next(i for i in status['issues'] if i.get('lot_id')==lot.lot_id)
    assert '券商净仓为0' in issue['reason'] and '清理无仓记录' in issue['reason']
    assert lot.state=='ACTIVE' and lot.filled_qty==10


def test_reconcile_flat_record_skips_stop_restore_but_keeps_history(tmp_path):
    from .test_order_lot import FakeGW, FakeTrade, mk_mgr, attach
    async def scenario():
        lot=row(symbol='NASDAQ:QCOM');lot.protection_restore_needed=True
        stop=FakeTrade(12,status='Cancelled',qty=10,action='SELL',order_type='STP')
        lot.trail_order_id=12
        gw=FakeGW(positions={},trades={12:stop});m=mk_mgr(gw,tmp_path,'flat-record')
        attach(m,lot,trail=stop)
        await m.reconcile()
        assert lot.state=='ACTIVE' and lot.filled_qty==10
        assert '券商净仓为0' in lot.note
        assert not gw.stop_only_calls and not gw.close_calls and not gw.cancel_calls
        assert m._position_differences==[{'symbol':'QCOM','local_qty':10,'broker_qty':0}]
        assert not m._defer_flat_record(lot,10) and lot.note==''
    run(scenario())


def test_confirmation_rechecks_broker_state_and_stale_plan(tmp_path):
    m,lot,snapshot=manager(tmp_path)
    async def scenario():
        p=await m.preview_record_cleanup()
        snapshot['positions'][0]['qty']=1
        with pytest.raises(ValueError):await m.cleanup_records(p['candidates'],'master')
        assert m.get(lot.lot_id).state=='ACTIVE'
        snapshot['positions'][0]['qty']=0
        with pytest.raises(ValueError):await m.cleanup_records([{**p['candidates'][0],'plan_id':'0'*64}],'master')
        assert m.get(lot.lot_id).state=='ACTIVE'
    run(scenario())


def test_storage_failure_rolls_back_state_and_archive(tmp_path,monkeypatch):
    m,lot,snapshot=manager(tmp_path)
    async def scenario():
        p=await m.preview_record_cleanup()
        def fail(connection):raise RuntimeError('fixture disk failure')
        monkeypatch.setattr(m._store,'_before_commit',fail)
        with pytest.raises(Exception):await m.cleanup_records(p['candidates'],'master')
        assert m.get(lot.lot_id).state=='ACTIVE'
        other=ExecutionStateStore(m._state_path);assert other.load()['lots'][0]['state']=='ACTIVE'
        assert not other.archive_records()
    run(scenario())


def test_pending_requires_current_day_explicit_cancelled_zero_fill():
    lot=row();lot.state='PENDING';lot.filled_qty=lot.entry_cumulative_qty=0
    s=facts(lot);s['fills']=[];s['completed']=s['completed'][:1]
    s['completed'][0].update(status='Cancelled',filled_quantity=0)
    p=build_plans([lot.to_dict()],s,time.time())
    assert p['candidates'][0]['target_state']=='CANCELLED'
    s['completed'][0]['filled_quantity']=None
    assert not build_plans([lot.to_dict()],s,time.time())['candidates']


def test_cleanup_routes_require_approved_trader_and_preserve_no_trade_boundary(console_app):
    c=console_app;lot=row();c.order_mgr._lots[lot.lot_id]=lot;c.order_mgr._save()
    c.gateway.record_cleanup_snapshot=AsyncMock(return_value=facts(lot))
    local=TestClient(c.app,client=('127.0.0.1',50000));remote=TestClient(c.app)
    assert remote.post('/api/lots/cleanup-preview').status_code==403
    assert remote.post('/api/lots/cleanup',json={'items':[]}).status_code==403
    preview=local.post('/api/lots/cleanup-preview');assert preview.status_code==200
    p=preview.json()['candidates']
    response=local.post('/api/lots/cleanup',json={'items':[{'lot_id':p[0]['lot_id'],'plan_id':p[0]['plan_id']}]})
    assert response.status_code==200,response.text
    assert c.order_mgr.get(lot.lot_id).state=='CLOSED'
    assert local.post('/api/lots/cleanup',json={'items':[]}).status_code==422


def test_readonly_gateway_snapshot_confirms_members_and_detects_changes(monkeypatch):
    from execution.ibkr import IBKRGateway
    gw=IBKRGateway('localhost',7496,11,'F','group',enabled=True);gw._connected=True
    gw.fa_accounts=AsyncMock(return_value=['A'])
    p=NS(account='A',contract=NS(symbol='TEST',conId=1),position=0)
    other=NS(account='OTHER',contract=NS(symbol='TEST',conId=1),position=99)
    ib=NS(reqPositionsAsync=AsyncMock(return_value=[p,other]),reqAllOpenOrdersAsync=AsyncMock(return_value=[]),
          reqExecutionsAsync=AsyncMock(return_value=[]),reqCompletedOrdersAsync=AsyncMock(return_value=[]))
    gw.ib=ib
    s=run(gw.record_cleanup_snapshot())
    assert s['accounts']==['A'] and len(s['positions'])==1 and not s['orders']
    assert gw.fa_accounts.await_count==2
    gw.fa_accounts.side_effect=[['A'],[]]
    with pytest.raises(ValueError,match='连接或FA成员变化'):run(gw.record_cleanup_snapshot())
