"""Validate the versioned session-range switch, never calculate an indicator."""
from datetime import datetime
from zoneinfo import ZoneInfo
from .premarket_ranking import finite, validate_premarket

MODEL = 'session_range_midpoint_v8'


def cycle_at(stamp):
    at = datetime.fromtimestamp(stamp - 60, ZoneInfo('America/New_York'))
    opening = int(at.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    pre = at.hour * 60 + at.minute < 570
    return dict(version=1, publication_seconds=300, input_seconds=60,
        reference_kind='premarket' if stamp < opening + 900 else 'opening15',
        reference_status='forming' if stamp < opening else 'locked_premarket' if stamp < opening + 900 else 'locked_opening15',
        switch_at=opening + 900, phase='premarket' if pre else 'regular',
        active_sortings=['premarket_position', 'ema_vwap'] if pre else
            ['st_consistency', 'dc_breakout', 'premarket_position', 'ema_vwap'] if stamp < opening + 900 else
            ['st_consistency', 'dc_breakout', 'premarket_position', 'opening_boundary', 'ema_vwap'])


def validate_session_range(frame):
    score = frame['scoring']; stamp = frame['as_of']; cycle = cycle_at(stamp)
    contract = dict(model=MODEL, version=8, interval_seconds=60, publication_seconds=300,
        price_source='close', source='pinets:session_range',
        normalization='(close-reference_midpoint)/(reference_width/2)', score_unit='reference_half_width',
        sort='abs_position_desc_then_symbol', views=['mixed', 'long', 'short'],
        reference_policy='premarket_until_0945_then_opening15', opening_window_minutes=15)
    legacy = dict(cycle, active_sortings=['premarket_position']) if cycle['phase'] == 'premarket' else cycle
    if (any(score.get(k) != v for k, v in contract.items()) or type(score.get('version')) is not int
            or stamp % 300 or frame.get('ranking_cycle') not in (cycle, legacy)
            or (frame.get('ranking_session') or {}).get('phase') != cycle['phase']):
        raise ValueError('区间切换或五分钟榜单契约无效')
    if set(frame.get('sortings') or {}) != set(frame['ranking_cycle']['active_sortings']):
        raise ValueError('当前交易阶段的榜单集合未齐备')
    pending = score.get('pending'); excluded = score.get('excluded')
    if not isinstance(pending, list) or not isinstance(excluded, list):
        raise ValueError('区间榜等待或排除清单无效')
    waiting = {r.get('symbol') for r in pending if isinstance(r, dict)}
    omitted = {r.get('symbol') for r in excluded if isinstance(r, dict)}
    if cycle['reference_kind'] == 'premarket':
        pm = dict(score, model='premarket_midpoint_position_1m_v1', version=1,
            source='pinets:premarket_position', window_start='04:00', window_end='09:30', timezone='America/New_York',
            normalization='(close-(premarket_high+premarket_low)/2)/((premarket_high-premarket_low)/2)',
            score_unit='premarket_half_width')
        validate_premarket(frame, dict(frame, scoring=pm))
    elif excluded:
        raise ValueError('开盘小区间不得沿用盘前参考排除')
    opening = cycle['switch_at'] - 900
    facts = {}
    for symbol in (frame.get('ranking_cohort') or {}).get('eligible', []):
        if symbol in waiting or symbol in omitted:
            continue
        series = frame['series'][symbol]; points = series['points']
        raw = series.get('premarket_position' if cycle['reference_kind'] == 'premarket' else 'opening_position') or {}
        pm = cycle['reference_kind'] == 'premarket'
        high, low, width, mid, x = [raw.get(k) for k in
            (('high', 'low', 'width', 'midpoint', 'position') if pm else
             ('opening_high', 'opening_low', 'width', 'midpoint', 'position'))]
        if (not points or points[-1][0] != stamp - 60 or series.get('issue')
                or raw.get('time') != stamp - 60 or raw.get('ready') != 1
                or not all(finite(v) for v in (high, low, width, mid, x)) or not 0 < low < high
                or abs(width - high + low) > 1e-7 or abs(mid - (high + low) / 2) > 1e-7
                or abs(x - (points[-1][7] - mid) / (width / 2)) > max(1e-6, abs(x) * 1e-8)
                or raw.get('direction') != (1 if x > 0 else -1 if x < 0 else 0)):
            raise ValueError('当前参考区间与确认Pine输出不一致')
        if not pm and (raw.get('opening_start') != opening or raw.get('range_confirmed_at') != opening + 900
                or raw.get('range_bars') != 15 or raw.get('range_position') != x
                or not finite(raw.get('day_open')) or not low <= raw['day_open'] <= high):
            raise ValueError('十五分钟小区间尚未完整确认')
        if pm and raw['bars'] > min(330, (stamp - (opening - 19800)) / 60):
            raise ValueError('盘前区间根数包含未来分钟')
        facts[symbol] = dict(ready=True, score=abs(x), opening_position=x, range_position=x,
            reference_kind=cycle['reference_kind'], reference_status=cycle['reference_status'],
            reference_high=high, reference_low=low, reference_width=width, reference_midpoint=mid,
            reference_start=opening - 19800 if pm else opening,
            reference_end=min(stamp, opening) if pm else opening + 900,
            reference_bars=raw['bars'] if pm else 15, source='pinets:premarket_position' if pm else 'pinets:opening_position',
            direction_sign=raw['direction'], direction_price=points[-1][7], direction_vwap=points[-1][2],
            bar_time=stamp - 60, confirmed_at=stamp, price_source='close')
    ordered = sorted((s for s, r in facts.items() if r['direction_sign']), key=lambda s: (-facts[s]['score'], s))
    for view in ('mixed', 'long', 'short'):
        members = [s for s in ordered if view == 'mixed' or facts[s]['direction_sign'] == (1 if view == 'long' else -1)]
        rows = frame['rankings'][view]
        if ([r['symbol'] for r in rows] != members[:10]
                or frame['rank_positions'][view] != {s: i + 1 for i, s in enumerate(members)}
                or any(any(r.get(k) != v for k, v in facts[r['symbol']].items()) for r in rows)):
            raise ValueError('区间来源、位置或完整排名不一致')
