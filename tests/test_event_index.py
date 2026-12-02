"""Synthetic event logs and derived indexes in temporary directories only."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import pytest
from engine.event_index import EventIndex


def append(path,*rows):
    with path.open('a') as f:
        for row in rows:f.write(json.dumps(row)+'\n')


def test_latest_filters_and_out_of_order_timestamps_match_history_semantics(tmp_path):
    old=tmp_path/'events-20261101.jsonl';new=tmp_path/'events-20261102.jsonl'
    append(old,{'ts':5,'type':'fill','lot_id':'a','order_id':9},
           {'ts':50,'type':'close','lot_id':'a','stop_order_id':10})
    append(new,{'ts':30,'type':'fill','lot_id':'b','entry_order_id':11},
           {'ts':50,'type':'close','lot_id':'b','order_id':'10'})
    index=EventIndex(tmp_path)
    assert [(r['ts'],r['lot_id']) for r in index.query(limit=3)]==[(50,'b'),(50,'a'),(30,'b')]
    assert index.query('fill',500,'b',11)==[{'ts':30,'type':'fill','lot_id':'b','entry_order_id':11}]
    assert [r['lot_id'] for r in index.query(order_id=10)]==['a']
    assert not index.query(lot_id='not-found')


def test_repeated_poll_and_restart_decode_only_new_complete_lines(tmp_path):
    path=tmp_path/'events-20261101.jsonl'
    append(path,*({'ts':i,'type':'tick','large_evidence':'x'*1000} for i in range(500)))
    index=EventIndex(tmp_path);before=path.read_bytes()
    assert len(index.query(limit=2))==2
    assert index.decoded_lines==500
    for _ in range(5):assert index.query(limit=1)[0]['ts']==499
    assert index.decoded_lines==500 and path.read_bytes()==before
    restarted=EventIndex(tmp_path);assert restarted.query(limit=1)[0]['ts']==499
    assert restarted.decoded_lines==0
    append(path,{'ts':500,'type':'fill'})
    assert restarted.query(limit=1)[0]['ts']==500 and restarted.decoded_lines==1
    with sqlite3.connect(index.path) as db:
        columns=[r[1] for r in db.execute('PRAGMA table_info(event_refs)')]
        assert 'payload' not in columns and 'large_evidence' not in columns


def test_partial_and_malformed_json_never_poison_following_appends(tmp_path):
    path=tmp_path/'events-20261101.jsonl';path.write_bytes(b'bad\n[]\n{"ts":1,"type":"fill"}\n{"ts":')
    index=EventIndex(tmp_path);assert [r['ts'] for r in index.query()]==[1]
    decoded=index.decoded_lines;assert [r['ts'] for r in index.query()]==[1]
    assert index.decoded_lines==decoded
    with path.open('ab') as f:f.write(b'2,"type":"close"}\n')
    assert [r['ts'] for r in index.query()]==[2,1]


def test_rotation_truncation_and_prefix_rewrite_rebuild_only_derived_references(tmp_path):
    path=tmp_path/'events-20261101.jsonl';append(path,{'ts':1,'type':'old'})
    index=EventIndex(tmp_path);assert index.query()[0]['type']=='old'
    path.write_text(json.dumps({'ts':2,'type':'new'})+'\n')
    assert [r['type'] for r in index.query()]==['new']
    path.rename(tmp_path/'archived.txt');append(path,{'ts':3,'type':'rotated'})
    assert [r['type'] for r in index.query()]==['rotated']
    path.write_text('broken line\n'+json.dumps({'ts':4,'type':'rewritten'})+'\n')
    assert [r['type'] for r in index.query()]==['rewritten']
    path.unlink();assert index.query()==[]
    assert (tmp_path/'archived.txt').exists()


def test_concurrent_clients_share_one_incremental_pass(tmp_path):
    path=tmp_path/'events-20261101.jsonl';append(path,*({'ts':i,'type':'fill'} for i in range(1000)))
    index=EventIndex(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(lambda _:index.query(limit=10),range(8)))
    assert all([r['ts'] for r in rs]==list(range(999,989,-1)) for rs in rows)
    assert index.decoded_lines==1000


def test_unknown_cache_version_is_not_overwritten(tmp_path):
    index=EventIndex(tmp_path)
    with sqlite3.connect(index.path) as db:db.execute('PRAGMA user_version=999')
    with pytest.raises(ValueError,match='版本未知'):index.query()
    with sqlite3.connect(index.path) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==999


@pytest.mark.parametrize('limit',[0,-1,5001])
def test_index_query_limit_is_bounded(tmp_path,limit):
    with pytest.raises(ValueError):EventIndex(tmp_path).query(limit=limit)


def test_utf8_offsets_and_invalid_numeric_metadata_preserve_original_bodies(tmp_path):
    path=tmp_path/'events-20261101.jsonl'
    append(path,{'ts':1,'type':'保护','lot_id':'中文','note':'保持原文🙂'},
           {'ts':2,'type':'close','order_id':10**400},
           {'ts':10**400,'type':'invalid-time'})
    index=EventIndex(tmp_path)
    assert index.query(lot_id='中文')[0]['note']=='保持原文🙂'
    assert index.query(limit=1)[0]['ts']==2
    assert not index.query(order_id=3)
