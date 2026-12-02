"""Post-replay, all-pool forward continuation labels. Never used by ranking."""
import importlib.util
import json
import statistics
from pathlib import Path

HERE=Path(__file__).resolve().parent
SPEC=importlib.util.spec_from_file_location('event_replay',HERE/'replay.py')
R=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(R)
METHOD=json.loads((HERE/'evaluation-method.json').read_text())


def main():
    sources=R.BASE.load_sources()
    regenerated,episodes,stocks=R.run(sources)
    new=[json.loads(l) for l in (HERE/'minute-rankings.jsonl').read_text().splitlines()]
    assert [R.digest(s) for s in regenerated]==[R.digest(s) for s in new]
    old=[json.loads(l) for l in (HERE.parent/'causal-replay/minute-rankings.jsonl').read_text().splitlines()]
    algorithms={'old':{s['as_of']:s for s in old},'new':{s['as_of']:s for s in new}}
    prices={symbol:{p['time']+60:p for p in s.points} for symbol,s in stocks.items()}

    def outcome(symbol,start,d):
        points=[prices[symbol].get(start+i*60) for i in range(11)]
        if any(p is None or p['z'] is None for p in points):return {'known':False}
        if any(t+60<=start+600 for t in stocks[symbol].gaps):return {'known':False}
        same=all(d*p['z']>=0 for p in points)
        outside=sum(d*p['z']>1 for p in points)/11
        advance=d*(points[-1]['ema3']-points[0]['ema3'])/points[0]['sigma']
        return {'known':True,'no_vwap_cross':same,'outside_fraction':outside,'advance_sigma':advance,
                'advance_ge_half_sigma':advance>=.5,'positive_event':same and outside>=.8 and advance>=.5}

    labels=[]
    for e in episodes:
        start=e['breakout_known_at']
        if e['start_kind']!='observed_outer_cross' or start<R.COMMON or start>R.END-600:continue
        result=outcome(e['symbol'],start,e['direction_sign'])
        labels.append({'episode_id':e['episode_id'],'symbol':e['symbol'],'breakout_known_at':R.clock(start),
                       'timestamp':start,'direction':e['direction'],'outcome':result})
    positives=[e for e in labels if e['outcome'].get('positive_event')]
    recall={}
    for algorithm,by_time in algorithms.items():
        recall[algorithm]={}
        for k in [6,10]:
            detections=[]
            for event in positives:
                delay=None
                for minute in range(11):
                    snapshot=by_time[event['timestamp']+minute*60]
                    if any(r['symbol']==event['symbol'] and r['metrics']['direction']==event['direction'] for r in snapshot['ranks'][:k]):
                        delay=minute
                        break
                detections.append({'episode_id':event['episode_id'],'symbol':event['symbol'],'breakout_at':event['breakout_known_at'],'delay_minutes':delay})
            recall[algorithm][str(k)]={'positive_events':len(positives),
                'captured_by_3m':sum(e['delay_minutes'] is not None and e['delay_minutes']<=3 for e in detections),
                'captured_by_5m':sum(e['delay_minutes'] is not None and e['delay_minutes']<=5 for e in detections),
                'captured_by_10m':sum(e['delay_minutes'] is not None for e in detections),
                'median_captured_delay_minutes':statistics.median(e['delay_minutes'] for e in detections if e['delay_minutes'] is not None) if any(e['delay_minutes'] is not None for e in detections) else None,
                'detections':detections}
    follow={}
    for algorithm,by_time in algorithms.items():
        follow[algorithm]={}
        for k in [6,10]:
            results=[]
            for as_of,s in by_time.items():
                if not R.START+20*60<=as_of<=R.END-600 or (as_of-R.START)%300:continue
                for row in s['ranks'][:k]:
                    result=outcome(row['symbol'],as_of,row['metrics']['direction_sign'])
                    results.append({'at':s['known_at_et'],'symbol':row['symbol'],'direction':row['metrics']['direction'],**result})
            known=[r for r in results if r['known']]
            follow[algorithm][str(k)]={'candidate_observations':len(results),'known_outcomes':len(known),
                'unknown_due_to_data':len(results)-len(known),
                'no_vwap_cross_fraction':sum(r['no_vwap_cross'] for r in known)/len(known) if known else None,
                'advance_ge_half_sigma_fraction':sum(r['advance_ge_half_sigma'] for r in known)/len(known) if known else None,
                'both_fraction':sum(r['no_vwap_cross'] and r['advance_ge_half_sigma'] for r in known)/len(known) if known else None,
                'observations':results}
    opportunity=[]
    for s in new:
        as_of=s['as_of']
        if not R.START+20*60<=as_of<=R.END-600 or (as_of-R.START)%300:continue
        for row in s['ranks']:
            m=row['metrics']
            o=outcome(row['symbol'],as_of,m['direction_sign'])
            if not o.get('positive_event'):continue
            hits={a:{str(k):any(r['symbol']==row['symbol'] and r['metrics']['direction']==m['direction'] for r in by_time[as_of]['ranks'][:k]) for k in [6,10]} for a,by_time in algorithms.items()}
            opportunity.append({'at':s['known_at_et'],'symbol':row['symbol'],'direction':m['direction'],'age_points':m['age_points'],'outcome':o,'hits':hits})
    opportunity_summary={'qualified_stock_time_observations':len(opportunity),
                         'unique_stocks':len({o['symbol'] for o in opportunity}),
                         'hits':{a:{str(k):sum(o['hits'][a][str(k)] for o in opportunity) for k in [6,10]} for a in algorithms},
                         'observations':opportunity}
    stability={}
    for name,by_time in algorithms.items():
        common=[s for t,s in sorted(by_time.items()) if t>=R.COMMON]
        stability[name]={}
        for limit in [6,10]:
            prev=None
            replacements=0
            for s in common:
                current={(r['symbol'],r['metrics']['direction']) for r in s['ranks'][:limit]}
                if prev is not None:replacements+=len(current-prev)
                prev=current
            spans=[run for symbol in sources for run in R.membership(symbol,common,limit=limit)]
            stability[name][str(limit)]={'common_window_minutes':373,
                'new_candidate_entries_after_initial_board':replacements,
                'entries_per_hour':replacements*60/373,
                'median_continuous_membership_minutes_including_close_censoring':statistics.median(r['duration_minutes'] for r in spans),
                'membership_spans':len(spans)}
    result={'method':METHOD,'observed_breakout_events_evaluated':len(labels),
            'unknown_event_outcomes':sum(not e['outcome']['known'] for e in labels),
            'positive_event_count':len(positives),'unique_positive_stocks':len({e['symbol'] for e in positives}),
            'recall':recall,'candidate_followthrough':follow,'event_labels':labels,
            'opportunity_recall':opportunity_summary,'board_stability':stability}
    R.dump(HERE/'all-pool-evaluation.json',result)
    small={'events':len(labels),'positive':len(positives),'stocks':result['unique_positive_stocks'],
           'recall':{a:{k:{x:y for x,y in v.items() if x!='detections'} for k,v in r.items()} for a,r in recall.items()},
           'followthrough':{a:{k:{x:y for x,y in v.items() if x!='observations'} for k,v in r.items()} for a,r in follow.items()}}
    small['opportunity_recall']={k:v for k,v in opportunity_summary.items() if k!='observations'}
    small['board_stability']=stability
    print(json.dumps(small,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
