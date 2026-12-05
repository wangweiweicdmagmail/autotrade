"""EMA9 audit regressions: fake broker, synthetic prices, temporary ledgers."""
from types import SimpleNamespace

import pytest

from console.runtime.strategy import StrategyRuntime
from engine.brokers import LiveBroker
from engine.pine_execution import PineExecutionEngine
from engine.pine_models import PineModelRegistry
from execution.order_lot import OrderManager
from .conftest import run
from .test_ema9_pullback import SYMBOL, output
from .test_pine_market_entry import manager_at
from .test_order_lot import FakeGW, mk_mgr, mk_lot, attach, cancel_watchers


@pytest.mark.parametrize('side', ['long', 'short'])
@pytest.mark.parametrize('snapshot', ['complete', 'incomplete', 'no_position'])
def test_missing_stop_is_durable_and_restored_only_with_verified_exposure(tmp_path, side, snapshot):
    sign = 1 if side == 'long' else -1
    gw = FakeGW(fills={}, positions={'QCOM': sign*10} if snapshot != 'no_position' else {})
    if snapshot == 'incomplete':
        async def unknown():
            return None
        gw.trade_map = unknown
    mgr = mk_mgr(gw, tmp_path, 'missing-stop')
    mgr.external_adoption_enabled = False
    lot = mk_lot(qty=10, side=side, stop_px=98 if sign == 1 else 102)
    lot.filled_qty = lot.entry_cumulative_qty = 10
    lot.avg_fill = 100
    lot.trail_order_id = None
    attach(mgr, lot)

    async def scenario():
        try:
            assert not await mgr._activate_filled_entry(lot, 'Filled')
            assert lot.protection_restore_needed
            loaded = OrderManager(gw, mgr._risk, mgr._state_path)
            assert loaded.get(lot.lot_id).protection_restore_needed
            await mgr._reconcile_once()
            await mgr._reconcile_once()
            if snapshot == 'complete':
                assert len(gw.stop_only_calls) == 1
                assert not lot.protection_restore_needed
                assert lot.trail_trade.order.totalQuantity == 10
            else:
                assert not gw.stop_only_calls
                assert lot.protection_restore_needed
        finally:
            cancel_watchers(mgr)
    run(scenario())


@pytest.mark.parametrize('resolved', ['ACTIVE', 'FAILED', 'CLOSED'])
@pytest.mark.parametrize('raises', [False, True])
@pytest.mark.parametrize('restart', [False, True])
def test_unknown_entry_announces_final_fact_once_without_resubmitting(tmp_path, resolved, raises, restart):
    mgr, gw = manager_at(tmp_path)
    events = []

    async def uncertain(*args, **kwargs):
        gw.calls.append(args)
        if raises:
            raise TimeoutError('acceptance unknown')
        return {'ok': False, 'entry_order_id': 11, 'stop_order_id': 12, 'error': 'acceptance unknown'}
    gw.place_market_with_stop = uncertain
    model = PineModelRegistry.load().get('ema9_pullback')
    broker = LiveBroker(mgr)
    engine = PineExecutionEngine(broker, model=model, emit=lambda name, **r: events.append((name, r)))
    engine.start([SYMBOL], 800, {SYMBOL: 1})
    run(engine.on_price(SYMBOL, 100, output(1), 600))
    lot = mgr.get(mgr.list_lots()[0]['lot_id'])
    assert engine.get_instance(SYMBOL).pending_lot_id == lot.lot_id
    assert len(gw.calls) == 1
    lot.state, lot.entry_submission_pending = resolved, False
    if resolved in ('ACTIVE', 'CLOSED'):
        lot.entry_cumulative_qty, lot.avg_fill = lot.qty, 100.05
        lot.filled_qty = lot.qty if resolved == 'ACTIVE' else 0
    else:
        lot.note = 'broker definitively rejected'
    mgr._save()
    if restart:
        engine = PineExecutionEngine(broker, model=model, emit=lambda name, **r: events.append((name, r)))
        # Terminal results are absent from this production open-lot projection.
        run(engine.adopt_manual_lots(mgr.list_lots(active_only=True)))
        run(engine.adopt_manual_lots(mgr.list_lots(active_only=True)))
    runtime = StrategyRuntime(SimpleNamespace(engines=lambda: [engine]))
    run(runtime.step({}, 605, trading=True, stale=True))
    engine.publish_entry_results()
    inst = engine.get_instance(SYMBOL)
    if inst:
        run(engine.on_price(SYMBOL, 100, output(1, stamp=1600), 610))
    results = [(n, r) for n, r in events if n in ('pyramid_entry_filled', 'pyramid_entry_ended')]
    assert len(results) == 1
    assert results[0][0] == ('pyramid_entry_ended' if resolved == 'FAILED' else 'pyramid_entry_filled')
    assert results[0][1]['lot_id'] == lot.lot_id
    if resolved != 'FAILED':
        assert results[0][1]['entry_px'] == 100.05
        assert results[0][1]['qty'] == lot.qty
    assert len(gw.calls) == 1
    assert not any(n == 'pyramid_order_placed' for n, _ in events)


def test_unknown_entry_identity_cannot_attach_sibling_or_ambiguous_intent(tmp_path):
    mgr, _ = manager_at(tmp_path)
    lot = mk_lot()
    lot.symbol, lot.limit_type = SYMBOL, 'auto_ema9_pullback'
    lot.signal_snapshot = {'strategy_id': 'ema9_pullback', 'strategy_instance_id': 'default',
                           'group_id': 'original', 'entry_index': 1}
    attach(mgr, lot)
    broker = LiveBroker(mgr)
    assert broker.find_entry_lot(SYMBOL, 'ema9_pullback', 'default', 'other', 1) is None
    assert broker.find_entry_lot(SYMBOL, 'ema9_pullback', 'other', 'original', 1) is None
    assert broker.find_entry_lot(SYMBOL, 'ema9_pullback', 'default', 'original', 2) is None
    assert broker.find_entry_lot(SYMBOL, 'ema9_pullback', 'default', 'original', 1) is lot
    duplicate = mk_lot()
    duplicate.lot_id, duplicate.symbol, duplicate.limit_type = 'sibling', SYMBOL, lot.limit_type
    duplicate.signal_snapshot = dict(lot.signal_snapshot)
    attach(mgr, duplicate)
    assert broker.find_entry_lot(SYMBOL, 'ema9_pullback', 'default', 'original', 1) is None


def test_fill_and_exit_before_unknown_reply_is_reported_as_real_fill(tmp_path):
    mgr, gw = manager_at(tmp_path)
    events = []
    async def filled_then_uncertain(*args, **kwargs):
        gw.calls.append(args)
        lot = next(iter(mgr._lots.values()))
        lot.state, lot.entry_cumulative_qty, lot.avg_fill = 'CLOSED', lot.qty, 100.07
        lot.filled_qty = 0
        raise TimeoutError('reply lost after fill')
    gw.place_market_with_stop = filled_then_uncertain
    engine = PineExecutionEngine(LiveBroker(mgr), model=PineModelRegistry.load().get('ema9_pullback'),
                                 emit=lambda n, **r: events.append((n, r)))
    engine.start([SYMBOL], 800, {SYMBOL: 1})
    run(engine.on_price(SYMBOL, 100, output(1), 600))
    engine.publish_entry_results()
    engine.publish_entry_results()
    filled = [r for n, r in events if n == 'pyramid_entry_filled']
    assert len(filled) == 1 and filled[0]['entry_px'] == 100.07
    assert len(gw.calls) == 1
