"""Premarket observation cohorts cannot loosen regular-session entry admission."""
from copy import deepcopy
from datetime import datetime
import json

import pytest

from console.services.rhythm import MarketRhythmReader
from execution.entry_admission import candidate_snapshot, ET
from .test_ranking_snapshot import raw, put, SYM, OTHER

PRE = int(datetime(2026, 11, 23, 9, 15, tzinfo=ET).timestamp())
OPEN = int(datetime(2026, 11, 23, 9, 30, tzinfo=ET).timestamp())


def pre(at=PRE, complete=False):
    frame=raw(at,complete=complete,with_beta=False)
    frame.update(day='2026-11-23',generated_at=at+10,universe=[SYM,OTHER],
                 ranking_session={'version':1,'phase':'premarket','cohort':'available','ready_after':at+10})
    frame['coverage']['received']=len(frame['series'])
    frame['ranks'][0]['ready']=True
    return frame


def test_premarket_warms_indicators_without_publishing_an_opening_range_board(tmp_path):
    path=tmp_path/'frame.json';f=pre();f['scoring']['stock_session']='extended';put(path,f)
    out=MarketRhythmReader(path,symbols=[SYM,OTHER],market_session='extended').read(now=PRE+11)
    assert out['status']=='waiting' and not out['ranks']
    assert '09:45' in out['message']
    assert not candidate_snapshot(out,PRE+11)['ready']


def test_premarket_does_not_replace_the_previous_complete_regular_batch(tmp_path):
    path=tmp_path/'frame.json';prior=raw(PRE-86400,with_beta=False);put(path,prior)
    reader=MarketRhythmReader(path,symbols=[SYM,OTHER]);first=reader.read(now=PRE)
    for at in (PRE,PRE+60):
        put(path,pre(at,complete=True));out=reader.read(now=at+11)
        assert out['ranking_snapshot']==first['ranking_snapshot'] and out['ranks']==first['ranks']
        assert out['batch_progress']['waiting']
    assert MarketRhythmReader(path,symbols=[SYM,OTHER]).read(now=PRE+72)['ranking_snapshot']==first['ranking_snapshot']


def test_regular_missing_batch_retains_cache_then_complete_batch_replaces_it(tmp_path):
    path=tmp_path/'frame.json';put(path,raw(PRE-86400,with_beta=False))
    reader=MarketRhythmReader(path,symbols=[SYM,OTHER]);before=reader.read(now=PRE)
    regular=raw(OPEN+900,complete=False,with_beta=False);put(path,regular)
    waiting=reader.read(now=OPEN+915)
    assert waiting['ranking_snapshot']==before['ranking_snapshot'] and waiting['batch_progress']['waiting']
    put(path,raw(OPEN+900,with_beta=False));after=reader.read(now=OPEN+916)
    assert after['ranking_snapshot']['id']!=before['ranking_snapshot']['id']
    assert after['coverage']['aligned']==after['coverage']['total']


@pytest.mark.parametrize('change',['wrong_clock','unknown_symbol','missing_list','bad_alignment','pending_rank','not_ready_rank'])
def test_premarket_metadata_cannot_hide_missing_or_unready_members(tmp_path,change):
    f=pre()
    if change=='wrong_clock':f['as_of']=OPEN+300;f['ranking_session']['ready_after']=OPEN+310
    elif change=='unknown_symbol':f['universe']=['UNEXPECTED',OTHER]
    elif change=='missing_list':f['coverage']['missing']=[]
    elif change=='bad_alignment':f['coverage']['aligned']=2
    elif change=='pending_rank':f['scoring']['pending']=[{'symbol':SYM}]
    else:f['ranks'][0]['ready']=False
    path=tmp_path/'frame.json';put(path,f)
    assert MarketRhythmReader(path,symbols=[SYM,OTHER]).read(now=OPEN+600)['status']=='waiting'


def test_archive_persists_premarket_cohort_but_never_accepts_regular_partial(tmp_path):
    from engine.research_store import ResearchStore
    from engine.research_archive import envelope
    store=ResearchStore(tmp_path/'research.sqlite3')
    f=pre();payload={k:f[k] for k in ('day','as_of','coverage','scoring','ranks','ranking_session','universe')}
    payload.update(batch_id='pre-batch',published_at=PRE+10,
        context={SYM:{'point':f['series'][SYM]['points'][-1]}})
    store.apply(envelope('ranking',payload,observed_at=PRE+11))
    assert store.rankings('2026-11-23')[0]['ranking_session']['phase']=='premarket'
    payload=deepcopy(payload);payload['batch_id']='bad-regular';payload['ranking_session']['phase']='regular'
    with pytest.raises(ValueError,match='完整'):store.apply(envelope('ranking',payload,observed_at=PRE+12))
