"""Build an isolated, verified OHLCV archive; never imports production state."""
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo('America/New_York')
REQUEST = json.loads((ROOT / 'request.json').read_text())


def eastern(t):
    return datetime.fromtimestamp(t, ET)


def main():
    db = sqlite3.connect(ROOT / 'ohlcv.sqlite3')
    db.executescript('''
        CREATE TABLE IF NOT EXISTS sources (
          symbol TEXT, interval_min INTEGER, requested_session TEXT,
          resolved_session TEXT, sha256 TEXT, filename TEXT, metadata_json TEXT,
          PRIMARY KEY(symbol,interval_min));
        CREATE TABLE IF NOT EXISTS bars (
          symbol TEXT, interval_min INTEGER, time INTEGER, open REAL, high REAL,
          low REAL, close REAL, volume REAL, date_et TEXT, is_rth INTEGER,
          is_target_day INTEGER, PRIMARY KEY(symbol,interval_min,time));
        CREATE INDEX IF NOT EXISTS day_bars ON bars(date_et,interval_min,symbol,time);
    ''')
    audit = {'date':REQUEST['date'], 'timezone':'America/New_York',
             'expected_series':len(REQUEST['symbols'])*2, 'series':[], 'parity':[], 'missing':[]}
    datasets = {}
    for symbol in REQUEST['symbols']:
        for interval in REQUEST['intervals']:
            filename = f'raw/{symbol.replace(":", "_")}_{interval}m.json'
            file = ROOT / filename
            if not file.exists():
                audit['missing'].append({'symbol':symbol,'interval':interval})
                continue
            data = json.loads(file.read_text())
            assert data['symbol'] == symbol and data['interval'] == interval
            assert data['date'] == REQUEST['date']
            if data['requested_session'] == '24h':
                assert data['metadata']['subsession_id'] == '24h'
            bars = data['bars']
            assert len({b['time'] for b in bars}) == len(bars)
            assert bars[0]['time'] <= REQUEST['start']
            rows, target, rth = [], [], []
            for b in bars:
                t = eastern(b['time'])
                date = t.strftime('%Y-%m-%d')
                regular = t.weekday() < 5 and '09:30' <= t.strftime('%H:%M') < '16:00'
                is_target = date == REQUEST['date']
                assert b['low'] > 0 and b['low'] <= min(b['open'],b['close']) <= max(b['open'],b['close']) <= b['high']
                rows.append((symbol,interval,b['time'],b['open'],b['high'],b['low'],b['close'],b['volume'],date,int(regular),int(is_target)))
                if is_target:
                    target.append(b)
                    if regular: rth.append(b)
            start = int(datetime(2026,11,18,9,30,tzinfo=ET).timestamp())
            expected = set(range(start, start+390*60,interval*60))
            actual = {b['time'] for b in rth}
            info = {'symbol':symbol,'interval':interval,'type':data['metadata'].get('type'),
                    'requested_session':data['requested_session'],
                    'resolved_session':data['metadata'].get('subsession_id'),
                    'total_bars':len(bars),'target_bars':len(target),'rth_bars':len(rth),
                    'expected_rth':len(expected),'rth_complete':actual==expected,
                    'missing_rth':[eastern(t).strftime('%H:%M') for t in sorted(expected-actual)],
                    'first_target':eastern(target[0]['time']).isoformat() if target else None,
                    'last_target':eastern(target[-1]['time']).isoformat() if target else None,
                    'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}
            audit['series'].append(info)
            datasets[(symbol,interval)] = rth
            with db:
                db.execute('INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?,?,?)',
                           (symbol,interval,data['requested_session'],data['metadata'].get('subsession_id'),info['sha256'],filename,json.dumps(data['metadata'])))
                db.execute('DELETE FROM bars WHERE symbol=? AND interval_min=?',(symbol,interval))
                db.executemany('INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?)',rows)
    for symbol in REQUEST['symbols']:
        if (symbol,1) not in datasets or (symbol,5) not in datasets: continue
        minute = {b['time']:b for b in datasets[(symbol,1)]}
        mismatches, compared, skipped, max_error = [], 0, 0, 0
        for b in datasets[(symbol,5)]:
            group = [minute.get(b['time']+i*60) for i in range(5)]
            if not all(group):
                skipped += 1
                continue
            aggregate = {'open':group[0]['open'],'high':max(p['high'] for p in group),
                         'low':min(p['low'] for p in group),'close':group[-1]['close']}
            error = max(abs(b[k]-v) for k,v in aggregate.items())
            max_error = max(max_error,error)
            compared += 1
            if error > 1e-7:
                mismatches.append({'time':eastern(b['time']).strftime('%H:%M'),'max_ohlc_error':error})
        audit['parity'].append({'symbol':symbol,'compared_5m':compared,'skipped_incomplete_groups':skipped,
                                'mismatch_count':len(mismatches),'max_ohlc_error':max_error,'mismatches':mismatches})
    audit['regular_verification'] = []
    for file in sorted((ROOT/'regular-check').glob('*.json')):
        check=json.loads(file.read_text())
        primary=json.loads((ROOT/'raw'/file.name).read_text())
        def regular_day(bars):
            return {b['time']:b for b in bars if eastern(b['time']).strftime('%Y-%m-%d')==REQUEST['date'] and '09:30'<=eastern(b['time']).strftime('%H:%M')<'16:00'}
        a,b=regular_day(primary['bars']),regular_day(check['bars'])
        assert check['metadata']['subsession_id']=='regular'
        audit['regular_verification'].append({'symbol':check['symbol'],'primary_24h_count':len(a),
            'independent_regular_count':len(b),'same_timestamps':a.keys()==b.keys(),
            'ohlc_differences':sum(any(abs(a[t][k]-b[t][k])>1e-7 for k in ('open','high','low','close')) for t in a.keys()&b.keys()),
            'sha256':hashlib.sha256(file.read_bytes()).hexdigest(),
            'conclusion':'Source returned no bars for these minutes in either session; no inference that no trades occurred.'})
    audit['summary'] = {'cached_series':len(audit['series']),
                        'cached_symbols':len({s['symbol'] for s in audit['series']}),
                        'raw_bars':sum(s['total_bars'] for s in audit['series']),
                        'target_bars':sum(s['target_bars'] for s in audit['series']),
                        'rth_complete_series':sum(s['rth_complete'] for s in audit['series']),
                        'missing_rth_1m_slots':sum(len(s['missing_rth']) for s in audit['series'] if s['interval']==1),
                        'rth_5m_complete_symbols':sum(s['rth_complete'] for s in audit['series'] if s['interval']==5),
                        'parity_compared_5m_bars':sum(p['compared_5m'] for p in audit['parity']),
                        'rth_ohlc_mismatches':sum(p['mismatch_count'] for p in audit['parity']),
                        'sqlite_integrity':db.execute('PRAGMA integrity_check').fetchone()[0]}
    db.close()
    (ROOT/'cache-audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(audit['summary'],ensure_ascii=False))
    print('incomplete:',[(s['symbol'],s['interval'],s['rth_bars']) for s in audit['series'] if not s['rth_complete']])
    print('missing:',audit['missing'])


if __name__ == '__main__': main()
