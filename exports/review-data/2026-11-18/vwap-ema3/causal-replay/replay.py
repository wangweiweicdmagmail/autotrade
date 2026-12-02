"""Chronological close-only replay. No live imports or retrospective ranking input."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import sqlite3
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
METHOD = json.loads((HERE/'method.json').read_text())
SPEC = importlib.util.spec_from_file_location('ema3_research_math', HERE.parent/'research.py')
MATH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MATH)
START, EVALUATE, END = MATH.START, MATH.EVALUATE, MATH.END
LOOKBACK = MATH.LOOKBACK
TARGETS = tuple(METHOD['observers'])


def clock(t):
    return MATH.clock(t).strftime('%H:%M')


def dump(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


def load_sources():
    sources={}
    audit=json.loads((HERE.parent.parent/'cache-audit.json').read_text())
    for file in sorted((HERE.parent.parent/'raw').glob('*_1m.json')):
        source=json.loads(file.read_text())
        if source['metadata'].get('type') not in ('stock','dr'):
            continue
        symbol=source['symbol']
        checksum=hashlib.sha256(file.read_bytes()).hexdigest()
        assert checksum==next(s['sha256'] for s in audit['series'] if s['symbol']==symbol and s['interval']==1)
        sources[symbol]={'bars':source['bars'],'sha256':checksum}
    assert len(sources)==44
    return sources


class Stock:
    def __init__(self, symbol, source_bars):
        self.symbol=symbol
        prior=[b for b in source_bars if b['time']<START and MATH.regular(b['time'])]
        self.warmup=len(prior)
        warmed=MATH.calculate(prior)
        self.ema=warmed[-1]['ema3'] if warmed else None
        self.weight=self.mean=self.m2=0.
        self.points=[]
        self.by_time={}
        self.gaps=[]
        self.received=0
        self.opened=False
        self.last_seen=None

    def push(self, bar, expected_open, as_of):
        assert expected_open+60==as_of
        if bar is None:
            self.gaps.append(expected_open)
            return
        assert bar['time']==expected_open and bar['time']+60<=as_of
        if self.last_seen is not None:
            assert bar['time']>self.last_seen
        self.last_seen=bar['time']
        self.received+=1
        if expected_open==START:
            self.opened=True
        self.ema=bar['close'] if self.ema is None else self.ema+.5*(bar['close']-self.ema)
        if bar['volume']>0:
            value=(bar['high']+bar['low']+bar['close'])/3
            delta=value-self.mean
            self.weight+=bar['volume']
            self.mean+=delta*bar['volume']/self.weight
            self.m2+=bar['volume']*delta*(value-self.mean)
        vwap=self.mean if self.weight and self.opened else None
        sigma=math.sqrt(max(0,self.m2/self.weight)) if self.weight and self.opened else None
        valid=sigma is not None and sigma>max(1e-10,abs(self.mean)*1e-12)
        p={'time':expected_open,'ema3':self.ema,'vwap':vwap,'sigma':sigma,
           'z':(self.ema-self.mean)/sigma if valid else None,
           'upper':vwap+sigma if vwap is not None else None,
           'lower':vwap-sigma if vwap is not None else None}
        previous=self.by_time.get(expected_open-LOOKBACK)
        for name,field in [('vwap_speed','vwap'),('upper_speed','upper'),('lower_speed','lower')]:
            p[name]=(p[field]-previous[field])/sigma if valid and previous is not None and previous[field] is not None else None
        self.points.append(p)
        self.by_time[expected_open]=p

    def metrics(self,as_of):
        expected=(as_of-START)//60
        if self.gaps:
            return None,{'reason':'known_prefix_gap','first_missing_bar':clock(self.gaps[0]),'gap_count':len(self.gaps)}
        if self.warmup<30 or self.received!=expected:
            return None,{'reason':'insufficient_past_data'}
        evaluation=[p for p in self.points if p['time']>=EVALUATE]
        if len(evaluation)<2:
            return None,{'reason':'fewer_than_two_evaluation_points'}
        if any(p['z'] is None or p['vwap_speed'] is None for p in evaluation):
            return None,{'reason':'indicator_not_ready'}
        assert max(p['time'] for p in self.points)+60==as_of
        m=MATH.measure(self.points)
        if m is None:
            return None,{'reason':'no_observed_direction'}
        assert m['valid_evaluation_points']==len(evaluation)
        return m,None


def run(sources,until=END):
    stocks={symbol:Stock(symbol,source['bars']) for symbol,source in sources.items()}
    # Future bars can be in the input cache, but only this exact closing batch is consumed.
    feeds={symbol:{b['time']:b for b in source['bars'] if START<=b['time']<END and MATH.regular(b['time'])} for symbol,source in sources.items()}
    snapshots=[]
    for as_of in range(START+60,until+1,60):
        for symbol,stock in stocks.items():
            stock.push(feeds[symbol].get(as_of-60),as_of-60,as_of)
        rows=[]
        excluded={}
        for symbol,stock in stocks.items():
            m,reason=stock.metrics(as_of)
            if reason:
                excluded[symbol]=reason
            else:
                rows.append({'symbol':symbol,'metrics':m,'last_used_bar_open':as_of-60})
        strengths=[max(0,r['metrics']['median_10m_speed']) for r in rows]
        for row in rows:
            m=row['metrics']
            m['rail_speed_percentile']=MATH.percentile(max(0,m['median_10m_speed']),strengths)
            m['rail_component']=m['rail_speed_percentile']*m['rail_direction_fraction']
            m['crossing_component']=1/(1+m['center_crossings']+2*m['full_channel_traversals'])
            row['score']=25*(m['rail_component']+m['outer_fraction']+m['same_side_fraction']+m['crossing_component'])
        rows.sort(key=lambda r:(-r['score'],-r['metrics']['median_10m_speed'],r['symbol']))
        for rank,row in enumerate(rows,1):
            row['rank']=rank
            row['metrics']={k:v for k,v in row['metrics'].items() if k not in ('center_events','traversal_events')}
        snapshots.append({'as_of':as_of,'known_at_et':clock(as_of),
                          'last_closed_bar_open_et':clock(as_of-60),
                          'evaluation_points_expected':max(0,(as_of-EVALUATE)//60),
                          'eligible_count':len(rows),'ranks':rows,'excluded':excluded})
    return snapshots,stocks


def episodes(symbol,snapshots):
    runs=[]
    current=None
    for snapshot in snapshots:
        match=next((r for r in snapshot['ranks'][:3] if r['symbol']==symbol),None)
        if match:
            if current is None:
                current={'entered_at':snapshot['known_at_et'],'entered_timestamp':snapshot['as_of'],
                         'entry_rank':match['rank'],'entry_direction':match['metrics']['direction'],
                         'entry_score':match['score'],
                         'entry_top_three':[{'symbol':r['symbol'],'rank':r['rank'],'direction':r['metrics']['direction'],'score':r['score']} for r in snapshot['ranks'][:3]],
                         'observations':0,'directions':[]}
            current['last_included_at']=snapshot['known_at_et']
            current['observations']+=1
            if not current['directions'] or current['directions'][-1]['direction']!=match['metrics']['direction']:
                current['directions'].append({'at':snapshot['known_at_et'],'direction':match['metrics']['direction']})
        elif current is not None:
            current.update({'exited_at':snapshot['known_at_et'],'observed_until':snapshot['known_at_et'],
                            'duration_minutes':(snapshot['as_of']-current['entered_timestamp'])//60,
                            'right_censored':False})
            runs.append(current)
            current=None
    if current is not None:
        cutoff=snapshots[-1]
        current.update({'exited_at':None,'observed_until':cutoff['known_at_et'],
                        'duration_minutes':(cutoff['as_of']-current['entered_timestamp'])//60,
                        'right_censored':True})
        runs.append(current)
    return runs


def summarize(snapshots):
    result={}
    mature=[s for s in snapshots if s['evaluation_points_expected']>=15]
    for symbol in TARGETS:
        spans=episodes(symbol,snapshots)
        mature_spans=episodes(symbol,mature)
        first=spans[0] if spans else None
        longest=max(spans,key=lambda r:r['duration_minutes']) if spans else None
        result[symbol]={'first_top_three':first,'longest_episode':longest,
                        'total_minutes':sum(r['duration_minutes'] for r in spans),
                        'episode_count':len(spans),'episodes':spans,
                        'first_after_fifteen_evaluation_points':mature_spans[0] if mature_spans else None}
    changes=[]
    previous=None
    for s in snapshots:
        key=tuple(r['symbol'] for r in s['ranks'][:3])
        if key and key!=previous:
            changes.append({'known_at':s['known_at_et'],'top_three':[{'symbol':r['symbol'],'direction':r['metrics']['direction'],'score':r['score']} for r in s['ranks'][:3]]})
        previous=key
    return {'date':METHOD['date'],'method':METHOD,'targets':result,'top_three_changes':changes,
            'snapshot_count':len(snapshots),'first_ranked_at':next(s['known_at_et'] for s in snapshots if s['ranks']),
            'first_ranked_universe':next(s['eligible_count'] for s in snapshots if s['ranks']),
            'last_ranked_universe':snapshots[-1]['eligible_count']}


def signature(snapshot):
    return hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def validate(sources,snapshots,stocks):
    checks=[]
    for hh,mm in [(10,30),(12,0)]:
        cutoff=START+((hh-9)*60+mm-30)*60
        actual=[s for s in snapshots if s['as_of']<=cutoff]
        truncated={symbol:{**source,'bars':[b for b in source['bars'] if b['time']+60<=cutoff]} for symbol,source in sources.items()}
        limited,_=run(truncated,until=cutoff)
        assert [signature(s) for s in limited]==[signature(s) for s in actual]
        corrupted={symbol:{**source,'bars':[{**b,**{k:b[k]*17+99999 for k in ('open','high','low','close')},'volume':b['volume']*29} if b['time']+60>cutoff else dict(b) for b in source['bars']]} for symbol,source in sources.items()}
        changed,_=run(corrupted,until=cutoff)
        assert [signature(s) for s in changed]==[signature(s) for s in actual]
        checks.append({'cutoff_known_at':clock(cutoff),'fresh_truncated_replay_equal':True,
                       'future_prices_and_volumes_corrupted_replay_equal':True,'snapshots_checked':len(actual)})
    # Confirm streaming indicator math against a separate batch implementation.
    maximum=0.
    for symbol in TARGETS:
        expected={p['time']:p for p in MATH.calculate(sources[symbol]['bars']) if START<=p['time']<END}
        for actual in stocks[symbol].points:
            for key in ('ema3','vwap','sigma','z'):
                other=expected[actual['time']][key]
                if other is None:
                    assert actual[key] is None
                else:
                    maximum=max(maximum,abs(actual[key]-other))
                    assert math.isclose(actual[key],other,rel_tol=1e-12,abs_tol=1e-10)
    first=next(s for s in snapshots if s['ranks'])
    assert first['eligible_count']==44, 'Future missing minutes prefiltered the morning universe'
    for s in snapshots:
        for row in s['ranks']:
            assert row['last_used_bar_open']+60<=s['as_of']
            stock=stocks[row['symbol']]
            assert not any(t+60<=s['as_of'] for t in stock.gaps)
        for symbol,reason in s['excluded'].items():
            if reason['reason']=='known_prefix_gap':
                assert any(t+60<=s['as_of'] for t in stocks[symbol].gaps)
    return {'cutoff_invariance':checks,'streaming_vs_batch_max_error':maximum,
            'no_future_completeness_prefilter':True,'initial_ranked_stocks':first['eligible_count'],
            'all_ranked_bars_closed_before_snapshot':True,'gap_exclusion_only_after_missing_minute_closed':True}


def save(sources,snapshots,summary,checks):
    with (HERE/'minute-rankings.jsonl').open('w') as f:
        for s in snapshots:
            f.write(json.dumps(s,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n')
    db=sqlite3.connect(HERE/'rankings.sqlite3')
    db.executescript('''CREATE TABLE IF NOT EXISTS snapshots(as_of INTEGER PRIMARY KEY,known_at_et TEXT,eligible_count INTEGER,payload_json TEXT);
        CREATE TABLE IF NOT EXISTS ranks(as_of INTEGER,symbol TEXT,rank INTEGER,score REAL,direction TEXT,last_used_bar_open INTEGER,metrics_json TEXT,PRIMARY KEY(as_of,symbol));
        CREATE INDEX IF NOT EXISTS rank_symbol ON ranks(symbol,as_of);''')
    with db:
        db.execute('DELETE FROM snapshots')
        db.execute('DELETE FROM ranks')
        for s in snapshots:
            db.execute('INSERT INTO snapshots VALUES(?,?,?,?)',(s['as_of'],s['known_at_et'],s['eligible_count'],json.dumps(s,ensure_ascii=False)))
            db.executemany('INSERT INTO ranks VALUES(?,?,?,?,?,?,?)',[(s['as_of'],r['symbol'],r['rank'],r['score'],r['metrics']['direction'],r['last_used_bar_open'],json.dumps(r['metrics'])) for r in s['ranks']])
    assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    db.close()
    dump(HERE/'source-hashes.json',{k:v['sha256'] for k,v in sources.items()})
    dump(HERE/'summary.json',summary)
    dump(HERE/'verification.json',checks)


def main():
    started=time.perf_counter()
    sources=load_sources()
    snapshots,stocks=run(sources)
    summary=summarize(snapshots)
    elapsed=time.perf_counter()-started
    checks=validate(sources,snapshots,stocks)
    summary['replay_calculation_seconds']=elapsed
    summary['verification_seconds']=time.perf_counter()-started-elapsed
    save(sources,snapshots,summary,checks)
    print(json.dumps({k:summary[k] for k in ('first_ranked_at','first_ranked_universe','last_ranked_universe','replay_calculation_seconds','verification_seconds')},ensure_ascii=False,indent=2))
    for symbol,details in summary['targets'].items():
        print(symbol,json.dumps(details,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
