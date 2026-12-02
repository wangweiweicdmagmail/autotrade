"""Read-only monitor and quote-gated startup; no TV, TWS or production state."""
import copy
import time

import pytest
from fastapi import HTTPException

from console.schemas import AutoStartRequest
from engine.pine_models import PineModelRegistry
from engine.strategy_quote_status import strategy_quote_status
from .conftest import run

SYMBOL = 'NASDAQ:NVDA'
START = 1800000000
NOW = START+10


def data_at(price=102):
    quote = dict(contract=1, symbol=SYMBOL, price=price, price_time=NOW-1, observed_at=NOW)
    return dict(data_mode='closed_minute_v1', quote=quote, quote_display=quote,
        quote_status={'symbols': [SYMBOL]}, price_tick_size=.01,
        e9pb=dict(time=START, indicator_basis_time=START, indicator_known_at=START,
            entry_signal=0, direction=1, long_direction=1, short_direction=-1,
            entry_price=110, long_stop=109, short_stop=111, quote_touch_price=100,
            quote_long_ready=1, quote_short_ready=1))


@pytest.mark.parametrize('direction,price,stop', [(1,102,99),(-1,98,101)])
def test_target_distance_is_mirrored_in_planned_R_not_in_current_price_to_stop(direction, price, stop):
    model = PineModelRegistry.load().get('ema9_pullback')
    data = data_at(price); before = copy.deepcopy(data)
    view = strategy_quote_status(SYMBOL, data, model, direction, NOW)
    assert view['state']=='ready' and view['plan_ready']
    assert view['target_price']==100 and view['planned_stop_price']==stop
    assert view['risk_distance']==1 and view['distance_r']==2
    assert data==before


def test_fixed_model_stop_is_used_at_target_and_crossing_has_signed_distance():
    model = PineModelRegistry.load().get('ema7_autotrade_v2')
    data = data_at(106);data[model.realtime_key]=dict(data['e9pb'],long_stop=97)
    assert strategy_quote_status(SYMBOL,data,model,1,NOW)['distance_r']==2
    data['quote']['price']=99
    assert strategy_quote_status(SYMBOL,data,model,1,NOW)['distance_r']==pytest.approx(-1/3)


def test_bid_only_stale_trade_can_be_displayed_but_not_produce_current_R():
    model=PineModelRegistry.load().get('ema9_pullback');data=data_at()
    data['quote_display']={**data['quote'], 'last_price':102, 'last_price_time':NOW-30,
                           'price':None, 'price_time':None, 'bid':101.9, 'ask':102.1}
    data['quote']=None
    view=strategy_quote_status(SYMBOL,data,model,1,NOW)
    assert view['state']=='stale' and view['subscribed']
    assert view['last_price']==102 and view['price'] is None
    assert view['target_price']==100 and view['distance_r'] is None


@pytest.mark.parametrize('patch', [
    {'quote_long_ready':0}, {'quote_touch_price':None}, {'long_stop':112},
    {'indicator_basis_time':START-600}, {'indicator_known_at':NOW+1}, {'long_direction':-1},
])
def test_invalid_or_expired_plan_never_publishes_a_distance_R(patch):
    model=PineModelRegistry.load().get('ema9_pullback');data=data_at()
    data['e9pb'].update(patch)
    view=strategy_quote_status(SYMBOL,data,model,1,NOW)
    assert view['state']=='ready' and not view['plan_ready']
    assert view['distance_r'] is None


def test_delayed_or_wrong_symbol_quote_cannot_show_ready():
    model=PineModelRegistry.load().get('ema9_pullback');data=data_at()
    data['quote']['update_mode']='delayed_streaming_900'
    assert strategy_quote_status(SYMBOL,data,model,1,NOW)['state']=='delayed'
    data['quote']['update_mode']='streaming';data['quote']['symbol']='NASDAQ:AAPL'
    assert strategy_quote_status(SYMBOL,data,model,1,NOW)['state']!='ready'


def test_strategy_start_waits_for_quote_and_returns_source_price_evidence(console_app, monkeypatch):
    context=console_app;context.collector.market_data_mode='closed_minute_v1'
    checked=[];starts=[]
    async def ensure(symbol,owner):
        checked.append((symbol,owner));now=time.time()
        context.collector.quotes.accept(dict(type='quote',contract=1,symbol=symbol,
            source='isolated',sequence=len(checked),price=102,price_time=now-1,observed_at=now),now)
        return context.collector.quotes.fresh(symbol)
    monkeypatch.setattr(context.collector,'ensure_quote',ensure)
    monkeypatch.setattr(context.auto_service,'start',lambda *a,**kw: starts.append(kw) or {'ok':True})
    req=AutoStartRequest(strategy='ema9_pullback',symbols=['NVDA'],params={'direction':1})
    preview=run(context.automatic.api_auto_start(req,preview=True))
    started=run(context.automatic.api_auto_start(req))
    assert checked==[(SYMBOL,'strategy-start')]*2
    assert starts==[{'preview':True,'confirmed_directions':{}},{'preview':False,'confirmed_directions':{}}]
    assert preview['quote_readiness']['state']=='ready'
    assert started['quote_readiness']['rows'][0]['symbol']==SYMBOL
    assert started['quote_readiness']['rows'][0]['price']==102


@pytest.mark.parametrize('failed_wait', [False,True])
def test_strategy_not_started_on_quote_timeout_or_expiry_during_wait(console_app, monkeypatch, failed_wait):
    context=console_app;context.collector.market_data_mode='closed_minute_v1';starts=[]
    async def ensure(*args):
        if failed_wait:
            raise ValueError('实时报价尚未到达或已过期，未发送订单')
        return {'price':102}  # A previous ensure result cannot replace final freshness.
    monkeypatch.setattr(context.collector,'ensure_quote',ensure)
    monkeypatch.setattr(context.auto_service,'start',lambda *a,**kw:starts.append(a))
    req=AutoStartRequest(strategy='ema9_pullback',symbols=[SYMBOL],params={'direction':1})
    with pytest.raises(HTTPException) as error:
        run(context.automatic.api_auto_start(req))
    assert error.value.status_code==409 and not starts


def test_instance_read_model_attaches_monitor_without_touching_orders(console_app,monkeypatch):
    context=console_app;row=dict(symbol=SYMBOL,strategy='ema9_pullback',start_direction=1,max_notional=0)
    monkeypatch.setattr(context.auto_service,'instances',lambda:[row.copy()])
    monkeypatch.setattr(context.collector,'latest',lambda:{SYMBOL:data_at()})
    monkeypatch.setattr('engine.strategy_quote_status.time.time',lambda:NOW)
    view=context.automatic._auto_instances()[0]
    assert view['quote_monitor']['distance_r']==2
    assert context.order_mgr.list_lots()==[]
