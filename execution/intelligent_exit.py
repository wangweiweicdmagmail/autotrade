"""Opt-in early risk reduction. Legacy module/state names stay compatible."""
from datetime import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from domain.contracts import finite_number
from execution.candidate_policy import ET, breakeven_due_at, confirmed_minute_end, protection_price

STATE_KEY = 'intelligent_exit'
VERSION = 2
WINDOW_SECONDS = 600


def valid_options(value):
    return (isinstance(value, dict) and type(value.get('version')) is int and value['version'] == VERSION
            and all(type(value.get(k)) is bool for k in ('enabled', 'timed_breakeven_enabled', 'trailing_enabled'))
            and type(value.get('breakeven_minutes')) is int and 1 <= value['breakeven_minutes'] <= 10)


def cost_stop(cost, side):
    # The first legal cent on the cost-or-better side; no sub-cent residual risk.
    return float(Decimal(str(cost)).quantize(Decimal('.01'),
                 rounding=ROUND_CEILING if side == 'long' else ROUND_FLOOR))


def plan_exit(lot, data, options, now):
    """Only reduce initial risk towards zero; never trail into profit or use TD.

    Before ten elapsed minutes, an optional full-minute timer or a fixed initial
    price-distance trail can tighten the existing STOP, capped at actual cost.
    At ten minutes the cost safeguard is mandatory under the master switch.
    An already crossed target exits via the coordinated market-exit operation.
    """
    waiting = {'action': 'waiting'}
    if not valid_options(options) or not options['enabled']:
        return waiting
    at = datetime.fromtimestamp(now, ET)
    if at.weekday() >= 5 or not 570 <= at.hour*60+at.minute < 960:
        return waiting
    cost, current = finite_number(lot.avg_fill), finite_number(lot.stop_px)
    if cost is None or cost <= 0 or current is None or current <= 0 or lot.side not in ('long', 'short'):
        return waiting
    state = lot.signal_snapshot.get(STATE_KEY) or {}
    if state.get('breakeven_completed'):
        return waiting
    entry = finite_number(state.get('entry_time') or lot.entry_broker_time or lot.entry_time)
    if entry is None or not 0 < entry <= now:
        return waiting
    target_cost = cost_stop(cost, lot.side)
    long = lot.side == 'long'
    if (current >= target_cost if long else current <= target_cost):
        return {'action': 'protected', 'state_updates': {'breakeven_completed': True,
                'completed_at': now, 'completion_source': 'existing_cost_stop'}}
    price = protection_price(data, now)
    observed = finite_number(data.get('price_observed_at')) if isinstance(data, dict) else None
    if price is None or observed is None or observed < entry:
        return waiting
    deadline = entry + WINDOW_SECONDS
    early_due = breakeven_due_at(entry, options['breakeven_minutes'])
    end = confirmed_minute_end(data, now)
    forced = now >= deadline
    timed = (options['timed_breakeven_enabled'] and now >= early_due
             and end is not None and end >= early_due)
    updates, sources = {}, []
    target = current
    if forced or timed:
        target = target_cost
        sources.append('ten_minute_deadline' if forced else 'timed_breakeven')
    elif options['trailing_enabled']:
        basis = state.get('trailing_basis')
        if not isinstance(basis, dict):
            initial = finite_number(lot.init_stop_px)
            # Never infer the original distance from an already amended stop.
            if initial is None or not (0 < initial < cost if long else initial > cost):
                return waiting
            # Wait for the parent to finish before freezing its actual average.
            parent = getattr(lot, 'entry_trade', None)
            if parent is not None and not parent.isDone():
                return waiting
            basis = {'cost': cost, 'initial_stop': initial, 'distance': abs(cost-initial),
                     'side': lot.side, 'entry_time': entry}
            updates['trailing_basis'] = basis
        distance = finite_number(basis.get('distance'))
        basis_cost = finite_number(basis.get('cost'))
        if (distance is None or distance <= 0 or basis_cost != cost or basis.get('side') != lot.side
                or basis.get('entry_time') != entry):
            return waiting
        previous_time = finite_number(state.get('trailing_observed_at'))
        peak = finite_number(state.get('favorable_price')) or cost
        if previous_time is not None and observed < previous_time:
            return waiting
        peak = max(peak, price) if long else min(peak, price)
        raw = Decimal(str(peak)) + Decimal(str(distance)) * (-1 if long else 1)
        candidate = float(raw.quantize(Decimal('.01'), rounding=ROUND_FLOOR if long else ROUND_CEILING))
        # Cost cap: achieving zero remaining risk completes this module.
        if (raw >= Decimal(str(cost)) if long else raw <= Decimal(str(cost))):
            candidate = target_cost
        candidate = min(candidate, target_cost) if long else max(candidate, target_cost)
        updates.update(favorable_price=peak, trailing_observed_at=observed,
                       trailing_target=candidate, trailing_deadline=deadline)
        target = max(current, candidate) if long else min(current, candidate)
        if target != current:
            sources.append('initial_risk_trailing')
    common = {'price': price, 'observed_at': observed, 'cost': cost, 'target_stop': target,
              'due_at': deadline if forced else early_due, 'breakeven_minutes': options['breakeven_minutes'],
              'deadline': deadline, 'forced': forced, 'sources': sources,
              'effective_options': dict(options), 'state_updates': updates}
    if not sources or target == current:
        return {**common, 'action': 'waiting'}
    legal = 0 < target < price if long else target > price > 0
    reason = ('intelligent_ten_minute_breakeven' if forced else 'intelligent_timed_breakeven'
              if timed else 'intelligent_initial_risk_trailing')
    return {**common, 'action': 'stop' if legal else 'close', 'exit_reason': reason}
