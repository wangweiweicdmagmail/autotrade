"""Closed-minute/Quote separation; no network, broker or production data."""
from types import SimpleNamespace
from engine.quote_feed import QuoteFeed, sync_quote_owners
from engine.realtime_collector import RealtimeCollector
from .conftest import run

SYMBOL='NASDAQ:QQQ'
NOW=1800000010


def fixture():
    commands=[]
    collector=SimpleNamespace(symbols=[SYMBOL],market_data_mode='closed_minute_v1',
                              _send_control=commands.append)
    feed=QuoteFeed(collector)
    collector.quotes=feed
    return collector,feed,commands


def quote(**changes):
    return dict(type='quote',contract=1,symbol=SYMBOL,source='test',sequence=1,
                price=100,price_time=NOW-1,observed_at=NOW,**changes)


def test_quote_source_time_not_receipt_controls_freshness_and_duplicate_rejection():
    _,feed,_=fixture()
    assert feed.accept(quote(),NOW)
    assert not feed.accept(quote(),NOW)
    assert feed.fresh(SYMBOL,NOW+14)
    assert feed.fresh(SYMBOL,NOW+15) is None
    stale=quote();stale.update(sequence=2,price_time=NOW-50)
    assert not feed.accept(stale,NOW)


def test_quote_overlay_does_not_change_confirmations_or_indicator_values():
    _,feed,_=fixture()
    data={SYMBOL:{'data_mode':'closed_minute_v1','bar':{'time':1800000000,'open':99,'high':101,'low':98,'close':99},
                  'bar_c':{'time':1799999700,'close':97},'e9pb':{'ema_9':99,'entry_signal':1}}}
    absent=feed.overlay(data,NOW)
    assert absent[SYMBOL]['price_observed_at'] is None
    assert absent[SYMBOL]['e9pb']['entry_signal']==0
    feed.accept(quote(),NOW)
    live=feed.overlay(data,NOW)
    assert live[SYMBOL]['bar']['close']==100
    assert live[SYMBOL]['bar_c']==data[SYMBOL]['bar_c']
    assert live[SYMBOL]['e9pb']['ema_9']==99
    assert data[SYMBOL]['bar']['close']==99


def test_demand_renewal_is_bounded_and_distinct_owners_are_independent():
    _,feed,commands=fixture()
    feed.request(SYMBOL,'card',30,NOW)
    feed.request(SYMBOL,'card',30,NOW+1)
    feed.request(SYMBOL,'holding',30,NOW+1)
    assert len(commands)==2
    feed.request(SYMBOL,'card',0,NOW+2)
    assert (SYMBOL,'holding') in feed.leases


def test_quote_unavailable_never_submits_or_treats_a_closed_price_as_live():
    _,feed,commands=fixture()
    try:
        run(feed.ensure(SYMBOL,timeout=.001))
    except ValueError as error:
        assert '未发送订单' in str(error)
    else:
        raise AssertionError('missing quote accepted')
    assert commands[0]['type']=='quote_lease'


def test_display_bid_ask_survives_stale_trade_without_making_it_executable():
    _,feed,_=fixture()
    row=quote();row.update(price=None,price_time=None,last_price=100,
        last_price_time=NOW-30,bid=99.9,ask=100.1,
        bid_observed_at=NOW,ask_observed_at=NOW)
    assert not feed.accept(row,NOW)
    assert feed.fresh(SYMBOL,NOW) is None
    market={SYMBOL:{'data_mode':'closed_minute_v1','bar':{'close':90}}}
    view=feed.overlay(market,NOW)[SYMBOL]
    assert view['quote'] is None
    assert view['bar']['close']==90
    assert view['price_observed_at'] is None
    assert view['quote_display']['display_only'] is True
    assert view['quote_display']['bid']==99.9
    assert view['quote_display']['last_price_time']==NOW-30
    # Old sequences cannot roll the display back; release clears all prices.
    old=dict(row,bid=1)
    assert not feed.accept(old,NOW)
    assert feed.display_rows[SYMBOL]['bid']==99.9
    assert feed.accept(dict(type='quote_reset',contract=1,symbol=SYMBOL,source='test'),NOW)
    assert feed.overlay(market,NOW)[SYMBOL]['quote_display'] is None


def test_delayed_display_quotes_and_clear_do_not_leave_executable_or_old_prices():
    _,feed,_=fixture()
    row=quote();row.update(update_mode='delayed_streaming_900',bid=99,ask=101)
    assert not feed.accept(row,NOW)
    assert feed.display_rows[SYMBOL]['bid']==99
    assert feed.fresh(SYMBOL,NOW) is None
    feed.clear()
    assert not feed.display_rows


def test_older_trade_or_bid_only_packet_cannot_roll_the_display_back_to_yesterdays_close():
    _,feed,_=fixture()
    assert feed.accept(quote(price_field='rtc'),NOW)
    stale=quote();stale.update(sequence=2,price=90,price_time=NOW-86400,
        last_price=90,last_price_time=NOW-86400,last_price_field='lp',bid=99.9,ask=100.1)
    assert not feed.accept(stale,NOW)
    shown=feed.display_rows[SYMBOL]
    assert shown['last_price']==100 and shown['last_price_time']==NOW-1
    assert shown['last_price_field']=='rtc' and shown['bid']==99.9
    # Keep the correct last trade as a reference, never give it a new source time.
    patch=quote();patch.update(sequence=3,price=None,price_time=None,bid=99.8,ask=100.2)
    assert not feed.accept(patch,NOW+30)
    assert feed.display_rows[SYMBOL]['last_price']==100
    assert feed.display_rows[SYMBOL]['last_price_time']==NOW-1
    assert feed.fresh(SYMBOL,NOW+30) is None
    correction=quote();correction.update(sequence=4,price=101,price_time=NOW+30,observed_at=NOW+30)
    assert feed.accept(correction,NOW+30)
    assert feed.display_rows[SYMBOL]['last_price']==101


def test_minute_health_uses_the_minute_watermark_without_renewing_source_quote_time():
    c=RealtimeCollector([SYMBOL]);c._running=True
    c._accept_tick({'type':'tick','data_mode':'closed_minute_v1','symbols':{SYMBOL:{
        'data_mode':'closed_minute_v1','minute_confirmed_at':NOW-50,
        'bar':{'time':1800000000,'close':100}}}},now=NOW)
    assert not c.data_health(NOW,trading=True)['stale']
    assert c.latest()[SYMBOL]['price_observed_at'] is None
    assert 'closed_minute_stale' in c.data_health(NOW+41,trading=True)['reason']


def test_active_order_and_strategy_keep_quote_until_the_last_owner_is_released():
    c,feed,commands=fixture()
    manager=SimpleNamespace(list_lots=lambda **_: [{'symbol':SYMBOL,'state':'ACTIVE'}])
    context=SimpleNamespace(collector=c,order_mgr=manager,auto_service=SimpleNamespace(engines=lambda:[]))
    sync_quote_owners(context)
    assert commands[-1]['owner']=='execution'
    manager.list_lots=lambda **_: []
    sync_quote_owners(context)
    assert commands[-1]['ttl']==0


def test_waiting_strategy_retains_quote_after_card_closes_and_filled_position_takes_over():
    c,feed,commands=fixture()
    rows=[]
    engine=SimpleNamespace(enabled=True,instances=lambda:[dict(symbol=SYMBOL,state='WATCHING',enabled=True)])
    manager=SimpleNamespace(list_lots=lambda **_:rows)
    context=SimpleNamespace(collector=c,order_mgr=manager,
                            auto_service=SimpleNamespace(engines=lambda:[engine]))
    feed.request(SYMBOL,'card',30)
    sync_quote_owners(context)
    feed.request(SYMBOL,'card',0)
    assert (SYMBOL,'execution') in feed.leases
    engine.enabled=False
    rows.append(dict(symbol=SYMBOL,state='ACTIVE'))
    sync_quote_owners(context)
    assert (SYMBOL,'execution') in feed.leases
    rows.clear();sync_quote_owners(context)
    assert commands[-1]==dict(type='quote_lease',symbol=SYMBOL,owner='execution',ttl=0)
