"""Read-only strategy monitor. Never subscribes, recalculates Pine or trades."""
import math
import time

from domain.contracts import finite_number as number


def strategy_quote_status(symbol, data, model, selected_direction=None, now=None):
    now = time.time() if now is None else now
    quote = data.get('quote') or {}
    display = data.get('quote_display') or quote
    price, stamp, received = (number(quote.get(key))
                              for key in ('price', 'price_time', 'observed_at'))
    delayed = str(display.get('update_mode', '')).startswith('delayed')
    ready = bool(quote.get('contract') == 1 and quote.get('symbol') == symbol
                 and price is not None and price > 0 and stamp is not None
                 and received is not None and 0 < stamp <= received <= now
                 and now-stamp <= 15 and not delayed)
    last_price = number(display.get('last_price')) or number(display.get('price'))
    last_time = number(display.get('last_price_time')) or number(display.get('price_time'))
    valid_last = (display.get('contract') == 1 and display.get('symbol') == symbol
                  and last_price is not None and last_price > 0
                  and last_time is not None and 0 < last_time <= now)
    subscribed = symbol in (data.get('quote_status') or {}).get('symbols', [])
    state = ('ready' if ready else 'delayed' if delayed else
             'stale' if valid_last and now-last_time > 15 else 'waiting')
    result = dict(version=1, state=state, subscribed=subscribed,
                  price=price if ready else None, price_time=stamp if ready else None,
                  last_price=last_price if valid_last else None,
                  last_price_time=last_time if valid_last else None,
                  target_price=None, planned_stop_price=None, risk_distance=None,
                  distance_r=None, distance_price=None, plan_ready=False,
                  direction=0)
    if data.get('data_mode') != 'closed_minute_v1' or not model.quote_trigger:
        return result
    raw = data.get(model.realtime_key) or {}
    output = model.decode(raw, selected_direction=selected_direction)
    direction = selected_direction if selected_direction in (1, -1) else output.direction
    target = number(raw.get('quote_touch_price'))
    basis = number(raw.get('indicator_basis_time', raw.get('time')))
    known = number(raw.get('indicator_known_at', basis))
    interval = model.interval_seconds
    window = math.floor((stamp if ready else now)/interval)*interval
    same_window = basis is not None and (math.floor(basis/interval)*interval == window or basis+interval == window)
    result.update(direction=direction, indicator_basis_time=basis, indicator_known_at=known,
                  target_price=target if target is not None and target > 0 else None)
    if (direction not in (1, -1) or output.direction != direction
            or target is None or target <= 0 or not same_window
            or known is None or known > now
            or raw.get('quote_long_ready' if direction == 1 else 'quote_short_ready') != 1):
        return result
    stop = output.long_stop if direction == 1 else output.short_stop
    if stop is None or stop <= 0:
        return result
    if model.quote_trigger.get('reanchor_stops'):
        # Same fixed Pine-exported stop distance as quote_execution.js, shown
        # at the target, rather than at the latest observed trade price.
        entry = output.entry_price
        if entry is None or entry <= 0 or (entry-stop)*direction <= 0:
            return result
        tick = number(data.get('price_tick_size')) or .01
        if tick <= 0:
            return result
        stop = math.floor((target-(entry-stop))/tick+.5)*tick
    risk = (target-stop)*direction
    if risk <= 0 or stop <= 0:
        return result
    distance = (price-target)*direction if ready else None
    result.update(plan_ready=True, planned_stop_price=stop, risk_distance=risk,
                  plan_valid_until=window+interval,
                  distance_price=distance, distance_r=distance/risk if distance is not None else None)
    return result
