"""Read-model isolation: only synthetic candles, no production data or broker."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest
from console.schemas import LimitStopOrderRequest
from console.services.rhythm import MarketRhythmReader

ROOT = Path(__file__).resolve().parents[1]
AAA, BBB = 'NASDAQ:AAA', 'NASDAQ:BBB'


@pytest.fixture(scope='module')
def frame():
    result = subprocess.run(['node', 'tests/premarket_ranking_fixture.js'], cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def put(path, frame):
    path.write_text(json.dumps(frame, allow_nan=False))


def reader(path):
    return MarketRhythmReader(path, symbols=[AAA, BBB], market_session='extended')


def test_actual_pine_frame_shares_atomic_snapshot_with_old_boards_and_restores_cache(tmp_path, frame):
    path = tmp_path / 'frame.json'; put(path, frame)
    r = reader(path).read(now=frame['generated_at'])
    assert r['status'] == 'ready', r
    assert r['sortings']['premarket_position']['rankings']['long'][0]['symbol'] == AAA
    assert r['sortings']['premarket_position']['rankings']['short'][0]['symbol'] == BBB
    restored = reader(path).read(now=frame['generated_at'] + 1)
    assert restored['ranking_snapshot'] == r['ranking_snapshot']
    assert restored['sortings'] == r['sortings']
    assert r['ranking_snapshot']['as_of'] == frame['as_of']


def test_upgrade_same_minute_preserves_all_existing_rankings(tmp_path, frame):
    old = deepcopy(frame); del old['sortings']['premarket_position']
    path = tmp_path / 'frame.json'; put(path, old); service = reader(path)
    before = service.read(now=frame['generated_at'])
    put(path, frame); after = service.read(now=frame['generated_at'] + 1)
    assert after['status'] == 'ready', after
    assert after['ranking_snapshot']['id'] != before['ranking_snapshot']['id']
    assert after['ranks'] == before['ranks']
    assert after['sortings']['st_consistency'] == before['sortings']['st_consistency']


def test_explicit_no_premarket_excludes_only_new_board_and_preserves_source_evidence(tmp_path):
    f = json.loads(subprocess.run(['node', 'tests/premarket_ranking_fixture.js', '--unavailable'], cwd=ROOT, capture_output=True, text=True, check=True).stdout)
    path = tmp_path / 'frame.json'; put(path, f); result = reader(path).read(now=f['generated_at'])
    assert result['status'] == 'ready', result
    assert f['scoring']['eligible'] == f['sortings']['st_consistency']['scoring']['eligible'] == 2
    pm = result['sortings']['premarket_position']
    assert pm['scoring']['eligible'] == 1
    assert pm['scoring']['excluded'] == [{'symbol': BBB, 'reason': 'premarket_no_bars'}]
    assert pm['rankings']['short'] == []


@pytest.mark.parametrize('bad', [
    {'window_start': '00:00'}, {'window_end': '09:45'}, {'source': 'python'},
    {'stock_session': 'regular'}, {'version': 2}, {'normalization': 'close/high'}, {'ready': True},
])
def test_wrong_contract_does_not_replace_valid_snapshot(tmp_path, frame, bad):
    path = tmp_path / 'frame.json'; put(path, frame); service = reader(path)
    accepted = service.read(now=frame['generated_at'])
    f = deepcopy(frame); f['sortings']['premarket_position']['scoring'].update(bad); put(path, f)
    result = service.read(now=frame['generated_at'] + 1)
    assert result['status'] == 'cached'
    assert result['ranking_snapshot'] == accepted['ranking_snapshot']
    # The accepted cache remains the original durable snapshot.
    assert json.loads(service.accepted_path.read_text())['id'] == accepted['ranking_snapshot']['id']


@pytest.mark.parametrize('bad', [
    {'time': 0}, {'position': 999}, {'high': 999}, {'bars': 331}, {'direction': -1},
    {'status': True}, {'status': -1, 'ready': 0, 'bars': 0}, {'status': -3, 'history_ready': 0, 'ready': 0},
])
def test_stale_malformed_or_undeclared_exclusion_evidence_is_rejected(tmp_path, frame, bad):
    f = deepcopy(frame); f['series'][AAA]['premarket_position'].update(bad)
    path = tmp_path / 'frame.json'; put(path, f)
    assert reader(path).read(now=frame['generated_at'])['status'] == 'error'


def test_pending_pine_calculation_retains_all_boards_and_snapshot_id(tmp_path, frame):
    # Adding a new observer with a missing result cannot publish a partial board.
    path = tmp_path / 'frame.json'; old = deepcopy(frame); del old['sortings']['premarket_position']
    put(path, old); service = reader(path); accepted = service.read(now=frame['generated_at'])
    f = deepcopy(frame); pm = f['sortings']['premarket_position']
    pm['scoring']['pending'] = [{'symbol': BBB, 'reason': 'premarket_position_pinets_pending'}]
    pm['scoring']['ready'] = 1
    for view in ('mixed', 'long', 'short'):
        pm['rankings'][view] = [r for r in pm['rankings'][view] if r['symbol'] != BBB]
        pm['rank_positions'][view].pop(BBB, None)
    pm['ranks'] = deepcopy(pm['rankings']['mixed'])
    put(path, f); pending = service.read(now=frame['generated_at'] + 1)
    assert pending['ranking_snapshot'] == accepted['ranking_snapshot']
    assert pending['sortings'] == accepted['sortings']
    assert '盘前高低点' in pending['batch_progress']['message']
    put(path, frame); ready = service.read(now=frame['generated_at'] + 2)
    assert ready['ranking_snapshot']['id'] != accepted['ranking_snapshot']['id']


def test_manual_source_accepts_new_board_without_registering_executable_strategy():
    request = LimitStopOrderRequest(symbol=AAA, side='short', entry_mode='default', limit_px=100, stop_px=101, candidate_sort='premarket_position')
    assert request.side == 'short' and request.candidate_sort == 'premarket_position'
    models = json.loads((ROOT / 'service/pine_strategies.json').read_text())
    assert 'premarket_position' not in {m['id'] for m in models['strategies']}
