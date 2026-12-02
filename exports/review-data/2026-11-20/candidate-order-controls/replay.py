"""Offline functional replay, production admission and protection, strictly simulated gateway."""
import asyncio
from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import logging
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from zoneinfo import ZoneInfo

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
sys.path.insert(0,str(ROOT))
from execution.order_lot import OrderManager, CLOSED
from execution.risk import RiskGate, RiskConfig
from execution.candidate_policy import POLICY_KEY, breakeven_due_at, vwap_entry_check
from execution.entry_admission import candidate_snapshot, check_candidate
from console.schemas import CandidateOrderOptions

logging.disable(logging.CRITICAL)
ET=ZoneInfo('America/New_York')
clock=lambda t: datetime.fromtimestamp(t,ET).strftime('%H:%M:%S') if t else None
source=json.loads((HERE/'prepared.json').read_text())
rankings={r['as_of']:r['ranks'] for r in json.loads((HERE/'inputs/rankings.json').read_text())}
MODES={'off':(False,False,'ema9_5m'),'five_minutes':(True,False,'ema9_5m'),
       'ema9':(False,True,'ema9_5m'),'st':(False,True,'st_1m_10_3'),'combined':(True,True,'ema9_5m')}


class SimGateway:
    enabled=False
    _connected=False
    def __init__(self):self.entries=[];self.modifications=[]
    async def realized_pnl(self):return 0
    async def place_market_with_stop(self,symbol,side,qty,stop,**kwargs):
        self.entries.append((symbol,side,qty,stop))
        return {'ok':True,'dry_run':True,'entry_order_id':1,'stop_order_id':2}
    async def modify_stop(self,lot,price):
        self.modifications.append(price)
        return True


def sample(symbol,t):return source['frames'].get(symbol,{}).get(str(t))


def perception(t):
    ranked=rankings[t];tracks=[];market={}
    for row in ranked:
        f=sample(row['symbol'],t)
        if not f:continue
        tracks.append({'symbol':row['symbol'],'aligned':True,'points':[f['point']],
            'td':{'version':1,'comparison_bars':4,'trend_threshold':3,'counts':[[t-60,f['td']]]}})
        market[row['symbol']]=f['data']
    return candidate_snapshot({'status':'ready','day':source['day'],'as_of':t,'ranks':ranked,'tracks':tracks},t,market)


def initial_stop(data,side):
    px=data['bar']['close'];atr=data['ts_c']['atr']
    extreme=data['bar']['low' if side=='long' else 'high']
    outside=round(extreme,2)
    if side=='long' and outside>=extreme:outside=round(outside-.01,2)
    if side=='short' and outside<=extreme:outside=round(outside+.01,2)
    return min(round(px-2*atr,2),outside) if side=='long' else max(round(px+2*atr,2),outside)


async def place(temp,case,mode='off',outside=True):
    symbol,t,side=case['symbol'],case['entry_at'],case['side']
    data=sample(symbol,t)['data'];snapshot=perception(t)
    policy=CandidateOrderOptions().dict()
    enabled,trail,choice=MODES[mode]
    controls={k:v for k,v in policy.items() if k!='vwap_outside_only'}
    controls.update(timed_breakeven_enabled=enabled,trailing_enabled=trail,trailing_source=choice)
    policy.update(controls,vwap_outside_only=outside)
    gw=SimGateway();mgr=OrderManager(gw,RiskGate(RiskConfig(max_open_positions=0),halt_dir=temp),state_path=temp/'orders.json')
    mgr.entry_admission=lambda s,d,now:check_candidate(snapshot,s,d)
    mgr.candidate_protection_options=lambda:dict(controls)
    px=data['bar']['close'];stop=initial_stop(data,side)
    with patch('execution.order_lot.time.time',return_value=t):
        lot,reason=await mgr.place_limit_stop_lot(symbol,side,1,px,stop,limit_type='market',manual_entry=True,
            entry_order_type='MKT',risk_ref_px=px,signal_snapshot={POLICY_KEY:policy})
    return mgr,gw,lot,reason,controls


async def run_case(temp,case,mode):
    mgr,gw,lot,reason,controls=await place(temp,case,mode)
    assert lot is not None, (case,reason)
    assert len(gw.entries)==1 and lot.filled_qty==1
    symbol,entry,side=case['symbol'],case['entry_at'],case['side']
    result={**case,'mode':mode,'entry_clock':clock(entry),'entry_price':lot.avg_fill,'initial_stop':lot.stop_px,
            'due_at':breakeven_due_at(entry,5),'due_clock':clock(breakeven_due_at(entry,5)),
            'moves':[],'st_flips_without_exit':0,'breakeven_at':None,'stop_at':None,'exit_price':None}
    sign=1 if side=='long' else -1
    bars={r['time']:r for r in source['bars'][symbol]}
    for t in sorted(bars):
        if t<entry:continue
        f=sample(symbol,t)
        if not f:result['end_reason']='missing_input';break
        data=f['data'];bar=bars[t]
        if sign*(bar['open']-lot.stop_px)<=0:
            result.update(stop_at=t,exit_price=bar['open'],end_reason='stop_gap');lot.state=CLOSED;break
        before=lot.stop_px
        with patch('execution.order_lot.time.time',return_value=t):
            outcome=await mgr.protect_candidate_order(lot.lot_id,data,now=t)
        assert outcome['ok'],outcome
        assert sign*(lot.stop_px-before)>=0
        if outcome['action']=='close_submitted':
            assert lot.state==CLOSED
            assert lot.exit_reason in ('candidate_timed_breakeven_stop','candidate_st_trailing_flip')
            if lot.exit_reason=='candidate_timed_breakeven_stop':
                assert t>=result['due_at'] and data['market_1m']['bar_c']['time']+60>=result['due_at']
            result.update(stop_at=t,exit_price=lot.exit_px,end_reason=lot.exit_reason,
                          timed_exit_at=t if lot.exit_reason=='candidate_timed_breakeven_stop' else None)
            break
        assert lot.state=='ACTIVE'
        st=data.get('candidate_st_1m_c') or {}
        if mode=='st' and st.get('direction')==-sign:result['st_flips_without_exit']+=1
        if lot.stop_px!=before:
            move={'time':t,'clock':clock(t),'old_stop':before,'new_stop':lot.stop_px,'price':bar['open'],
                  'sources':outcome['sources'],'reference':outcome.get('reference')}
            result['moves'].append(move)
            if 'timed_breakeven' in outcome['sources']:
                assert t>=result['due_at']
                assert data['market_1m']['bar_c']['time']+60>=result['due_at']
            if not result['breakeven_at'] and lot.breakeven_reached:result['breakeven_at']=t
        low=bar['low'] if side=='long' else bar['high']
        if sign*(low-lot.stop_px)<=0:
            result.update(stop_at=t,exit_price=lot.stop_px,end_reason='protective_stop');lot.state=CLOSED;break
    else:result['end_reason']='end_of_cache_open'
    result['breakeven_clock']=clock(result['breakeven_at']);result['stop_clock']=clock(result['stop_at'])
    result['timed_exit_clock']=clock(result.get('timed_exit_at'))
    result['move_count']=len(result['moves'])
    result['remaining_stop']=lot.stop_px
    result['protection_state']=deepcopy(lot.signal_snapshot.get('candidate_order_protection',{}))
    if mode=='off':assert not result['moves']
    if mode=='five_minutes':assert all(m['sources']==['timed_breakeven'] for m in result['moves'])
    if mode in ('ema9','st'):
        expected='ema9_5m' if mode=='ema9' else 'st_1m_10_3'
        for m in result['moves']:
            assert m['sources']==[expected]
            ref=m['reference'];period=300 if mode=='ema9' else 60
            assert ref['bar_time']+period<=m['time']
    return result


async def main():
    counts=Counter();inside=[];outside=[]
    for t in rankings:
        if t<min(int(k) for f in source['frames'].values() for k in f):continue
        snap=perception(t)
        for r in snap['rows']:
            check=vwap_entry_check(r,r['side'],t)
            counts['checked']+=1
            if check['ok']:counts['outside_allowed']+=1
            elif r.get('sigma') and abs(r['ema9_price']-r['vwap'])<=r['sigma']:counts['inside_blocked']+=1
            else:counts['opposite_or_unready_blocked']+=1
            if check_candidate(snap,r['symbol'],r['side'])['ok']:
                item={'symbol':r['symbol'],'entry_at':t,'side':r['side'],'price':r['ema9_price'],
                      'vwap':r['vwap'],'sigma':r['sigma'],'rank':r['rank']}
                (outside if check['ok'] else inside).append(item)
    assert inside and outside
    case_results=[];filter_orders=[]
    with tempfile.TemporaryDirectory(prefix='candidate-history-orders-',dir='/private/tmp') as tmp:
        temp=Path(tmp)
        for i,item in enumerate((inside[0],outside[0])):
            for enabled in [True,False]:
                folder=temp/f'filter-{i}-{enabled}';folder.mkdir()
                mgr,gw,lot,reason,_=await place(folder,item,outside=enabled)
                expected=i==1 or not enabled
                assert bool(lot)==expected and len(gw.entries)==int(expected)
                filter_orders.append({**item,'clock':clock(item['entry_at']),'enabled':enabled,'simulated_orders':len(gw.entries),'reason':reason})
        for i,case in enumerate(source['selection']):
            for mode in MODES:
                folder=temp/f'case-{i}-{mode}';folder.mkdir()
                case_results.append(await run_case(folder,case,mode))
        assert not list(temp.rglob('*credentials*'))
    summary={m:{'cases':sum(r['mode']==m for r in case_results),
                'with_modifications':sum(r['mode']==m and bool(r['moves']) for r in case_results),
                'modifications':sum(r['move_count'] for r in case_results if r['mode']==m),
                'breakeven_reached':sum(r['mode']==m and r['breakeven_at'] is not None for r in case_results)} for m in MODES}
    for mode in MODES:summary[mode]['timed_market_exits']=sum(r['mode']==mode and r.get('timed_exit_at') is not None for r in case_results)
    for row in case_results:
        if row['mode']=='five_minutes':
            assert (row['breakeven_at'] or row.get('timed_exit_at'))==row['due_at']
    output={'day':source['day'],'stocks_prepared':len(source['symbols']),'observations':source['observations'],
        'filter_counts':dict(counts),'filter_order_verification':filter_orders,'summary':summary,'cases':case_results,
        'verification':{'production_order_manager':True,'production_candidate_admission':True,
            'gateway':'SimGateway','gateway_enabled':False,'production_state_written':False,'network_used':False,
            'timer_rule':'exclude entry minute, wait for five complete one-minute closes',
            'expiry_action':'tighten to cost when legal; market exit immediately when at/beyond cost',
            'selected_st_flip_action':'market exit; other strategies and other trailing sources unchanged',
            'entry_price':'next available one-minute OPEN','protective_stop':'then minute OHLC, gap at OPEN, no costs/slippage',
            'st_warmup':'yesterday regular OHLC from 09:30; entries start 10:30 (60 closed minutes), no prior-session warmup available in frozen point cache',
            'portfolio_test':False,'initial_stop':'5-minute 2ATR outside known current candle','quantity':1,
            'all_assertions_passed':True}}
    (HERE/'results.json').write_text(json.dumps(output,ensure_ascii=False,indent=2))
    print(json.dumps({k:output[k] for k in ('day','filter_counts','filter_order_verification','summary')},ensure_ascii=False,indent=2))


if __name__=='__main__':asyncio.run(main())
