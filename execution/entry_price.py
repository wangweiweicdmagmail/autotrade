"""Recent manual sizing references; no indicator or automatic signal calculation."""
import math
from domain.contracts import finite_number

MAX_AGE = 60
POLICY = 'manual_recent_price_60s_v1'
CALIBRATION = 'manual_fill_stop_calibration'


def reference(data, symbol, now):
    data = data if isinstance(data, dict) else {}
    choices = []
    for q in (data.get('quote'), data.get('quote_display')):
        if not isinstance(q, dict) or q.get('contract') != 1 or q.get('symbol') != symbol:
            continue
        received = finite_number(q.get('observed_at'))
        if received is None or received > now or str(q.get('update_mode', '')).startswith('delayed'):
            continue
        for price_key, time_key in (('price', 'price_time'), ('last_price', 'last_price_time')):
            price, stamp = finite_number(q.get(price_key)), finite_number(q.get(time_key))
            if price and price > 0 and stamp and 0 < stamp <= received and 0 <= now-stamp <= MAX_AGE:
                choices.append(dict(price=price, at=stamp, source='quote', observed_at=received))
    minute = data.get('minute_price') or {}
    if (minute.get('contract') == 1 and minute.get('symbol') == symbol
            and minute.get('source') == 'tv_1m_update'):
        stamp, bar_time, price = (finite_number(minute.get(k)) for k in ('observed_at', 'time', 'close'))
        o,h,l = (finite_number(minute.get(k)) for k in ('open','high','low'))
        if (stamp and bar_time and price and price > 0 and bar_time % 60 == 0
                and None not in (o,h,l) and 0 < l <= min(o,price) <= max(o,price) <= h
                and bar_time <= stamp < bar_time+60 and 0 <= now-stamp <= MAX_AGE):
            choices.append(dict(price=price, at=stamp, source='minute_update', observed_at=stamp, bar=minute))
    closed = (data.get('market_1m') or {}).get('bar_c') or {}
    bar_time, price, cutoff = (finite_number(closed.get('time')), finite_number(closed.get('close')),
                               finite_number(data.get('minute_confirmed_at')))
    if (data.get('data_mode') == 'closed_minute_v1' and bar_time and price and price > 0
            and bar_time % 60 == 0 and cutoff == bar_time+60 and 0 <= now-cutoff <= MAX_AGE):
        choices.append(dict(price=price, at=cutoff, source='minute_close', observed_at=cutoff, bar=closed))
    if not choices:
        return {'version': 1, 'policy': POLICY, 'symbol': symbol, 'ready': False,
                'reason': '最近60秒没有可用价格参考', 'max_age_seconds': MAX_AGE}
    # Prefer the newest real observation; never renew it from a UI/read timer.
    latest = max(choices, key=lambda x: (x['at'], x['source'] == 'quote'))
    return {'version': 1, 'policy': POLICY, 'symbol': symbol, 'ready': True,
            'max_age_seconds': MAX_AGE, **latest}


def state(data, symbol, now):
    if data.get('data_mode') != 'closed_minute_v1':
        from execution.entry_admission import quote_entry_state
        return quote_entry_state(data, now, symbol)
    ref = reference(data, symbol, now)
    return {'quote_price': ref.get('price'), 'quote_ready': ref['ready'],
            'quote_bar_time': math.floor(ref['at']/300)*300 if ref['ready'] else None,
            'quote_observed_at': ref.get('at'), 'quote_block_reason': ref.get('reason', ''),
            'entry_reference': ref, 'entry_price_policy': POLICY}


def pricing_view(data, symbol, now):
    ref = reference(data, symbol, now)
    if not ref['ready']:
        return data
    current = math.floor(now/300)*300
    old = data.get('bar') or {}
    source = old if old.get('time') == current else ref.get('bar') or {}
    o,h,l,c = [finite_number(source.get(k)) for k in ('open','high','low','close')]
    extremes = None not in (o,h,l,c) and 0 < l <= min(o,c) <= max(o,c) <= h
    prices = [finite_number(source.get(k)) for k in ('open', 'high', 'low')]
    values = [p for p in prices if p is not None and p > 0] + [ref['price']]
    bar = dict(time=current, open=values[0], high=max(values), low=min(values), close=ref['price'],
               candle_extremes_valid=old.get('time') == current and old.get('candle_extremes_valid') is not False,
               manual_reference_view=True, manual_extremes_valid=bool(extremes))
    return {**data, 'bar': bar, 'manual_reference': ref, 'price_observed_at': ref['at']}


def calibration_target(lot):
    policy = lot.signal_snapshot.get(CALIBRATION) or {}
    distance = finite_number(policy.get('risk_distance'))
    cost = finite_number(lot.avg_fill)
    if (policy.get('version') != 1 or policy.get('state') == 'unconfirmed'
            or lot.entry_order_type != 'MKT' or lot.limit_type != 'market'
            or lot.signal_snapshot.get('strategy_id') or lot.external_managed
            or lot.state not in ('PENDING', 'ACTIVE') or lot.filled_qty <= 0
            or distance is None or distance <= 0 or cost is None or cost <= 0):
        return None
    sign = 1 if lot.side == 'long' else -1 if lot.side == 'short' else 0
    if not sign:
        return None
    raw = cost-sign*distance
    # Round toward cost, so cent rounding cannot enlarge the fixed risk distance.
    target = (math.ceil(raw*100-1e-8) if sign == 1 else math.floor(raw*100+1e-8))/100
    target = max(lot.stop_px, target) if sign == 1 else min(lot.stop_px, target)
    return target if target > 0 else None
