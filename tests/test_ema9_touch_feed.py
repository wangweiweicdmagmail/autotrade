"""EMA9 observation leases/events only; no running collector, broker or production data."""
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.ema9_touch_feed import Ema9TouchFeed
from console.schemas import Ema9TouchWatchRequest
from .conftest import run

SYMBOL = 'NASDAQ:QQQ'
OTHER = 'NASDAQ:NVDA'
START = datetime.fromisoformat('2026-12-03T10:00:00-05:00').timestamp()


def fixture():
    commands, audit, clock = [], [], [START + 150]
    collector = SimpleNamespace(symbols=[SYMBOL, OTHER], _send_control=commands.append)
    feed = Ema9TouchFeed(collector, clock=lambda: clock[0], on_event=audit.append)
    return feed, commands, audit, clock


def message(owner='alice'):
    return dict(contract=1, stream_id='test-stream', audiences=[owner], delivered_at=START + 150,
                event=dict(id=f'ema9:{SYMBOL}:{int(START)}', symbol=SYMBOL, bar_time=START,
                           observed_at=START + 149, computed_at=START + 150, ema9=100, price=100.1,
                           direction=1, interval_seconds=300, source='pinets:ema9_touch',
                           source_sha256='a' * 64,
                           bar=dict(time=START, open=101, high=102, low=99, close=100.1)))


def test_lease_audiences_change_independently_and_relaunch_restores_only_active_leases():
    feed, commands, _, clock = fixture()
    feed.request('alice', [SYMBOL, SYMBOL])
    feed.request('bob', [OTHER])
    assert commands[-2]['symbols'] == [SYMBOL]
    assert all(c['type'] == 'ema9_touch_watch' for c in commands)  # No Quote subscription.
    feed.request('alice', [OTHER])
    assert not feed.accept(message())
    feed.request('alice', [SYMBOL])
    assert feed.accept(message())
    feed.request('bob', [], 0)
    commands.clear()
    feed.on_launch()
    assert [c['owner'] for c in commands] == ['alice']
    clock[0] += 31
    commands.clear(); feed.on_launch()
    assert commands == [] and feed.snapshot()['events'] == []


def test_first_touch_is_sticky_audited_once_and_new_viewer_gets_same_fact():
    feed, _, audit, _ = fixture()
    feed.request('alice', [SYMBOL]); feed.request('bob', [SYMBOL])
    first = message()
    assert feed.accept(first) and feed.accept(first)
    later = message('bob'); later['event'].update(ema9=101, price=101.2)
    assert feed.accept(later)
    row = feed.snapshot()['events'][0]
    assert row['ema9'] == 100 and row['price'] == 100.1
    assert row['audiences'] == ['alice', 'bob'] and len(audit) == 1
    assert audit[0]['observed_at'] == START + 149
    row['bar']['close'] = -1
    assert feed.snapshot()['events'][0]['bar']['close'] == 100.1
    assert not feed.accept(message('not-watching'))


@pytest.mark.parametrize('fault', ['contract', 'future', 'expired', 'hash', 'no_touch',
                                 'source', 'old_delivery', 'wrong_symbol', 'boolean_direction',
                                 'nan', 'bad_id', 'wrong_interval', 'bad_bar', 'audience'])
def test_invalid_or_stale_events_never_publish(fault):
    feed, _, audit, _ = fixture(); feed.request('alice', [SYMBOL])
    msg = message(); event = msg['event']
    if fault == 'contract': msg['contract'] = True
    elif fault == 'future': event['observed_at'] += 100
    elif fault == 'expired': event['bar_time'] -= 300
    elif fault == 'hash': event['source_sha256'] = ''
    elif fault == 'no_touch': event['ema9'] = 110
    elif fault == 'source': event['source'] = 'quote'
    elif fault == 'old_delivery': msg['delivered_at'] -= 16
    elif fault == 'wrong_symbol': event['symbol'] = 'NASDAQ:UNKNOWN'
    elif fault == 'boolean_direction': event['direction'] = True
    elif fault == 'nan': event['price'] = float('nan')
    elif fault == 'bad_id': event['id'] = 'different'
    elif fault == 'wrong_interval': event['interval_seconds'] = 60
    elif fault == 'bad_bar': event['bar'] = []
    elif fault == 'audience': msg['audiences'] = [dict(owner='alice')]
    assert not feed.accept(msg)
    assert not feed.snapshot()['events'] and not audit


@pytest.mark.parametrize('owner,symbols,ttl', [
    ('bad.owner', [SYMBOL], 30), ('alice', ['NASDAQ:UNKNOWN'], 30),
    ('alice', [SYMBOL], True), ('alice', [SYMBOL], 61), ('alice', [SYMBOL] * 33, 30),
])
def test_invalid_watch_never_sends_command(owner, symbols, ttl):
    feed, commands, _, _ = fixture()
    with pytest.raises(ValueError): feed.request(owner, symbols, ttl)
    assert not commands


def test_http_requires_identity_and_scopes_same_client_id_to_trader(console_app, monkeypatch):
    c = console_app
    commands = []
    c.collector.symbols = [SYMBOL]
    monkeypatch.setattr(c.collector, '_send_control', commands.append)
    local = TestClient(c.app, client=('127.0.0.1', 50000))
    remote = TestClient(c.app)
    payload = dict(client_id='browser', symbols=['QQQ'])
    assert remote.post('/api/market/ema9-touch-watch', json=payload).status_code == 403
    registered = remote.post('/api/clients/register', json={'name': 'ema9-tester'}).json()
    token = registered['token']
    local.post(f'/api/clients/{token}/approve')
    mine = local.post('/api/market/ema9-touch-watch', json=payload)
    theirs = remote.post('/api/market/ema9-touch-watch', json=payload, headers={'X-Trader-Token': token})
    assert mine.status_code == theirs.status_code == 200
    assert mine.json()['owner'] != theirs.json()['owner']
    assert mine.json()['symbols'] == [SYMBOL]
    assert len(c.collector.ema9_touches.owners) == 2
    invalid = local.post('/api/market/ema9-touch-watch', json={**payload, 'symbols': ['UNKNOWN']})
    assert invalid.status_code == 400
    assert local.post('/api/market/ema9-touch-watch', json={**payload, 'owner': 'other'}).status_code == 422
    assert all(row['type'] == 'ema9_touch_watch' for row in commands)


def test_snapshot_carries_observations_without_changing_market_or_orders(console_app, monkeypatch):
    feed, _, _, _ = fixture()
    feed.request('alice', [SYMBOL]); assert feed.accept(message())
    monkeypatch.setattr(console_app.collector, 'ema9_touches', feed)
    before_market = deepcopy(console_app.collector.latest())
    before_lots = deepcopy(console_app.order_mgr.list_lots())
    result = run(console_app.snapshot.build_snapshot())
    assert result['ema9_touch_alerts']['events'][0]['ema9'] == 100
    assert console_app.collector.latest() == before_market
    assert console_app.order_mgr.list_lots() == before_lots


def test_watch_schema_disallows_execution_options():
    with pytest.raises(ValueError):
        Ema9TouchWatchRequest(client_id='browser', symbols=[SYMBOL], qty=10)
