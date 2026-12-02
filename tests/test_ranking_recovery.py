"""Restart recovery is presentation-only when the subscription pool changes."""
from copy import deepcopy
import json

import pytest

from console.services.rhythm import MarketRhythmReader
from .test_ranking_snapshot import raw,put,UNIVERSE,SYM,OTHER,STAMP,NOW,admission
from .test_st_consistency_ranking import both

ADDED='NASDAQ:ANT'

def enlarged(at=STAMP+60,complete=True):
    f=both(at)
    row=deepcopy(f['series'][OTHER]);row['symbol']=ADDED;f['series'][ADDED]=row
    f['universe']=[*UNIVERSE,ADDED]
    f['coverage'].update(total=5,received=5,aligned=5 if complete else 4,missing=[] if complete else [ADDED])
    if not complete:f['series'][ADDED]['last_closed']-=60
    return f


def test_changed_pool_restart_shows_verified_cache_time_but_never_grants_candidate_entry(tmp_path):
    path=tmp_path/'frame.json';put(path,both());old=MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)
    saved=path.with_name('frame.accepted.json').read_bytes()
    put(path,enlarged(complete=False));reader=MarketRhythmReader(path,symbols=[*UNIVERSE,ADDED])
    display=reader.read(now=NOW+60)
    assert display['status']=='cached' and display['cache_display']['display_only']
    assert not display['cache_display']['universe_matches']
    assert display['ranking_snapshot']==old['ranking_snapshot'] and display['as_of']==STAMP
    assert display['sortings']==old['sortings'] and display['ranks']==old['ranks']
    assert not admission(reader,SYM,NOW+60)['ok']
    assert reader.accepted_path.read_bytes()==saved
    put(path,enlarged());current=reader.read(now=NOW+61)
    assert current['status']=='ready' and not current['cache_display']['display_only']
    assert current['as_of']==STAMP+60 and current['ranking_snapshot']['id']!=old['ranking_snapshot']['id']
    assert current['coverage']['total']==5 and admission(reader,SYM,NOW+61)['ok']
    assert current['sortings']['st_consistency']['scoring']['pending']==[]
    assert MarketRhythmReader(path,symbols=[*UNIVERSE,ADDED]).read(now=NOW+62)['ranking_snapshot']==current['ranking_snapshot']


def test_missing_or_broken_new_source_keeps_display_cache_without_relabeling(tmp_path):
    path=tmp_path/'frame.json';put(path,both());old=MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)
    path.unlink();reader=MarketRhythmReader(path,symbols=[*UNIVERSE,ADDED]);missing=reader.read(now=NOW+60)
    assert missing['status']=='cached' and missing['ranking_snapshot']==old['ranking_snapshot']
    path.write_text('broken');broken=reader.read(now=NOW+61)
    assert broken['status']=='cached' and broken['ranks']==old['ranks']
    assert '读取失败' in broken['batch_progress']['message']
    assert not admission(reader,SYM,NOW+61)['ok']


def test_same_pool_warm_restart_keeps_shared_snapshot_and_exposes_original_time(tmp_path):
    path=tmp_path/'frame.json';put(path,both());old=MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)
    put(path,raw(STAMP+60,pending=True));reader=MarketRhythmReader(path,symbols=UNIVERSE)
    display=reader.read(now=NOW+60)
    assert display['status']=='ready' and display['cache_display']['active']
    assert display['cache_display']['as_of']==STAMP
    assert display['ranking_snapshot']==old['ranking_snapshot']
    assert admission(reader,SYM,NOW+60)['ok']


def test_cache_checksum_failure_never_displays_or_overwrites_saved_data(tmp_path):
    path=tmp_path/'frame.json';put(path,both());MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)
    saved=path.with_name('frame.accepted.json');d=json.loads(saved.read_text());d['frame']['ranks'][0]['symbol']=OTHER
    saved.write_text(json.dumps(d));before=saved.read_bytes()
    result=MarketRhythmReader(path,symbols=[*UNIVERSE,ADDED]).read(now=NOW)
    assert result['status']=='error' and not result['ranks'] and saved.read_bytes()==before


def test_repair_progress_is_diagnostic_and_never_makes_an_incomplete_frame_ready(tmp_path):
    path=tmp_path/'frame.json';f=enlarged(complete=False)
    f['minute_repair']={'version':1,'active':True,'pending':[{'symbol':ADDED,'missing':2,'state':'repairing'}]}
    put(path,f);reader=MarketRhythmReader(path,symbols=[*UNIVERSE,ADDED]);result=reader.read(now=NOW+60)
    assert result['status']=='waiting'
    assert result['batch_progress']['minute_repair']['active']
    assert not admission(reader,SYM,NOW+60)['ok']


def test_previous_day_pool_changed_cache_remains_view_only(tmp_path):
    path=tmp_path/'frame.json';put(path,both());old=MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)
    path.unlink();reader=MarketRhythmReader(path,symbols=[*UNIVERSE,ADDED]);result=reader.read(now=NOW+86400)
    assert result['day']==old['day'] and result['status']=='cached'
    assert not admission(reader,SYM,NOW+86400)['ok']


def test_changed_pool_cannot_publish_position_sort_while_still_repairing_st(tmp_path):
    path=tmp_path/'frame.json';put(path,both());old=MarketRhythmReader(path,symbols=UNIVERSE).read(now=NOW)
    complete=enlarged();complete['sortings']['st_consistency']['scoring']['pending']=[{'symbol':ADDED,'reason':'st_count_incomplete'}]
    put(path,complete);reader=MarketRhythmReader(path,symbols=[*UNIVERSE,ADDED])
    waiting=reader.read(now=NOW+60)
    assert waiting['status']=='cached' and waiting['ranking_snapshot']==old['ranking_snapshot']
    assert waiting['sortings']==old['sortings'] and not admission(reader,SYM,NOW+60)['ok']
    complete['sortings']['st_consistency']['scoring']['pending']=[];put(path,complete)
    current=reader.read(now=NOW+61)
    assert current['status']=='ready' and current['as_of']==STAMP+60
    assert current['ranking_snapshot']['id']!=old['ranking_snapshot']['id']
