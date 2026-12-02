"""Independent EMA9 model: in-memory execution and temporary ledger only."""

import pytest
from types import SimpleNamespace
from dataclasses import replace
from fastapi.testclient import TestClient

from engine.brokers import LiveBroker
from engine.pine_execution import PineExecutionEngine
from engine.pine_models import PineModelRegistry
from console.services.auto import AutoService, AutoServiceError
from console.runtime.strategy import StrategyRuntime
from console.schemas import AutoStartRequest
from .conftest import run
from .test_pine_market_entry import manager_at
from .test_pyramid_safety import StateBroker, row_for

SYMBOL = "NASDAQ:GOOGL"


def output(direction, *, stamp=1000, signal=1, price=100, atr=1):
    return {"time": stamp, "entry_signal": signal, "direction": direction,
            "entry_price": price, "ema_9": price, "atr": atr,
            "long_stop": price - 2 * atr, "short_stop": price + 2 * atr,
            "long_signal": signal if direction == 1 else 0,
            "short_signal": signal if direction == -1 else 0,
            "long_direction": 1, "short_direction": -1}


@pytest.mark.parametrize("direction", [1, -1])
def test_market_entry_uses_own_two_atr_stop_and_risk_budget(tmp_path, direction):
    manager, gateway = manager_at(tmp_path)
    model = PineModelRegistry.load().get("ema9_pullback")
    engine = PineExecutionEngine(LiveBroker(manager), model=model)
    engine.start([SYMBOL], 1000, {SYMBOL: direction})
    run(engine.on_price(SYMBOL, 100, output(direction), 600))
    assert len(gateway.calls) == 1
    assert gateway.calls[0][:5] == ("MKT", SYMBOL, "long" if direction == 1 else "short", 500, 100 - direction * 2)
    lot = manager.list_lots()[0]
    assert lot["entry_order_type"] == "MKT"
    assert lot["limit_type"] == "auto_ema9_pullback"
    assert lot["init_risk_usd"] == 1000
    assert lot["signal_snapshot"]["strategy_id"] == "ema9_pullback"
    assert lot["signal_snapshot"]["execution_profile"] == "single_entry_fixed_stop"


@pytest.mark.parametrize("direction", [1, -1])
def test_no_pyramid_no_implicit_trailing_no_reverse_exit_and_isolated_restore(direction):
    model = PineModelRegistry.load().get("ema9_pullback")
    broker = StateBroker()
    events = []
    engine = PineExecutionEngine(broker, model=model, emit=lambda event, **data: events.append(event))
    engine.start([SYMBOL], 1000, {SYMBOL: direction})
    run(engine.on_price(SYMBOL, 100, output(direction), 600))
    initial_stop = 100 - direction * 2
    favorable_price = 100 + direction * 10
    run(engine.on_price(SYMBOL, favorable_price, output(direction, stamp=1300), 605))
    run(engine.on_bar(SYMBOL, {"time": 1300, "close": favorable_price},
                      output(direction, stamp=1300, price=favorable_price)))
    assert len(broker.calls) == 1
    assert broker.lots["lot-1"].stop_px == initial_stop
    assert not engine.breakeven_enabled
    run(engine.on_bar(SYMBOL, {"time": 1600, "close": 100}, output(-direction, stamp=1600)))
    assert broker.lots["lot-1"].state == "ACTIVE"
    assert broker.lots["lot-1"].stop_px == initial_stop
    restored = PineExecutionEngine(broker, model=model)
    run(restored.adopt_manual_lots([row_for(lot) | {"symbol": SYMBOL, "limit_type": lot.limit_type}
                                   for lot in broker.lots.values()]))
    assert restored.instances()[0]["lot_ids"] == ["lot-1"]
    assert restored.instances()[0]["start_direction"] == direction
    run(restored.close_symbol(SYMBOL, 100))
    assert broker.lots["lot-1"].state == "CLOSED"
    run(restored.on_price(SYMBOL, 100, output(direction, stamp=1900), 610))
    assert len(broker.calls) == 1


def test_no_signal_or_invalid_plan_never_submits():
    broker = StateBroker()
    engine = PineExecutionEngine(broker, model=PineModelRegistry.load().get("ema9_pullback"))
    engine.start([SYMBOL], 1000, {SYMBOL: 1})
    run(engine.on_price(SYMBOL, 100, output(1, signal=0), 600))
    run(engine.on_price(SYMBOL, 100, output(1) | {"long_stop": 101}, 600))
    run(engine.on_price(SYMBOL, 100, output(1) | {"atr": None, "long_stop": None}, 600))
    assert broker.calls == []


@pytest.mark.parametrize("direction", [1, -1])
def test_user_direction_selects_a_pine_plan_and_survives_runtime_dispatch(direction):
    broker = StateBroker()
    # Primary chart defaults to Long. Selecting Short must read the Short Pine
    # plan, and must not rewrite/borrow the primary chart's entry signal.
    raw = output(1) | {"long_signal": int(direction == 1), "short_signal": int(direction == -1)}
    market = {SYMBOL: {"bar": {"time": 1000, "close": 100}, "e9pb": raw}}
    service = AutoService(broker, SimpleNamespace(latest=lambda: market), None)
    preview = service.start("ema9_pullback", [SYMBOL], {"direction": direction}, preview=True)
    assert preview["directions"][SYMBOL] == direction
    assert service.engines() == []
    service.start("ema9_pullback", [SYMBOL], {"direction": direction, "initial_risk_usd": 1000})
    run(StrategyRuntime(service).step(market, 600, trading=True))
    assert broker.calls == []  # Only live events may start this model.
    assert service.instances()[0]["startup_params"]["direction_source"] == "user_selected_pine_plan"
    with pytest.raises(AutoServiceError, match="方向已锁定"):
        service.start("ema9_pullback", [SYMBOL], {"direction": -direction})
    assert broker.calls == []


@pytest.mark.parametrize("choice", [None, 0, True, "long", "1", 1.0, 2])
def test_manual_direction_is_required_and_invalid_choices_never_start(choice):
    broker = StateBroker()
    service = AutoService(broker, SimpleNamespace(latest=lambda: {}), None)
    with pytest.raises(AutoServiceError, match="选择做多或做空"):
        service.start("ema9_pullback", [SYMBOL], {"direction": choice})
    assert service.engines() == []
    assert broker.calls == []


def test_no_selection_no_opposite_plan_fallback_and_corrupt_direction_fail_closed():
    model = PineModelRegistry.load().get("ema9_pullback")
    raw = output(1)
    assert not model.decode(raw).entry_signal
    assert model.decode(raw).direction == 0
    assert not model.decode(raw, selected_direction=-1).entry_signal
    invalid = model.decode(raw | {"long_direction": -1}, selected_direction=1)
    assert invalid.errors
    assert invalid.execution_values()["entry_signal"] == 0
    registry = PineModelRegistry()
    with pytest.raises(ValueError, match="字段映射不完整"):
        registry.register(replace(model, directional_fields={"1": None, "-1": {}}))


def test_start_api_passes_direction_and_the_explicit_lower_risk(console_app, monkeypatch):
    calls = []
    def capture(*args, **kwargs):
        calls.append((args, kwargs))
        return {"ok": True}
    monkeypatch.setattr(console_app.auto_service, "start", capture)
    request = AutoStartRequest(strategy="ema9_pullback", symbols=[SYMBOL],
                               params={"direction": -1, "initial_risk_usd": 1})
    run(console_app.automatic.api_auto_start(request, preview=True))
    assert calls[0][0][2] == {"initial_risk_usd": 1, "direction": -1}


def test_new_model_backtest_reuses_history_for_direction_or_start_time_changes(console_app, monkeypatch):
    from .test_backtest_run import bar, DAY
    calls = []
    async def fetch(*args):
        calls.append(args)
        return [row | {"e9pb": output(1, stamp=row["time"], signal=int(i == 1))
                       | {"short_signal": int(i == 1)}}
                for i, row in enumerate([bar("09:40"), bar("09:45"), bar("09:50")])]
    monkeypatch.setattr("backtest_trend.fetch_history", fetch)
    client = TestClient(console_app.app)
    request = {"symbol": SYMBOL, "day": DAY, "strategy": "ema9_pullback", "start_time": "09:45"}
    missing = client.post("/api/bt/run", json=request)
    assert missing.status_code == 400 and not calls
    first = client.post("/api/bt/run", json=request | {"params": {"direction": 1}})
    second = client.post("/api/bt/run", json=request | {"params": {"direction": -1}})
    later = client.post("/api/bt/run", json=request | {"start_time": "09:50", "params": {"direction": -1}})
    assert first.status_code == second.status_code == later.status_code == 200
    assert len(calls) == 1
    assert second.json()["history_reused"] is True
    assert later.json()["history_reused"] is True
    assert first.json()["orders"][0]["side"] == "long"
    assert second.json()["orders"][0]["side"] == "short"
    assert later.json()["orders"] == []
