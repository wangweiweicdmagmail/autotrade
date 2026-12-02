"""Validated PineTS events and task-local quotes; no indicator or broker code."""
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import time

from domain.contracts import finite_number
from engine.live_audit import decision_market_frame

logger = logging.getLogger(__name__)
_event_scope = ContextVar("pine_price_event_scope", default=None)
MAX_EVENT_AGE = 15.0


def _bar(value, interval=300):
    if not isinstance(value, dict):
        return False
    numbers = [finite_number(value.get(k)) for k in ("time", "open", "high", "low", "close")]
    if any(v is None or v <= 0 for v in numbers):
        return False
    stamp, opening, high, low, close = numbers
    return stamp % interval == 0 and low <= min(opening, close) <= max(opening, close) <= high


class PinePriceEventStream:
    def __init__(self, collector):
        self.collector = collector
        self.streams = {}
        self.quotes = {}
        from engine.pine_models import PineModelRegistry
        self.models = {model.strategy_id: model for model in PineModelRegistry.load()._models.values()
                       if model.event_driven_entry or model.quote_trigger}

    @staticmethod
    def key(event):
        return (event.get('symbol') if event.get('model') == 'ema9_pullback'
                else (event.get('symbol'), event.get('model')))

    def clear(self):
        self.streams.clear()
        self.quotes.clear()

    def current(self, event):
        state = self.streams.get(self.key(event))
        return bool(state and state[:2] == (event.get("source"), event.get("generation")) and state[2] >= 0)

    def accept(self, event, now=None):
        now = time.time() if now is None else now
        symbol, source, generation = event.get("symbol"), event.get("source"), event.get("generation")
        model = self.models.get(event.get('model'))
        interval = model.interval_seconds if model else 300
        key = self.key(event)
        if (type(event.get("contract")) is not int or event.get("contract") != 1 or model is None
                or symbol not in self.collector.symbols or not isinstance(source, str)
                or not 0 < len(source) <= 128 or type(generation) is not int or generation < 1):
            return False
        state = self.streams.get(key)
        if event.get("type") == "pine_price_reset":
            if state and state[0] == source and generation <= state[1]:
                return False
            self.streams[key] = (source, generation, 0)
            self.quotes.pop(key, None)
            return True
        if event.get("type") != "pine_price_event" or not state or state[:2] != (source, generation):
            return False
        sequence = event.get("sequence")
        if type(sequence) is not int or state[2] < 0 or sequence <= state[2]:
            return False
        if sequence != state[2] + 1:
            self.streams[key] = (source, generation, -1)
            self.quotes.pop(key, None)
            logger.error("Pine实时触线事件序列缺口，暂停该流至重新预热 %s %s -> %s", symbol, state[2], sequence)
            return False
        self.streams[key] = (source, generation, sequence)
        observed, computed = finite_number(event.get("observed_at")), finite_number(event.get("computed_at"))
        quote, output, bar = event.get("quote"), event.get("output"), event.get("bar")
        if (observed is None or computed is None or not 0 <= now-observed <= MAX_EVENT_AGE
                or not observed <= computed <= now or not _bar(bar, interval)
                or not bar["time"] <= observed < bar["time"]+interval
                or type(event.get("initial")) is not bool or event["initial"] != (sequence == 1)
                or not isinstance(output, dict) or output.get("time") != bar["time"]
                or not isinstance(quote, dict) or not _bar(quote.get("bar"), interval)
                or not self.collector._confirmed_session(symbol, event.get("session") or {})):
            return False
        quote_time = finite_number(quote.get("observed_at"))
        if (quote_time is None or not observed <= quote_time <= computed
                or not bar["time"] <= quote["bar"]["time"] <= quote_time < quote["bar"]["time"]+interval):
            return False
        self.quotes[key] = quote
        event["received_at"] = now
        if self.collector.on_pine_event:
            self.collector.on_pine_event(event)
        return True

    def market(self, event):
        if not self.current(event):
            raise ValueError("Pine实时触线事件流已重建或发生缺口")
        quote = self.quotes[self.key(event)]
        if not 0 <= time.time()-quote["observed_at"] <= MAX_EVENT_AGE:
            raise ValueError("Pine实时报价已过期")
        base = self.collector.quotes.overlay(self.collector._snapshot) if hasattr(self.collector, 'quotes') else self.collector._snapshot
        row = {**base.get(event["symbol"], {}), "price_observed_at": quote["observed_at"], "pine_price_event": event}
        if event.get('attack_c') is not None:
            row['attack_c'] = event['attack_c']
        if self.models[event['model']].interval_seconds == 60:
            row['market_1m'] = {**row.get('market_1m', {}), 'bar': quote['bar'],
                'bar_c': quote.get('bar_c'), 'price_observed_at': quote['observed_at']}
        else:
            row.update(bar=quote['bar'], bar_c=quote.get('bar_c'))
        return {**base, event["symbol"]: row}

    def latest(self, snapshot):
        scope = _event_scope.get()
        return self.market(scope[1]) if scope and scope[0] is self and scope[2]["active"] else snapshot

    @contextmanager
    def scope(self, event):
        view = self.market(event)
        frame = self.collector.audit.capture(view, time.time(), event["observed_at"]) if self.collector.audit else None
        lifetime = {"active": True}
        token = _event_scope.set((self, event, lifetime))
        frame_token = decision_market_frame.set(frame)
        try:
            yield self.latest(view)[event["symbol"]]
        finally:
            lifetime["active"] = False
            decision_market_frame.reset(frame_token)
            _event_scope.reset(token)
