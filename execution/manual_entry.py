"""Manual order pricing and per-order profit protection; no indicator calculation."""
from domain.contracts import finite_number

PROFIT_BREAKEVEN_KEY = 'manual_profit_breakeven'
MANUAL_ENTRY_TYPES = ('market', 'vwap_limit', 'ema9_limit')


def ema9_limit_reference(data, now):
    """Read the real EMA9 Pine output; never substitute the legacy EMA7 model.

    This is the minute-clocked, forming five-minute EMA, not a reconstruction
    from Quote or the alert's historical first-touch value.
    """
    raw = data.get('e9pb') or {}
    ema, basis, known = (finite_number(raw.get(key))
                         for key in ('ema_9', 'indicator_basis_time', 'indicator_known_at'))
    window = int(now // 300) * 300
    if (ema is None or ema <= 0 or basis is None or basis % 300 != 0
            or known is None or known % 60 != 0 or not basis < known <= basis + 300
            or not 0 <= now - known <= 120
            or not (basis == window or basis + 300 == window and known == window)):
        raise ValueError('五分钟EMA9限价未就绪，请等待最新本地指标')
    price = round(ema, 2)
    if price <= 0:
        raise ValueError('EMA9限价取整后无效')
    return dict(version=1, source='e9pb.ema_9', interval_seconds=300,
                ema9=ema, price=price, indicator_basis_time=basis,
                indicator_known_at=known, indicator_revision=raw.get('indicator_revision'),
                pricing_policy='minute_clocked_ema9_fixed_limit_v1')


def ema9_limit_stop(data, side, reference, now):
    """One confirmed five-minute ATR(14) from the EMA limit, mirrored by side."""
    raw = data.get('e9pb_c') or {}
    atr, stamp = finite_number(raw.get('atr')), finite_number(raw.get('time'))
    if (atr is None or atr <= 0 or stamp != int(now // 300) * 300 - 300
            or stamp != (data.get('bar_c') or {}).get('time')):
        raise ValueError('五分钟确认ATR未就绪，无法计算EMA9限价止损')
    stop = round(reference + (-1 if side == 'long' else 1) * atr, 2)
    if side not in ('long', 'short') or not (0 < stop < reference if side == 'long' else 0 < reference < stop):
        raise ValueError('EMA9限价1×ATR止损取整后无效')
    return stop, atr, stamp


def entry_risk_budget(requested, default):
    """An explicit lower budget must never silently become the default."""
    ceiling = finite_number(default)
    chosen = ceiling if requested is None else finite_number(requested)
    if ceiling is None or ceiling < 1:
        raise ValueError('系统单笔风险预算无效')
    if chosen is None or not 1 <= chosen <= ceiling:
        raise ValueError(f'本次风险金额须为1至{ceiling:g}美元')
    return chosen


def profit_breakeven_due(lot, data, now):
    """Use an actual fill and fresh post-entry quote; historical candle wicks cannot trigger."""
    policy = (lot.get('signal_snapshot') or {}).get(PROFIT_BREAKEVEN_KEY) or {}
    if (policy.get('version') != 1 or policy.get('trigger_r') != 1
            or lot.get('state') != 'ACTIVE' or lot.get('external_managed')
            or lot.get('breakeven_reached') or (lot.get('filled_qty') or 0) <= 0):
        return None
    cost, stop = finite_number(lot.get('avg_fill')), finite_number(lot.get('init_stop_px'))
    side = lot.get('side')
    entry = finite_number(lot.get('entry_broker_time') or lot.get('entry_time'))
    if cost is None or stop is None or cost <= 0 or stop <= 0 or entry is None or entry <= 0:
        return None
    risk = cost - stop if side == 'long' else stop - cost if side == 'short' else 0
    if risk <= 0:
        return None
    bar = data.get('bar') or {}
    price, stamp, observed = (finite_number(bar.get('close')), finite_number(bar.get('time')),
                              finite_number(data.get('price_observed_at')))
    if (price is None or price <= 0 or stamp is None or stamp % 300 != 0
            or not 0 <= now - stamp < 300 or observed is None
            or not max(stamp, entry) <= observed <= now or now - observed > 45):
        return None
    profit = price - cost if side == 'long' else cost - price
    if profit + 1e-8 < risk:
        return None
    return {'trigger': 'manual_profit_1r', 'unrealized_r': profit / risk,
            'initial_risk_per_share': risk, 'price': price, 'price_observed_at': observed,
            'new_stop': round(cost, 2)}


def vwap_limit_price(side, level, vwap, sigma):
    if side not in ('long', 'short') or level not in ('vwap', 'upper' if side == 'long' else 'lower'):
        raise ValueError('做多仅可选VWAP或上轨，做空仅可选VWAP或下轨')
    mid, deviation = finite_number(vwap), finite_number(sigma)
    if mid is None or mid <= 0:
        raise ValueError('确认VWAP中线未就绪')
    if level != 'vwap' and (deviation is None or deviation <= 0):
        raise ValueError('确认VWAP标准差未就绪，不能计算外轨限价')
    price = round(mid + (deviation if level == 'upper' else -deviation if level == 'lower' else 0), 2)
    if price <= 0:
        raise ValueError('VWAP限价取整后无效')
    return price
