"""Cross-language acceptance of causal EMA9/VWAP rankings. No broker or live data."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess

import pytest
from console.schemas import LimitStopOrderRequest
from console.services.rhythm import MarketRhythmReader
from console.services.rhythm import _encoded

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
    {'model': 'wrong'}, {'version': 5}, {'interval_seconds': 300}, {'ema_period': 7},
    {'ema_interval_seconds': 60}, {'source': 'python'}, {'weights': {'position': 50, 'persistence': 50}},
    {'time_scale_minutes': 20}, {'reset': '04:00'}, {'ready': True},
    {'outer_base_score': 0}, {'inner_position_scale': 100}, {'outer_minute_score': True},
    {'outer_position_tiebreak_scale': 2}, {'sort': 'outside_first_score_desc_position_desc_symbol'},
    {'two_sigma_interval_seconds': 60}, {'two_sigma_window_bars': 20}, {'two_sigma_threshold': 1},
    {'two_sigma_scope': 'extended'}, {'outer_two_sigma_score': 1},
])
def test_wrong_contract_does_not_replace_valid_snapshot(tmp_path, ema_frame, bad):
    path = tmp_path / 'ranking.json'; put(path, ema_frame); service = reader(path)
    accepted = service.read(now=ema_frame['generated_at'])
    f = deepcopy(ema_frame); f['sortings']['ema_vwap']['scoring'].update(bad); put(path, f)
    assert service.read(now=f['generated_at'] + 1)['ranking_snapshot'] == accepted['ranking_snapshot']


@pytest.mark.parametrize('bad', [
    {'outside_minutes': 900}, {'outside_start': 0}, {'ema_known_at': 0}, {'ema9': 120},
    {'outer': False}, {'score': 999}, {'ema_vwap_position': 999}, {'previous_outside_minutes': 999},
    {'score_version': 1}, {'score_parts': {'tier': 0, 'position': 999, 'persistence': 999}},
    {'two_sigma_count': 11}, {'two_sigma_samples': 11}, {'two_sigma_window_end': 0},
    {'two_sigma_up_count': -1}, {'two_sigma_down_count': 999},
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


def legacy_frame(frame, version=1):
    """Rebuild the historical regular-session score independently of v4."""
    old = deepcopy(frame)
    variant = old['sortings']['ema_vwap']; score = variant['scoring']
    for key in ('score_method', 'inner_position_scale', 'outer_base_score', 'outer_minute_score',
                'outer_position_tiebreak_scale', 'outer_two_sigma_score', 'two_sigma_window_bars',
                'two_sigma_interval_seconds', 'two_sigma_threshold', 'two_sigma_price_source',
                'two_sigma_rails_source', 'two_sigma_scope'):
        score.pop(key)
    score.update(model=f'ema9_vwap_persistence_5m_v{version}', version=version, reset='09:30 America/New_York')
    if version == 1:
        score.update(weights={'position': 60, 'persistence': 40}, time_scale_minutes=10,
                     sort='outside_first_score_desc_position_desc_symbol')
    elif version == 2:
        score.update(score_method='outer_tier_elapsed_minutes_v1', inner_position_scale=50,
                     outer_base_score=100, outer_minute_score=1, outer_position_tiebreak_scale=.5,
                     sort='outside_first_duration_desc_position_desc_symbol')
    else:
        score.update(score_method='outer_tier_duration_2sigma_count_v1', inner_position_scale=50,
            outer_base_score=100, outer_minute_score=1, outer_two_sigma_score=.05,
            outer_position_tiebreak_scale=.025, two_sigma_window_bars=10, two_sigma_interval_seconds=300,
            two_sigma_threshold=2, two_sigma_price_source='confirmed_5m_close',
            two_sigma_rails_source='confirmed_1m_at_5m_close', two_sigma_scope='current_regular_session',
            sort='outside_first_duration_desc_2sigma_count_desc_position_desc_symbol')
    rows = []
    for symbol in old['ranking_cohort']['eligible']:
        series = old['series'][symbol]; row = series['ema_vwap']; history = series['ema9_5m']['values']
        start = side = last = None; previous = 0
        for point in series['points']:
            at = point[0] + 60
            ema = next(v for v in reversed(history) if v['known_at'] <= at)
            if point[3] <= 0:
                start = side = None; last = at; continue
            z = (ema['value'] - point[2]) / point[3]; d = 1 if z > 0 else -1 if z < 0 else 0
            if abs(z) > 1:
                if start is None or side != d:
                    if start is not None: previous = (last-start)/60
                    start, side = at, d
            else:
                if start is not None: previous = (last-start)/60
                start = side = None
            last = at
        minutes = 0 if start is None else (last-start)/60
        row.update(outside_minutes=minutes, outside_start=start, previous_outside_minutes=previous)
        row.pop('ranking_phase'); row.pop('session_start')
        closes = [p for p in series['points'] if (p[0]+60)%300 == 0][-10:]
        up = sum(p[7] > p[2]+2*p[3] for p in closes); down = sum(p[7] < p[2]-2*p[3] for p in closes)
        count = up if row['direction_sign'] == 1 else down if row['direction_sign'] == -1 else 0
        if version < 3:
            for key in ('two_sigma_count','two_sigma_up_count','two_sigma_down_count','two_sigma_samples',
                        'two_sigma_window_start','two_sigma_window_end'): row.pop(key)
        else:
            row.update(two_sigma_count=count, two_sigma_up_count=up, two_sigma_down_count=down,
                two_sigma_samples=len(closes), two_sigma_window_start=closes[0][0]-240 if closes else None,
                two_sigma_window_end=closes[-1][0]+60 if closes else None)
        excess = max(abs(row['ema_vwap_position'])-1, 0)
        if version == 1:
            position, persistence = 60*excess/(1+excess), 40*minutes/(minutes+10)
            row.pop('score_version'); row.update(score=position+persistence,
                score_parts={'position':position,'persistence':persistence})
        else:
            tier = 100 if row['outer'] else 0
            position = (0.5 if version == 2 else .025)*excess/(1+excess) if row['outer'] else 50*abs(row['ema_vwap_position'])
            parts = dict(tier=tier,position=position,persistence=minutes)
            if version == 3: parts['breakout'] = .05*count if row['outer'] else 0
            row.update(score_version=version,score=sum(parts.values()),score_parts=parts)
        if row['direction_sign']: rows.append(dict(symbol=symbol, **row))
    rows.sort(key=lambda r:(not r['outer'], -(r['outside_minutes'] if version >= 2 else r['score']) if r['outer'] else 0,
        -r['two_sigma_count'] if version == 3 and r['outer'] else 0,-abs(r['ema_vwap_position']),r['symbol']))
    for view in ('mixed','long','short'):
        ordered = [dict(r,rank=i+1) for i,r in enumerate(r for r in rows
            if view == 'mixed' or r['direction_sign'] == (1 if view == 'long' else -1))]
        variant['rankings'][view] = ordered[:10]
        variant['rank_positions'][view] = {r['symbol']:r['rank'] for r in ordered}
    variant['ranks'] = variant['rankings']['mixed']
    return old


def save_legacy_cache(path, frame):
    identity = hashlib.sha256(_encoded(frame).encode()).hexdigest()
    accepted_path = path.with_name(path.stem + '.accepted.json')
    accepted_path.write_text(_encoded(dict(version=1, id=identity,
                                         accepted_at=frame['generated_at'], frame=frame)))
    return accepted_path, identity


@pytest.mark.parametrize('legacy_version', [1, 2, 3])
def test_legacy_cache_is_verified_readonly_until_complete_v4_arrives_at_same_cutoff(tmp_path, ema_frame, legacy_version):
    path = tmp_path / 'ranking.json'
    old = legacy_frame(ema_frame, legacy_version)
    accepted_path, identity = save_legacy_cache(path, old)
    original = accepted_path.read_bytes()
    put(path, old)
    service = reader(path)
    cached = service.read(now=old['generated_at'])
    assert cached['status'] == 'cached', cached
    assert cached['cache_display']['display_only'] is True
    assert cached['ranking_snapshot']['id'] == identity
    assert 'v4' in cached['batch_progress']['message']
    assert accepted_path.read_bytes() == original

    pending = deepcopy(ema_frame)
    pending['sortings']['ema_vwap']['scoring']['pending'] = [dict(symbol=SYMBOLS[-1], reason='ema9_history_pending')]
    pending['sortings']['ema_vwap']['scoring']['ready'] -= 1
    variant = pending['sortings']['ema_vwap']
    for view, rows in variant['rankings'].items():
        variant['rankings'][view] = [dict(r, rank=i + 1) for i, r in enumerate(
            r for r in rows if r['symbol'] != SYMBOLS[-1])]
        variant['rank_positions'][view] = {r['symbol']: r['rank'] for r in variant['rankings'][view]}
    variant['ranks'] = variant['rankings']['mixed']
    put(path, pending)
    waiting = service.read(now=old['generated_at'] + 1)
    assert waiting['ranking_snapshot']['id'] == identity
    assert waiting['cache_display']['display_only'] is True
    assert 'EMA9' in waiting['batch_progress']['message']
    assert accepted_path.read_bytes() == original

    put(path, ema_frame)
    upgraded = service.read(now=old['generated_at'] + 2)
    assert upgraded['status'] == 'ready', upgraded
    assert upgraded['ranking_snapshot']['id'] != identity
    assert upgraded['ranking_snapshot']['as_of'] == cached['ranking_snapshot']['as_of']
    assert upgraded['ranks'] == cached['ranks']
    assert upgraded['sortings']['ema_vwap']['scoring']['version'] == 4
    assert reader(path).read(now=old['generated_at'] + 3)['ranking_snapshot'] == upgraded['ranking_snapshot']


@pytest.mark.parametrize('legacy_version', [1, 2, 3])
def test_stale_legacy_worker_cannot_downgrade_an_accepted_v4_snapshot(tmp_path, ema_frame, legacy_version):
    path = tmp_path / 'ranking.json'
    put(path, ema_frame)
    service = reader(path)
    accepted = service.read(now=ema_frame['generated_at'])
    put(path, legacy_frame(ema_frame, legacy_version))
    waiting = service.read(now=ema_frame['generated_at'] + 1)
    assert waiting['ranking_snapshot'] == accepted['ranking_snapshot']
    assert waiting['sortings']['ema_vwap']['scoring']['version'] == 4
    assert 'v4' in waiting['batch_progress']['message']


@pytest.mark.parametrize('legacy_version', [1, 2, 3])
def test_legacy_live_input_is_not_accepted_as_the_new_algorithm(tmp_path, ema_frame, legacy_version):
    path = tmp_path / 'ranking.json'
    put(path, legacy_frame(ema_frame, legacy_version))
    result = reader(path).read(now=ema_frame['generated_at'])
    assert result['status'] == 'waiting'
    assert not path.with_name('ranking.accepted.json').exists()
