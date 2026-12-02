"""User-confirmed local record reconciliation. This module has no broker write APIs."""
import asyncio
from contextlib import AsyncExitStack
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import time
from zoneinfo import ZoneInfo

from domain.contracts import finite_number

OPEN = ('PENDING', 'ACTIVE', 'CLOSING')
IDENTITY_FIELDS = ('lot_id', 'symbol', 'side', 'state', 'qty', 'filled_qty', 'avg_fill',
    'entry_order_id', 'entry_cumulative_qty', 'entry_submission_pending', 'entry_time',
    'close_order_id', 'close_permId', 'close_filled_qty', 'close_avg_fill', 'partial_exit')


def _ticker(symbol):
    return symbol.rsplit(':', 1)[-1].upper()


def _fingerprint(row):
    return {key: row.get(key) for key in IDENTITY_FIELDS}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _closed_episode(fills, entry, qty, entry_side):
    """Stop at this entry's first complete exit; later flat-to-flat trades are unrelated.

    A second entry before that boundary remains ambiguous. Fills sharing a broker
    timestamp are checked together: their exec IDs do not prove execution order.
    """
    entry = sorted(entry, key=lambda f: (f['at'], f['exec_id']))
    entry_ids = {f['exec_id'] for f in entry}
    if len(entry_ids) != len(entry):
        raise ValueError('入场成交身份重复，不能确认完整成交')
    groups = {}
    for fill in fills:
        if fill['at'] >= entry[0]['at']:
            groups.setdefault(fill['at'], []).append(fill)
    seen, exits, entered, exited = set(), [], 0, 0
    for at in sorted(groups):
        batch = sorted(groups[at], key=lambda f: f['exec_id'])
        if any(f['side'] == entry_side and f['exec_id'] not in entry_ids for f in batch):
            raise ValueError('本轮平仓确认前出现其他同标的建仓，无法唯一归因')
        for fill in batch:
            if fill['exec_id'] in seen:
                raise ValueError('本轮成交身份重复，不能确认完整成交')
            seen.add(fill['exec_id'])
            if fill['side'] == entry_side:
                entered += fill['qty']
            else:
                exits.append(fill)
                exited += fill['qty']
        if exited > entered:
            raise ValueError('本轮退出数量超过已确认入场，无法唯一归因')
        if entered == exited == qty and entry_ids <= seen:
            return entry, exits
    raise ValueError('未取得足额、可归因的真实平仓成交')


def build_plans(lots, snapshot, now):
    if (not isinstance(snapshot, dict) or snapshot.get('version') != 1
            or snapshot.get('source') != 'ibkr_record_cleanup_v1' or not snapshot.get('accounts')
            or not isinstance(snapshot.get('checked_at'), (int, float))
            or not 0 <= now - snapshot['checked_at'] <= 30):
        raise ValueError('券商完整快照未确认，未清理任何记录')
    candidates, blocked = [], []
    for row in lots:
        if row['state'] not in OPEN:
            continue
        symbol = _ticker(row['symbol'])
        item = {'lot_id': row['lot_id'], 'symbol': row['symbol'], 'side': row['side'], 'state': row['state']}
        try:
            if row.get('external_account') or row.get('external_fa_group'):
                raise ValueError('接管仓位需继续按原FA成交对账，不在本次清理范围')
            if row.get('entry_submission_pending') or row.get('partial_exit') or row.get('close_filled_qty', 0):
                raise ValueError('受理未知或存在部分退出，不能人工简化归因')
            if symbol in snapshot.get('unstable_symbols', []):
                raise ValueError('核对期间仓位或订单变化，请稍后重试')
            siblings = [r for r in lots if r['state'] in OPEN and _ticker(r['symbol']) == symbol]
            if len(siblings) != 1:
                raise ValueError('同标的有多个未结束批次，需逐单核对成交归属')
            if any(p['symbol'] == symbol and p['qty'] != 0 for p in snapshot['positions']):
                raise ValueError('券商仍有该标的持仓')
            if any(o['symbol'] == symbol for o in snapshot['orders']):
                raise ValueError('券商仍有该标的活动订单')
            ref = f"autotrade:{row['lot_id']}:entry"
            master = snapshot['master_account']
            fills = [f for f in snapshot['fills'] if f['symbol'] == symbol and f['account'] == master]
            # Only the FA parent stream is counted, never parent plus allocations.
            entry_side = 'BOT' if row['side'] == 'long' else 'SLD'
            entry = [f for f in fills if f['ref'] == ref and f['side'] == entry_side
                     and f['order_id'] == row['entry_order_id']]
            complete = [o for o in snapshot['completed'] if o['symbol'] == symbol
                        and o['ref'] == ref and o['account'] == master and o['fa_group'] == snapshot['fa_group']]
            if row['state'] == 'PENDING' and not entry and not row.get('filled_qty'):
                created = finite_number(row.get('created_at'))
                current_day = datetime.fromtimestamp(now, ZoneInfo('America/New_York')).date()
                if (len(complete) != 1 or complete[0]['status'] != 'Cancelled'
                        or complete[0].get('filled_quantity') != 0 or created is None
                        or datetime.fromtimestamp(created, ZoneInfo('America/New_York')).date() != current_day):
                    raise ValueError('未取得当日入场单已撤且零成交的明确回报')
                result = deepcopy(row)
                result.update(state='CANCELLED', protection_restore_needed=False,
                              note=row.get('note', '') + '；人工核对券商已撤、零成交，无仓记录已清理')
                proof = {'kind': 'confirmed_cancelled', 'completed': complete}
                qty = 0
            else:
                qty = row.get('entry_cumulative_qty') or row.get('filled_qty')
                if (not entry or not qty or sum(f['qty'] for f in entry) != qty
                        or row['filled_qty'] != qty):
                    raise ValueError('无法按本批次入场引用与订单号确认完整成交')
                entry, exits = _closed_episode(fills, entry, qty, entry_side)
                entry_avg = sum(f['qty'] * f['price'] for f in entry) / qty
                if abs(entry_avg - row['avg_fill']) > .0001:
                    raise ValueError('券商入场成交与本地成本不一致')
                for fill in exits:
                    matches = [o for o in snapshot['completed'] if o['perm_id'] == fill['perm_id']
                               and o['account'] == master and o['status'] == 'Filled'
                               and o['fa_group'] == snapshot['fa_group']]
                    if len(matches) != 1:
                        raise ValueError('平仓单的FA组及最终成交状态尚未确认')
                price = sum(f['qty'] * f['price'] for f in exits) / qty
                closed_at = max(f['at'] for f in exits)
                gross = round((price - row['avg_fill']) * qty * (1 if row['side'] == 'long' else -1), 2)
                result = deepcopy(row)
                result.update(state='CLOSED', close_order_id=exits[-1]['order_id'], close_permId=exits[-1]['perm_id'],
                    close_requested_qty=qty, close_order_filled_qty=qty, close_order_avg_fill=price,
                    close_filled_qty=qty, close_avg_fill=price, exit_px=price, closed_at=closed_at,
                    exit_reason='external_close', close_reason='external_close', realized_pnl=gross,
                    actual_rr=round(gross / row['init_risk_usd'], 3) if row.get('init_risk_usd', 0) > 0 else 0,
                    pnl=0.0, protection_restore_needed=False,
                    exit_seconds=round(closed_at - (row.get('entry_broker_time') or row['entry_time']), 1),
                    note=row.get('note', '') + '；人工按券商真实成交补登平仓，无仓记录已清理')
                proof = {'kind': 'verified_external_close', 'entry_fills': entry, 'exit_fills': exits,
                         'matching': 'first_flat_episode_v1'}
            plan_id = _digest({'before': _fingerprint(row), 'proof': proof})
            result.setdefault('signal_snapshot', {})['record_cleanup'] = {
                'version': 1, 'plan_id': plan_id, 'before': _fingerprint(row),
                'proof': proof, 'broker_checked_at': snapshot['checked_at'], 'scope': snapshot['accounts']}
            candidates.append({**item, 'plan_id': plan_id, 'target_state': result['state'], 'qty': qty,
                'exit_px': result.get('exit_px') or None, 'closed_at': result.get('closed_at') or None,
                'reason': '券商无仓、无活动单，完整成交链已核实' if qty else '券商已撤且零成交已核实',
                'replacement': result})
        except (ValueError, TypeError, KeyError, ZeroDivisionError) as error:
            blocked.append({**item, 'reason': str(error)})
    return {'version': 1, 'checked_at': snapshot['checked_at'], 'candidates': candidates, 'blocked': blocked}


async def preview(manager):
    async with manager._reconcile_lock:
        snapshot = await manager._gw.record_cleanup_snapshot()
        result = build_plans([lot.to_dict() for lot in manager._lots.values()], snapshot, time.time())
    return {**result, 'candidates': [{k: v for k, v in p.items() if k != 'replacement'} for p in result['candidates']]}


async def apply(manager, items, trader):
    from execution.order_lot import OrderLot
    if not items or len({p['lot_id'] for p in items}) != len(items):
        raise ValueError('请选择不重复的清理记录')
    if manager._storage_error or manager._needs_storage_recovery:
        raise ValueError('本地账本尚未恢复，不能清理记录')
    async with manager._reconcile_lock, manager._placement_lock, AsyncExitStack() as stack:
        for item in sorted(items, key=lambda p: p['lot_id']):
            lot = manager.get(item['lot_id'])
            if lot is None:
                raise ValueError('记录已不存在，请重新核对')
            await stack.enter_async_context(manager._lot_lock(lot))
        snapshot = await manager._gw.record_cleanup_snapshot()
        plans = build_plans([lot.to_dict() for lot in manager._lots.values()], snapshot, time.time())
        indexed = {p['lot_id']: p for p in plans['candidates']}
        selected = []
        for item in items:
            p = indexed.get(item['lot_id'])
            if p is None or p['plan_id'] != item['plan_id']:
                raise ValueError('记录或券商事实已变化，未清理任何记录；请重新核对')
            selected.append(p)
        before = dict(manager._lots)
        pending = dict(manager._pending_archives)
        now = time.time()
        replacements = {}
        archives = {}
        for p in selected:
            row = p['replacement']
            row['updated_at'] = now
            row['signal_snapshot']['record_cleanup'].update(performed_at=now, trader=trader)
            row['signal_snapshot']['record_cleanup']['before_state'] = p['state']
            replacements[p['lot_id']] = OrderLot.from_dict(row)
            if row['state'] == 'CLOSED':
                day = time.strftime('%Y%m%d', time.localtime(row['closed_at']))
                archives[(row['lot_id'], row['closed_at'])] = (day, replacements[p['lot_id']].to_dict())
        try:
            manager._lots.update(replacements)
            manager._pending_archives.update(archives)
            manager._save()
        except Exception:
            manager._lots = before
            manager._pending_archives = pending
            raise
        ids = {p['lot_id'] for p in selected}
        for key, task in list(manager._watchers.items()):
            if key[0] in ids and task is not asyncio.current_task():
                task.cancel()
        manager._reconcile_issues = [r for r in manager._reconcile_issues if r.get('lot_id') not in ids]
        symbols = {_ticker(p['symbol']) for p in selected}
        manager._position_differences = [r for r in manager._position_differences if r.get('symbol') not in symbols]
    return {'ok': True, 'cleaned': [{k: v for k, v in p.items() if k != 'replacement'} for p in selected],
            'lots': [manager._lots[p['lot_id']].to_dict() for p in selected]}
