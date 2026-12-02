"""Entry time policy and research labels; never creates a signal or an order."""
from datetime import datetime
from zoneinfo import ZoneInfo
import config

ET=ZoneInfo('America/New_York')


def entry_window_state(now):
    at=datetime.fromtimestamp(now,ET)
    minute=at.hour*60+at.minute
    regular=at.weekday()<5 and 570<=minute<960
    opening=regular and minute<585
    enabled=config.OPENING_15M_ENTRY_ENABLED
    phase=('closed_day' if at.weekday()>=5 else 'premarket' if minute<570 else
           'afterhours' if minute>=960 else 'opening_15m' if opening else 'regular_after_15m')
    return {'version':1,'evaluated_at':now,'day':at.date().isoformat(),
            'opening_15m_entry_enabled':enabled,'phase':phase,
            'minutes_after_open':minute-570 if regular else None,
            'regular':regular,'allowed':regular and (enabled or not opening),
            'entry_start':'09:30' if enabled else '09:45'}
