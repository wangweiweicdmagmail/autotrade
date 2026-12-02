"""Extended warm-up contract, using temporary data and no live connections."""
from copy import deepcopy
import pytest
import config
from console.services.rhythm import MarketRhythmReader
from execution.confirmed_minute import observation
from engine.ranking_replay import cache_day, replay_inputs, rank_at, day_bounds
from engine.research_store import ResearchStore
from .confirmed_minute_helpers import minute_data
from .test_st_consistency_ranking import both
from .test_ranking_snapshot import put, UNIVERSE, SYM, STAMP, NOW
from .conftest import run


def extended(at=STAMP):
    value=both(at)
    value['scoring']['stock_session']='extended'
    value['sortings']['st_consistency']['scoring']['stock_session']='extended'
    return value


def test_regular_cache_remains_timestamped_view_only_until_the_new_extended_whole_batch(tmp_path):
    path=tmp_path/'rhythm.json';put(path,both())
    old=MarketRhythmReader(path,symbols=UNIVERSE,market_session='regular').read(now=NOW)
    saved=path.with_name('rhythm.accepted.json').read_bytes()
    reader=MarketRhythmReader(path,symbols=UNIVERSE,market_session='extended')
    pending=reader.read(now=NOW+60)
    assert pending['status']=='cached' and pending['ranking_snapshot']==old['ranking_snapshot']
    assert not pending['cache_display']['session_matches'] and pending['cache_display']['display_only']
    assert reader.accepted_path.read_bytes()==saved
    value=extended(STAMP+60);value['sortings']['st_consistency']['scoring']['pending']=[{'symbol':SYM}]
    put(path,value);assert reader.read(now=NOW+61)['ranking_snapshot']==old['ranking_snapshot']
    value['sortings']['st_consistency']['scoring']['pending']=[];put(path,value)
    current=reader.read(now=NOW+62)
    assert current['status']=='ready' and current['scoring']['stock_session']=='extended'
    assert current['sortings']['st_consistency']['scoring']['stock_session']=='extended'
    assert current['ranking_snapshot']['id']!=old['ranking_snapshot']['id']
    assert current['cache_display']['session_matches'] and not current['cache_display']['active']
    assert MarketRhythmReader(path,symbols=UNIVERSE,market_session='extended').read(now=NOW+63)['ranking_snapshot']==current['ranking_snapshot']


def test_mixing_st_and_position_sessions_is_rejected(tmp_path):
    path=tmp_path/'rhythm.json';value=extended();value['sortings']['st_consistency']['scoring']['stock_session']='regular'
    put(path,value)
    out=MarketRhythmReader(path,symbols=UNIVERSE,market_session='extended').read(now=NOW)
    assert out['status']=='error' and not out['ranks']


@pytest.mark.parametrize('td',[False,True])
def test_extended_confirmed_values_are_shared_with_entry_and_td_readers(td):
    value=minute_data(STAMP,session='extended')
    assert observation(value,NOW,require_td=td)['ready']
    value['rhythm_confirmed_1m']['session']='24h'
    if not td:assert not observation(value,NOW,require_td=False)['known']


def test_runtime_reader_uses_the_same_session_as_the_collector(console_app):
    assert config.TV_MARKET_SESSION=='extended'
    assert console_app.collector.market_session=='extended'
    assert console_app.research._market_rhythm.market_session=='extended'
    assert console_app.research._local_pine_history.market_session=='extended'


def test_default_research_archives_extended_candles_and_replays_only_causal_data(tmp_path):
    day='2026-10-07';plan,start,end=day_bounds(day);opening=plan['regular_open']
    store=ResearchStore(tmp_path/'research.sqlite3');calls=[]
    async def fetch(series,cutoff,count,credentials):
        calls.append((series,count));step=60 if series['interval']=='1m' else 300
        stamps=list(range(plan['extended_open'],plan['extended_close'],step))
        return {'metadata':{'timezone':'America/New_York','minmove':1,'pricescale':100,'type':'stock','resolved_symbol':SYM},
          'bars':[{'time':t,'open':100+i*.01,'high':101+i*.01,'low':99+i*.01,'close':100+i*.01,'volume':100} for i,t in enumerate(stamps)]}
    first=run(cache_day(store,day,[SYM],set(),tmp_path/'unused',fetch=fetch,now=end+1))
    assert first['complete'] and all(s['session']=='extended' for s,_ in calls)
    assert next(n for s,n in calls if s['interval']=='1m')==4000
    assert all(s['session']=='extended' for s in store.series(SYM))
    again=run(cache_day(store,day,[SYM],set(),tmp_path/'unused',fetch=fetch,now=end+2))
    assert again['complete'] and len(calls)==2
    inputs=replay_inputs(store,day,opening+1200,[SYM],set())
    bars=inputs['datasets'][SYM]['bars']
    assert bars[0]['time']==plan['extended_open'] and bars[-1]['time']==opening+1140
    ranked=run(rank_at(store,day,'09:50',[SYM],set()))
    assert ranked['complete'] and ranked['scoring']['stock_session']=='extended'
    assert ranked['sortings']['st_consistency']['scoring']['stock_session']=='extended'
    legacy=replay_inputs(store,day,opening+1200,[SYM],set(),market_session='regular')
    assert not legacy['datasets'] and legacy['missing']
