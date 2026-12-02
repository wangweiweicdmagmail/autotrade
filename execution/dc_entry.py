"""Direction for manual orders explicitly originating from the accepted DC board."""
from copy import deepcopy
from domain.contracts import finite_number

POLICY = 'dc_breakout_side_v1'
SOURCE = 'confirmed_dc_breakout_v1'
SCOPE = 'manual_dc_breakout_v1'


def snapshot(frame, market, now, *, view='mixed', base=None, root_guard=None):
    from execution.entry_admission import manual_snapshot, candidate_snapshot
    base = manual_snapshot(market, now) if base is None else base
    root_guard = candidate_snapshot(frame, now, market) if root_guard is None else root_guard
    result = {**base, 'rows': [], 'entry_scope': SCOPE, 'candidate_membership_required': True,
              'entry_policy': POLICY, 'direction_source': SOURCE, 'vwap_direction_required': False,
              'ranking_view': view, 'candidate_sort': 'dc_breakout',
              'ranking_snapshot': frame.get('ranking_snapshot'), 'as_of':frame.get('as_of')}
    variant = (frame.get('sortings') or {}).get('dc_breakout') or {}
    score = variant.get('scoring') or {}
    if view not in ('mixed', 'long', 'short'):
        result.update(ready=False, reason='DC榜视图无效');return result
    if not base.get('ready') or not root_guard.get('ready'):
        result.update(ready=False, reason=base.get('reason') or root_guard.get('reason'));return result
    if score.get('model') != 'dc_breakout_count_position_1m_v3' or score.get('version') != 3 or score.get('pending') != []:
        result.update(ready=False, reason='等待完整的DC突破与位置补位榜单');return result
    prices = {r['symbol']: r for r in base['rows']}
    for ranked in (variant.get('rankings') or {}).get(view, [])[:10]:
        sign = ranked.get('direction_sign')
        if sign not in (-1, 1) or ranked.get('bar_time') != frame['as_of']-60 or ranked.get('confirmed_at') != frame['as_of']:
            continue
        row = prices.get(ranked['symbol'])
        if row is None:
            continue
        row = deepcopy(row)
        fact = {'version': 1, 'source': SOURCE, 'known': True, 'ready': True,
            'direction': sign, 'bar_time': ranked['bar_time'], 'confirmed_at': frame['as_of'],
            'snapshot_id': frame['ranking_snapshot']['id'], 'count': ranked['dc_count'],
            'position': ranked['dc_position'], 'tier': 'breakout' if ranked['dc_count'] else 'position'}
        row.update(rank=ranked['rank'], direction=sign, side='long' if sign==1 else 'short',
            entry_scope=SCOPE, entry_policy=POLICY, direction_source=SOURCE, price_fact=row['direction_fact'],
            direction_fact=fact, direction_ready=True, candidate_sort='dc_breakout',
            entry_allowed=row['direction_fact'].get('ready') is True and row['quote_ready'],
            entry_block_reason=(row['direction_fact'].get('reason') or row['quote_block_reason']),
            ranking_evidence={'candidate_sort':'dc_breakout','ranking_view':view,'model':score['model'],
                              'snapshot_id':fact['snapshot_id'],'dc_count':ranked['dc_count'],'dc_position':ranked['dc_position']})
        result['rows'].append(row)
    return result


def check(snapshot, symbol, side):
    from execution.confirmed_minute import VWAP_SOURCE
    if (snapshot.get('entry_scope') != SCOPE or snapshot.get('candidate_membership_required') is not True
            or snapshot.get('entry_policy') != POLICY or snapshot.get('direction_source') != SOURCE
            or snapshot.get('data_contract_version') != 4 or snapshot.get('candidate_sort') != 'dc_breakout'
            or snapshot.get('vwap_direction_required') is not False):
        return {'ok': False, 'reason': 'DC突破方向准入契约未就绪'}
    if not snapshot.get('ready'):
        return {'ok': False, 'reason': snapshot.get('reason') or 'DC榜未就绪'}
    symbol = symbol.strip().upper()
    rows = [r for r in snapshot['rows'] if r['symbol']==symbol or ':' not in symbol and r['symbol'].rsplit(':',1)[-1]==symbol]
    if len(rows) != 1:
        return {'ok':False,'reason':'标的不在当前所选DC前十榜单'}
    row=rows[0];fact=row.get('direction_fact') or {};price=row.get('price_fact') or {}
    direction=fact.get('direction')
    if (fact.get('source')!=SOURCE or fact.get('version')!=1 or fact.get('ready') is not True
            or fact.get('snapshot_id')!=(snapshot.get('ranking_snapshot') or {}).get('id')
            or direction not in (-1,1) or direction!=row.get('direction')
            or fact.get('confirmed_at')!=snapshot.get('as_of')
            or fact.get('bar_time')!=snapshot.get('as_of',0)-60
            or type(fact.get('count')) is not int or not 0<=fact['count']<=10
            or finite_number(fact.get('position')) is None or abs(fact['position'])>1+1e-7):
        return {'ok':False,'reason':'DC方向与榜单快照不一致'}
    if side!=('long' if direction==1 else 'short') or row.get('side')!=side:
        return {'ok':False,'reason':'DC方向仅可'+('做多' if direction==1 else '做空')}
    if (price.get('source')!=VWAP_SOURCE or price.get('ready') is not True or not row.get('entry_allowed')
            or not row.get('quote_ready')):
        return {'ok':False,'reason':row.get('entry_block_reason') or '等待有效确认行情及新鲜报价'}
    return {'ok':True,'evidence':dict(row,day=snapshot['day'],as_of=snapshot['as_of'])}
