"""Confirmed broker stop widening exits only the violating symbol's lots."""
import asyncio
import logging
import math
import time

log = logging.getLogger(__name__)
KEY = 'stop_widening_guard'


class StopWideningGuard:
    def __init__(self, manager):
        self.manager = manager
        self.tasks = {}
        self.dirty = {}
        self.reading = set()
        self.closed = False

    def remember(self, lot, price):
        if not self.manager.prohibit_stop_widening:
            return
        values = [v for v in (lot.init_stop_px,lot.stop_px,price,
                    lot.signal_snapshot.get(KEY,{}).get('tightest_stop'))
                  if type(v) in (int,float) and math.isfinite(v) and v>0]
        if values:
            state=lot.signal_snapshot.setdefault(KEY,{})
            previous=state.get('tightest_stop')
            state['tightest_stop']=(max if lot.side=='long' else min)(values)
            return previous != state['tightest_stop']
        return False

    def entry_block(self,symbol):
        ticker=symbol.split(':')[-1].upper()
        if self.manager.prohibit_stop_widening and any(
                l.symbol.split(':')[-1].upper()==ticker and l.state in ('PENDING','ACTIVE','CLOSING')
                and l.signal_snapshot.get(KEY,{}).get('violation') for l in self.manager._lots.values()):
            return '该股票止损放宽违规，正在退出／对账，禁止新增仓位'
        return ''

    def observe(self,trade):
        mgr=self.manager
        if self.closed or not mgr.prohibit_stop_widening:
            return
        try:
            order=trade.order
            ticker=trade.contract.symbol.upper()
            if ticker in self.reading:
                return
            self.resume(ticker)
            if order.orderType!='STP' or trade.orderStatus.status not in ('Submitted','PreSubmitted'):
                return
            ticker=trade.contract.symbol.upper();price=float(order.auxPrice)
            if not math.isfinite(price) or price<=0:
                return
            oid=int(order.orderId or 0);perm=int(order.permId or 0)
            matched=[];changed=False
            for lot in mgr._lots.values():
                if lot.state not in ('PENDING','ACTIVE','CLOSING') or lot.symbol.split(':')[-1].upper()!=ticker:
                    continue
                if order.action!=('SELL' if lot.side=='long' else 'BUY'):
                    continue
                if not ({oid,perm}-{0}) & set(mgr.legacy_order_ids(lot)):
                    continue
                changed = self.remember(lot,lot.stop_px) or changed
                baseline=lot.signal_snapshot[KEY]['tightest_stop']
                widened=(price-baseline)*(1 if lot.side=='long' else -1)<-.005
                if widened or lot.signal_snapshot[KEY].get('violation'):
                    matched.append((lot.lot_id,baseline))
                else:
                    changed = self.remember(lot,price) or changed
            if changed:
                mgr._save()
            if not matched:
                return
            self.dirty[ticker]=(oid,perm,matched)
            if ticker not in self.tasks or self.tasks[ticker].done():
                self.tasks[ticker]=asyncio.create_task(self._run(ticker))
        except Exception:
            log.exception('止损防放宽事件读取失败')

    def resume(self,ticker=None):
        if self.closed or not self.manager.prohibit_stop_widening:
            return
        for lot in self.manager._lots.values():
            state=lot.signal_snapshot.get(KEY,{})
            name=lot.symbol.split(':')[-1].upper()
            proof=state.get('violation')
            if (not proof or lot.state not in ('PENDING','ACTIVE') or state.get('exit_attempted')
                    or ticker and ticker!=name or name in self.reading):
                continue
            item=proof[0]
            self.dirty[name]=(item['order_id'],item['perm_id'],[(lot.lot_id,item['before'])])
            if name not in self.tasks or self.tasks[name].done():
                self.tasks[name]=asyncio.create_task(self._run(name))

    def amendment_block(self,lot,new_stop):
        if not self.manager.prohibit_stop_widening:
            return ''
        self.remember(lot,lot.stop_px)
        anchor=lot.signal_snapshot.get(KEY,{}).get('tightest_stop',lot.stop_px)
        if (new_stop-anchor)*(1 if lot.side=='long' else -1)<-.005:
            return '止损只允许收紧，禁止放宽初始或已生效保护价格'
        return ''

    async def shutdown(self):
        self.closed = True
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(),return_exceptions=True)
        self.tasks.clear()

    async def _run(self,ticker):
        mgr=self.manager;gw=mgr._gw
        try:
            while ticker in self.dirty:
                oid,perm,matched=self.dirty.pop(ticker)
                if not (gw.enabled and gw._connected) or mgr._storage_error or mgr._needs_storage_recovery:
                    return
                if getattr(gw,'fa_group',''):
                    accounts=set(await gw.fa_accounts(confirmed_only=True))
                else:
                    accounts={getattr(gw,'account_id','')}-{''}
                if not accounts:
                    log.error('止损放宽核对暂停：FA成员未确认 %s',ticker);return
                self.reading.add(ticker)
                try:
                    trades=await gw.open_orders_snapshot()
                finally:
                    self.reading.discard(ticker)
                if trades is None:
                    return
                proof=[]
                for trade in trades:
                    o=trade.order
                    if (trade.contract.symbol.upper()!=ticker or trade.isDone() or o.orderType!='STP'
                            or not ((int(o.orderId or 0)==oid and oid) or (int(o.permId or 0)==perm and perm))):
                        continue
                    account=getattr(o,'account','')
                    group=getattr(gw,'fa_group','')
                    if account and account not in accounts and account!=group:
                        continue
                    if not account and not (group and getattr(o,'faGroup','')==group):
                        continue
                    price=float(o.auxPrice)
                    for lot_id,baseline in matched:
                        lot=mgr._lots.get(lot_id)
                        if lot and (price-baseline)*(1 if lot.side=='long' else -1)<-.005:
                            proof.append({'lot_id':lot_id,'before':baseline,'after':price,
                                'order_id':o.orderId,'perm_id':o.permId,'client_id':getattr(o,'clientId',None),'at':time.time()})
                # A pending violation remains latched even if the stop was put back.
                latched=any(l.signal_snapshot.get(KEY,{}).get('violation') for l in mgr._lots.values()
                            if l.symbol.split(':')[-1].upper()==ticker and l.state in ('PENDING','ACTIVE','CLOSING'))
                if not proof and not latched:
                    continue
                affected=[l for l in mgr._lots.values() if l.symbol.split(':')[-1].upper()==ticker
                          and l.state in ('PENDING','ACTIVE','CLOSING') and not l.external_managed]
                for lot in affected:
                    state=lot.signal_snapshot.setdefault(KEY,{})
                    if not state.get('violation'):
                        state['violation']=proof
                mgr._save()
                if proof and mgr.on_risk_event:
                    mgr.on_risk_event('stop_widening_violation',symbol=ticker,proof=proof,scope='symbol')
                for lot in affected:
                    state=lot.signal_snapshot[KEY]
                    if lot.state=='PENDING' and not lot.entry_submission_pending and not state.get('cancel_attempted'):
                        state['cancel_attempted']=True;mgr._save()
                        await mgr.cancel_lot(lot.lot_id)
                    if lot.state!='ACTIVE' or lot.filled_qty<=0 or lot.partial_exit or state.get('exit_attempted'):
                        continue
                    verified,_=await mgr._has_broker_position(lot)
                    if not verified:
                        continue
                    state['exit_attempted']=True;mgr._save()
                    ok,error=await mgr.close_lot(lot.lot_id,exit_reason='stop_widening_violation',market_exit=True)
                    if mgr.on_risk_event:
                        mgr.on_risk_event('stop_widening_exit_result',lot_id=lot.lot_id,symbol=lot.symbol,ok=ok,error=error)
        except Exception:
            log.exception('止损放宽退出结果待核对 %s；不自动重发',ticker)
