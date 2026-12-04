"""Validate ordering of existing Pine observations; never calculate an indicator."""
import math
from datetime import datetime
from zoneinfo import ZoneInfo


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_boundary(frame, variant):
    score = variant.get('scoring') or {}
    if (score.get('model') != 'opening15_boundary_distance_1m_v1'
            or type(score.get('version')) is not int or score['version'] != 1
            or score.get('interval_seconds') != 60 or score.get('price_source') != 'close'
            or score.get('source') != 'pinets:opening_position' or score.get('opening_window_minutes') != 15
            or score.get('views') != ['mixed'] or score.get('sort') != 'boundary_distance_asc_then_symbol'
            or score.get('normalization') != 'min(abs(close-opening_high),abs(close-opening_low))/(opening_width/2)'
            or score.get('score_unit') != 'opening_range_half_width'
            or score.get('stock_session') not in ('regular', 'extended')
            or score['stock_session'] != (frame.get('scoring') or {}).get('stock_session')):
        raise ValueError('小区间边界排序参数或版本无效')
    eligible = (frame.get('ranking_cohort') or {}).get('eligible')
    pending = score.get('pending')
    if (not isinstance(eligible, list) or not isinstance(pending, list)
            or any(not isinstance(r, dict) or r.get('symbol') not in eligible for r in pending)
            or len({r['symbol'] for r in pending}) != len(pending)
            or type(score.get('eligible')) is not int or score['eligible'] != len(eligible)
            or type(score.get('ready')) is not int or score['ready'] != len(eligible) - len(pending)):
        raise ValueError('小区间边界排序有效股票池不一致')
    as_of = frame['as_of']
    at = datetime.fromtimestamp(as_of - 60, ZoneInfo('America/New_York'))
    opening = int(at.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    waiting = {r['symbol'] for r in pending}
    facts = {}
    for symbol in eligible:
        if symbol in waiting:
            continue
        series = frame['series'].get(symbol) or {}
        raw = series.get('opening_position') or {}
        points = series.get('points') or []
        if not points or points[-1][0] != as_of - 60 or series.get('issue'):
            raise ValueError('小区间边界价格未对齐确认分钟')
        price = points[-1][7]
        high, low, width, mid, x, day_open = (raw.get(k) for k in
            ('opening_high', 'opening_low', 'width', 'midpoint', 'position', 'day_open'))
        if (raw.get('time') != as_of - 60 or raw.get('ready') != 1
                or raw.get('opening_start') != opening or raw.get('range_confirmed_at') != opening + 900
                or raw.get('range_bars') != 15 or as_of < opening + 900
                or not all(finite(v) for v in (price, high, low, width, mid, x, day_open))
                or price <= 0 or not 0 < low < high or not low <= day_open <= high
                or width <= 0 or abs(width - (high - low)) > max(1e-7, width * 1e-9)
                or abs(mid - (high + low) / 2) > 1e-7
                or abs(x - (price - mid) / (width / 2)) > max(1e-6, abs(x) * 1e-8)
                or raw.get('range_position') != x
                or raw.get('direction') != (1 if x > 0 else -1 if x < 0 else 0)):
            raise ValueError('小区间边界参考与Pine输出不一致')
        up, down = abs(price - high), abs(price - low)
        facts[symbol] = {'raw': raw, 'price': price, 'distance': min(up, down) / (width / 2),
                         'price_distance': min(up, down), 'target': high if up <= down else low,
                         'side': 'upper' if up <= down else 'lower'}
    ordered = sorted(facts, key=lambda s: (facts[s]['distance'], s))
    views = variant.get('rankings') or {}
    positions = variant.get('rank_positions') or {}
    if (set(views) != {'mixed', 'long', 'short'} or views['long'] != [] or views['short'] != []
            or [r.get('symbol') for r in views['mixed']] != ordered[:10]
            or positions != {'mixed': {s: i + 1 for i, s in enumerate(ordered)}, 'long': {}, 'short': {}}):
        raise ValueError('小区间边界须按距离统一混合排序')
    for row in views['mixed']:
        fact = facts[row['symbol']]; raw = fact['raw']
        pairs = [('boundary_distance', fact['distance']), ('boundary_price_distance', fact['price_distance']),
                 ('boundary_target', fact['target']), ('boundary_target_side', fact['side']),
                 ('score', -fact['distance']), ('direction_price', fact['price']),
                 ('opening_high', raw['opening_high']), ('opening_low', raw['opening_low']),
                 ('opening_width', raw['width']), ('opening_midpoint', raw['midpoint']),
                 ('opening_position', raw['position']), ('range_position', raw['range_position']),
                 ('direction_sign', raw['direction']), ('opening_start', opening),
                 ('range_confirmed_at', opening + 900), ('bar_time', as_of - 60), ('confirmed_at', as_of),
                 ('source', 'pinets:opening_position'), ('price_source', 'close')]
        if any(row.get(key) != value for key, value in pairs):
            raise ValueError('小区间边界距离、目标价或来源无效')
