"""Incremental byte-offset index over authoritative append-only event JSONL.

Only searchable metadata is copied into SQLite. Event bodies are read from their
original files, with bounded query results and no whole-history object graph.
This derived read model never opens or changes the execution ledger.
"""
from contextlib import ExitStack, closing
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import threading

_SCHEMA = """
CREATE TABLE IF NOT EXISTS event_files (
 name TEXT PRIMARY KEY, dev INTEGER, ino INTEGER, offset INTEGER,
 size INTEGER, mtime INTEGER, head_size INTEGER, head_digest BLOB
);
CREATE TABLE IF NOT EXISTS event_refs (
 file TEXT NOT NULL, offset INTEGER NOT NULL, length INTEGER NOT NULL,
 ts REAL NOT NULL, kind TEXT, lot_id TEXT, order_id INTEGER,
 entry_order_id INTEGER, stop_order_id INTEGER,
 PRIMARY KEY(file, offset)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS event_time ON event_refs(ts DESC, file DESC, offset ASC);
CREATE INDEX IF NOT EXISTS event_kind ON event_refs(kind, ts DESC);
CREATE INDEX IF NOT EXISTS event_lot ON event_refs(lot_id, ts DESC);
CREATE INDEX IF NOT EXISTS event_order ON event_refs(order_id);
CREATE INDEX IF NOT EXISTS event_entry ON event_refs(entry_order_id);
CREATE INDEX IF NOT EXISTS event_stop ON event_refs(stop_order_id);
"""


def _order_id(value):
    # Keep JSON's numeric equality; a string "123" did not match order_id=123.
    if not isinstance(value, (int, float)) or isinstance(value, float) and not math.isfinite(value):
        return None
    result = int(value)
    return result if value == result and -(2**63) <= result < 2**63 else None



class EventIndex:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = self.directory / 'events_read_index.sqlite3'
        self._lock = threading.Lock()
        self.decoded_lines = 0  # Diagnostics/tests: unchanged history is not decoded again.

    def _refresh_file(self, db, path):
        previous = db.execute('SELECT dev,ino,offset,size,mtime,head_size,head_digest '
                              'FROM event_files WHERE name=?', (path.name,)).fetchone()
        with path.open('rb') as source:
            import os
            stat = os.fstat(source.fileno())
            head_size = min(stat.st_size, 512)
            head = source.read(head_size)
            same = bool(previous and (stat.st_dev, stat.st_ino) == previous[:2]
                        and stat.st_size >= previous[3]
                        and hashlib.sha256(head[:previous[5]]).digest() == previous[6]
                        and (stat.st_size != previous[3] or stat.st_mtime_ns == previous[4]))
            if same and stat.st_size == previous[3]:
                return
            offset = previous[2] if same else 0
            if not same:
                db.execute('DELETE FROM event_refs WHERE file=?', (path.name,))
            source.seek(offset)
            batch = []
            while offset < stat.st_size:
                line = source.readline(stat.st_size - offset)
                if not line.endswith(b'\n'):
                    break  # Concurrent append is incomplete; retry from its start next time.
                start = offset
                offset += len(line)
                self.decoded_lines += 1
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(record, dict):
                    continue
                stamp = record.get('ts', 0)
                try:
                    stamp = float(stamp) if type(stamp) in (int, float) else 0
                    stamp = stamp if math.isfinite(stamp) else 0
                except OverflowError:
                    stamp = 0
                batch.append((path.name, start, len(line), stamp,
                    record.get('type') if isinstance(record.get('type'), str) else None,
                    record.get('lot_id') if isinstance(record.get('lot_id'), str) else None,
                    *(_order_id(record.get(k)) for k in ('order_id','entry_order_id','stop_order_id'))))
                if len(batch) == 200:
                    db.executemany('INSERT INTO event_refs VALUES (?,?,?,?,?,?,?,?,?)', batch)
                    batch.clear()
            if batch:
                db.executemany('INSERT INTO event_refs VALUES (?,?,?,?,?,?,?,?,?)', batch)
            db.execute('INSERT OR REPLACE INTO event_files VALUES (?,?,?,?,?,?,?,?)',
                (path.name, stat.st_dev, stat.st_ino, offset, stat.st_size,
                 stat.st_mtime_ns, head_size, hashlib.sha256(head).digest()))

    def _refresh(self, db):
        paths = {p.name: p for p in self.directory.glob('events-*.jsonl')}
        for (name,) in db.execute('SELECT name FROM event_files').fetchall():
            if name not in paths:
                db.execute('DELETE FROM event_refs WHERE file=?', (name,))
                db.execute('DELETE FROM event_files WHERE name=?', (name,))
        for path in paths.values():
            self._refresh_file(db, path)

    def query(self, event_type=None, limit=500, lot_id=None, order_id=None):
        if not 1 <= limit <= 5000:
            raise ValueError('事件查询条数必须在1到5000之间')
        self.directory.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(sqlite3.connect(self.path, timeout=30)) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise ValueError('事件读取索引版本未知；原始日志保持不变')
            if version == 0:
                db.execute('PRAGMA journal_mode=WAL')
                db.executescript(_SCHEMA)
                db.execute('PRAGMA user_version=1')
            with db:
                self._refresh(db)
            clauses, values = [], []
            for key, value in (('kind',event_type),('lot_id',lot_id)):
                if value is not None:
                    clauses.append('r.'+key+'=?'); values.append(value)
            if order_id is not None:
                clauses.append('(r.order_id=? OR r.entry_order_id=? OR r.stop_order_id=?)')
                values.extend([order_id]*3)
            where = ' WHERE '+' AND '.join(clauses) if clauses else ''
            refs = db.execute('SELECT r.file,r.offset,r.length,f.dev,f.ino FROM event_refs r '
                'JOIN event_files f ON f.name=r.file'+where+
                ' ORDER BY r.ts DESC,r.file DESC,r.offset ASC LIMIT ?', [*values,limit]).fetchall()
            result = []
            with ExitStack() as stack:
                sources = {}
                for name, offset, length, dev, ino in refs:
                    if name not in sources:
                        sources[name] = stack.enter_context((self.directory/name).open('rb'))
                        import os
                        stat = os.fstat(sources[name].fileno())
                        if (stat.st_dev,stat.st_ino) != (dev,ino):
                            raise ValueError('事件日志在查询期间已轮换，请重试')
                    source = sources[name]; source.seek(offset)
                    raw = source.read(length)
                    if len(raw) != length or not raw.endswith(b'\n'):
                        raise ValueError('事件日志在查询期间已变化，请重试')
                    result.append(json.loads(raw))
            return result
