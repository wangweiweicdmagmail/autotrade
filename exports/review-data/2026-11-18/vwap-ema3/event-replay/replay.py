"""Offline close-only event replay. All observer/baseline analysis happens after ranking."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import sqlite3
import time
from pathlib import Path

HERE=Path(__file__).resolve().parent
METHOD=json.loads((HERE/'method.json').read_text())
SPEC=importlib.util.spec_from_file_location('old_causal_replay',HERE.parent/'causal-replay/replay.py')
BASE=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BASE)
START,END=BASE.START,BASE.END
COMMON=START+17*60


def clock(t):return BASE.clock(t)


def dump(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


class ResearchStock(BASE.Stock):
    """Enforce exactly zero one-sample variance; avoid phantom opening breakouts."""
    def __init__(self,symbol,bars):
        super().__init__(symbol,bars)
        self.volume_samples=0

    def push(self,bar,expected_open,as_of):
        first_positive=bar is not None and bar['volume']>0 and self.weight==0
        super().push(bar,expected_open,as_of)
        if bar is None:return
        if bar['volume']>0:self.volume_samples+=1
        if first_positive:
            # Welford's first sample has variance exactly0; x*w/w can round off.
            self.mean=(bar['high']+bar['low']+bar['close'])/3
            self.m2=0.
        if self.volume_samples<2:
            p=self.by_time[expected_open]
            p.update({'vwap':self.mean if self.weight else None,
                      'sigma':0. if self.weight else None,'z':None,
                      'upper':self.mean if self.weight else None,
                      'lower':self.mean if self.weight else None,
                      'vwap_speed':None,'upper_speed':None,'lower_speed':None})


class Episode:
    def __init__(self,symbol,number,direction,point,kind):
        self.id=f'{symbol}/{number}'
        self.direction=direction
        self.points=[]
        self.by_time={}
        self.kind=kind
        self.peak=None
        self.max_drawdown=0.
        self.outside=0
        self.reexpansions=0
        self.last_reexpansion=None
        self.add(point)

    def add(self,p):
        assert self.direction*p['z']>=0
        if self.points:
            previous=self.points[-1]
            assert p['time']==previous['time']+60
            if self.direction*previous['z']<=1 and self.direction*p['z']>1:
                self.reexpansions+=1
                self.last_reexpansion=p['time']+60
        self.points.append(p)
        self.by_time[p['time']]=p
        self.outside+=self.direction*p['z']>1
        value=self.direction*p['ema3']
        self.peak=value if self.peak is None else max(self.peak,value)
        self.max_drawdown=max(self.max_drawdown,self.peak-value)

    def metrics(self):
        p=self.points[-1]
        first=self.points[0]
        ref=self.by_time[max(first['time'],p['time']-180)]
        dt=(p['time']-ref['time'])/60
        speed=self.direction*(p['vwap']-ref['vwap'])/(dt*p['sigma']) if dt else 0.
        ema_speed=self.direction*(p['ema3']-ref['ema3'])/(dt*p['sigma']) if dt else 0.
        a,b=self.by_time.get(p['time']-180),self.by_time.get(p['time']-360)
        acceleration=self.direction*(p['vwap']-2*a['vwap']+b['vwap'])/(9*p['sigma']) if a and b else None
        n=len(self.points)
        return {'episode_id':self.id,'direction':'long' if self.direction==1 else 'short',
                'direction_sign':self.direction,'episode_start_bar':first['time'],
                'episode_start_bar_et':clock(first['time']),'breakout_known_at':first['time']+60,
                'breakout_known_at_et':clock(first['time']+60),'start_kind':self.kind,
                'age_points':n,'elapsed_known_minutes':n-1,
                'outer_fraction':self.outside/n,'same_side_fraction':1.,
                'confidence':min(n/10,1.),'rail_speed':speed,'ema_speed':ema_speed,
                'rail_acceleration':acceleration,'rail_reference_bar':ref['time'],
                'rail_net_sigma':self.direction*(p['vwap']-first['vwap'])/p['sigma'],
                'price_net_sigma':self.direction*(p['ema3']-first['ema3'])/p['sigma'],
                'maximum_drawdown_sigma':self.max_drawdown/p['sigma'],
                'drawdown_quality':1/(1+self.max_drawdown/p['sigma']),
                'z':p['z'],'ema3':p['ema3'],'vwap':p['vwap'],'sigma':p['sigma'],
                'phase':'touch_vwap' if p['z']==0 else 'new_breakout' if n<3 else 'outside_progress' if self.direction*p['z']>1 else 'pullback_inside',
                'reexpansion_count':self.reexpansions,'last_reexpansion_known_at':self.last_reexpansion}

    def record(self,until,reason,termination=None):
        m=self.metrics()
        return {**m,'observed_until':until,'observed_until_et':clock(until),
                'duration_minutes':(until-m['breakout_known_at'])//60,
                'end_reason':reason,'right_censored':reason=='session_end',
                'last_valid_bar':self.points[-1]['time'],
                'termination_z':termination['z'] if termination else None}


class Tracker:
    def __init__(self,symbol):
        self.symbol=symbol
        self.active=None
        self.previous=None
        self.number=0
        self.closed=[]
        self.last_end=None

    def end(self,as_of,reason,p=None):
        if self.active:
            record=self.active.record(as_of,reason,p)
            self.closed.append(record)
            self.last_end=record
            self.active=None

    def observe(self,p,as_of,unavailable=False):
        if unavailable or p is None or p['z'] is None:
            self.end(as_of,'data_unavailable' if unavailable else 'indicator_invalid')
            self.previous=None
            return
        assert p['time']+60==as_of
        if self.active and self.active.direction*p['z']<0:
            self.end(as_of,'crossed_vwap',p)
        if self.active:
            self.active.add(p)
        else:
            direction=0
            kind='observed_outer_cross'
            if self.previous is None:
                direction=1 if p['z']>1 else -1 if p['z']<-1 else 0
                kind='first_valid_outside'
            elif self.previous['z']<=1 and p['z']>1:
                direction=1
            elif self.previous['z']>=-1 and p['z']<-1:
                direction=-1
            if direction:
                self.number+=1
                self.active=Episode(self.symbol,self.number,direction,p,kind)
        self.previous=p


def positive_percentile(value,values):
    return BASE.MATH.percentile(value,values) if value>0 else 0.


def run(sources,until=END):
    stocks={s:ResearchStock(s,d['bars']) for s,d in sources.items()}
    trackers={s:Tracker(s) for s in sources}
    feeds={s:{b['time']:b for b in d['bars'] if START<=b['time']<END and BASE.MATH.regular(b['time'])} for s,d in sources.items()}
    snapshots=[]
    for as_of in range(START+60,until+1,60):
        rows=[]
        inactive={}
        for symbol,stock in stocks.items():
            stock.push(feeds[symbol].get(as_of-60),as_of-60,as_of)
            p=stock.by_time.get(as_of-60)
            missing=bool(stock.gaps) or stock.warmup<30
            tracker=trackers[symbol]
            tracker.observe(p,as_of,unavailable=missing)
            if tracker.active:
                rows.append({'symbol':symbol,'metrics':tracker.active.metrics(),'last_used_bar_open':as_of-60})
            else:
                inactive[symbol]={'reason':'known_prefix_gap' if stock.gaps else 'insufficient_warmup' if stock.warmup<30 else 'waiting_for_breakout',
                                  'current_z':p['z'] if p else None,
                                  'last_end_reason':tracker.last_end['end_reason'] if tracker.last_end else None,
                                  'first_missing_bar':clock(stock.gaps[0]) if stock.gaps else None}
        speeds=[max(0,r['metrics']['rail_speed']) for r in rows]
        accelerations=[max(0,r['metrics']['rail_acceleration'] or 0) for r in rows]
        for row in rows:
            m=row['metrics']
            m['rail_speed_percentile']=positive_percentile(max(0,m['rail_speed']),speeds)
            m['rail_acceleration_percentile']=positive_percentile(max(0,m['rail_acceleration'] or 0),accelerations)
            m['rail_component']=.75*m['rail_speed_percentile']+.25*m['rail_acceleration_percentile']
            w=METHOD['weights']
            row['score']=100*(w['outer_fraction']*m['outer_fraction']+w['confidence']*m['confidence']+w['rail_component']*m['rail_component']+w['drawdown_quality']*m['drawdown_quality'])
        rows.sort(key=lambda r:(-r['score'],-r['metrics']['rail_speed'],-r['metrics']['direction_sign']*r['metrics']['z'],r['symbol']))
        for rank,row in enumerate(rows,1):row['rank']=rank
        snapshots.append({'as_of':as_of,'known_at_et':clock(as_of),'last_closed_bar_open_et':clock(as_of-60),
                          'eligible_count':len(rows),'ranks':rows,'candidates':rows[:6],'inactive':inactive})
    episodes=[]
    for symbol,tracker in trackers.items():
        episodes.extend({'symbol':symbol,**r} for r in tracker.closed)
        if tracker.active:
            episodes.append({'symbol':symbol,**tracker.active.record(until,'session_end')})
    return snapshots,episodes,stocks


def membership(symbol,snapshots,direction=None,split_episode=False,limit=6):
    spans=[]
    active=None
    for s in snapshots:
        row=next((r for r in s['ranks'][:limit] if r['symbol']==symbol and (direction is None or r['metrics']['direction']==direction)),None)
        identity=(row['metrics'].get('episode_id'),row['metrics']['direction']) if row and split_episode else (row['metrics']['direction'],) if row else None
        if active and (row is None or identity!=active['_identity']):
            active.update({'exited_at':s['known_at_et'],'observed_until':s['known_at_et'],
                           'duration_minutes':(s['as_of']-active['entered_timestamp'])//60,'right_censored':False})
            active.pop('_identity')
            spans.append(active)
            active=None
        if row:
            if active is None:
                active={'entered_at':s['known_at_et'],'entered_timestamp':s['as_of'],
                        'direction':row['metrics']['direction'],'episode_id':row['metrics'].get('episode_id'),
                        'entry_score':row['score'],'entry_rank':row['rank'],'_identity':identity,'observations':0}
            active['last_included_at']=s['known_at_et']
            active['observations']+=1
    if active:
        active.update({'exited_at':None,'observed_until':snapshots[-1]['known_at_et'],
                       'duration_minutes':(snapshots[-1]['as_of']-active['entered_timestamp'])//60,'right_censored':True})
        active.pop('_identity')
        spans.append(active)
    return spans


def compact_spans(spans):
    return {'first':spans[0] if spans else None,'longest':max(spans,key=lambda s:s['duration_minutes']) if spans else None,
            'total_minutes':sum(s['duration_minutes'] for s in spans),'entry_count':len(spans),'spans':spans}


def summarize(snapshots,episodes):
    old=[json.loads(l) for l in (HERE.parent/'causal-replay/minute-rankings.jsonl').read_text().splitlines()]
    common_new=[s for s in snapshots if s['as_of']>=COMMON]
    common_old=[s for s in old if s['as_of']>=COMMON]
    result={'date':METHOD['date'],'method':METHOD,'snapshots':len(snapshots),
            'first_new_ranking_at':next(s['known_at_et'] for s in snapshots if s['ranks']),
            'common_window':'09:47–16:00','common_window_minutes':(END-COMMON)//60,'comparison':{}}
    for symbol,direction in METHOD['observers'].items():
        new=compact_spans(membership(symbol,snapshots,direction,True))
        new_common=compact_spans(membership(symbol,common_new,direction,True))
        old_common=compact_spans(membership(symbol,common_old,direction))
        active_minutes=sum(any(r['symbol']==symbol and r['metrics']['direction']==direction for r in s['ranks']) for s in common_new if s['as_of']<END)
        flags=[any(r['symbol']==symbol and r['metrics']['direction']==direction for r in s['ranks'][:6]) for s in common_new if s['as_of']<END]
        maxgap=gap=0
        for present in flags:
            gap=0 if present else gap+1
            maxgap=max(maxgap,gap)
        result['comparison'][symbol]={'reference_direction':direction,
              'reference_label_used_only_for_summary':True,'new_full_day':new,
              'new_common':new_common,'old_common':old_common,
              'new_common_coverage':new_common['total_minutes']/result['common_window_minutes'],
              'old_common_coverage':old_common['total_minutes']/result['common_window_minutes'],
              'active_direction_minutes_common':active_minutes,
              'active_direction_top6_fraction':new_common['total_minutes']/active_minutes if active_minutes else None,
              'longest_common_outside_top6_minutes':maxgap,
              'new_any_direction':compact_spans(membership(symbol,snapshots,split_episode=True)),
              'trend_episodes':[e for e in episodes if e['symbol']==symbol]}
        result['comparison'][symbol]['top10']={
            'new_full_day':compact_spans(membership(symbol,snapshots,direction,True,limit=10)),
            'new_common':compact_spans(membership(symbol,common_new,direction,True,limit=10)),
            'old_common':compact_spans(membership(symbol,common_old,direction,limit=10))}
        t=result['comparison'][symbol]['top10']
        t['new_common_coverage']=t['new_common']['total_minutes']/result['common_window_minutes']
        t['old_common_coverage']=t['old_common']['total_minutes']/result['common_window_minutes']
        t['active_direction_top10_fraction']=t['new_common']['total_minutes']/active_minutes if active_minutes else None
    # Explicitly inspect the user-supplied09:52 PANW bar; this never affects ranking.
    known=START+23*60
    sample=next(s for s in snapshots if s['as_of']==known)
    row=next(r for r in sample['ranks'] if r['symbol']=='NASDAQ:PANW')
    eid=row['metrics']['episode_id']
    episode_rows=[(s,r) for s in snapshots for r in s['ranks'] if r['metrics']['episode_id']==eid]
    top=[(s,r) for s,r in episode_rows if r['rank']<=6]
    result['panw_0952_episode']={'episode_id':eid,'start_bar':row['metrics']['episode_start_bar_et'],
         'breakout_known_at':row['metrics']['breakout_known_at_et'],'first_top6_known_at':top[0][0]['known_at_et'] if top else None,
         'top6_minutes':sum(s['as_of']<END for s,r in top),
         'snapshots':[{'at':s['known_at_et'],'rank':r['rank'],'score':r['score'],'age_points':r['metrics']['age_points'],'outside':r['metrics']['outer_fraction']} for s,r in episode_rows if s['known_at_et'] in ['09:48','09:49','09:53','10:00','10:02','10:06']]}
    return result


def digest(s):return hashlib.sha256(json.dumps(s,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def state_checks():
    def p(t,z,v=100,ema=None):return {'time':START+t*60,'z':z,'sigma':1.,'vwap':v,'ema3':ema if ema is not None else v+z}
    tr=Tracker('TEST')
    for t,z in enumerate([.5,1.2,.8,0.]):tr.observe(p(t,z),START+(t+1)*60)
    assert tr.active and tr.active.direction==1 and len(tr.active.points)==3
    first=tr.active.id
    tr.observe(p(4,-.001),START+5*60)
    assert tr.active is None and tr.closed[-1]['end_reason']=='crossed_vwap'
    assert tr.closed[-1]['age_points']==3 and tr.closed[-1]['termination_z']==-.001
    tr.observe(p(5,.5),START+6*60)
    assert tr.active is None
    tr.observe(p(6,1.3),START+7*60)
    assert tr.active and tr.active.id!=first and len(tr.active.points)==1
    tr.observe(p(7,-1.2),START+8*60)
    assert tr.active.direction==-1 and len(tr.active.points)==1
    tr.observe(p(8,-.5),START+9*60)
    tr.observe(p(9,0),START+10*60)
    assert tr.active.direction==-1
    tr.observe(p(10,.001),START+11*60)
    assert tr.active is None
    tr=Tracker('TEST')
    for t,z in enumerate([.5,1.2,.9,1.1]):tr.observe(p(t,z),START+(t+1)*60)
    assert len(tr.active.points)==3 and tr.active.reexpansions==1
    tr.observe(None,START+5*60,unavailable=True)
    assert tr.active is None and tr.closed[-1]['end_reason']=='data_unavailable'
    # A pre-breakout chatter path cannot affect identical subsequent episode metrics.
    a,b=Tracker('TEST'),Tracker('TEST')
    for t,z in enumerate([-.7,.4,.2]):a.observe(p(t,z),START+(t+1)*60)
    for t,z in enumerate([.1,.9,.2]):b.observe(p(t,z),START+(t+1)*60)
    for t,z in enumerate([1.2,1.4,.8,1.3],3):
        a.observe(p(t,z,v=100+t*.1),START+(t+1)*60)
        b.observe(p(t,z,v=100+t*.1),START+(t+1)*60)
    assert a.active.metrics()==b.active.metrics()
    a,b=Tracker('TEST'),Tracker('TEST')
    for t,z in enumerate([-.5,-1.2,.2]):a.observe(p(t,z),START+(t+1)*60)
    for t,z in enumerate([.1,.9,.2]):b.observe(p(t,z),START+(t+1)*60)
    for t,z in enumerate([1.2,1.4,.8,1.3],3):
        a.observe(p(t,z,v=100+t*.1),START+(t+1)*60)
        b.observe(p(t,z,v=100+t*.1),START+(t+1)*60)
    am,bm=a.active.metrics(),b.active.metrics()
    am.pop('episode_id');bm.pop('episode_id')
    assert am==bm, 'An earlier failed episode leaked into the new episode score'
    return {'vwap_contact_allowed_but_any_opposite_side_ends':True,
            'same_side_inside_pullback_keeps_episode':True,'opposite_outer_can_start_new_episode':True,
            'same_side_reexpansion_does_not_reset':True,'new_episode_does_not_inherit_prior_state':True,
            'data_unavailable_distinct_from_trend_failure':True}


def validate(sources,snapshots,episodes,stocks):
    checks=state_checks()
    checks['prefix_checks']=[]
    for minute in [60,150]:
        cutoff=START+minute*60
        expected=[s for s in snapshots if s['as_of']<=cutoff]
        truncated={s:{**v,'bars':[b for b in v['bars'] if b['time']+60<=cutoff]} for s,v in sources.items()}
        actual,_,_=run(truncated,until=cutoff)
        assert [digest(s) for s in actual]==[digest(s) for s in expected]
        mutated={s:{**v,'bars':[{**b,**{k:b[k]*17+99999 for k in ('open','high','low','close')},'volume':b['volume']*29} if b['time']+60>cutoff else dict(b) for b in v['bars']]} for s,v in sources.items()}
        actual,_,_=run(mutated,until=cutoff)
        assert [digest(s) for s in actual]==[digest(s) for s in expected]
        checks['prefix_checks'].append({'cutoff':clock(cutoff),'truncation_equal':True,'corrupt_future_equal':True,'snapshots':len(expected)})
    maximum=0.
    for symbol in METHOD['observers']:
        batch={p['time']:p for p in BASE.MATH.calculate(sources[symbol]['bars']) if START<=p['time']<END}
        for p in stocks[symbol].points:
            if p['time']==START:
                assert p['sigma']==0 and p['z'] is None
                continue
            for key in ['ema3','vwap','sigma','z']:
                other=batch[p['time']][key]
                assert (p[key] is None)==(other is None)
                if other is not None:
                    maximum=max(maximum,abs(p[key]-other))
                    assert math.isclose(p[key],other,abs_tol=1e-10,rel_tol=1e-12)
    for s in snapshots:
        assert len(s['candidates'])<=6 and len({r['symbol'] for r in s['candidates']})==len(s['candidates'])
        for r in s['ranks']:
            m=r['metrics']
            assert r['last_used_bar_open']+60==s['as_of']
            assert m['direction_sign']*m['z']>=0
            assert m['episode_start_bar']<=m['rail_reference_bar']<=r['last_used_bar_open']
            assert not any(t+60<=s['as_of'] for t in stocks[r['symbol']].gaps)
            assert 0<=r['score']<=100
    assert not snapshots[0]['ranks'], 'A single VWAP sample manufactured a breakout'
    for e in episodes:
        if e['end_reason']=='crossed_vwap':assert e['direction_sign']*e['termination_z']<0
    checks.update({'streaming_indicator_max_error_after_first_sample':maximum,'one_sample_sigma_exactly_zero':True,'all_bars_closed':True,
                   'score_windows_never_reach_before_breakout':True,'no_active_episode_crosses_vwap':True,
                   'no_future_gap_prefilter':True,'at_most_six_unique_candidates':True})
    return checks


def save(sources,snapshots,episodes,summary,checks):
    for name,records in [('minute-rankings.jsonl',snapshots),('top-six-candidates.jsonl',[{k:s[k] for k in ['as_of','known_at_et','last_closed_bar_open_et','eligible_count','candidates']} for s in snapshots]),
                         ('top-ten-candidates.jsonl',[{'as_of':s['as_of'],'known_at_et':s['known_at_et'],'last_closed_bar_open_et':s['last_closed_bar_open_et'],'eligible_count':s['eligible_count'],'candidates':s['ranks'][:10]} for s in snapshots])]:
        with (HERE/name).open('w') as f:
            for r in records:f.write(json.dumps(r,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n')
    db=sqlite3.connect(HERE/'research.sqlite3')
    db.executescript('''CREATE TABLE IF NOT EXISTS snapshots(as_of INTEGER PRIMARY KEY,known_at_et TEXT,eligible_count INTEGER,payload_json TEXT);
        CREATE TABLE IF NOT EXISTS ranks(as_of INTEGER,symbol TEXT,rank INTEGER,score REAL,direction TEXT,episode_id TEXT,last_used_bar_open INTEGER,metrics_json TEXT,PRIMARY KEY(as_of,symbol));
        CREATE INDEX IF NOT EXISTS ranks_symbol ON ranks(symbol,as_of);
        CREATE TABLE IF NOT EXISTS episodes(episode_id TEXT PRIMARY KEY,symbol TEXT,payload_json TEXT);''')
    with db:
        for table in ['snapshots','ranks','episodes']:db.execute('DELETE FROM '+table)
        for s in snapshots:
            db.execute('INSERT INTO snapshots VALUES(?,?,?,?)',(s['as_of'],s['known_at_et'],s['eligible_count'],json.dumps(s,ensure_ascii=False)))
            db.executemany('INSERT INTO ranks VALUES(?,?,?,?,?,?,?,?)',[(s['as_of'],r['symbol'],r['rank'],r['score'],r['metrics']['direction'],r['metrics']['episode_id'],r['last_used_bar_open'],json.dumps(r['metrics'])) for r in s['ranks']])
        db.executemany('INSERT INTO episodes VALUES(?,?,?)',[(e['episode_id'],e['symbol'],json.dumps(e,ensure_ascii=False)) for e in episodes])
    assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    db.close()
    dump(HERE/'episodes.json',episodes)
    dump(HERE/'summary.json',summary)
    dump(HERE/'verification.json',checks)
    dump(HERE/'source-hashes.json',{s:v['sha256'] for s,v in sources.items()})


def main():
    begin=time.perf_counter()
    sources=BASE.load_sources()
    snapshots,episodes,stocks=run(sources)
    elapsed=time.perf_counter()-begin
    checks=validate(sources,snapshots,episodes,stocks)
    summary=summarize(snapshots,episodes)
    summary['calculation_seconds']=elapsed
    summary['validation_and_summary_seconds']=time.perf_counter()-begin-elapsed
    save(sources,snapshots,episodes,summary,checks)
    print('first ranking',summary['first_new_ranking_at'],'episodes',len(episodes),'seconds',elapsed)
    for s,c in summary['comparison'].items():
        print(s,'new first',c['new_full_day']['first'],'old minutes',c['old_common']['total_minutes'],'new common minutes',c['new_common']['total_minutes'],'new longest',c['new_full_day']['longest'],'active coverage',c['active_direction_top6_fraction'])
    print('PANW0952',summary['panw_0952_episode'])


if __name__=='__main__':main()
