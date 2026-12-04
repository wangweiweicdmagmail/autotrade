"""Atomic session-range switches and five-minute snapshots, without live services."""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import subprocess

import pytest
from console.services.rhythm import MarketRhythmReader

ROOT = Path(__file__).resolve().parents[1]
SYMBOLS = ['NASDAQ:AAA', 'NASDAQ:BBB', 'NASDAQ:CCC']


@lru_cache(maxsize=12)
def source_frame(offset, missing=False):
    args = ['node', 'tests/session_range_fixture.js', str(offset)]
    if missing:
        args.append('--missing-premarket')
    return json.loads(subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True).stdout)


def frame(offset=900, missing=False):
    return deepcopy(source_frame(offset, missing))


def put(path, data):
    path.write_text(json.dumps(data, allow_nan=False))


def reader(path, **kwargs):
    return MarketRhythmReader(path, symbols=SYMBOLS, market_session='extended', adaptive_required=True, **kwargs)


def test_premarket_through_opening_switch_uses_one_snapshot_for_display_and_admission(tmp_path):
    path = tmp_path / 'ranking.json'; service = reader(path)
    ids = set()
    for offset in (-600, 0, 300, 600, 900, 1200):
        f = frame(offset); put(path, f); result = service.read(now=f['generated_at'])
        assert result['status'] == 'ready', result
        assert result['ranking_cycle'] == f['ranking_cycle']
        assert result['ranks'] == f['ranks']
        snapshot = result['ranking_snapshot']; ids.add(snapshot['id'])
        assert snapshot['as_of'] == f['as_of']
        assert snapshot['day'] == f['day']
        assert result['ranking_cycle']['reference_kind'] == ('premarket' if offset < 900 else 'opening15')
    assert len(ids) == 6
    assert reader(path).read(now=f['generated_at'] + 1)['ranking_snapshot'] == snapshot


def test_premarket_partial_universe_is_honest_and_regular_session_requires_complete_batch(tmp_path):
    f = frame(-600); f['series'].pop(SYMBOLS[-1]); f['ranking_cohort']['eligible'].pop()
    f['coverage'].update(total=3, received=2, aligned=2, ready=2, missing=[SYMBOLS[-1]])
    for variant in [f, *f['sortings'].values()]:
        variant['scoring'].update(eligible=2, ready=2)
        for view, rows in variant['rankings'].items():
            kept = [r for r in rows if r['symbol'] != SYMBOLS[-1]]
            variant['rankings'][view] = [dict(r, rank=i + 1) for i, r in enumerate(kept)]
            variant['rank_positions'][view] = {r['symbol']: r['rank'] for r in variant['rankings'][view]}
        variant['ranks'] = variant['rankings']['mixed']
    path = tmp_path / 'ranking.json'; put(path, f); service = reader(path)
    accepted = service.read(now=f['generated_at']); assert accepted['status'] == 'ready', accepted
    rth = frame(300); rth['coverage'].update(aligned=2, missing=[SYMBOLS[-1]]); put(path, rth)
    waiting = service.read(now=rth['generated_at'])
    assert waiting['ranking_snapshot'] == accepted['ranking_snapshot']
    assert waiting['batch_progress']['waiting']


def test_no_premarket_data_does_not_block_others_and_stock_recovers_at_0945(tmp_path):
    path = tmp_path / 'ranking.json'; service = reader(path)
    early = frame(300, True); put(path, early)
    accepted = service.read(now=early['generated_at']); assert accepted['status'] == 'ready', accepted
    assert accepted['scoring']['excluded'] == [{'symbol': SYMBOLS[-1], 'reason': 'premarket_no_bars'}]
    later = frame(900, True); put(path, later)
    complete = service.read(now=later['generated_at']); assert complete['status'] == 'ready', complete
    assert complete['scoring']['excluded'] == []
    assert any(r['symbol'] == SYMBOLS[-1] for r in complete['ranks'])


@pytest.mark.parametrize('bad', [
    {'publication_seconds': 60}, {'interval_seconds': 300}, {'version': 7},
    {'reference_policy': 'merge_premarket_and_opening'}, {'price_source': 'forming_close'},
])
def test_forged_contract_retains_last_verified_snapshot(tmp_path, bad):
    path = tmp_path / 'ranking.json'; good = frame(); put(path, good); service = reader(path)
    accepted = service.read(now=good['generated_at']); f = frame(); f['scoring'].update(bad); put(path, f)
    assert service.read(now=good['generated_at'] + 60)['ranking_snapshot'] == accepted['ranking_snapshot']


@pytest.mark.parametrize('bad', [
    {'reference_kind': 'premarket'}, {'reference_high': 999}, {'reference_midpoint': 999},
    {'reference_bars': 14}, {'reference_start': 0}, {'reference_end': 0}, {'opening_position': 999},
])
def test_forged_range_or_coordinate_never_reaches_order_admission(tmp_path, bad):
    f = frame(); symbol = f['ranks'][0]['symbol']
    for rows in [f['ranks'], *f['rankings'].values()]:
        for row in rows:
            if row['symbol'] == symbol:
                row.update(bad)
    path = tmp_path / 'ranking.json'; put(path, f)
    assert reader(path).read(now=f['generated_at'])['status'] == 'error'


def test_one_missing_opening_output_keeps_0940_premarket_snapshot_instead_of_switching_partially(tmp_path):
    path = tmp_path / 'ranking.json'; old = frame(600); put(path, old); service = reader(path)
    accepted = service.read(now=old['generated_at'])
    new = frame(900); symbol = SYMBOLS[-1]
    new['scoring']['ready'] -= 1
    new['scoring']['pending'] = [{'symbol': symbol, 'reason': 'opening_range_incomplete'}]
    for view, rows in new['rankings'].items():
        new['rankings'][view] = [dict(r, rank=i + 1) for i, r in enumerate(r for r in rows if r['symbol'] != symbol)]
        new['rank_positions'][view] = {r['symbol']: r['rank'] for r in new['rankings'][view]}
    new['ranks'] = new['rankings']['mixed']; put(path, new)
    waiting = service.read(now=new['generated_at'])
    assert waiting['ranking_snapshot'] == accepted['ranking_snapshot']
    assert waiting['ranking_cycle']['reference_kind'] == 'premarket'
    put(path, frame(900)); switched = service.read(now=new['generated_at'] + 1)
    assert switched['ranking_cycle']['reference_kind'] == 'opening15'
    assert switched['as_of'] == new['as_of']


def test_source_revision_inside_same_five_minute_batch_does_not_reshuffle(tmp_path):
    path = tmp_path / 'ranking.json'; good = frame(); put(path, good); service = reader(path)
    accepted = service.read(now=good['generated_at']); revised = frame()
    revised['generated_at'] += 60; put(path, revised)
    result = service.read(now=revised['generated_at'])
    assert result['ranking_snapshot'] == accepted['ranking_snapshot']
    assert result['ranks'] == accepted['ranks']


def test_old_v7_cache_is_display_only_and_cannot_grant_new_policy_entry(tmp_path):
    path = tmp_path / 'ranking.json'
    old = json.loads(subprocess.run(['node', 'tests/opening_boundary_fixture.js'], cwd=ROOT,
                                    capture_output=True, text=True, check=True).stdout)
    put(path, old)
    legacy = MarketRhythmReader(path, symbols=SYMBOLS, market_session='extended').read(now=old['generated_at'])
    assert legacy['status'] == 'ready'
    restored = reader(path).read(now=old['generated_at'] + 1)
    assert restored['status'] == 'cached' and restored['cache_display']['display_only'] is True
    assert restored['ranking_snapshot'] == legacy['ranking_snapshot']


def test_non_five_minute_timestamp_is_rejected_even_with_other_contract_fields_intact(tmp_path):
    f = frame(); f['as_of'] += 60
    path = tmp_path / 'ranking.json'; put(path, f)
    assert reader(path).read(now=f['generated_at']+60)['status'] == 'error'


def test_production_api_and_entry_use_same_five_minute_id_with_fresh_independent_minute_data(console_app, monkeypatch):
    from starlette.testclient import TestClient
    from .test_candidate_entry_admission import market, SYM
    f = frame(); now = f['generated_at']
    runtime = console_app.research._market_rhythm
    assert runtime.adaptive_required is True
    runtime.expected_symbols = set(SYMBOLS); runtime.market_session = 'extended'
    put(runtime.path, f)
    monkeypatch.setattr('console.services.rhythm.time.time', lambda: now)
    displayed = TestClient(console_app.app).get('/api/market-rhythm').json()
    assert displayed['status'] == 'ready', displayed
    identity = displayed['ranking_snapshot']['id']
    for offset in (0, 240):
        live = market(now=now + offset)
        console_app.collector._snapshot = {SYMBOLS[0]: live[SYM]}
        allowed = console_app.research.check_candidate_entry(SYMBOLS[0], 'long', now + offset)
        assert allowed['ok'], allowed
        evidence = allowed['evidence']['ranking_evidence']
        assert evidence['snapshot_id'] == identity
        assert evidence['reference_kind'] == 'opening15'


def test_staggered_real_candles_wait_without_falsely_marking_previous_snapshot_as_corrupt(tmp_path):
    old = frame(900); path = tmp_path / 'ranking.json'; put(path, old); service = reader(path)
    accepted = service.read(now=old['generated_at'])
    partial = json.loads(subprocess.run(['node', 'tests/session_range_fixture.js', '--staggered'],
                                       cwd=ROOT, capture_output=True, text=True, check=True).stdout)
    assert partial['coverage']['aligned'] == 1 and partial['coverage']['total'] == 3
    assert partial['scoring']['eligible'] == 3
    assert {r['symbol'] for r in partial['scoring']['pending']} == set(SYMBOLS[1:])
    put(path, partial); waiting = service.read(now=partial['generated_at'])
    assert waiting['status'] == 'ready', waiting
    assert waiting['cache_display']['display_only'] is False
    assert waiting['ranking_snapshot'] == accepted['ranking_snapshot']
    assert waiting['batch_progress']['waiting'] is True
    assert '缓存读取失败' not in waiting['batch_progress']['message']
    complete = frame(1200); put(path, complete)
    result = service.read(now=complete['generated_at'] + 1)
    assert result['status'] == 'ready'
    assert result['ranking_snapshot']['id'] != accepted['ranking_snapshot']['id']
