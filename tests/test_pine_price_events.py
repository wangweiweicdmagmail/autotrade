"""Synthetic PineTS events, fake brokers and temporary execution ledgers only."""
import asyncio
import copy
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from console.runtime.strategy import StrategyRuntime
from console.services.auto import AutoService
from engine.brokers import LiveBroker
from engine.realtime_collector import RealtimeCollector
from .conftest import run
from .test_ema9_pullback import SYMBOL, output
from .test_pine_market_entry import manager_at
from .test_pyramid_safety import StateBroker

BAR=int(datetime(2026,11,24,10,tzinfo=ZoneInfo('America/New_York')).timestamp())
NOW=BAR+15
SESSION={'requested':'regular','resolved':'regular','accepted':True}


def candle(price=100,stamp=BAR):
    return {'time':stamp,'open':100,'high':106,'low':94,'close':price,'volume':100}


def event(sequence,direction=1,*,initial=None,stamp=NOW+.1,generation=1,signal=1):
    return {'type':'pine_price_event','contract':1,'model':'ema9_pullback','symbol':SYMBOL,
        'source':'isolated-stream','generation':generation,'sequence':sequence,
        'initial':sequence==1 if initial is None else initial,'observed_at':stamp,'computed_at':stamp+.01,
        'session':SESSION,'bar':candle(),'bar_c':candle(stamp=BAR-300),
        'output':output(direction,stamp=BAR,signal=signal),
        'quote':{'bar':candle(100+direction),'bar_c':candle(stamp=BAR-300),'observed_at':stamp},
        'attack_c':{'time':BAR-300,'opening3High':90,'opening3Low':80}}


def reset(generation=1):
    return {'type':'pine_price_reset','contract':1,'model':'ema9_pullback','symbol':SYMBOL,
            'source':'isolated-stream','generation':generation}


def make_runtime(monkeypatch,broker=None,direction=1,**options):
    clock=SimpleNamespace(now=NOW)
    monkeypatch.setattr('time.time',lambda:clock.now)
    collector=RealtimeCollector([SYMBOL],market_session="regular")
    collector._snapshot={SYMBOL:{'bar':candle(105),'session':SESSION,
        'e9pb':output(1,stamp=BAR),'price_observed_at':NOW}}
    collector.data_health=lambda:{'stale':False}
    records=[];broker=broker or StateBroker()
    service=AutoService(broker,collector,None,record_event=lambda name,**data:records.append((name,data)))
    service.start('ema9_pullback',[SYMBOL],{'direction':direction,'initial_risk_usd':1000})
    runtime=StrategyRuntime(service,**options);collector.on_pine_event=runtime.on_price_event
    assert collector.price_events.accept(reset())
    return clock,collector,service,runtime,broker,records


async def drain(runtime):
    if runtime._price_tasks:
        results=await asyncio.gather(*runtime._price_tasks.values(),return_exceptions=True)
        assert all(r is None or isinstance(r,asyncio.CancelledError) for r in results)


@pytest.mark.parametrize('direction',[1,-1])
def test_touch_survives_bounce_without_duplicate_orders(monkeypatch,direction):
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch,direction=direction);clock.now=NOW+1
        c.price_events.accept(event(1,direction,signal=0));touched=event(2,direction)
        assert c.price_events.accept(touched)
        for i in range(3,23):assert c.price_events.accept(event(i,direction,signal=0 if i==3 else 1))
        await drain(r);assert len(b.calls)==1
        call=b.calls[0]
        assert call['meta']['entry_order_type']=='MKT'
        assert call['meta']['entry_event']['sequence']==2
        assert call['meta']['risk_reference_price']==100+direction
        assert call['stop_px']==100-direction*2 and call['qty']==333
        assert c.latest()[SYMBOL]['bar']['close']==105
        assert not c.price_events.accept(copy.deepcopy(touched))
        await drain(r);assert len(b.calls)==1
        assert any(name=='pine_price_trigger' for name,_ in records)
    run(scenario())


@pytest.mark.parametrize('case',['initial','pre_start','stopped','expired','reset','shutdown','outside_hours','stale'])
def test_old_or_disabled_events_never_place(monkeypatch,case):
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch);clock.now=NOW+1
        c.price_events.accept(event(1))
        if case!='initial':
            assert c.price_events.accept(event(2,stamp=NOW-.1 if case=='pre_start' else NOW+.1))
            if case=='stopped':s.engines()[0].stop_symbol(SYMBOL)
            if case=='expired':clock.now+=16
            if case=='reset':c.price_events.accept(reset(2))
            if case=='shutdown':await r.stop_price_events()
            if case=='outside_hours':r.trading_allowed=lambda:False
            if case=='stale':c.data_health=lambda:{'stale':True}
        await drain(r);assert b.calls==[]
    run(scenario())


def test_sequence_gap_blocks_until_a_new_warm_stream(monkeypatch):
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch);clock.now=NOW+1
        c.price_events.accept(event(1,signal=0));c.price_events.accept(event(2))
        assert not c.price_events.accept(event(4))
        await drain(r);assert b.calls==[]
        c.price_events.accept(reset(2));c.price_events.accept(event(1,generation=2))
        await drain(r);assert b.calls==[]
        c.price_events.accept(event(2,generation=2));await drain(r);assert len(b.calls)==1
    run(scenario())


def test_reader_dispatches_without_display_tick_or_poll(monkeypatch):
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch);clock.now=NOW+1
        reader=asyncio.StreamReader()
        reader.feed_data(b''.join((json.dumps(e)+'\n').encode() for e in [event(1,signal=0),event(2),event(3,signal=0)]))
        reader.feed_eof();await c._reader_loop(SimpleNamespace(stdout=reader));await drain(r)
        assert len(b.calls)==1 and c._last_update==0
    run(scenario())


def test_production_handler_is_supervised(console_app):
    assert console_app.collector.on_pine_event==console_app.strategy_runtime.on_price_event
    assert console_app.strategy_runtime.schedule==console_app.tasks.start


def test_quote_context_updates_and_does_not_leak_to_background(monkeypatch):
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch);c.on_pine_event=None;clock.now=NOW+1
        e=event(1);c.price_events.accept(e);release=asyncio.Event()
        async def child():
            await release.wait();return c.latest()[SYMBOL]['bar']['close']
        with c.price_events.scope(e):
            assert c.latest()[SYMBOL]['bar']['close']==101
            task=asyncio.create_task(child());updated=event(2);updated['quote']['bar']=candle(102)
            c.price_events.accept(updated);assert c.latest()[SYMBOL]['bar']['close']==102
        release.set();assert await task==105 and c.latest()[SYMBOL]['bar']['close']==105
    run(scenario())


def test_opening_range_gate_is_preserved(monkeypatch):
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch,require_opening_range=True);clock.now=NOW+1
        c.price_events.accept(event(1,signal=0));blocked=event(2)
        blocked['attack_c']={'time':BAR-300,'opening3High':102,'opening3Low':99}
        c.price_events.accept(blocked);await drain(r);assert b.calls==[]
        assert '小区间' in s.instances()[0]['last_decision_reason']
        c.price_events.accept(event(3));await drain(r);assert len(b.calls)==1
    run(scenario())


@pytest.mark.parametrize('outcome',['unknown','rejected'])
def test_recorded_submission_is_not_resent_on_a_new_bar(tmp_path,monkeypatch,outcome):
    manager,gateway=manager_at(tmp_path)
    async def reject(*args,**kwargs):
        gateway.calls.append((args,kwargs))
        return {'ok':False,'error':outcome,**({'not_sent':True} if outcome=='rejected' else {})}
    gateway.place_market_with_stop=reject
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch,LiveBroker(manager));clock.now=NOW+1
        c.price_events.accept(event(1,signal=0));c.price_events.accept(event(2));await drain(r)
        assert len(gateway.calls)==1
        clock.now+=300;another=event(3,stamp=NOW+300+.1)
        another['bar']=candle(stamp=BAR+300);another['bar_c']=candle(stamp=BAR)
        another['output']['time']=BAR+300
        another['quote']={'bar':candle(101,BAR+300),'bar_c':candle(stamp=BAR),'observed_at':NOW+300+.1}
        c.price_events.accept(another);await drain(r)
        assert len(gateway.calls)==1 and len(manager.list_lots())==1
        assert manager.list_lots()[0]['entry_submission_pending']==(outcome=='unknown')
    run(scenario())


def test_shutdown_during_broker_await_preserves_unknown_submission(tmp_path,monkeypatch):
    manager,gateway=manager_at(tmp_path)
    async def scenario():
        entered=asyncio.Event()
        async def hanging(*args,**kwargs):
            gateway.calls.append((args,kwargs));entered.set();await asyncio.Event().wait()
        gateway.place_market_with_stop=hanging
        clock,c,s,r,b,records=make_runtime(monkeypatch,LiveBroker(manager));clock.now=NOW+1
        c.price_events.accept(event(1,signal=0));c.price_events.accept(event(2))
        await asyncio.wait_for(entered.wait(),1);await r.stop_price_events()
        lot=manager.list_lots()[0]
        assert len(gateway.calls)==1 and lot['entry_submission_pending'] is True
        assert lot['signal_snapshot']['entry_event']['sequence']==2
        c.price_events.accept(event(3));await drain(r);assert len(gateway.calls)==1
    run(scenario())


@pytest.mark.parametrize('change',[
    {'observed_at':NOW+5},{'observed_at':NOW-20},{'computed_at':NOW+5},{'output':{'time':BAR-300}},
    {'bar':candle(-1)},{'session':{'resolved':'extended'}},{'initial':'false'},{'initial':False}])
def test_invalid_payloads_do_not_trade_or_refresh_normal_health(monkeypatch,change):
    clock,c,s,r,b,records=make_runtime(monkeypatch);clock.now=NOW+1
    c.on_pine_event=lambda e:pytest.fail('invalid event dispatched')
    previous=c._last_update;assert not c.price_events.accept(event(1)|change)
    assert c._last_update==previous and b.calls==[]


@pytest.mark.parametrize('block',['candidate','risk'])
def test_event_entry_cannot_bypass_public_admission_or_risk(tmp_path,monkeypatch,block):
    manager,gateway=manager_at(tmp_path)
    if block=='candidate':manager.entry_admission=lambda *a,**k:{'ok':False,'reason':'候选入场限制：不在榜单'}
    else:manager._risk.cfg=replace(manager._risk.cfg,max_total_risk_usd=10)
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch,LiveBroker(manager));clock.now=NOW+1
        c.price_events.accept(event(1,signal=0));c.price_events.accept(event(2));await drain(r)
        assert gateway.calls==[] and manager.list_lots()==[]
    run(scenario())


@pytest.mark.parametrize('direction',[1,-1])
def test_real_pinets_burst_reaches_market_gateway_and_temporary_ledger(tmp_path,monkeypatch,direction):
    script=r'''
const {createPinePriceEvents}=require('./service/pine_price_events');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
let now=input.now*1000;const events=[];
const bars=Array.from({length:420},(_,i)=>({time:input.bar-(419-i)*300,open:100,high:101,low:99,close:100,volume:100}));
const infos={timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'regular'};
let warm,finish;const warmed=new Promise(r=>warm=r),done=new Promise(r=>finish=r);
const pool=createPinePriceEvents({workers:1,clock:()=>now,onEvent:e=>{events.push(e);if(e.sequence===1)warm();if(e.sequence===3)finish();}});
function feed(price){const current={...bars.at(-1),high:102,low:98,close:price};
const rows=[...bars.slice(0,-1),current];pool.observe(input.symbol,[...rows].reverse(),infos,{bar:current,bar_c:rows.at(-2)},
{requested:'regular',resolved:'regular',accepted:true},[],now);}
(async()=>{feed(100+input.direction*.8);await warmed;now+=10;feed(100-input.direction*.2);now+=10;feed(100+input.direction*.8);
await done;await pool.close();process.stdout.write(JSON.stringify(events));})().catch(e=>{console.error(e);process.exit(1);});
'''
    payload={'now':NOW,'bar':BAR,'symbol':SYMBOL,'direction':direction}
    result=subprocess.run(['node','-e',script],input=json.dumps(payload),text=True,capture_output=True,
                          timeout=10,cwd=Path(__file__).resolve().parents[1])
    assert result.returncode==0,result.stderr
    events=json.loads(result.stdout);manager,gateway=manager_at(tmp_path)
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch,LiveBroker(manager),direction)
        s.engines()[0].get_instance(SYMBOL).started_at=NOW+.005
        quotes=[]
        def admission(*a,**k):
            quotes.append(c.latest()[SYMBOL]['bar']['close']);return {'ok':True}
        manager.entry_admission=admission;clock.now=NOW+.1
        for e in events:assert c.price_events.accept(e)
        await drain(r);assert len(gateway.calls)==1 and gateway.calls[0][0]=='MKT'
        lot=manager.list_lots()[0];trigger=next(e for e in events if e.get('sequence')==2)
        assert lot['stop_px']==trigger['output']['long_stop' if direction==1 else 'short_stop']
        assert lot['signal_snapshot']['entry_event']['sequence']==2
        assert lot['signal_snapshot']['entry_event']['bar']['close']==100-direction*.2
        assert lot['avg_fill']==100+direction*.8
        assert lot['qty']*abs(lot['avg_fill']-lot['stop_px'])<=1000
        assert quotes and set(quotes)=={100+direction*.8}
        assert c.latest()[SYMBOL]['bar']['close']==105
    run(scenario())


@pytest.mark.parametrize('direction',[1,-1])
def test_predicted_next_plan_quote_touch_reaches_mkt_and_keeps_atr_stop(tmp_path,monkeypatch,direction):
    script=r'''
const {createMinuteIndicators}=require('./service/minute_indicators');
const {createQuotePriceEvents}=require('./service/quote_execution');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8')),events=[];
const bars=Array.from({length:45},(_,i)=>({time:input.bar-(45-i)*300,open:100,high:101,low:99,close:100,volume:100}));
bars[44]={...bars[44],close:100+input.direction,high:102,low:98};
const infos={timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'regular'};
let finish;const done=new Promise(resolve=>finish=resolve);
const adapter=createMinuteIndicators({workers:1,minBars:10,indicatorKeys:['e9pb'],onResult:finish,
 onError:(_s,_k,error)=>{console.error(error);process.exit(1);}});
(async()=>{try{
 adapter.observe(input.symbol,[...bars].reverse(),infos,{bar:bars.at(-1),bar_c:bars.at(-2),confirmed_through:input.bar});
 await done;
 const bar={time:input.bar,open:101,high:102,low:98,close:101,volume:1};
 const view=adapter.snapshot(input.symbol,{bar,bar_c:bars.at(-1),calculation_bar:bars.at(-1),confirmed_through:input.bar});
 const plan=view.outputs.e9pb[0],row={bar,bar_c:bars.at(-1),e9pb:plan},target=plan.quote_touch_price;
 const stream=createQuotePriceEvents(e=>{if(e.model==='ema9_pullback')events.push(e);});
 const session={requested:'regular',resolved:'regular',accepted:true};let previous=null;
 for(const [i,price]of [target+input.direction*.3,target-input.direction*.02,target+input.direction*.3].entries()){
  const q={price:Math.round(price*100)/100,price_time:input.now+(i+1)*.01,observed_at:input.now+(i+1)*.01};
  stream.observe(input.symbol,row,q,previous,session);previous=q;
 }
 process.stdout.write(JSON.stringify({events,plan}));
}finally{await adapter.close();}})().catch(error=>{console.error(error);process.exit(1);});
'''
    result=subprocess.run(['node','-e',script],input=json.dumps(dict(now=NOW,bar=BAR,symbol=SYMBOL,direction=direction)),
        text=True,capture_output=True,timeout=10,cwd=Path(__file__).resolve().parents[1])
    assert result.returncode==0,result.stderr
    data=json.loads(result.stdout);events,plan=data['events'],data['plan']
    assert plan['quote_touch_price']==pytest.approx(100+direction*4/9)
    assert plan['quote_prediction_base']==pytest.approx(100+direction*2/9)
    assert plan['quote_prediction_previous']==pytest.approx(100)
    manager,gateway=manager_at(tmp_path)
    async def scenario():
        clock,c,s,r,b,records=make_runtime(monkeypatch,LiveBroker(manager),direction)
        s.engines()[0].get_instance(SYMBOL).started_at=NOW+.005
        clock.now=NOW+.1
        for e in events:assert c.price_events.accept(e)
        await drain(r)
        assert len(gateway.calls)==1 and gateway.calls[0][0]=='MKT'
        lot=manager.list_lots()[0];trigger=next(e for e in events if e.get('sequence')==2)
        assert lot['stop_px']==trigger['output']['long_stop' if direction==1 else 'short_stop']
        assert abs(trigger['output']['entry_price']-lot['stop_px'])==pytest.approx(
            plan['entry_price']-plan['long_stop'] if direction==1 else plan['short_stop']-plan['entry_price'])
        saved=lot['signal_snapshot']['entry_event']
        assert saved['output']['quote_touch_price']==plan['quote_touch_price']
        assert saved['output']['quote_prediction_factor']==1
        assert saved['calculation']['source_version']=='2.1'
        assert saved['output']['quote_prediction_base']==plan['quote_prediction_base']
        assert lot['qty']*abs(lot['avg_fill']-lot['stop_px'])<=1000
        assert any(name=='pine_price_trigger' for name,_ in records)
    run(scenario())
