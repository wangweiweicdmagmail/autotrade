"""Research-only calendar. Unknown schedules never imply complete coverage.

Cash-equity dates verified against ICE's 2025-12-23 publication:
https://ir.theice.com/press/news-details/2025/NYSE-Group-Announces-2026-2027-and-2028-Holiday-and-Early-Closings-Calendar/
"""
from datetime import datetime, time
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
# One reference calendar shared by research coverage and ranking observation.
# This does not change broker entry/exit authorization.
import json
from pathlib import Path
_CALENDAR = json.loads((Path(__file__).resolve().parents[1]/'service/cash_session_calendar.json').read_text())
HOLIDAYS = {int(year): dates for year, dates in _CALENDAR['holidays'].items()}
EARLY = set(_CALENDAR['early_closes'])
VERSION = _CALENDAR['version']


def schedule(day):
    date = datetime.strptime(day, '%Y-%m-%d').date()
    if date.year not in HOLIDAYS:
        return None
    if date.weekday() >= 5 or day[5:] in HOLIDAYS[date.year].split():
        return {'closed': True, 'version': VERSION}
    stamp = lambda h, m=0: int(datetime.combine(date, time(h, m), ET).timestamp())
    return {'closed': False, 'version': VERSION, 'regular_open': stamp(9, 30),
            'regular_close': stamp(13 if day in EARLY else 16),
            'extended_open': stamp(4), 'extended_close': stamp(17 if day in EARLY else 20)}
