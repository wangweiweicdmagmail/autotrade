"""Source-backed cohort exclusions; no live service, broker or production data."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import pytest
from console.services.rhythm import MarketRhythmReader
from .test_ranking_snapshot import put

@pytest.fixture(scope='module')
def source_frame():
    p=subprocess.run(['node','tests/ranking_gap_fixture.js'],cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=45)
    assert p.returncode==0,p.stderr
    return json.loads(p.stdout)

def test_same_snapshot_contains_three_complete_boards_and_gap_diagnostics(tmp_path,source_frame):
    f=deepcopy(source_frame);path=tmp_path/'frame.json';put(path,f)
    reader=MarketRhythmReader(path,symbols=f['universe'],market_session='extended')
    result=reader.read(now=f['as_of']+5)
    assert result['status']=='ready',result
    assert result['ranking_cohort']==f['ranking_cohort']
    assert not result['batch_progress']['waiting']
    for rows in [result['ranks'],*(v['ranks'] for v in result['sortings'].values())]:
        assert rows and all(r['symbol']!='NASDAQ:GAP' for r in rows)
    restored=MarketRhythmReader(path,symbols=f['universe'],market_session='extended').read(now=f['as_of']+6)
    assert restored['ranking_snapshot']==result['ranking_snapshot']
    assert restored['ranking_cohort']==result['ranking_cohort']

@pytest.mark.parametrize('fault',['hide_healthy','omit_gap','fake_evidence','duplicate','wrong_pool','rank_bad','wrong_eligible','unresolved_calculator','late_minute'])
def test_forged_exclusions_or_incomplete_healthy_data_cannot_replace_cache(tmp_path,source_frame,fault):
    f=deepcopy(source_frame);path=tmp_path/'frame.json';put(path,f)
    reader=MarketRhythmReader(path,symbols=f['universe']);first=reader.read(now=f['as_of']+5)
    bad=f['ranking_cohort']['excluded'][0]
    if fault=='hide_healthy':bad['symbol']='NASDAQ:GOOD'
    elif fault=='omit_gap':f['ranking_cohort']['excluded']=[]
    elif fault=='fake_evidence':bad['missing_minutes']=[f['as_of']-60]
    elif fault=='duplicate':f['ranking_cohort']['excluded'].append(deepcopy(bad))
    elif fault=='wrong_pool':f['universe'].remove('NASDAQ:GAP')
    elif fault=='rank_bad':
        for view,rows in f['rankings'].items():
            for r in rows:r['symbol']='NASDAQ:GAP'
    elif fault=='wrong_eligible':f['sortings']['st_consistency']['scoring']['eligible']=3
    elif fault=='unresolved_calculator':f['sortings']['dc_breakout']['scoring'].update(ready=1,pending=[{'symbol':'NASDAQ:GOOD','reason':'dc_count_pinets_pending'}])
    else:
        f['series']['NASDAQ:GOOD']['last_closed']-=60
        f['coverage'].update(aligned=3,missing=['NASDAQ:GOOD'])
    put(path,f);current=reader.read(now=f['as_of']+6)
    if current['status']=='error':return
    assert current['ranking_snapshot']==first['ranking_snapshot']
    assert current['batch_progress']['waiting']
    assert current['ranking_cohort']==first['ranking_cohort']


def test_no_admission_membership_is_created_for_excluded_stock(tmp_path,source_frame):
    from execution.entry_admission import candidate_snapshot, check_candidate
    f=deepcopy(source_frame);path=tmp_path/'frame.json';put(path,f)
    result=MarketRhythmReader(path).read(now=f['as_of']+5,latest_only=True)
    snapshot=candidate_snapshot(result,f['as_of']+5,{})
    assert snapshot['ready']
    assert {r['symbol'] for r in snapshot['rows']} == {'NASDAQ:GOOD','NASDAQ:SHORT'}
    assert not check_candidate(snapshot,'NASDAQ:GAP','long')['ok']
    # Calculator revisions cannot change membership or exclusions within this minute.
    first=result['ranking_snapshot'];f['ranking_cohort']['excluded'][0]['missing_minutes'].append(f['as_of']-60);put(path,f)
    assert MarketRhythmReader(path).read(now=f['as_of']+6)['ranking_snapshot']==first


def test_research_database_preserves_exclusions_without_claiming_source_repair(tmp_path,source_frame):
    from engine.research_store import ResearchStore
    from engine.research_archive import envelope
    f=deepcopy(source_frame)
    payload={k:f[k] for k in ('day','as_of','coverage','scoring','ranking_session','ranking_cohort','universe','ranks','rankings','sortings')}
    payload.update(batch_id='cohort-test',published_at=f['as_of']+5)
    store=ResearchStore(tmp_path/'research.sqlite3')
    store.apply(envelope('ranking',payload,observed_at=f['as_of']+5))
    saved=store.rankings(f['day'],at=f['as_of'],as_of=f['as_of']+5)[0]
    assert saved['ranking_cohort']==f['ranking_cohort']
    assert saved['coverage']['excluded']==f['coverage']['excluded']
