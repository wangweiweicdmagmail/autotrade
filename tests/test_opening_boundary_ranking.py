"""Boundary-distance ranking read model; synthetic data and temporary caches only."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest
from console.schemas import LimitStopOrderRequest
from console.services.rhythm import MarketRhythmReader

ROOT = Path(__file__).resolve().parents[1]
SYMBOLS = ['NASDAQ:AAA', 'NASDAQ:BBB', 'NASDAQ:CCC']


@pytest.fixture(scope='module')
def boundary_frame():
    result = subprocess.run(['node', 'tests/opening_boundary_fixture.js'], cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def reader(path):
    return MarketRhythmReader(path, symbols=SYMBOLS, market_session='extended')


def put(path, frame):
    path.write_text(json.dumps(frame, allow_nan=False))


def test_real_pine_frame_accepts_mixed_only_including_midpoint_and_restores_cache(tmp_path, boundary_frame):
    f = boundary_frame; path = tmp_path / 'ranking.json'; put(path, f)
    r = reader(path).read(now=f['generated_at'])
    assert r['status'] == 'ready', r
    new = r['sortings']['opening_boundary']
    assert [r['symbol'] for r in new['ranks']] == SYMBOLS
    assert [r['boundary_distance'] for r in new['ranks']] == [0, 0, 1]
    assert new['rankings']['long'] == new['rankings']['short'] == []
    assert reader(path).read(now=f['generated_at'] + 1)['ranking_snapshot'] == r['ranking_snapshot']


def test_same_minute_upgrade_keeps_original_position_members_and_manual_direction(tmp_path, boundary_frame):
    path = tmp_path / 'ranking.json'; old = deepcopy(boundary_frame); old.pop('sortings')
    put(path, old); service = reader(path); accepted = service.read(now=old['generated_at'])
    put(path, boundary_frame); new = service.read(now=old['generated_at'] + 1)
    assert new['ranks'] == accepted['ranks']
    assert new['ranking_snapshot']['id'] != accepted['ranking_snapshot']['id']
    # Selection is audited without making either reference edge a direction gate.
    for side in ('long', 'short'):
        req = LimitStopOrderRequest(symbol=SYMBOLS[0], side=side, limit_px=110, stop_px=109 if side == 'long' else 111, candidate_sort='opening_boundary')
        assert req.side == side and req.candidate_sort == 'opening_boundary'


@pytest.mark.parametrize('bad', [
    {'model': 'wrong'}, {'version': 2}, {'interval_seconds': 300}, {'sort': 'boundary_distance_desc'},
    {'source': 'python'}, {'views': ['mixed', 'long']}, {'eligible': 2}, {'ready': True},
])
def test_wrong_contract_does_not_replace_valid_snapshot(tmp_path, boundary_frame, bad):
    path = tmp_path / 'ranking.json'; put(path, boundary_frame); service = reader(path)
    accepted = service.read(now=boundary_frame['generated_at'])
    f = deepcopy(boundary_frame); f['sortings']['opening_boundary']['scoring'].update(bad); put(path, f)
    result = service.read(now=f['generated_at'] + 1)
    assert result['status'] == 'cached' and result['ranking_snapshot'] == accepted['ranking_snapshot']


@pytest.mark.parametrize('bad', [
    {'boundary_distance': .5}, {'boundary_target': 100}, {'boundary_target_side': 'lower'},
    {'boundary_price_distance': 1}, {'score': 1}, {'bar_time': 0}, {'confirmed_at': 0}, {'opening_high': 111},
])
def test_wrong_distance_target_price_or_time_is_rejected(tmp_path, boundary_frame, bad):
    f = deepcopy(boundary_frame)
    for rows in [f['sortings']['opening_boundary']['ranks'], f['sortings']['opening_boundary']['rankings']['mixed']]:
        rows[0].update(bad)
    path = tmp_path / 'ranking.json'; put(path, f)
    assert reader(path).read(now=f['generated_at'])['status'] == 'error'


@pytest.mark.parametrize('bad', [{'time': 0}, {'range_bars': 14}, {'opening_start': 0}, {'ready': 0}, {'width': 0}, {'position': 999}])
def test_invalid_or_incomplete_pine_reference_cannot_enter_new_board(tmp_path, boundary_frame, bad):
    f = deepcopy(boundary_frame); f['series'][SYMBOLS[0]]['opening_position'].update(bad)
    path = tmp_path / 'ranking.json'; put(path, f)
    assert reader(path).read(now=f['generated_at'])['status'] == 'error'


def test_pending_reference_retains_previous_atomic_snapshot(tmp_path, boundary_frame):
    old = deepcopy(boundary_frame); old.pop('sortings')
    path = tmp_path / 'ranking.json'; put(path, old); service = reader(path); accepted = service.read(now=old['generated_at'])
    f = deepcopy(boundary_frame); new = f['sortings']['opening_boundary']; new['scoring']['ready'] = 2
    new['scoring']['pending'] = [{'symbol': SYMBOLS[-1], 'reason': 'opening_range_incomplete'}]
    new['ranks'] = new['ranks'][:2]; new['rankings']['mixed'] = new['rankings']['mixed'][:2]
    new['rank_positions']['mixed'].pop(SYMBOLS[-1]); put(path, f)
    waiting = service.read(now=f['generated_at'] + 1)
    assert waiting['ranking_snapshot'] == accepted['ranking_snapshot']
    assert '小区间边界' in waiting['batch_progress']['message']
