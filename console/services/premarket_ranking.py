"""Validate Pine-produced premarket references, not a local indicator calculator."""
import math
from datetime import datetime
from zoneinfo import ZoneInfo

REASONS = {-1: 'premarket_no_bars', -2: 'premarket_zero_width', -3: 'premarket_history_truncated'}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_premarket(frame, variant):
    score = variant.get('scoring') or {}
    if (score.get('model') != 'premarket_midpoint_position_1m_v1' or type(score.get('version')) is not int
            or score['version'] != 1 or score.get('interval_seconds') != 60
            or score.get('source') != 'pinets:premarket_position' or score.get('price_source') != 'close'
            or score.get('window_start') != '04:00' or score.get('window_end') != '09:30'
            or score.get('timezone') != 'America/New_York'
            or score.get('normalization') != '(close-(premarket_high+premarket_low)/2)/((premarket_high-premarket_low)/2)'
            or score.get('sort') != 'abs_position_desc_then_symbol' or score.get('score_unit') != 'premarket_half_width'
            or score.get('views') != ['mixed', 'long', 'short']
            or type(score.get('eligible')) is not int or type(score.get('ready')) is not int
            or score.get('stock_session') not in ('regular', 'extended')
            or score['stock_session'] != frame['scoring'].get('stock_session')
            or not isinstance(score.get('pending'), list) or not isinstance(score.get('excluded'), list)):
        raise ValueError('盘前高低点排序参数或版本无效')
    eligible = (frame.get('ranking_cohort') or {}).get('eligible')
    if not isinstance(eligible, list):
        raise ValueError('盘前排序缺少股票池证据')
    as_of = frame['as_of']
    at = datetime.fromtimestamp(as_of - 60, ZoneInfo('America/New_York'))
    opening = int(at.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    pending = {r.get('symbol') for r in score['pending'] if isinstance(r, dict)}
    if len(pending) != len(score['pending']) or not pending <= set(eligible):
        raise ValueError('盘前排序等待清单无效')
    excluded, facts = [], {}
    for symbol in eligible:
        if symbol in pending:
            continue
        series = frame['series'][symbol]
        raw = series.get('premarket_position') or {}
        if (raw.get('time') != as_of - 60 or raw.get('start') != opening - 330 * 60
                or raw.get('end') != opening or type(raw.get('bars')) is not int or not 0 <= raw['bars'] <= 330):
            raise ValueError('盘前区间不属于当前确认分钟')
        status = raw.get('status')
        if type(status) is int and status in REASONS:
            if (raw.get('ready') != 0 or raw.get('history_ready') != (0 if status == -3 else 1)
                    or status == -1 and raw['bars'] != 0
                    or status == -2 and not (raw['bars'] > 0 and finite(raw.get('high'))
                        and raw['high'] > 0 and raw.get('low') == raw['high'] and raw.get('width') == 0)):
                raise ValueError('盘前区间排除证据无效')
            excluded.append({'symbol': symbol, 'reason': REASONS[status]})
            continue
        high, low, width, mid, x = (raw.get(k) for k in ('high', 'low', 'width', 'midpoint', 'position'))
        close = series['points'][-1][7]
        if (type(status) is not int or status != 1 or raw.get('ready') != 1 or raw.get('history_ready') != 1 or not raw['bars']
                or not all(finite(v) for v in (high, low, width, mid, x, close)) or not 0 < low < high
                or width <= 0 or abs(width - (high - low)) > 1e-7 or abs(mid - (high + low) / 2) > 1e-7
                or abs(x - (close - mid) / (width / 2)) > max(1e-6, abs(x) * 1e-8)
                or raw.get('direction') != (1 if x > 0 else -1 if x < 0 else 0)):
            raise ValueError('盘前归一位置与Pine输出或收盘价不一致')
        facts[symbol] = raw
    excluded.sort(key=lambda r: r['symbol'])
    if (score['excluded'] != excluded or score.get('eligible') != len(eligible) - len(excluded)
            or score.get('ready') != len(facts)):
        raise ValueError('盘前有效股票池或排除清单不一致')
    ranked = sorted((s for s, r in facts.items() if r['direction']), key=lambda s: (-abs(facts[s]['position']), s))
    expected = {'mixed': ranked, 'long': [s for s in ranked if facts[s]['direction'] == 1],
                'short': [s for s in ranked if facts[s]['direction'] == -1]}
    for view, symbols in expected.items():
        rows = (variant.get('rankings') or {}).get(view, [])
        if ([r.get('symbol') for r in rows] != symbols[:10]
                or (variant.get('rank_positions') or {}).get(view) != {s: i + 1 for i, s in enumerate(symbols)}):
            raise ValueError('盘前排序与完整Pine位置不一致')
        for row in rows:
            raw = facts[row['symbol']]
            pairs = [('premarket_position', 'position'), ('premarket_high', 'high'), ('premarket_low', 'low'),
                     ('premarket_width', 'width'), ('premarket_midpoint', 'midpoint'), ('premarket_bars', 'bars'),
                     ('premarket_start', 'start'), ('premarket_end', 'end'), ('direction_sign', 'direction')]
            if (any(row.get(a) != raw[b] for a, b in pairs) or row.get('score') != abs(raw['position'])
                    or row.get('direction_price') != frame['series'][row['symbol']]['points'][-1][7]
                    or row.get('bar_time') != as_of - 60 or row.get('confirmed_at') != as_of
                    or row.get('opening_start') != opening or row.get('source') != 'pinets:premarket_position'):
                raise ValueError('盘前榜单价格或确认时刻无效')
    return {r['symbol'] for r in excluded}
