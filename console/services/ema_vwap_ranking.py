"""Validate Pine EMA evidence and ranking arithmetic; do not calculate EMA."""
import math
from datetime import datetime
from zoneinfo import ZoneInfo


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _facts(points, history, as_of, opening):
    start = side = last = latest = None
    previous = 0
    for p in points:
        at = p[0] + 60
        if p[0] < opening or at > as_of:
            continue
        ema = next((v for v in reversed(history) if v['known_at'] <= at), None)
        expected = at // 300 * 300
        if ema is None and expected < opening + 300:
            start = side = latest = None
            last = at
            continue
        if ema is None or expected >= opening + 300 and ema['known_at'] != expected:
            raise ValueError('EMA9缺少对应已收盘五分钟值')
        vwap, sigma = p[2], p[3]
        if (not finite(vwap) or not finite(sigma) or vwap <= 0
                or sigma <= max(1e-10, abs(vwap) * 1e-12)):
            start = side = latest = None
            last = at
            continue
        z = (ema['value'] - vwap) / sigma
        direction = 1 if z > 0 else -1 if z < 0 else 0
        outer = abs(z) > 1
        if last is not None and at != last + 60:
            start = side = None
        if outer:
            if start is None or side != direction:
                if start is not None:
                    previous = (last - start) / 60
                start, side = at, direction
        else:
            if start is not None:
                previous = (last - start) / 60
            start = side = None
        minutes = 0 if start is None else (at - start) / 60
        excess = max(abs(z) - 1, 0)
        position, persistence = 60 * excess / (1 + excess), 40 * minutes / (minutes + 10)
        latest = dict(ready=True, score=position + persistence,
            score_parts={'position': position, 'persistence': persistence},
            ema_vwap_position=z, ema9=ema['value'], ema_bar_time=ema['time'], ema_known_at=ema['known_at'],
            vwap=vwap, sigma=sigma, outer=outer, outside_minutes=minutes, outside_start=start,
            previous_outside_minutes=previous, direction_sign=direction,
            direction_price=p[7], direction_vwap=vwap, bar_time=p[0], confirmed_at=at,
            source='pinets:e9pb', price_source='confirmed_5m_ema9')
        last = at
    if latest is None:
        raise ValueError('EMA9与VWAP标准差未就绪')
    return latest


def _matches(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and _matches(actual[k], v) for k, v in expected.items())
    if type(expected) in (int, float):
        return finite(actual) and math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-9)
    return type(actual) is type(expected) and actual == expected


def validate_ema_vwap(frame, variant):
    score = variant.get('scoring') or {}
    contract = dict(model='ema9_vwap_persistence_5m_v1', version=1, source='pinets:e9pb',
        price_source='confirmed_5m_ema9', interval_seconds=60, ema_interval_seconds=300, ema_period=9,
        normalization='(confirmed_5m_ema9-vwap_1m)/sigma_1m', weights={'position': 60, 'persistence': 40},
        time_scale_minutes=10, reset='09:30 America/New_York',
        sort='outside_first_score_desc_position_desc_symbol', views=['mixed', 'long', 'short'])
    if (any(score.get(k) != v for k, v in contract.items()) or type(score.get('version')) is not int
            or score.get('stock_session') not in ('regular', 'extended')
            or score['stock_session'] != (frame.get('scoring') or {}).get('stock_session')):
        raise ValueError('EMA9／VWAP排序参数或版本无效')
    eligible = (frame.get('ranking_cohort') or {}).get('eligible')
    pending = score.get('pending')
    if (not isinstance(eligible, list) or not isinstance(pending, list)
            or any(not isinstance(r, dict) or r.get('symbol') not in eligible for r in pending)
            or len({r['symbol'] for r in pending}) != len(pending)
            or type(score.get('eligible')) is not int or score['eligible'] != len(eligible)
            or type(score.get('ready')) is not int or score['ready'] != len(eligible) - len(pending)):
        raise ValueError('EMA9／VWAP有效股票池不一致')
    as_of = frame['as_of']
    at = datetime.fromtimestamp(as_of - 60, ZoneInfo('America/New_York'))
    opening = int(at.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    waiting = {r['symbol'] for r in pending}
    facts = {}
    for symbol in eligible:
        if symbol in waiting:
            continue
        series = frame['series'][symbol]
        points, history = series['points'], series.get('ema9_5m') or {}
        values = history.get('values')
        if (not points or points[-1][0] != as_of - 60 or series.get('issue')
                or history.get('version') != 1 or history.get('source') != 'pinets:e9pb'
                or history.get('session') != score['stock_session'] or history.get('period') != 9
                or history.get('interval_seconds') != 300 or not finite(history.get('as_of'))
                or history['as_of'] > as_of or history['as_of'] % 300
                or not isinstance(values, list) or not values):
            raise ValueError('EMA9五分钟Pine证据或收盘时刻无效')
        last = None
        for value in values:
            if (not isinstance(value, dict) or not all(finite(value.get(k)) for k in ('time', 'known_at', 'value'))
                    or value['time'] % 300 or value['known_at'] != value['time'] + 300
                    or value['value'] <= 0 or value['known_at'] > history['as_of']
                    or last is not None and value['time'] <= last):
                raise ValueError('EMA9证据包含未来值、重复值或非法价格')
            last = value['time']
        times = [p[0] for p in points]
        regular_times = [t for t in times if opening <= t < as_of]
        if times != sorted(set(times)) or regular_times != list(range(opening, int(as_of), 60)):
            raise ValueError('EMA9持续时间的分钟序列无效')
        fact = _facts(points, values, as_of, opening)
        if not _matches(series.get('ema_vwap'), fact):
            raise ValueError('EMA9位置、持续时间或评分与确认数据不一致')
        facts[symbol] = fact
    ordered = sorted((s for s, r in facts.items() if r['direction_sign']), key=lambda s: (
        not facts[s]['outer'], -facts[s]['score'] if facts[s]['outer'] else 0,
        -abs(facts[s]['ema_vwap_position']), s))
    for view in ('mixed', 'long', 'short'):
        symbols = [s for s in ordered if view == 'mixed' or facts[s]['direction_sign'] == (1 if view == 'long' else -1)]
        rows = (variant.get('rankings') or {}).get(view, [])
        if ([r.get('symbol') for r in rows] != symbols[:10]
                or (variant.get('rank_positions') or {}).get(view) != {s: i + 1 for i, s in enumerate(symbols)}):
            raise ValueError('EMA9／VWAP须按外轨优先及综合分排序')
        if any(not _matches(row, facts[row['symbol']]) for row in rows):
            raise ValueError('EMA9／VWAP榜单与完整观察证据不一致')
