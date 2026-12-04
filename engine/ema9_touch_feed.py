"""Read-only minute-driven EMA9 touch alerts. No broker or order dependencies."""
import math
import re
import time
from hashlib import sha256
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')


def watch_owner(trader, client_id):
    return 'ema9:' + sha256(str(trader).encode()).hexdigest()[:16] + ':' + client_id


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


class Ema9TouchFeed:
    def __init__(self, collector, *, clock=time.time, on_event=None):
        self.collector, self.clock, self.on_event = collector, clock, on_event
        self.owners, self.events = {}, {}

    def _prune(self):
        now = self.clock(); day = datetime.fromtimestamp(now, ET).date()
        self.owners = {k: v for k, v in self.owners.items() if v['expires_at'] > now}
        self.events = {k: v for k, v in self.events.items()
                       if datetime.fromtimestamp(v['bar_time'], ET).date() == day}

    def request(self, owner, symbols, ttl=30):
        self._prune()
        if (not isinstance(owner, str) or not re.fullmatch(r'[a-zA-Z0-9:_-]{1,100}', owner)
                or not isinstance(symbols, list) or len(symbols) > 32
                or any(not isinstance(s, str) or s not in self.collector.symbols for s in symbols)
                or type(ttl) is not int or not 0 <= ttl <= 60):
            raise ValueError('EMA9提醒监听范围或租约无效')
        if not ttl or not symbols:
            self.owners.pop(owner, None)
        else:
            if owner not in self.owners and len(self.owners) >= 64:
                raise ValueError('EMA9提醒客户端数量已达上限')
            self.owners[owner] = {'symbols': list(dict.fromkeys(symbols)), 'expires_at': self.clock() + ttl}
        self.collector._send_control({'type': 'ema9_touch_watch', 'owner': owner,
            'symbols': self.owners.get(owner, {}).get('symbols', []),
            'expires_at': self.owners.get(owner, {}).get('expires_at', self.clock())})
        return {'enabled': owner in self.owners, 'owner': owner,
                'symbols': self.owners.get(owner, {}).get('symbols', [])}

    def on_launch(self):
        self._prune()
        for owner, value in self.owners.items():
            self.collector._send_control({'type': 'ema9_touch_watch', 'owner': owner, **value})

    def accept(self, message):
        self._prune(); now = self.clock(); event = message.get('event') or {}
        if not isinstance(event,dict) or not isinstance(event.get('bar'),dict) or not isinstance(message.get('audiences'),list):
            return False
        bar = event.get('bar') or {}; symbol = event.get('symbol'); stamp = event.get('bar_time')
        if (type(message.get('contract')) is not int or message['contract'] != 1
                or not isinstance(message.get('stream_id'), str) or not message['stream_id']
                or not isinstance(symbol, str) or symbol not in self.collector.symbols or not finite(stamp) or stamp % 300
                or not stamp <= now < stamp + 300 or event.get('id') != f'ema9:{symbol}:{int(stamp)}'
                or event.get('source') != 'pinets:ema9_touch' or event.get('interval_seconds') != 300
                or not re.fullmatch(r'[a-f0-9]{64}', str(event.get('source_sha256', '')))
                or not all(finite(event.get(k)) for k in ('observed_at', 'computed_at', 'ema9', 'price'))
                or not stamp <= event['observed_at'] <= event['computed_at'] <= now + 1
                or event['ema9'] <= 0 or event['price'] <= 0 or type(event.get('direction')) is not int or event['direction'] not in (-1,0,1) or bar.get('time') != stamp
                or not all(finite(bar.get(k)) for k in ('low', 'high', 'close'))
                or not 0 < bar['low'] <= event['ema9'] <= bar['high']
                or not bar['low'] <= event['price'] <= bar['high']
                or not finite(message.get('delivered_at')) or not 0 <= now - message['delivered_at'] <= 15):
            return False
        audiences = [a for a in message.get('audiences', []) if isinstance(a,str) and a in self.owners
                     and symbol in self.owners[a]['symbols']]
        if not audiences:
            return False
        key = event['id']; previous = self.events.get(key)
        if previous is None:
            previous = self.events[key] = {**deepcopy(event), 'audiences': [], 'received_at': now}
            if self.on_event:
                self.on_event(deepcopy(event))
        previous['audiences'] = list(dict.fromkeys([*previous['audiences'], *audiences]))
        previous['delivered_at'] = now
        if len(self.events) > 5000:
            self.events.pop(next(iter(self.events)))
        return True

    def snapshot(self):
        self._prune()
        active=set(self.owners)
        rows=[r for r in self.events.values() if active.intersection(r['audiences'])]
        return {'version': 1, 'source': 'pinets:ema9_touch', 'events': deepcopy(rows[-512:])}

    def active_events(self, owner):
        """Current-page signals for display only; never reads or modifies orders."""
        self._prune()
        lease = self.owners.get(owner)
        if not lease:
            return []
        now = self.clock()
        return [{k: deepcopy(row[k]) for k in ('id', 'symbol', 'bar_time', 'ema9')}
                for row in self.events.values()
                if owner in row['audiences'] and row['symbol'] in lease['symbols']
                and row['bar_time'] <= now < row['bar_time'] + 300]
