"""New manual risk policy, with no production data or broker connection."""
from datetime import datetime

import pytest

import config
from console.schemas import LimitStopOrderRequest
from execution.manual_entry import PROFIT_BREAKEVEN_KEY
from .confirmed_minute_helpers import minute_data
from .conftest import run
from .test_manual_market_direction import manual_market


@pytest.mark.parametrize('side', ['long', 'short'])
@pytest.mark.parametrize('kind', ['market', 'vwap_limit'])
@pytest.mark.parametrize('mode,multiple',[(None,1),('atr_1',1),('atr_2',2)])
def test_800_budget_and_default_one_atr_recompute_share_count(manual_market, side, kind, mode, multiple):
    c = manual_market
    stamp = c.data['bar']['time']
    c.data['bar'].update(low=99, high=101)
    c.data.update(price_observed_at=stamp + 5, **minute_data(stamp, 1 if side == 'long' else -1,
        vwap=99 if side == 'long' else 101))
    c.app.order_mgr.manual_entry_admission = c.app.research.check_manual_entry
    request = LimitStopOrderRequest(symbol='NASDAQ:NVDA', side=side, entry_mode='rhythm_atr',
        limit_type=kind, limit_px=1, stop_px=1, **({'manual_stop_mode':mode} if mode else {}))
    assert request.manual_stop_mode == (mode or 'atr_1')
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    sent = c.place.await_args.kwargs
    reference = sent['limit_px']
    stop = reference - multiple*2 if side == 'long' else reference + multiple*2
    # The LMT midpoint can require a larger outside-bar distance for the short side.
    outside = 98.99 if side == 'long' else 101.01
    expected = min(stop, outside) if side == 'long' else max(stop, outside)
    assert sent['stop_px'] == expected
    risk = sent['qty'] * abs(reference - sent['stop_px'])
    assert sent['risk_usd'] == config.RISK_PER_TRADE_USD == 800
    assert 0 < risk <= 800
    assert sent['atr_mult'] == multiple and config.MANUAL_STOP_ATR_MULT == 1
    metadata = sent['signal_snapshot']
    assert metadata['stop_source'] == f'market_{multiple}atr_outside_bar'
    assert metadata['stop_atr_multiple'] == multiple
    assert metadata[PROFIT_BREAKEVEN_KEY]['trigger_r'] == 1
    if kind == 'market':
        assert sent['qty'] == int(800 / (multiple*c.data['ts_c']['atr'])) == 400//multiple


def test_explicit_two_atr_request_is_supported(manual_market):
    c = manual_market
    request = LimitStopOrderRequest(symbol='NASDAQ:NVDA', side='long', limit_type='market',
        manual_stop_mode='atr_2', limit_px=100, stop_px=96)
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    sent=c.place.await_args.kwargs
    assert sent['manual_entry'] and sent['atr_mult']==2
    assert sent['signal_snapshot']['stop_source']=='market_2atr_outside_bar'


def test_existing_atr2_order_retains_its_original_multiplier_on_repricing(manual_market):
    c = manual_market
    c.data['bar'].update(low=99, high=101)
    now = datetime.fromtimestamp(c.data['bar']['time'] + 5)
    assert c.app.trading._manual_stop_price(c.data, 'long', 100, 'atr_1', now) == 98
    assert c.app.trading._manual_stop_price(c.data, 'long', 100, 'atr_2', now) == 96
