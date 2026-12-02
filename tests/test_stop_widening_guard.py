"""Synthetic broker events: exits are AsyncMocks, never production brokers."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import pytest
from execution.order_lot import OrderLot
from .test_risk_exposure import make_mgr
from .conftest import run


def lot(identity,symbol='NASDAQ:AAA',side='long'):
 return OrderLot(lot_id=identity,symbol=symbol,side=side,qty=10,entry_px=100,stop_px=99 if side=='long' else 101,
                init_stop_px=99 if side=='long' else 101,trail_amount=0,avg_fill=100,filled_qty=10,state='ACTIVE',entry_time=1,
                trail_order_id=int(identity),owned_order_ids=[int(identity)])
def trade(oid,price,ticker='AAA',side='long',account='A'):
 return NS(contract=NS(symbol=ticker),order=NS(orderId=oid,permId=oid+100,orderType='STP',auxPrice=price,
           action='SELL' if side=='long' else 'BUY',account=account,faGroup='',clientId=11),
           orderStatus=NS(status='Submitted'),isDone=lambda:False)

@pytest.mark.parametrize('side,good,bad',[('long',100,99.5),('short',100,100.5)])
def test_confirmed_widening_exits_same_symbol_only_and_duplicate_events_do_not_resend(tmp_path,side,good,bad):
 async def scenario():
  m=make_mgr(tmp_path);m.prohibit_stop_widening=True
  a,b,c=lot('11',side=side),lot('12',side=side),lot('13',symbol='NASDAQ:BBB',side=side)
  m._lots={l.lot_id:l for l in [a,b,c]};m._gw.enabled=True;m._gw._connected=True;m._gw.fa_group='dt_test'
  m._gw.fa_accounts=AsyncMock(return_value=['A']);t=trade(11,good,side=side)
  m._gw.open_orders_snapshot=AsyncMock(return_value=[t]);m._has_broker_position=AsyncMock(return_value=(True,''))
  async def close(identity,**kw):
   m._lots[identity].state='CLOSING';return True,''
  m.close_lot=AsyncMock(side_effect=close);m.on_risk_event=lambda *a,**k:None
  m.stop_guard.observe(t);assert a.signal_snapshot['stop_widening_guard']['tightest_stop']==good
  t.order.auxPrice=bad;m.stop_guard.observe(t)
  await asyncio.gather(*list(m.stop_guard.tasks.values()))
  assert {call.args[0] for call in m.close_lot.await_args_list}=={'11','12'}
  assert all(call.kwargs=={'exit_reason':'stop_widening_violation','market_exit':True} for call in m.close_lot.await_args_list)
  assert c.state=='ACTIVE' and m.stop_guard.entry_block('AAA') and not m.stop_guard.entry_block('BBB')
  m.stop_guard.observe(t);await asyncio.gather(*list(m.stop_guard.tasks.values()))
  assert m.close_lot.await_count==2
 run(scenario())

@pytest.mark.parametrize('fault',['unowned','cancelled','fa_unknown','outside_scope','ambiguous_group','stale_event','snapshot_unknown'])
def test_unconfirmed_or_unrelated_changes_never_close(tmp_path,fault):
 async def scenario():
  m=make_mgr(tmp_path);m.prohibit_stop_widening=True;a=lot('11');m._lots={'11':a}
  m._gw.enabled=True;m._gw._connected=True;m._gw.fa_group='dt_test';m._gw.fa_accounts=AsyncMock(return_value=['A'])
  t=trade(11,98);fresh=trade(11,98)
  if fault=='unowned':t.order.orderId=999
  if fault=='cancelled':t.orderStatus.status='Cancelled'
  if fault=='fa_unknown':m._gw.fa_accounts.return_value=[]
  if fault=='outside_scope':fresh.order.account='OTHER'
  if fault=='ambiguous_group':fresh.order.account='OTHER';fresh.order.faGroup='dt_test'
  if fault=='stale_event':fresh.order.auxPrice=99
  m._gw.open_orders_snapshot=AsyncMock(return_value=None if fault=='snapshot_unknown' else [fresh])
  m.close_lot=AsyncMock();m.stop_guard.observe(t)
  await asyncio.gather(*list(m.stop_guard.tasks.values()))
  m.close_lot.assert_not_awaited()
 run(scenario())


def test_high_watermark_persists_after_reload_and_public_stop_update_cannot_widen(tmp_path):
 async def scenario():
  m=make_mgr(tmp_path);m.prohibit_stop_widening=True;a=lot('11');m._lots={'11':a}
  a.stop_px=100;m.stop_guard.remember(a,100);m._save()
  restored=make_mgr(tmp_path);restored.prohibit_stop_widening=True
  assert restored.get('11').signal_snapshot['stop_widening_guard']['tightest_stop']==100
  m._gw.modify_stop=AsyncMock();ok,error=await m.update_trail('11',99)
  assert not ok;m._gw.modify_stop.assert_not_awaited()
 run(scenario())

@pytest.mark.parametrize('side,quote,blocked',[('long',99,True),('long',100,False),('long',101,False),('short',101,True),('short',100,False),('short',99,False)])
def test_losing_addition_gate_uses_fresh_quote_and_actual_weighted_cost(tmp_path,side,quote,blocked):
 async def scenario():
  m=make_mgr(tmp_path);m.block_losing_additions=True;m.price_provider=lambda s:quote
  a=lot('11',side=side);m._lots={'11':a}
  reason=await m._losing_addition_block('AAA',side,9999 if side=='long' else .01)
  assert bool(reason)==blocked
  assert not await m._losing_addition_block('BBB',side,quote)
  a.state='CLOSED';assert not await m._losing_addition_block('AAA',side,quote)
 run(scenario())


def test_losing_addition_is_rechecked_after_waiting_for_pnl_before_submit(tmp_path):
 async def scenario():
  m=make_mgr(tmp_path);m.block_losing_additions=True;quote=[101];m.price_provider=lambda s:quote[0]
  a=lot('11');m._lots={'11':a}
  async def pnl():quote[0]=99;return 0
  from dataclasses import replace as _replace_risk
  m._risk.cfg = _replace_risk(m._risk.cfg, daily_loss_halt_enabled=True)
  m._gw.realized_pnl=pnl;m._gw.place_limit_with_stop=AsyncMock()
  new,error=await m.place_limit_stop_lot('AAA','long',10,101,98,manual_entry=True)
  assert new is None and '浮亏' in error;m._gw.place_limit_with_stop.assert_not_awaited()
 run(scenario())


def test_unknown_positions_defer_exit_and_latched_violation_resumes_without_resending(tmp_path):
 async def scenario():
  m=make_mgr(tmp_path);m.prohibit_stop_widening=True;a=lot('11');m._lots={'11':a}
  m._gw.enabled=True;m._gw._connected=True;m._gw.fa_group='dt_test'
  m._gw.fa_accounts=AsyncMock(return_value=['A']);t=trade(11,98)
  m._gw.open_orders_snapshot=AsyncMock(return_value=[t]);m._has_broker_position=AsyncMock(return_value=(False,'unknown'))
  m.close_lot=AsyncMock();m.stop_guard.observe(t);await asyncio.gather(*list(m.stop_guard.tasks.values()))
  m.close_lot.assert_not_awaited();assert m.stop_guard.entry_block('AAA')
  t.order.auxPrice=99;m._has_broker_position.return_value=(True,'')
  async def close(identity,**kw):m.get(identity).state='CLOSING';return False,'unknown acceptance'
  m.close_lot.side_effect=close;m.stop_guard.resume();await asyncio.gather(*list(m.stop_guard.tasks.values()))
  assert m.close_lot.await_count==1
  m.stop_guard.observe(t);m.stop_guard.resume();await asyncio.gather(*list(m.stop_guard.tasks.values()))
  assert m.close_lot.await_count==1
 run(scenario())
