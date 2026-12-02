"""Read-only, connection-bound IBKR PnL stream; no order interfaces."""
import asyncio
from datetime import datetime
import math
import time
from zoneinfo import ZoneInfo


class DailyRealizedPnL:
    def __init__(self, ib, *, clock=time.time, timeout=5.0, max_age=15.0, retry_interval=5.0):
        self.ib, self.clock, self.timeout, self.max_age = ib, clock, timeout, max_age
        self.values, self.owned = {}, set()
        self.day = None
        self.requested_at, self.retry_interval = {}, retry_interval
        self.changed = asyncio.Event()
        self.lock = asyncio.Lock()
        ib.pnlEvent += self._observe

    def _day(self):
        return datetime.fromtimestamp(self.clock(), ZoneInfo('America/New_York')).date().isoformat()

    def _observe(self, pnl):
        if getattr(pnl, 'modelCode', ''):
            return
        value = pnl.realizedPnL
        at = self.clock()
        self.values[pnl.account] = (value, at, self._day())
        self.changed.set()

    def _state(self, account):
        value, observed, day = self.values.get(account, (None, 0, None))
        if day != self._day():
            return 'waiting', None
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) >= 1e100:
            return 'invalid', None
        if not 0 <= self.clock() - observed <= self.max_age:
            return 'stale', None
        return 'fresh', value

    def _total(self, accounts):
        values = [self._state(account)[1] for account in accounts]
        return sum(values) if values and all(value is not None for value in values) else None

    def status(self, accounts):
        states = [self._state(account)[0] for account in accounts]
        fresh = states.count('fresh')
        ready = bool(states) and fresh == len(states)
        reason = '' if ready else ('尚未确认FA成员账户' if not states else
            f'已实现盈亏：{fresh}/{len(states)}个成员已就绪；'
            + ('等待券商刷新过期回报' if 'stale' in states else
               '券商回报数值无效，等待重新确认' if 'invalid' in states else '等待券商首次回报'))
        return {'source': 'ibkr_req_pnl_v1', 'ready': ready, 'reason': reason,
                'member_count': len(states), 'fresh_count': fresh, 'day': self._day()}

    async def read(self, accounts):
        async with self.lock:
            # Keep only this confirmed scope; never reuse values from an old day.
            day = self._day()
            if day != self.day:
                self.values.clear()
                self.requested_at.clear()
                self.day = day
            for account in self.owned-set(accounts):
                self.ib.cancelPnL(account, '')
                self.owned.discard(account)
                self.values.pop(account, None)
                self.requested_at.pop(account, None)
            for account in accounts:
                existing = [p for p in self.ib.pnl(account) if not getattr(p, 'modelCode', '')]
                # An idle/flat account may publish once, rather than repeat an
                # unchanged zero. Re-request only our own stale subscription and
                # require a new broker event; never re-date the cached value.
                refresh = (account in self.owned and self._state(account)[0] != 'fresh'
                    and self.clock() - self.requested_at.get(account, -math.inf) >= self.retry_interval)
                if existing and refresh:
                    self.ib.cancelPnL(account, '')
                    self.values.pop(account, None)
                    existing = []
                if not existing:
                    self.requested_at[account] = self.clock()
                    self.ib.reqPnL(account, '')
                    self.owned.add(account)
            end = asyncio.get_running_loop().time()+self.timeout
            while True:
                self.changed.clear()
                total = self._total(accounts)
                if total is not None:
                    return total
                remaining = end-asyncio.get_running_loop().time()
                if remaining <= 0:
                    return None
                try:
                    await asyncio.wait_for(self.changed.wait(), remaining)
                except asyncio.TimeoutError:
                    return None

    def close(self):
        self.ib.pnlEvent -= self._observe
        for account in self.owned:
            try:
                self.ib.cancelPnL(account, '')
            except ConnectionError:
                pass
        self.owned.clear()
        self.values.clear()
        self.requested_at.clear()
