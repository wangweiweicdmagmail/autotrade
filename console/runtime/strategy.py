"""统一行情分发：按模型与执行实例隔离 bar 游标，不推导 Pine 信号。"""

import logging
import time
import asyncio
from collections import deque
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from domain.contracts import ClosedBar, PriceObservation, finite_number
from engine.opening_range import opening_entry_block
from engine.pine_price_events import MAX_EVENT_AGE

logger = logging.getLogger(__name__)


class StrategyRuntime:
    def __init__(self, service, *, require_opening_range=False, schedule=None, trading_allowed=lambda: True):
        self.service = service
        self.require_opening_range = require_opening_range
        self.last_bars = {}
        self.adopt_tick = 0
        self.rejected_signals = {}
        self.unverified_confirmed = set()
        self.schedule = schedule or (lambda name, factory: asyncio.create_task(factory(), name=name))
        self.trading_allowed = trading_allowed
        self._price_queues = {}
        self._price_tasks = {}
        self._accept_price_events = True

    async def stop_price_events(self):
        self._accept_price_events = False
        for queue in self._price_queues.values():
            queue.clear()
        current = asyncio.current_task()
        tasks = [task for task in self._price_tasks.values() if task is not current and not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def on_price_event(self, event):
        """Latch the first touch while quotes keep updating during broker awaits."""
        if not self._accept_price_events or event.get("initial") or not self.service.collector.price_events.current(event):
            return
        for engine in self.service.engines():
            quote_mode=getattr(getattr(self.service,'collector',None),'market_data_mode',None)=='closed_minute_v1'
            if engine.model.strategy_id != event.get("model") or not (engine.model.event_driven_entry or quote_mode and engine.model.quote_trigger):
                continue
            symbol = event["symbol"]
            inst = engine.get_instance(symbol)
            if (not inst or not engine.enabled or not inst.enabled or inst.entries or inst.lot_ids
                    or inst.state in ("CLOSING", "DONE") or event["observed_at"] <= inst.started_at):
                continue
            output = engine.model.decode(event["output"], selected_direction=inst.start_direction)
            if not output.entry_signal:
                continue
            key = (engine.model.strategy_id, engine.instance_id, symbol)
            queue = self._price_queues.setdefault(key, deque())
            # Keep one original touch per pending bar, never overwrite it with a bounce.
            if any(old[0] is inst and old[1]["bar"]["time"] == event["bar"]["time"] for old in queue):
                continue
            if len(queue) >= 32:
                self.service.record_event("pine_price_queue_full", symbol=symbol, strategy_id=engine.model.strategy_id)
                continue
            queue.append((inst, event))
            task = self._price_tasks.get(key)
            if task is None or task.done():
                self._price_tasks[key] = self.schedule(
                    "pine-price." + ":".join(key), lambda e=engine, s=symbol, k=key: self._drain_price_events(e, s, k))

    async def _drain_price_events(self, engine, symbol, key):
        queue = self._price_queues[key]
        while queue:
            instance, event = queue.popleft()
            try:
                await self._price_event(engine, symbol, instance, event)
            except Exception as error:
                logger.exception("Pine触线事件执行失败 %s", symbol)
                self.service.record_event("pine_price_event_failed", symbol=symbol, error=str(error),
                                          source=event["source"], sequence=event["sequence"])

    async def _price_event(self, engine, symbol, inst, event):
        now = time.time()
        if (not self._accept_price_events or engine.get_instance(symbol) is not inst or not engine.enabled or not inst.enabled
                or inst.entries or inst.lot_ids or not self.trading_allowed()
                or event["observed_at"] <= inst.started_at or not 0 <= now-event["observed_at"] <= MAX_EVENT_AGE):
            return
        collector = self.service.collector
        if collector.data_health().get("stale"):
            return
        output = engine.model.decode(event["output"], selected_direction=inst.start_direction).for_bar(
            event["bar"]["time"], received_at=now)
        if output.errors or not output.entry_signal:
            self.service.record_event("pine_price_output_rejected", symbol=symbol, errors=list(output.errors))
            return
        with collector.price_events.scope(event) as data:
            prices = engine.model.market_bars(data)
            price = prices["bar"]["close"]
            block = opening_entry_block(
                data,
                output.direction,price,as_of=event["observed_at"],
            ) if self.require_opening_range else ""
            self.service.record_event("pine_price_trigger", symbol=symbol,
                strategy_id=engine.model.strategy_id, strategy_instance_id=engine.instance_id,
                entry_event=event, observed_price=price, blocked=block)
            clock = datetime.fromtimestamp(now, ZoneInfo("America/New_York"))
            await engine.on_output(symbol, price, output, clock.hour*60+clock.minute,
                observed_at=data["price_observed_at"], entry_block_reason=block, entry_event=event)

    async def _confirmed(self, engine, symbol, data, *, force=False):
        model = engine.model
        prices = model.market_bars(data)
        raw_bar = prices.get("bar_c") or {}
        raw_output = data.get(model.confirmed_key) or {}
        if not raw_bar or not raw_output:
            return
        key = (model.strategy_id, engine.instance_id, symbol)
        try:
            bar = ClosedBar.from_mapping(symbol, raw_bar, model.interval_seconds)
        except ValueError:
            return
        current_open = finite_number((prices.get("bar") or {}).get("time"))
        if current_open and bar.open_time >= current_open:
            return
        stamp = raw_output.get("time")
        if stamp is not None and finite_number(stamp) != bar.open_time:
            return
        if not force and bar.open_time <= self.last_bars.get(key, 0):
            return
        instance = engine.get_instance(symbol)
        direction = instance.start_direction if instance else None
        output = model.decode(raw_output, selected_direction=direction).for_bar(bar.open_time, confirmed=True, received_at=time.time())
        if output.alignment == "unknown" and key not in self.unverified_confirmed:
            self.unverified_confirmed.add(key)
            self.service.record_event(
                "pine_confirmation_unverified", strategy_id=model.strategy_id,
                strategy_instance_id=engine.instance_id, symbol=symbol,
                reason="旧确认快照缺少指标时间，按兼容模式处理，未宣称时间已核验",
            )
        await engine.on_confirmed_bar(bar, output)
        # A failed dispatch must remain retryable on the next snapshot.
        self.last_bars[key] = bar.open_time

    async def step(self, market, now_hm, *, trading, stale=False):
        for engine in self.service.engines():
            publish = getattr(engine, 'publish_entry_results', None)
            if publish:
                publish()
        if not market or (trading and stale):
            return
        engines = self.service.engines()
        for engine in engines:
            model = engine.model
            for symbol, data in market.items():
                key = (model.strategy_id, engine.instance_id, symbol)
                try:
                    await self._confirmed(engine, symbol, data)
                except Exception:
                    logger.exception("Pine 收盘管理异常 %s %s", model.strategy_id, symbol)
                prices = model.market_bars(data)
                price = (prices.get("bar") or {}).get("close")
                if data.get('data_mode') == 'closed_minute_v1' and prices.get('price_observed_at') is None:
                    continue  # Closed candles are not executable quotes.
                if trading and price:
                    try:
                        observation = PriceObservation.from_market(symbol, prices, time.time())
                        instance = engine.get_instance(symbol)
                        direction = instance.start_direction if instance else None
                        output = model.from_market(data, selected_direction=direction).for_bar(
                            observation.bar_open_time, received_at=observation.received_at,
                        )
                        if model.event_driven_entry or (getattr(getattr(self.service,'collector',None),'market_data_mode',None)=='closed_minute_v1' and model.quote_trigger):
                            # Polling only manages this model's positions and confirmations.
                            output = replace(output, entry_signal=False)
                        if output.entry_signal and output.errors:
                            fingerprint = (output.time, output.errors)
                            if self.rejected_signals.get(key) != fingerprint:
                                self.rejected_signals[key] = fingerprint
                                self.service.record_event(
                                    "pine_output_rejected",
                                    strategy_id=model.strategy_id,
                                    strategy_instance_id=engine.instance_id,
                                    symbol=symbol,
                                    errors=list(output.errors),
                                )
                        block = ""
                        if self.require_opening_range and output.entry_signal:
                            block = opening_entry_block(
                                data, output.direction, observation.price,
                                as_of=observation.received_at,
                            )
                        if block:
                            await engine.on_observation(
                                observation, output, now_hm, entry_block_reason=block,
                            )
                        else:
                            await engine.on_observation(observation, output, now_hm)
                    except Exception:
                        logger.exception(
                            "Pine 实时执行异常 %s %s", model.strategy_id, symbol
                        )
        self.adopt_tick += 1
        if self.adopt_tick >= 5:
            self.adopt_tick = 0
            lots = self.service.order_manager.list_lots(active_only=True)
            # 先根据持久化归属发现执行实例，避免重启后只恢复默认策略。
            for row in lots:
                meta = row.get("signal_snapshot") or {}
                strategy_id = meta.get("strategy_id")
                if strategy_id:
                    try:
                        self.service.engine(
                            strategy_id, meta.get("strategy_instance_id") or "default"
                        )
                    except ValueError:
                        logger.error("无法恢复未注册 Pine 模型的订单 %s", row["lot_id"])
            for engine in self.service.engines():
                try:
                    adopted = await engine.adopt_manual_lots(lots, signals=market)
                    for symbol in adopted:
                        data = market.get(symbol) or {}
                        await self._confirmed(engine, symbol, data, force=True)
                except Exception:
                    logger.exception("Pine 持仓恢复异常 %s", engine.model.strategy_id)
