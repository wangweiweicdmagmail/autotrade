"""Validate Pine EMA evidence and ranking arithmetic; do not calculate EMA."""
import math
from datetime import datetime
from zoneinfo import ZoneInfo


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _two_sigma_facts(points, as_of, opening, direction, *, cash_opening=None):
    by_time = {p[0]: p for p in points if opening <= p[0] and p[0] + 60 <= as_of}
    buckets = {}
    if cash_opening is not None:
        for p in sorted(by_time.values(), key=lambda p: p[0]):
            bucket = p[0] // 300 * 300
            if bucket + 300 <= as_of:
                buckets[bucket] = p
    closes = sorted(buckets.values() if cash_opening is not None else
        (p for p in by_time.values() if (p[0] + 60) % 300 == 0), key=lambda p: p[0])[-10:]
    up = down = 0
    for p in closes:
        end = p[0] // 300 * 300 + 300
        if ((cash_opening is None or end > cash_opening) and any(end - 300 + i * 60 not in by_time for i in range(5))
                or not all(finite(p[i]) for i in (2, 3, 7)) or p[2] <= 0 or p[3] < 0 or p[7] <= 0):
            raise ValueError('2σ次数缺少完整五分钟收盘或当时轨道')
        up += int(p[7] > p[2] + 2 * p[3])
        down += int(p[7] < p[2] - 2 * p[3])
    return dict(two_sigma_count=up if direction == 1 else down if direction == -1 else 0,
        two_sigma_up_count=up, two_sigma_down_count=down, two_sigma_samples=len(closes),
        two_sigma_window_start=closes[0][0] // 300 * 300 if closes else None,
        two_sigma_window_end=closes[-1][0] // 300 * 300 + 300 if closes else None)


def _facts(points, history, as_of, opening, *, version=4, cash_opening=None):
    start = side = last = latest = None
    previous = 0
    completed_ends = sorted({p[0] // 300 * 300 + 300 for p in points}) if version == 4 else []
    completed_index = -1
    for p in points:
        at = p[0] + 60
        if p[0] < opening or at > as_of:
            continue
        ema = next((v for v in reversed(history) if v['known_at'] <= at), None)
        expected = at // 300 * 300
        strict_opening = opening if cash_opening is None else cash_opening
        if ema is None and expected < strict_opening + 300:
            start = side = latest = None
            last = at
            continue
        if ema is None or at > strict_opening and expected >= strict_opening + 300 and ema['known_at'] != expected:
            raise ValueError('EMA9缺少对应已收盘五分钟值')
        if version == 4:
            while completed_index + 1 < len(completed_ends) and completed_ends[completed_index + 1] <= at:
                completed_index += 1
            if completed_index >= 0 and ema['known_at'] < completed_ends[completed_index]:
                raise ValueError('EMA9缺少真实已收盘五分钟组的确认值')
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
        if version == 1:
            position, persistence = 60 * excess / (1 + excess), 40 * minutes / (minutes + 10)
            scores = dict(score=position + persistence,
                score_parts={'position': position, 'persistence': persistence})
        elif version == 2:
            tier = 100 if outer else 0
            position = .5 * excess / (1 + excess) if outer else 50 * abs(z)
            persistence = minutes if outer else 0
            scores = dict(score_version=2, score=tier + position + persistence,
                score_parts={'tier': tier, 'position': position, 'persistence': persistence})
        else:
            scores = {}
        latest = dict(ready=True, **scores,
            ema_vwap_position=z, ema9=ema['value'], ema_bar_time=ema['time'], ema_known_at=ema['known_at'],
            vwap=vwap, sigma=sigma, outer=outer, outside_minutes=minutes, outside_start=start,
            previous_outside_minutes=previous, direction_sign=direction,
            direction_price=p[7], direction_vwap=vwap, bar_time=p[0], confirmed_at=at,
            source='pinets:e9pb', price_source='confirmed_5m_ema9')
        last = at
    if latest is None:
        raise ValueError('EMA9与VWAP标准差未就绪')
    if version >= 3:
        counts = _two_sigma_facts(points, as_of, opening, latest['direction_sign'], cash_opening=cash_opening)
        outer, z = latest['outer'], latest['ema_vwap_position']
        excess = max(abs(z) - 1, 0)
        tier = 100 if outer else 0
        position = .025 * excess / (1 + excess) if outer else 50 * abs(z)
        persistence = latest['outside_minutes'] if outer else 0
        breakout = .05 * counts['two_sigma_count'] if outer else 0
        latest.update(**counts, score_version=version, score=tier + persistence + breakout + position,
            score_parts={'tier': tier, 'position': position, 'persistence': persistence, 'breakout': breakout})
        if version == 4:
            latest.update(ranking_phase='premarket' if as_of <= cash_opening else 'regular', session_start=opening)
    return latest


def _matches(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and _matches(actual[k], v) for k, v in expected.items())
    if type(expected) in (int, float):
        return finite(actual) and math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-9)
    return type(actual) is type(expected) and actual == expected


def validate_ema_vwap(frame, variant):
    score = variant.get('scoring') or {}
    version = score.get('version')
    contract = dict(model=f'ema9_vwap_persistence_5m_v{version}', version=version, source='pinets:e9pb',
        price_source='confirmed_5m_ema9', interval_seconds=60, ema_interval_seconds=300, ema_period=9,
        normalization='(confirmed_5m_ema9-vwap_1m)/sigma_1m', reset='09:30 America/New_York',
        views=['mixed', 'long', 'short'])
    if version == 1:
        contract.update(weights={'position': 60, 'persistence': 40}, time_scale_minutes=10,
            sort='outside_first_score_desc_position_desc_symbol')
    elif version == 2:
        contract.update(score_method='outer_tier_elapsed_minutes_v1', inner_position_scale=50,
            outer_base_score=100, outer_minute_score=1, outer_position_tiebreak_scale=.5,
            sort='outside_first_duration_desc_position_desc_symbol')
    else:
        contract.update(score_method='outer_tier_duration_2sigma_count_v1', inner_position_scale=50,
            outer_base_score=100, outer_minute_score=1, outer_two_sigma_score=.05,
            outer_position_tiebreak_scale=.025, two_sigma_window_bars=10, two_sigma_interval_seconds=300,
            two_sigma_threshold=2, two_sigma_price_source='confirmed_5m_close',
            two_sigma_rails_source='confirmed_1m_at_5m_close', two_sigma_scope='current_regular_session',
            sort='outside_first_duration_desc_2sigma_count_desc_position_desc_symbol')
        if version == 4:
            contract.update(two_sigma_rails_source='last_confirmed_1m_in_5m',
                two_sigma_scope='current_extended_session', reset='04:00 America/New_York')
    if (type(version) is not int or version not in (1, 2, 3, 4)
            or version in (2, 3, 4) and any(k in score for k in ('weights', 'time_scale_minutes'))
            or version in (2, 3, 4) and any(not finite(score.get(k)) for k in (
                'inner_position_scale', 'outer_base_score', 'outer_minute_score', 'outer_position_tiebreak_scale'))
            or version in (3, 4) and any(not finite(score.get(k)) for k in (
                'outer_two_sigma_score', 'two_sigma_window_bars', 'two_sigma_interval_seconds', 'two_sigma_threshold'))
            or any(score.get(k) != v for k, v in contract.items())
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
    cash_opening = int(at.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    opening = cash_opening - 19800 if version == 4 else cash_opening
    waiting = {r['symbol'] for r in pending}
    facts = {}
    for symbol in eligible:
        if symbol in waiting:
            continue
        series = frame['series'][symbol]
        points = series.get('ema_vwap_points') if version == 4 else series['points']
        history = series.get('ema9_5m') or {}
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
        if version == 4:
            if not isinstance(points, list) or any(not isinstance(p, list) or len(p) != 11
                    or not finite(p[0]) or p[0] % 60 or not opening <= p[0] < as_of
                    or not all(finite(p[i]) and p[i] > 0 for i in (4, 5, 6, 7))
                    or not p[6] <= min(p[4], p[7]) <= max(p[4], p[7]) <= p[5] for p in points):
                raise ValueError('EMA9全天确认分钟证据无效')
            by_time = {p[0]: p for p in points}
            if any(by_time.get(p[0]) != p for p in series['points']):
                raise ValueError('EMA9全天证据与同批一分钟数据不一致')
        times = [p[0] for p in points]
        regular_times = [t for t in times if cash_opening <= t < as_of]
        if times != sorted(set(times)) or regular_times != list(range(cash_opening, int(as_of), 60)):
            raise ValueError('EMA9持续时间的分钟序列无效')
        fact = _facts(points, values, as_of, opening, version=version,
                      cash_opening=cash_opening if version == 4 else None)
        if not _matches(series.get('ema_vwap'), fact):
            raise ValueError('EMA9位置、持续时间或评分与确认数据不一致')
        facts[symbol] = fact
    ordered = sorted((s for s, r in facts.items() if r['direction_sign']), key=lambda s: (
        not facts[s]['outer'], -(facts[s]['outside_minutes'] if version >= 2 else facts[s]['score']) if facts[s]['outer'] else 0,
        -facts[s]['two_sigma_count'] if version >= 3 and facts[s]['outer'] else 0,
        -abs(facts[s]['ema_vwap_position']), s))
    for view in ('mixed', 'long', 'short'):
        symbols = [s for s in ordered if view == 'mixed' or facts[s]['direction_sign'] == (1 if view == 'long' else -1)]
        rows = (variant.get('rankings') or {}).get(view, [])
        if ([r.get('symbol') for r in rows] != symbols[:10]
                or (variant.get('rank_positions') or {}).get(view) != {s: i + 1 for i, s in enumerate(symbols)}):
            raise ValueError('EMA9／VWAP须按对应版本的外轨优先规则排序')
        if any(not _matches(row, facts[row['symbol']]) for row in rows):
            raise ValueError('EMA9／VWAP榜单与完整观察证据不一致')
