"""New manual risk policy, with no production data or broker connection."""
from datetime import datetime

import pytest
from fastapi import HTTPException

import config
from console.schemas import LimitStopOrderRequest
from execution.manual_entry import PROFIT_BREAKEVEN_KEY
from .confirmed_minute_helpers import minute_data
from .conftest import run
from .test_manual_market_direction import manual_market


@pytest.mark.parametrize('side', ['long', 'short'])
@pytest.mark.parametrize('kind', ['market', 'vwap_limit'])
def test_500_budget_and_one_atr_keep_the_ideal_original_share_count(manual_market, side, kind):
    c = manual_market
    stamp = c.data['bar']['time']
    c.data['bar'].update(low=99, high=101)
    c.data.update(price_observed_at=stamp + 5, **minute_data(stamp, 1 if side == 'long' else -1,
        vwap=99 if side == 'long' else 101))
    c.app.order_mgr.manual_entry_admission = c.app.research.check_manual_entry
    request = LimitStopOrderRequest(symbol='NASDAQ:NVDA', side=side, entry_mode='rhythm_atr',
        limit_type=kind, limit_px=1, stop_px=1)
    assert request.manual_stop_mode == 'atr_1'
    assert run(c.app.trading.api_place_limit_stop(request))['ok']
    sent = c.place.await_args.kwargs
    reference = sent['limit_px']
    stop = reference - 2 if side == 'long' else reference + 2
    # The LMT midpoint can require a larger outside-bar distance for the short side.
    outside = 98.99 if side == 'long' else 101.01
    expected = min(stop, outside) if side == 'long' else max(stop, outside)
    assert sent['stop_px'] == expected
    risk = sent['qty'] * abs(reference - sent['stop_px'])
    assert sent['risk_usd'] == config.RISK_PER_TRADE_USD == 500
    assert 0 < risk <= 500
    assert sent['atr_mult'] == config.MANUAL_STOP_ATR_MULT == 1
    metadata = sent['signal_snapshot']
    assert metadata['stop_source'] == 'market_1atr_outside_bar'
    assert metadata['stop_atr_multiple'] == 1
    assert metadata[PROFIT_BREAKEVEN_KEY]['trigger_r'] == 1
    if kind == 'market':
        assert sent['qty'] == int(1000 / (2 * c.data['ts_c']['atr'])) == 250


def test_old_client_cannot_create_a_new_two_atr_order(manual_market):
    c = manual_market
    request = LimitStopOrderRequest(symbol='NASDAQ:NVDA', side='long', limit_type='market',
        manual_stop_mode='atr_2', limit_px=100, stop_px=96)
    with pytest.raises(HTTPException) as error:
        run(c.app.trading.api_place_limit_stop(request))
    assert error.value.status_code == 409
    c.place.assert_not_awaited()


def test_existing_atr2_order_retains_its_original_multiplier_on_repricing(manual_market):
    c = manual_market
    c.data['bar'].update(low=99, high=101)
    now = datetime.fromtimestamp(c.data['bar']['time'] + 5)
    assert c.app.trading._manual_stop_price(c.data, 'long', 100, 'atr_1', now) == 98
    assert c.app.trading._manual_stop_price(c.data, 'long', 100, 'atr_2', now) == 96
