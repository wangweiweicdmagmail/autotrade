"""All-day EMA9 ranking evidence and old-cache upgrades; temporary files only."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import subprocess

import pytest
from console.services.rhythm import MarketRhythmReader, _encoded

ROOT=Path(__file__).resolve().parents[1]
SYMBOLS=['NASDAQ:AAA','NASDAQ:BBB','NASDAQ:CCC']


@lru_cache(None)
def source(offset):
    result=subprocess.run(['node','tests/session_range_fixture.js',str(offset)],cwd=ROOT,
        capture_output=True,text=True,check=True)
    return json.loads(result.stdout)


def reader(path):
    return MarketRhythmReader(path,symbols=SYMBOLS,market_session='extended',adaptive_required=True)


@pytest.mark.parametrize('offset',[-600,0,300,900])
def test_premarket_and_regular_full_frames_share_the_same_all_day_contract(tmp_path,offset):
    frame=deepcopy(source(offset));path=tmp_path/'frame.json';path.write_text(_encoded(frame))
    result=reader(path).read(now=frame['generated_at'])
    assert result['status']=='ready',result
    score=result['sortings']['ema_vwap']['scoring']
    assert score['version']==4 and score['reset']=='04:00 America/New_York'
    assert score['two_sigma_scope']=='current_extended_session'
    assert result['ranking_snapshot']['as_of']==frame['as_of']


@pytest.mark.parametrize('bad',['missing','duplicate','future','different_price','regular_gap'])
def test_forged_or_unaligned_all_day_trace_is_rejected(tmp_path,bad):
    frame=deepcopy(source(300));series=frame['series'][SYMBOLS[0]];points=series['ema_vwap_points']
    if bad=='missing':series.pop('ema_vwap_points')
    elif bad=='duplicate':points.insert(0,points[0].copy())
    elif bad=='future':points.append([frame['as_of'],*points[-1][1:]])
    elif bad=='different_price':points[-1][7]-=.01
    else:points.pop()
    path=tmp_path/'frame.json';path.write_text(_encoded(frame))
    assert reader(path).read(now=frame['generated_at'])['status']=='error'


def test_legacy_premarket_cache_stays_readonly_until_complete_ema_frame_arrives(tmp_path):
    frame=deepcopy(source(-600));old=deepcopy(frame)
    old['ranking_cycle']['active_sortings']=['premarket_position'];old['sortings'].pop('ema_vwap')
    path=tmp_path/'frame.json';path.write_text(_encoded(old))
    identity=hashlib.sha256(_encoded(old).encode()).hexdigest()
    accepted=path.with_name('frame.accepted.json')
    accepted.write_text(_encoded(dict(version=1,id=identity,accepted_at=old['generated_at'],frame=old)))
    original=accepted.read_bytes();service=reader(path)
    cached=service.read(now=old['generated_at'])
    assert cached['status']=='cached',cached
    assert cached['cache_display']['display_only'] is True
    assert cached['ranking_snapshot']['id']==identity and accepted.read_bytes()==original
    path.write_text(_encoded(frame));upgraded=service.read(now=frame['generated_at']+1)
    assert upgraded['status']=='ready',upgraded
    assert upgraded['ranking_snapshot']['id']!=identity
    assert upgraded['ranks']==cached['ranks']


def test_legacy_premarket_live_input_is_pending_not_corrupt_and_not_accepted(tmp_path):
    old=deepcopy(source(-600));old['ranking_cycle']['active_sortings']=['premarket_position']
    old['sortings'].pop('ema_vwap');path=tmp_path/'frame.json';path.write_text(_encoded(old))
    result=reader(path).read(now=old['generated_at'])
    assert result['status']=='waiting',result
    assert not path.with_name('frame.accepted.json').exists()
