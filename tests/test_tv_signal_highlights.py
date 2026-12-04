"""Display-only routing uses current server signals and the originating console scope."""
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from engine.ema9_touch_feed import watch_owner
from .test_ema9_touch_feed import fixture, message, SYMBOL, OTHER, START


def test_current_highlights_follow_owner_scope_and_expire_without_rewriting_event_times():
    feed, _, _, clock = fixture()
    feed.request('alice', [SYMBOL]); feed.request('bob', [OTHER])
    assert feed.accept(message())
    assert feed.active_events('alice')[0]['bar_time'] == START
    assert feed.active_events('bob') == []
    feed.request('alice', [OTHER]); assert feed.active_events('alice') == []
    feed.request('alice', [SYMBOL]); assert len(feed.active_events('alice')) == 1
    clock[0] = START + 300
    assert feed.active_events('alice') == []


@pytest.mark.parametrize('focus_fails', [False, True])
def test_http_reads_only_own_active_events_and_never_uses_client_prices_or_orders(console_app, monkeypatch, focus_fails):
    c = console_app
    feed, _, _, _ = fixture()
    owner = watch_owner('master', 'browser')
    feed.request(owner, [SYMBOL]); assert feed.accept(message(owner))
    monkeypatch.setattr(c.collector, 'ema9_touches', feed)
    def forbidden(*a, **k): pytest.fail('A visual highlight must not read or modify the order manager')
    monkeypatch.setattr(c.order_mgr, 'list_lots', forbidden)
    calls = []
    class Chart:
        def __init__(self, layout): self.layout = layout
        async def evaluate(self, script):
            tail = script.rsplit('return highlightTradingViewSignals(', 1)[1]
            events, _ = json.JSONDecoder().raw_decode(tail)
            calls.append((self.layout, events))
            return {'ok': True, 'highlighted': [e['symbol'] for e in events] if self.layout == 'candidates' else []}
    @asynccontextmanager
    async def scope(origin, token, *, layout):
        assert origin == 'http://testserver' and token == 'a' * 32
        if focus_fails and layout == 'focus': raise RuntimeError('focus unavailable')
        yield Chart(layout), 'https://cn.tradingview.com/chart/test/'
    monkeypatch.setattr(c.desktop, '_chart_scope', scope)
    local = TestClient(c.app, client=('127.0.0.1', 5000))
    remote = TestClient(c.app, client=('192.0.2.10', 5000))
    payload = {'source_token': 'a' * 32, 'client_id': 'browser'}
    token = remote.post('/api/clients/register', json={'name': 'highlight-client'}).json()['token']
    local.post(f'/api/clients/{token}/approve')
    assert remote.post('/api/tv/signal-highlights', json=payload, headers={'X-Trader-Token': token}).status_code == 403
    assert not calls
    assert local.post('/api/tv/signal-highlights', json={**payload, 'signals': [message()['event']]}).status_code == 422
    response = local.post('/api/tv/signal-highlights', json=payload)
    assert response.status_code == 200 and response.json()['ok'] is not focus_fails
    assert response.json()['highlighted'] == [SYMBOL]
    assert len(calls) == (1 if focus_fails else 2)
    assert calls[0][1] == feed.active_events(owner)
    calls.clear()
    # Another page cannot obtain this page's signals even with the same trader.
    local.post('/api/tv/signal-highlights', json={**payload, 'client_id': 'other-page'})
    assert all(events == [] for _, events in calls)
