"""Notification facts only; fake brokers, temporary console fixture, no live connections."""
import pytest
from engine.pine_execution import PineExecutionEngine
from engine.pine_models import PineModelRegistry
from .conftest import run
from .test_ema9_pullback import SYMBOL, output
from .test_pyramid_safety import PendingBroker


def emit_setup(app, monkeypatch, rows=()):
    audit = []
    monkeypatch.setattr(app.automatic, '_auto_notices', {})
    monkeypatch.setattr(app.events, 'record_event', lambda name, **data: audit.append((name, data)))
    monkeypatch.setattr(app.order_mgr, 'list_lots', lambda: list(rows))
    return audit


def test_trigger_and_gate_rejection_project_to_notices_without_changing_original_audit(console_app, monkeypatch):
    app = console_app
    audit = emit_setup(app, monkeypatch)
    app.automatic._emit_auto('pyramid_entry_decision', symbol=SYMBOL, side='long', group_id='g')
    app.automatic._emit_auto('pyramid_signal', symbol=SYMBOL, action='ignored', reason='风险检查未通过')
    app.automatic._emit_auto('pyramid_signal', symbol=SYMBOL, action='placed', reason='已提交')
    assert [r['event'] for r in app.automatic._auto_notices.values()] == ['pyramid_entry_decision', 'pyramid_entry_blocked']
    assert [r[0] for r in audit] == ['auto_pyramid_entry_decision', 'auto_pyramid_signal', 'auto_pyramid_signal']


@pytest.mark.parametrize('state,group,expected', [
    ('PENDING','g','pyramid_entry_pending'), ('CLOSING','g','pyramid_entry_pending'),
    ('ACTIVE','g','pyramid_entry_pending'),
    ('FAILED','g','pyramid_order_failed'), ('PENDING','other','pyramid_order_failed'),
])
def test_error_speech_uses_exact_group_ledger_state(console_app, monkeypatch, state, group, expected):
    app = console_app
    emit_setup(app, monkeypatch, [{'state':state, 'signal_snapshot':{'group_id':group}}])
    app.automatic._emit_auto('pyramid_order_failed', symbol=SYMBOL, group_id='g', error='受理检查')
    assert list(app.automatic._auto_notices.values())[0]['event'] == expected


def test_unavailable_ledger_cannot_turn_an_unknown_submission_into_a_failure(console_app, monkeypatch):
    app = console_app
    emit_setup(app, monkeypatch)
    def unavailable():
        raise RuntimeError('ledger unavailable')
    monkeypatch.setattr(app.order_mgr, 'list_lots', unavailable)
    app.automatic._emit_auto('pyramid_order_failed', symbol=SYMBOL, group_id='g', error='timeout')
    assert list(app.automatic._auto_notices.values())[0]['event'] == 'pyramid_entry_pending'


def pending_engine():
    broker = PendingBroker()
    events = []
    engine = PineExecutionEngine(broker, model=PineModelRegistry.load().get('ema9_pullback'),
                                 emit=lambda name, **row: events.append((name,row)))
    engine.start([SYMBOL], 800, {SYMBOL:1})
    run(engine.on_price(SYMBOL, 100, output(1), 600))
    return engine, broker, events, engine.get_instance(SYMBOL), broker.get('lot-1')


def test_pending_is_not_filled_and_later_rejection_has_one_result_notice():
    engine, broker, events, inst, lot = pending_engine()
    assert len(broker.calls) == 1
    assert 'pyramid_entry_decision' in [name for name,_ in events]
    assert not any(name == 'pyramid_entry_filled' for name,_ in events)
    lot.state, lot.note = 'FAILED', '券商拒绝订单'
    run(engine._refresh(inst));run(engine._refresh(inst))
    ended = [r for name,r in events if name == 'pyramid_entry_ended']
    assert len(ended) == 1 and ended[0]['reason'] == '券商拒绝订单'
    assert len(broker.calls) == 1


def test_actual_fill_after_pending_is_announced_once_with_actual_price_and_size():
    engine, broker, events, inst, lot = pending_engine()
    broker.fill(lot.lot_id)
    lot.avg_fill = 100.05
    run(engine._refresh(inst));run(engine._refresh(inst))
    filled = [r for name,r in events if name == 'pyramid_entry_filled']
    assert len(filled) == 1 and filled[0]['entry_px'] == 100.05 and filled[0]['qty'] == lot.qty
    assert len(broker.calls) == 1


def test_entry_that_fills_and_exits_between_polls_still_announces_its_real_fill():
    engine, broker, events, inst, lot = pending_engine()
    lot.state, lot.filled_qty, lot.entry_cumulative_qty, lot.avg_fill = 'CLOSED', 0, lot.qty, 100.03
    run(engine._refresh(inst));run(engine._refresh(inst))
    filled = [r for name,r in events if name == 'pyramid_entry_filled']
    assert len(filled) == 1 and filled[0]['entry_px'] == 100.03
    assert not any(name == 'pyramid_entry_ended' for name,_ in events)
    assert len(broker.calls) == 1


def test_repeated_result_projection_keeps_a_stable_notice_identity(console_app, monkeypatch):
    app = console_app
    emit_setup(app, monkeypatch)
    for _ in range(2):
        app.automatic._emit_auto('pyramid_entry_filled', symbol=SYMBOL, side='long',
                                 lot_id='known-lot', notice_id='entry-result:known-lot:filled')
    assert list(app.automatic._auto_notices) == ['entry-result:known-lot:filled']
