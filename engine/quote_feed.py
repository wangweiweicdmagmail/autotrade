"""Demand-owned quotes, separate from closed-minute indicator inputs."""
import asyncio
import math
import time

from domain.contracts import finite_number


def execution_bar(bar, quote, interval):
    stamp = math.floor(quote['price_time'] / interval) * interval
    usable = bar and bar.get('time') == stamp and all(
        (finite_number(bar.get(key)) or 0) > 0 for key in ('open', 'high', 'low'))
    base = dict(bar) if usable else {
        'time': stamp, 'open': quote['price'], 'high': quote['price'],
        'low': quote['price'], 'volume': 0, 'candle_extremes_valid': False,
    }
    base.update(close=quote['price'], high=max(base['high'], quote['price']),
                low=min(base['low'], quote['price']), quote_execution_view=True)
    return base


class QuoteFeed:
    def __init__(self, collector):
        self.collector = collector
        self.rows = {}
        self.display_rows = {}
        self.leases = {}
        self.sequences = {}
        self.extremes = {}
        self.minute_prices = {}

    def clear(self):
        self.rows.clear()
        self.display_rows.clear()
        self.sequences.clear()
        self.leases.clear()
        self.extremes.clear()
        self.minute_prices.clear()

    def accept_minute_price(self, message, now=None):
        now = time.time() if now is None else now
        symbol = message.get('symbol')
        stamp, bar_time = finite_number(message.get('observed_at')), finite_number(message.get('time'))
        o, h, l, c = [finite_number(message.get(k)) for k in ('open','high','low','close')]
        if (message.get('contract') != 1 or message.get('source') != 'tv_1m_update'
                or symbol not in self.collector.symbols or stamp is None or bar_time is None
                or bar_time % 60 or not bar_time <= stamp < bar_time+60 or not 0 <= now-stamp <= 60
                or None in (o,h,l,c) or not 0 < l <= min(o,c) <= max(o,c) <= h):
            return False
        previous = self.minute_prices.get(symbol)
        if previous and stamp <= previous['observed_at']:
            return False
        self.minute_prices[symbol] = {**message, 'received_at': now}
        return True

    def request(self, symbol, owner, ttl=30, now=None):
        if symbol not in self.collector.symbols:
            raise ValueError('标的不在行情股票池，未自动新增订阅')
        now = time.time() if now is None else now
        key = (symbol, owner)
        previous = self.leases.get(key, 0)
        if ttl > 0 and previous > now + ttl * .6:
            return
        self.leases[key] = now + ttl
        self.collector._send_control({'type': 'quote_lease', 'symbol': symbol,
                                      'owner': owner, 'ttl': ttl})
        if ttl <= 0:
            self.leases.pop(key, None)

    def accept(self, message, now=None):
        now = time.time() if now is None else now
        symbol = message.get('symbol')
        source = message.get('source')
        if (symbol not in self.collector.symbols or message.get('contract') != 1
                or not isinstance(source, str) or not source or len(source) > 128):
            return False
        if message.get('type') == 'quote_reset':
            self.rows.pop(symbol, None)
            self.display_rows.pop(symbol, None)
            self.sequences.pop(symbol, None)
            self.extremes.pop(symbol, None)
            for key in self.leases:
                if key[0] == symbol:
                    self.leases[key] = 0
            return True
        sequence = message.get('sequence')
        previous = self.sequences.get(symbol)
        if type(sequence) is not int or sequence < 1:
            return False
        if previous and previous[0] == source and sequence <= previous[1]:
            return False
        self.sequences[symbol] = (source, sequence)
        row = dict(message)
        price, stamp, received = (finite_number(row.get(key))
                                  for key in ('price', 'price_time', 'observed_at'))
        # A read-only view keeps bid/ask and the last source trade visible even
        # when that trade is too old for execution. Never use it in fresh().
        if received is not None and 0 < received <= now:
            display = {key: row.get(key) for key in (
                'contract', 'symbol', 'source', 'sequence', 'observed_at',
                'price', 'price_time', 'price_field', 'last_price', 'last_price_time', 'last_price_field',
                'bid', 'ask', 'bid_observed_at', 'ask_observed_at', 'update_mode')}
            old_display = self.display_rows.get(symbol) or {}
            candidates = []
            for record in (old_display, display):
                for p, t, f in (('last_price','last_price_time','last_price_field'),
                                ('price','price_time','price_field')):
                    value, at = finite_number(record.get(p)), finite_number(record.get(t))
                    if value is not None and value > 0 and at is not None and 0 < at <= now:
                        candidates.append((at, value, record.get(f)))
            if candidates:
                # Stable max chooses the later arriving correction for equal times.
                at, value, field = max(enumerate(candidates), key=lambda item:(item[1][0],item[0]))[1]
                display.update(last_price=value, last_price_time=at, last_price_field=field)
            display.update(display_only=True, received_at=now)
            self.display_rows[symbol] = display
        if (price is None or price <= 0 or stamp is None or received is None
                or not stamp <= received <= now or now-stamp > 15
                or str(row.get('update_mode', '')).startswith('delayed')):
            self.rows.pop(symbol, None)
            return False
        row['received_at'] = now
        previous_quote = self.rows.get(symbol)
        if previous_quote and stamp < previous_quote['price_time']:
            return False
        bars = self.extremes.setdefault(symbol, {})
        for interval in (60, 300):
            bars[interval] = execution_bar(bars.get(interval), row, interval)
        self.rows[symbol] = row
        return True

    def fresh(self, symbol, now=None):
        now = time.time() if now is None else now
        row = self.rows.get(symbol)
        return row if row and 0 <= now-row['price_time'] <= 15 else None

    def expire(self, now=None):
        now = time.time() if now is None else now
        for key, until in list(self.leases.items()):
            if until <= now:
                self.leases.pop(key, None)

    def overlay(self, market, now=None):
        result = dict(market)
        for symbol, data in market.items():
            if data.get('data_mode') != 'closed_minute_v1':
                continue
            quote = self.fresh(symbol, now)
            row = {**data, 'quote': quote, 'quote_display': self.display_rows.get(symbol),
                   'minute_price': self.minute_prices.get(symbol),
                   'price_observed_at': None}
            from execution.entry_price import reference
            row['entry_reference'] = reference(row, symbol, time.time() if now is None else now)
            if quote:
                bar = execution_bar(data.get('bar'), quote, 300)
                extreme = self.extremes.get(symbol, {}).get(300)
                if extreme and extreme['time'] == bar['time']:
                    bar.update(high=max(bar['high'], extreme['high']), low=min(bar['low'], extreme['low']))
                row.update(bar=bar,
                           price_observed_at=quote['price_time'])
                if data.get('market_1m'):
                    row['market_1m'] = {**data['market_1m'],
                        'bar': execution_bar(data['market_1m'].get('bar'), quote, 60),
                        'price_observed_at': quote['price_time']}
            else:
                # Historical indicator pulses cannot masquerade as fresh entries.
                for key in ('e9', 'e9pb', 'e20', 'e7v2', 'golden', 'vwap_pullback'):
                    if key in data:
                        row[key] = {**data[key], 'entry_signal': 0,
                                    'long_signal': 0, 'short_signal': 0, 'touch': 0}
            result[symbol] = row
        return result

    async def ensure(self, symbol, owner='entry', timeout=4):
        if self.collector.market_data_mode != 'closed_minute_v1':
            return None  # Compatibility with existing isolated feeds.
        self.request(symbol, owner)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            row = self.fresh(symbol)
            if row:
                return row
            await asyncio.sleep(.025)
        raise ValueError('实时报价尚未到达或已过期，未发送订单')


def sync_quote_owners(context):
    """Called by the existing execution loop; never creates a broker action."""
    collector = context.collector
    if getattr(collector, 'market_data_mode', None) != 'closed_minute_v1':
        return
    collector.quotes.expire()
    symbols = {row['symbol'] for row in context.order_mgr.list_lots(active_only=True)
               if row.get('state') in ('PENDING', 'ACTIVE', 'CLOSING')}
    for engine in context.auto_service.engines():
        if engine.enabled:
            symbols.update(row['symbol'] for row in engine.instances()
                           if row.get('enabled') and row.get('state') not in ('DONE', 'CLOSING'))
    opening = getattr(context, 'opening_vwap', None)
    if opening:
        symbols.update(order['preview']['symbol'] for order in getattr(opening, '_orders', {}).values()
                       if order.get('status') == 'armed')
    for symbol in symbols:
        if symbol in collector.symbols:
            collector.quotes.request(symbol, 'execution', 15)
    for symbol, owner in list(collector.quotes.leases):
        if owner == 'execution' and symbol not in symbols:
            collector.quotes.request(symbol, owner, 0)
