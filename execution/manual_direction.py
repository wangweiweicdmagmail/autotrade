"""User-selected ordinary manual direction; indicator direction is advice only."""
from datetime import datetime
from zoneinfo import ZoneInfo

import config

POLICY = 'manual_user_side_v1'
SOURCE = 'user_selected_v1'
VERSION = 5


def snapshot(market, now, *, base=None, recommendations=None):
    from execution.entry_admission import manual_snapshot
    base = manual_snapshot(market, now) if base is None else base
    at = datetime.fromtimestamp(now, ZoneInfo('America/New_York'))
    minute = at.hour * 60 + at.minute
    reason = ('手动入场仅限当日常规盘' if at.weekday() >= 5 or not 570 <= minute < 960 else
              '开盘前15分钟不开仓，09:45起允许新开仓' if not config.OPENING_15M_ENTRY_ENABLED and minute < 585 else '')
    advice = {r['symbol']: r for r in (recommendations or {}).get('rows', [])} if (recommendations or {}).get('ready') else {}
    rows = []
    for row in base['rows']:
        candidate = advice.get(row['symbol'], row)
        fact = candidate.get('direction_fact') or {}
        sign = candidate.get('direction') if fact.get('ready') is True else 0
        side = 'long' if sign == 1 else 'short' if sign == -1 else None
        rows.append({**row, 'entry_policy': POLICY, 'direction_source': SOURCE,
            'recommended_side': side, 'recommended_direction': sign if side else 0,
            'recommendation_source': fact.get('source'), 'recommendation_fact': fact,
            'side': side, 'entry_allowed': row['quote_ready'],
            'entry_block_reason': row.get('quote_block_reason', '')})
    return {**base, 'ready': not reason, 'reason': reason, 'rows': rows,
            'data_contract_version': VERSION, 'entry_policy': POLICY, 'direction_source': SOURCE,
            'user_direction_allowed': True, 'vwap_direction_required': False}


def check(snapshot, symbol, side):
    from execution.entry_admission import MANUAL_SCOPE
    if (snapshot.get('data_contract_version') != VERSION or snapshot.get('entry_policy') != POLICY
            or snapshot.get('direction_source') != SOURCE or snapshot.get('user_direction_allowed') is not True
            or snapshot.get('entry_scope') != MANUAL_SCOPE or snapshot.get('candidate_membership_required') is not False):
        return {'ok': False, 'reason': '手动方向准入契约未就绪，请刷新控制台'}
    if side not in ('long', 'short'):
        return {'ok': False, 'reason': '请选择做多或做空'}
    if not snapshot.get('ready'):
        return {'ok': False, 'reason': snapshot.get('reason') or '手动入场未就绪'}
    symbol = symbol.strip().upper()
    rows = [r for r in snapshot['rows'] if r['symbol'] == symbol or ':' not in symbol and r['symbol'].rsplit(':', 1)[-1] == symbol]
    if len(rows) != 1:
        return {'ok': False, 'reason': '本标的没有可用的本地行情，未自动新增订阅'}
    row = rows[0]
    if not row.get('entry_allowed') or not row.get('quote_ready'):
        return {'ok': False, 'reason': row.get('entry_block_reason') or '等待最近60秒的有效价格参考'}
    return {'ok': True, 'evidence': {**row, 'day': snapshot['day'], 'as_of': snapshot['as_of'],
        'side': side, 'direction': 1 if side == 'long' else -1, 'direction_selection': 'user',
        'selected_side': side}}
