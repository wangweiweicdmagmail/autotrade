"""EMA9 manual LMT pricing, fixed one-ATR protection, and final admission isolation."""
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from console.schemas import LimitStopOrderRequest, CandidateOrderOptions
from execution.manual_entry import ema9_limit_reference, ema9_limit_stop, PROFIT_BREAKEVEN_KEY
from execution.manual_direction import snapshot
from execution.entry_admission import check_manual_entry
from .test_manual_market_direction import manual_market
from .test_manual_symbol_entry import minute_data
from .test_candidate_entry_admission import NOW, SYM, market
from .test_risk_exposure import make_mgr
from .conftest import run


def ema_data(now, value=100.234):
    window = int(now // 300) * 300
    return {'e9pb': {'ema_9': value, 'time': window, 'indicator_basis_time': window - 300,
                     'indicator_known_at': window, 'indicator_revision': 17},
            'e9pb_c': {'time': window - 300, 'atr': 2}, 'bar_c': {'time': window - 300}}


def prepare(case):
    now = case.data['bar']['time'] + 5
    case.data.update(price_observed_at=now, **minute_data(now - 5, 1, vwap=99), **ema_data(now))
    case.app.order_mgr.manual_entry_admission = case.app.research.check_manual_entry
    return now


def request(side='long', **overrides):
    return LimitStopOrderRequest(**dict(dict(symbol=SYM, side=side, limit_type='ema9_limit',
        entry_mode='rhythm_atr', market_direction_mode='manual', limit_px=9999, stop_px=1,
        risk_usd=20, manual_stop_mode='vwap_sigma', candidate_order=CandidateOrderOptions()), **overrides))


@pytest.mark.parametrize('side,stop', [('long', 98.23), ('short', 102.23)])
def test_http_uses_real_ema9_and_fixed_confirmed_one_atr_not_client_prices_or_bar_extremes(manual_market, side, stop):
    c = manual_market; now = prepare(c)
    c.data['bar'].update(low=80, high=120)
    c.data['e9'] = {'ema_9': 777}  # The legacy EMA9-named model defaults to EMA7.
    c.data['ts_c']['atr'] = 999
    assert run(c.app.trading.api_place_limit_stop(request(side)))['ok']
    sent = c.place.await_args.kwargs
    assert sent['limit_px'] == 100.23 and sent['stop_px'] == stop
    assert sent['qty'] == 10 and sent['risk_usd'] == 20 and sent['atr_mult'] == 1
    assert sent['entry_order_type'] == 'LMT' and sent['manual_entry']
    proof = sent['signal_snapshot']
    assert proof['manual_stop_mode'] == 'atr_1' and proof['stop_source'] == 'ema9_limit_atr_1'
    assert proof[PROFIT_BREAKEVEN_KEY]['trigger_r'] == 1
    assert 'manual_fill_stop_calibration' not in proof
    ref = proof['rhythm_entry']['ema9_limit_reference']
    assert ref['source'] == 'e9pb.ema_9' and ref['ema9'] == 100.234
    assert ref['indicator_revision'] == 17 and ref['atr_period'] == 14
    assert ref['atr_multiple'] == 1 and ref['stop_price'] == stop
    assert ref['atr_bar_time'] == now - 305
    # A later indicator update cannot mutate the submitted plan or protection.
    c.data['e9pb']['ema_9'] = 102
    assert sent['limit_px'] == 100.23 and ref['ema9'] == 100.234


@pytest.mark.parametrize('fault', ['missing', 'nan', 'future', 'stale', 'window', 'clock', 'atr', 'atr_time', 'bar_c'])
def test_http_never_falls_back_to_market_or_another_indicator(manual_market, fault):
    c = manual_market; now = prepare(c)
    if fault == 'missing': c.data.pop('e9pb')
    elif fault == 'nan': c.data['e9pb']['ema_9'] = float('nan')
    elif fault == 'future': c.data['e9pb']['indicator_known_at'] = now + 55
    elif fault == 'stale': c.data['e9pb']['indicator_known_at'] -= 180
    elif fault == 'window': c.data['e9pb']['indicator_basis_time'] -= 300
    elif fault == 'clock': c.data['e9pb']['indicator_known_at'] += .5
    elif fault == 'atr': c.data['e9pb_c']['atr'] = None
    elif fault == 'atr_time': c.data['e9pb_c']['time'] -= 300
    else: c.data['bar_c']['time'] -= 300
    with pytest.raises(HTTPException, match='EMA9|ATR'):
        run(c.app.trading.api_place_limit_stop(request()))
    c.place.assert_not_awaited()


def test_atr_ema_limit_needs_no_vwap_direction_or_rails(manual_market):
    c = manual_market; prepare(c)
    c.data.pop('rhythm_confirmed_1m', None)
    assert run(c.app.trading.api_place_limit_stop(request('short')))['ok']
    assert c.place.await_args.kwargs['side'] == 'short'


def test_closed_minute_production_path_uses_recent_price_without_waiting_for_quote(manual_market, monkeypatch):
    c = manual_market; now = prepare(c); at = now - 5
    c.data.update(data_mode='closed_minute_v1', minute_confirmed_at=at, quote=None)
    c.data['market_1m']['bar_c'].update(open=99, high=101, low=98, close=100)
    wait = AsyncMock(side_effect=AssertionError('EMA9 manual LMT must not wait for Quote'))
    monkeypatch.setattr(c.app.collector, 'ensure_quote', wait)
    assert run(c.app.trading.api_place_limit_stop(request()))['ok']
    wait.assert_not_awaited()
    sent = c.place.await_args.kwargs
    assert sent['entry_order_type'] == 'LMT' and sent['limit_px'] == 100.23
    assert sent['signal_snapshot']['manual_entry_reference']['source'] == 'minute_close'


def test_model_input_is_read_only_and_valid_in_the_current_forming_window():
    data = ema_data(NOW); window = int(NOW // 300) * 300
    data['e9pb'].update(indicator_basis_time=window, indicator_known_at=window + 60)
    before = deepcopy(data)
    assert ema9_limit_reference(data, window + 61)['price'] == 100.23
    assert data == before
    with pytest.raises(ValueError): ema9_limit_reference(data, window + 181)
    data['e9pb_c']['atr'] = .001
    with pytest.raises(ValueError, match='取整'): ema9_limit_stop(data, 'long', 100, window + 61)


def test_ema_limit_preserves_risk_rejection_and_requires_ordinary_manual_mode(manual_market):
    c = manual_market; prepare(c)
    with pytest.raises(HTTPException, match='仅用于手动入场'):
        run(c.app.trading.api_place_limit_stop(request(entry_mode='default')))
    c.place.assert_not_awaited()
    c.place.return_value = (None, '总风险敞口超限')
    with pytest.raises(HTTPException, match='总风险敞口超限'):
        run(c.app.trading.api_place_limit_stop(request()))


@pytest.mark.parametrize('automatic', [False, True])
def test_final_manager_lmt_has_protection_and_no_strategy_admission_bypass(tmp_path, automatic):
    async def go():
        mgr = make_mgr(tmp_path, dry_run=False)
        mgr._gw.place_limit_with_stop = AsyncMock(return_value={'ok': True, 'entry_order_id': 1, 'stop_order_id': 2})
        mgr._gw.place_market_with_stop = AsyncMock()
        mgr.manual_entry_admission = lambda symbol, side, now: check_manual_entry(snapshot(market(), NOW), symbol, side)
        mgr.entry_admission = lambda *a, **k: {'ok': False, 'reason': 'strategy rejected'}
        lot, error = await mgr.place_limit_stop_lot(SYM, 'short', 10, 100, 102,
            manual_entry=True, limit_type='ema9_limit', entry_order_type='LMT',
            signal_snapshot={'strategy_id': 'ema7'} if automatic else {})
        mgr._gw.place_market_with_stop.assert_not_awaited()
        if automatic:
            assert lot is None and error == 'strategy rejected'
            mgr._gw.place_limit_with_stop.assert_not_awaited()
        else:
            assert lot is not None and lot.entry_order_type == 'LMT', error
            mgr._gw.place_limit_with_stop.assert_awaited_once_with(SYM, 'short', 10, 100, 102)
    run(go())
