"""Isolated production risk limits, sizing, persistence and broker PnL proof."""
import asyncio
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo
import math
import pytest
import config
import execution.risk as risk_module
from execution.risk import RiskGate,RiskConfig
from execution.order_lot import OrderManager
from execution.daily_realized import DailyRealizedPnL
from .test_risk_exposure import FakeGateway
from .conftest import run


def gate(tmp_path):
 return RiskGate(RiskConfig(per_trade_usd=500,max_order_qty=100000,max_open_positions=0,
  max_total_risk_usd=1200,max_direction_risk_usd=1200,daily_loss_limit_usd=2000,
  daily_loss_halt_enabled=True),halt_dir=tmp_path)


def test_production_injection_and_snapshot(console_app):
 c=console_app
 assert config.RISK_DAILY_LOSS_HALT_ENABLED is False
 c.risk_gate.cfg=replace(c.risk_gate.cfg,daily_loss_halt_enabled=True)
 assert config.RISK_PER_TRADE_USD==c.risk_gate.cfg.per_trade_usd==800
 assert c.risk_gate.cfg.max_total_risk_usd==3000 and c.risk_gate.cfg.max_direction_risk_usd==2000
 assert c.risk_gate.cfg.daily_loss_limit_usd==2000 and c.risk_gate.cfg.daily_loss_halt_enabled
 c.accounts._equity_cache.update(equity=100000,daily_pnl=-1700,daily_realized_pnl=-1800,ts=__import__('time').time())
 status=run(c.snapshot.build_snapshot())['status']
 assert status['available_entry_risk_usd']==200 and status['daily_remaining_risk_usd']==200
 assert status['daily_loss_halt_enabled'] and status['risk_per_trade_usd']==800
 assert status['block_losing_additions'] and status['stop_widening_guard_enabled']

@pytest.mark.parametrize('pnl',[None,float('nan'),float('inf'),True,1.7976931348623157e308])
def test_unknown_pnl_blocks_without_permanently_halting(tmp_path,pnl):
 g=gate(tmp_path)
 ok,reason=g.check_new_order('AAA','long',100,99,1,0,daily_pnl=pnl)
 assert not ok and '未就绪' in reason and not g.is_halted()
 assert g.check_new_order('AAA','long',100,99,1,0,daily_pnl=0)[0]


def test_remaining_day_budget_reserves_existing_risk_and_survives_restart(tmp_path):
 g=gate(tmp_path)
 assert g.risk_capacity(-1800)['available_entry_risk_usd']==200
 assert g.risk_capacity(-1800,150)['available_entry_risk_usd']==50
 assert g.risk_capacity(0,1000)['available_entry_risk_usd']==200
 assert not g.check_new_order('AAA','long',100,99,201,0,daily_pnl=-1800)[0]
 assert g.check_new_order('AAA','long',100,99,200,0,daily_pnl=-1800)[0]
 assert not g.check_new_order('AAA','long',100,99,1,0,daily_pnl=-2000)[0]
 assert gate(tmp_path).is_halted()
 assert not gate(tmp_path).check_new_order('AAA','long',100,99,1,0,daily_pnl=500)[0]


def test_halt_day_is_eastern_not_local_midnight(tmp_path,monkeypatch):
 now=[datetime.fromisoformat('2026-11-30T23:59:00+08:00').timestamp()]
 monkeypatch.setattr(risk_module.time,'time',lambda:now[0]);g=gate(tmp_path);g.halt('test')
 now[0]+=120
 assert g.is_halted() and g.daily_loss_day()=='20261130'
 now[0]=datetime.fromisoformat('2026-12-01T00:01:00-05:00').timestamp()
 assert not g.is_halted()

@pytest.mark.parametrize('side',['long','short'])
def test_1800_loss_scales_500_request_to_200_and_reserves_it(tmp_path,side):
 async def scenario():
  gw=FakeGateway(True);gw.realized_pnl=AsyncMock(return_value=-1800)
  mgr=OrderManager(gw,gate(tmp_path),state_path=tmp_path/'lots.json')
  stop=99 if side=='long' else 101
  first,error=await mgr.place_limit_stop_lot('AAA',side,500,100,stop,risk_usd=500)
  assert first is not None,error
  assert first.qty==200 and first.init_risk_usd==200
  assert first.signal_snapshot['risk_allocation']['submitted_qty']==200
  rejected,error=await mgr.place_limit_stop_lot('BBB',side,500,100,stop,risk_usd=500)
  assert rejected is None and '不足1股' in error
  first.stop_px=first.avg_fill
  third,error=await mgr.place_limit_stop_lot('CCC',side,500,100,stop,risk_usd=500)
  assert third is not None,error
  assert third.qty==200
 run(scenario())


def test_concurrent_clients_cannot_share_the_same_remaining_200(tmp_path):
 async def scenario():
  gw=FakeGateway(True);gw.realized_pnl=AsyncMock(return_value=-1800)
  mgr=OrderManager(gw,gate(tmp_path),state_path=tmp_path/'lots.json')
  rows=await asyncio.gather(*(mgr.place_limit_stop_lot(s,'long',500,100,99,risk_usd=500) for s in ['AAA','BBB']))
  assert sum(lot is not None for lot,error in rows)==1
  assert mgr.risk_exposure()['total']==200
 run(scenario())

class Event:
 def __init__(self):self.handlers=[]
 def __iadd__(self,fn):self.handlers.append(fn);return self
 def __isub__(self,fn):self.handlers.remove(fn);return self
 def emit(self,p):
  for fn in list(self.handlers):fn(p)
class IB:
 def __init__(self):self.pnlEvent=Event();self.subs={};self.cancelled=[]
 def pnl(self,account):return [v for k,v in self.subs.items() if k==account]
 def reqPnL(self,account,model):self.subs[account]=NS(account=account,modelCode=model,realizedPnL=0)
 def cancelPnL(self,account,model):self.cancelled.append(account);self.subs.pop(account,None)
 def publish(self,account,value,model=''):self.pnlEvent.emit(NS(account=account,modelCode=model,realizedPnL=value))


def test_realized_stream_requires_all_members_fresh_current_day_and_excludes_all(tmp_path):
 async def scenario():
  now=[datetime.fromisoformat('2026-11-30T10:00:00-05:00').timestamp()]
  ib=IB();feed=DailyRealizedPnL(ib,clock=lambda:now[0],timeout=.02,max_age=15)
  async def publish():
   await asyncio.sleep(0);ib.publish('All',99999);ib.publish('A',-1200);ib.publish('B',-600)
  task=asyncio.create_task(publish());assert await feed.read({'A','B'})==-1800;await task
  assert len(ib.subs)==2
  ib.publish('A',500,model='other');assert await feed.read({'A','B'})==-1800
  now[0]+=16;assert await feed.read({'A','B'}) is None
  ib.publish('A',0);assert await feed.read({'A','B'}) is None
  ib.publish('B',0);assert await feed.read({'A','B'})==0
  now[0]+=86400;assert await feed.read({'A','B'}) is None
  feed.close();assert not ib.subs and not ib.pnlEvent.handlers
 run(scenario())


def test_gateway_confirms_fa_and_usd_before_reading_realized_stream(monkeypatch):
 from execution.ibkr import IBKRGateway
 async def scenario():
  gw=IBKRGateway('localhost',7496,11,'','group');gw._connected=True;ib=IB();gw.ib=ib
  gw.fa_accounts=AsyncMock(return_value=['A','B'])
  ib.accountSummaryAsync=AsyncMock(return_value=[NS(account=a,tag='NetLiquidation',currency='USD') for a in ['A','B']])
  fake=NS(ib=ib,read=AsyncMock(return_value=-1800));gw._daily_realized_feed=fake
  assert await gw.realized_pnl()==-1800
  gw.fa_accounts.assert_awaited_with(confirmed_only=True)
  gw.fa_accounts.return_value=[];assert await gw.realized_pnl() is None
  gw.fa_accounts.return_value=['A','B'];ib.accountSummaryAsync.return_value=[NS(account='A',tag='NetLiquidation',currency='USD')]
  assert await gw.realized_pnl() is None
  assert fake.read.await_count==1
 run(scenario())


def test_disabled_daily_guard_does_not_wait_for_pnl_or_block_entry(console_app, tmp_path):
 async def scenario():
  gw=FakeGateway(True);gw.realized_pnl=AsyncMock(side_effect=AssertionError('Disabled guard must not query PnL'))
  cfg=replace(gate(tmp_path).cfg,daily_loss_halt_enabled=False)
  mgr=OrderManager(gw,RiskGate(cfg,halt_dir=tmp_path),state_path=tmp_path/'lots.json')
  lot,error=await mgr.place_limit_stop_lot('AAA','long',500,100,99,risk_usd=500)
  assert lot is not None,error
  assert lot.qty==500 and mgr.risk_exposure()['total']==500
  gw.realized_pnl.assert_not_awaited()
  c=console_app;c.gateway.realized_pnl=AsyncMock(side_effect=AssertionError('Disabled status must not query PnL'))
  c.accounts._equity_cache['ts']=0
  status=(await c.snapshot.build_snapshot())['status']
  assert not status['daily_loss_halt_enabled'] and status['available_entry_risk_usd']==800
  assert status['daily_risk_ready'] and not status['daily_risk_block_reason']
  c.gateway.realized_pnl.assert_not_awaited()
 run(scenario())


def test_flat_account_stale_stream_is_requested_again_and_requires_a_new_broker_event():
 async def scenario():
  now=[datetime.fromisoformat('2026-11-30T10:00:00-05:00').timestamp()]
  ib=IB();requests=[]
  original=ib.reqPnL
  def request(account,model):
   requests.append(account);original(account,model)
   asyncio.get_running_loop().call_soon(ib.publish,account,0)
  ib.reqPnL=request
  feed=DailyRealizedPnL(ib,clock=lambda:now[0],timeout=.01)
  assert await feed.read({'A'})==0
  first=feed.values['A'][1]
  now[0]+=16
  assert await feed.read({'A'})==0
  assert requests==['A','A'] and ib.cancelled==['A']
  assert feed.values['A'][1]>first and feed.status({'A'})['ready']
  ib.reqPnL=original;now[0]+=16
  assert await feed.read({'A'}) is None
  assert not feed.status({'A'})['ready']
  feed.close()
 run(scenario())
