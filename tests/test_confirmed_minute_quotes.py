"""Confirmed candles and demand quotes have independent freshness clocks."""
from copy import deepcopy
import pytest

from execution.confirmed_minute import observation
from execution.entry_admission import quote_entry_state, quote_subscription_state

STAMP = 1800000000
NOW = STAMP + 5


def market_data():
    return {'data_mode':'closed_minute_v1','minute_confirmed_at':STAMP,
        'bar':{'time':STAMP,'open':100,'high':101,'low':99,'close':100},
        'price_observed_at':NOW-1,
        'quote':{'contract':1,'symbol':'NASDAQ:NVDA','price':100,'price_time':NOW-1,'observed_at':NOW,'update_mode':'streaming'},
        'rhythm_price_1m':{'bar':{'time':STAMP-60,'close':100},'price_observed_at':None},
        'rhythm_confirmed_1m':{'version':1,'time':STAMP-60,'interval_seconds':60,
            'comparison_bars':4,'session':'extended','close':100,'vwap':99,'sigma':1,
            'ema3':100,'td_count':3,'issue':None,'received_at':STAMP-.1,
            'computed_at':STAMP+.1,'published_at':STAMP+.2}}


@pytest.mark.parametrize('require_td',[True,False])
def test_closed_confirmation_does_not_depend_on_the_retired_forming_quote_field(require_td):
    data=market_data()
    fact=observation(data,NOW,require_td=require_td)
    assert fact['ready'],fact
    assert fact['input_contract']=='closed_minute_v1'
    assert fact['observed_at'] is None
    assert quote_entry_state(data,NOW)['quote_ready']


def test_missing_quote_blocks_entry_but_does_not_make_a_valid_candle_stale():
    data=market_data();data.update(quote=None,price_observed_at=None)
    assert observation(data,NOW,require_td=False)['ready']
    result=quote_entry_state(data,NOW)
    assert not result['quote_ready']
    assert 'Quote' in result['quote_block_reason']


@pytest.mark.parametrize('fault',['expired','watermark','gap','future_publication'])
def test_fresh_quote_cannot_hide_a_bad_or_old_confirmation(fault):
    data=market_data();now=NOW
    if fault=='expired':now=STAMP+91
    elif fault=='watermark':data['minute_confirmed_at']-=60
    elif fault=='gap':data['rhythm_confirmed_1m']['issue']='minute_gap'
    else:data['rhythm_confirmed_1m']['published_at']=NOW+1
    data.update(price_observed_at=now,quote={'contract':1,'price':100,'price_time':now,'observed_at':now})
    assert not observation(data,now,require_td=False)['ready']


@pytest.mark.parametrize('fault',['missing','old','future','delayed'])
def test_a_minute_heartbeat_cannot_impersonate_a_quote(fault):
    data=market_data()
    if fault=='missing':data.pop('quote')
    elif fault=='old':data['price_observed_at']=NOW-16;data['quote']['price_time']=NOW-16
    elif fault=='future':data['quote']['observed_at']=NOW+1
    else:data['quote']['update_mode']='delayed_streaming_900'
    assert observation(data,NOW,require_td=False)['ready']
    assert not quote_entry_state(data,NOW)['quote_ready']


@pytest.mark.parametrize('fault',['missing_bar','old_bar','watermark','gap','different_bar_price'])
def test_quote_check_uses_only_quote_not_candle_or_direction_filters(fault):
    data=market_data()
    if fault=='missing_bar':data.pop('bar')
    elif fault=='old_bar':data['bar']['time']-=300
    elif fault=='watermark':data['minute_confirmed_at']-=60
    elif fault=='gap':data['rhythm_confirmed_1m']['issue']='minute_gap'
    else:data['bar']['close']=99
    assert quote_entry_state(data,NOW,'NASDAQ:NVDA')['quote_ready']


def test_subscription_can_be_ready_with_old_last_trade_and_live_bid_ask_without_allowing_old_execution_price():
    data=market_data();data['quote']=None
    data['quote_status']={'symbols':['NASDAQ:NVDA']}
    data['quote_display']={'contract':1,'symbol':'NASDAQ:NVDA','observed_at':NOW,
        'last_price':100,'last_price_time':NOW-30,'bid':99.9,'ask':100.1}
    assert quote_subscription_state(data,NOW,'NASDAQ:NVDA')['quote_subscription_ready']
    assert not quote_entry_state(data,NOW,'NASDAQ:NVDA')['quote_ready']
    data['quote_status']['symbols']=[]
    assert not quote_subscription_state(data,NOW,'NASDAQ:NVDA')['quote_subscription_ready']
    data['quote_status']['symbols']=['NASDAQ:NVDA']
    assert not quote_subscription_state(data,NOW,'NASDAQ:AAPL')['quote_subscription_ready']


def test_legacy_feed_still_requires_its_original_realtime_minute_quote():
    data=market_data();data.pop('data_mode')
    assert not observation(data,NOW,require_td=False)['ready']
    data['rhythm_price_1m']={'bar':{'time':STAMP,'close':100},'price_observed_at':NOW}
    assert observation(data,NOW,require_td=False)['ready']
