"""Per-request risk overrides. Temporary fixtures and simulation only."""
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from console.schemas import LimitStopOrderRequest, AutoStartRequest
from execution.manual_entry import entry_risk_budget
from engine.pine_models import PineModelRegistry
from .confirmed_minute_helpers import minute_data
from .conftest import run
from .test_manual_market_direction import manual_market


@pytest.mark.parametrize('value,expected',[(None,500),(20,20),(1,1),(500,500),(20.5,20.5)])
def test_budget_uses_default_or_explicit_amount(value,expected):
    assert entry_risk_budget(value,500)==expected


@pytest.mark.parametrize('value',[0,-1,501,float('nan'),float('inf'),True,'20'])
def test_invalid_explicit_budget_does_not_fall_back_to_500(value):
    with pytest.raises(ValueError):entry_risk_budget(value,500)


@pytest.mark.parametrize('side',['long','short'])
@pytest.mark.parametrize('kind',['market','vwap_limit'])
def test_20_dollar_manual_orders_recompute_quantity_and_record_the_budget(manual_market,side,kind):
    c=manual_market;stamp=c.data['bar']['time']
    c.data['bar'].update(low=99.9,high=100.1)
    c.data.update(price_observed_at=stamp+5,**minute_data(stamp,1 if side=='long' else -1,
        vwap=99 if side=='long' else 101))
    c.app.order_mgr.manual_entry_admission=c.app.research.check_manual_entry
    req=LimitStopOrderRequest(symbol='NASDAQ:NVDA',side=side,entry_mode='rhythm_atr',
        limit_type=kind,risk_usd=20,limit_px=999,stop_px=1,qty=100000)
    assert run(c.app.trading.api_place_limit_stop(req))['ok']
    plan=c.place.await_args.kwargs
    reference=plan.get('risk_ref_px') or plan['limit_px']
    risk=plan['qty']*abs(reference-plan['stop_px'])
    assert plan['risk_usd']==20 and 0<risk<=20+1e-8
    assert plan['signal_snapshot']['requested_risk_usd']==20
    assert plan['signal_snapshot']['risk_budget_source']=='manual_override'
    assert plan['qty']<=int(20/abs(reference-plan['stop_px']))


@pytest.mark.parametrize('value',[0,-1,801,1000,float('nan'),float('inf')])
def test_invalid_manual_budget_is_rejected_before_broker_submission(manual_market,value):
    c=manual_market
    req=LimitStopOrderRequest(symbol='NASDAQ:NVDA',limit_type='market',risk_usd=value,limit_px=100,stop_px=98)
    with pytest.raises(HTTPException) as error:run(c.app.trading.api_place_limit_stop(req))
    assert error.value.status_code==400
    c.place.assert_not_awaited()


@pytest.mark.parametrize('preview',[False,True])
def test_strategy_start_uses_lower_budget_and_does_not_edit_existing_settings(console_app,monkeypatch,preview):
    calls=[]
    monkeypatch.setattr(console_app.auto_service,'start',lambda *a,**kw:calls.append(a) or {'ok':True})
    req=AutoStartRequest(strategy='ema9_pullback',symbols=['NASDAQ:NVDA'],params={'direction':1,'initial_risk_usd':20})
    assert run(console_app.automatic.api_auto_start(req,preview=preview))['ok']
    assert calls[0][2]=={'initial_risk_usd':20,'direction':1}
    import config
    assert config.RISK_PER_TRADE_USD==800


@pytest.mark.parametrize('value',[0,-1,801,1000,float('nan'),float('inf'),True])
def test_invalid_strategy_budget_never_starts(console_app,monkeypatch,value):
    start=Mock();monkeypatch.setattr(console_app.auto_service,'start',start)
    req=AutoStartRequest(symbols=['NASDAQ:NVDA'],params={'initial_risk_usd':value})
    with pytest.raises(HTTPException) as error:run(console_app.automatic.api_auto_start(req))
    assert error.value.status_code==400
    start.assert_not_called()


def test_existing_filled_strategy_cannot_silently_keep_500_when_20_is_requested(console_app,monkeypatch):
    row=dict(strategy='ema9_pullback',strategy_instance_id='default',symbol='NASDAQ:NVDA',
             state='ACTIVE',entries=1,initial_risk_usd=500)
    monkeypatch.setattr(console_app.auto_service,'instances',lambda:[row])
    start=Mock();monkeypatch.setattr(console_app.auto_service,'start',start)
    req=AutoStartRequest(strategy='ema9_pullback',symbols=['NASDAQ:NVDA'],params={'direction':1,'initial_risk_usd':20})
    with pytest.raises(HTTPException) as error:run(console_app.automatic.api_auto_start(req))
    assert error.value.status_code==409 and '已锁定' in error.value.detail
    start.assert_not_called()


def test_risk_is_rechecked_if_first_fill_arrives_while_waiting_for_quote(console_app,monkeypatch):
    row=dict(strategy='ema9_pullback',strategy_instance_id='default',symbol='NASDAQ:NVDA',
             state='WATCHING',entries=0,initial_risk_usd=500)
    monkeypatch.setattr(console_app.auto_service,'instances',lambda:[row])
    async def ensure(*args):row.update(state='ACTIVE',entries=1)
    monkeypatch.setattr(console_app.collector,'ensure_quote',ensure)
    start=Mock();monkeypatch.setattr(console_app.auto_service,'start',start)
    req=AutoStartRequest(strategy='ema9_pullback',symbols=['NASDAQ:NVDA'],params={'direction':1,'initial_risk_usd':20})
    with pytest.raises(HTTPException) as error:run(console_app.automatic.api_auto_start(req))
    assert error.value.status_code==409 and '已锁定' in error.value.detail
    start.assert_not_called()


def test_backtest_reuses_loaded_history_when_budget_changes_to_20(console_app,monkeypatch):
    from .test_backtest_run import registry,bar,SYMBOL,DAY
    calls=[]
    async def fetch(*args):
        calls.append(args);return [bar('09:55',signal=0),bar('10:00')]
    monkeypatch.setattr('backtest_trend.fetch_history',fetch)
    models=registry();monkeypatch.setattr(PineModelRegistry,'load',lambda:models)
    client=TestClient(console_app.app)
    request=dict(symbol=SYMBOL,day=DAY,strategy='fixture_pullback',start_time='10:00',
                 params={'initial_risk_usd':500,'equity':100000})
    first=client.post('/api/bt/run',json=request)
    request['params']['initial_risk_usd']=20
    second=client.post('/api/bt/run',json=request)
    assert first.status_code==second.status_code==200
    full,small=first.json(),second.json()
    assert small['history_reused'] is True and len(calls)==1
    assert small['params']['initial_risk_usd']==20
    assert full['orders'][0]['qty']==250 and small['orders'][0]['qty']==10
