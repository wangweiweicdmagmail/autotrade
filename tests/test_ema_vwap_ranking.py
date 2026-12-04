"""Cross-language acceptance of causal EMA9/VWAP rankings. No broker or live data."""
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
def ema_frame():
    result = subprocess.run(['node', 'tests/ema_vwap_fixture.js'], cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def put(path, frame):
    path.write_text(json.dumps(frame, allow_nan=False))


def reader(path):
    return MarketRhythmReader(path, symbols=SYMBOLS, market_session='extended')


def test_real_pine_frame_accepts_all_views_and_recovers_evidence_after_restart(tmp_path, ema_frame):
    path = tmp_path / 'ranking.json'; put(path, ema_frame)
    result = reader(path).read(now=ema_frame['generated_at'])
    assert result['status'] == 'ready', result
    new = result['sortings']['ema_vwap']
    assert new['scoring']['ready'] == len(SYMBOLS)
    assert new['ranks'][0]['outer'] is True
    tracks = result['tracks'] + result.get('ranking_tracks', [])
    assert any(r.get('ema_vwap', {}).get('confirmed_at') == ema_frame['as_of'] for r in tracks)
    assert reader(path).read(now=ema_frame['generated_at'] + 1)['ranking_snapshot'] == result['ranking_snapshot']


def test_same_minute_additive_upgrade_preserves_original_members_and_manual_direction(tmp_path, ema_frame):
    path = tmp_path / 'ranking.json'; old = deepcopy(ema_frame); old['sortings'].pop('ema_vwap')
    put(path, old); service = reader(path); accepted = service.read(now=old['generated_at'])
    put(path, ema_frame); new = service.read(now=old['generated_at'] + 1)
    assert new['ranks'] == accepted['ranks']
    assert new['ranking_snapshot']['id'] != accepted['ranking_snapshot']['id']
    for side in ('long', 'short'):
        req = LimitStopOrderRequest(symbol=SYMBOLS[0], side=side, limit_px=110,
                                    stop_px=109 if side == 'long' else 111, candidate_sort='ema_vwap')
        assert req.side == side and req.candidate_sort == 'ema_vwap'


@pytest.mark.parametrize('bad', [
    {'model': 'wrong'}, {'version': 2}, {'interval_seconds': 300}, {'ema_period': 7},
    {'ema_interval_seconds': 60}, {'source': 'python'}, {'weights': {'position': 50, 'persistence': 50}},
    {'time_scale_minutes': 20}, {'reset': '04:00'}, {'ready': True},
])
def test_wrong_contract_does_not_replace_valid_snapshot(tmp_path, ema_frame, bad):
    path = tmp_path / 'ranking.json'; put(path, ema_frame); service = reader(path)
    accepted = service.read(now=ema_frame['generated_at'])
    f = deepcopy(ema_frame); f['sortings']['ema_vwap']['scoring'].update(bad); put(path, f)
    assert service.read(now=f['generated_at'] + 1)['ranking_snapshot'] == accepted['ranking_snapshot']


@pytest.mark.parametrize('bad', [
    {'outside_minutes': 900}, {'outside_start': 0}, {'ema_known_at': 0}, {'ema9': 120},
    {'outer': False}, {'score': 999}, {'ema_vwap_position': 999}, {'previous_outside_minutes': 999},
])
def test_forged_positions_duration_and_score_are_rejected(tmp_path, ema_frame, bad):
    f = deepcopy(ema_frame); row = f['sortings']['ema_vwap']['ranks'][0]
    symbol = row['symbol']; row.update(bad)
    for rows in f['sortings']['ema_vwap']['rankings'].values():
        for r in rows:
            if r['symbol'] == symbol:
                r.update(bad)
    f['series'][symbol]['ema_vwap'].update(bad)
    path = tmp_path / 'ranking.json'; put(path, f)
    assert reader(path).read(now=f['generated_at'])['status'] == 'error'


@pytest.mark.parametrize('kind', ['future', 'duplicate', 'unaligned', 'missing', 'wrong_session'])
def test_future_or_invalid_pine_history_cannot_be_used(tmp_path, ema_frame, kind):
    f = deepcopy(ema_frame); h = f['series'][SYMBOLS[0]]['ema9_5m']
    if kind == 'future':
        h['values'].append({'time': f['as_of'], 'known_at': f['as_of'] + 300, 'value': 100})
    elif kind == 'duplicate':
        h['values'].append(h['values'][-1].copy())
    elif kind == 'unaligned':
        h['values'][-1]['known_at'] -= 60
    elif kind == 'missing':
        h['values'].pop()
    else:
        h['session'] = 'regular'
    path = tmp_path / 'ranking.json'; put(path, f)
    assert reader(path).read(now=f['generated_at'])['status'] == 'error'


def test_pending_ema_preserves_entire_previous_minute_snapshot(tmp_path, ema_frame):
    old = deepcopy(ema_frame); old['sortings'].pop('ema_vwap')
    path = tmp_path / 'ranking.json'; put(path, old); service = reader(path)
    accepted = service.read(now=old['generated_at'])
    f = deepcopy(ema_frame); new = f['sortings']['ema_vwap']; symbol = SYMBOLS[-1]
    new['scoring']['ready'] -= 1
    new['scoring']['pending'] = [{'symbol': symbol, 'reason': 'ema9_history_pending'}]
    for view, rows in new['rankings'].items():
        new['rankings'][view] = [dict(r, rank=i + 1) for i, r in enumerate(r for r in rows if r['symbol'] != symbol)]
        new['rank_positions'][view] = {r['symbol']: r['rank'] for r in new['rankings'][view]}
    new['ranks'] = new['rankings']['mixed']; put(path, f)
    waiting = service.read(now=f['generated_at'] + 1)
    assert waiting['ranking_snapshot'] == accepted['ranking_snapshot']
    assert 'EMA9' in waiting['batch_progress']['message']


def test_stale_worker_missing_algorithm_cannot_remove_accepted_sort(tmp_path, ema_frame):
    path = tmp_path / 'ranking.json'; put(path, ema_frame); service = reader(path)
    accepted = service.read(now=ema_frame['generated_at'])
    f = deepcopy(ema_frame); f['sortings'].pop('ema_vwap'); put(path, f)
    waiting = service.read(now=f['generated_at'] + 1)
    assert waiting['ranking_snapshot'] == accepted['ranking_snapshot']
    assert 'EMA9' in waiting['batch_progress']['message']
