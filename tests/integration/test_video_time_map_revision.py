from __future__ import annotations

import time

from photo_search.catalog.db import Catalog
from photo_search.media.video import parse_probe
from photo_search.media.video_store import publish_video_facts
from photo_search.taken_time.contract import civil_key
from photo_search.taken_time.effective_catalog import initialize_state, run_background_batch


def test_video_map_revision_changes_only_for_actual_geo_identity(tmp_path):
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,4,1)", [(1,"a" * 64),(2,"b" * 64)])
            db.executemany("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,?,1,?,?,4,2,'PRESENT')", [(1,1,'a.mp4','a.mp4'),(2,1,'copy.mp4','copy.mp4')])
            facts = parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":"2025-01-02T03:00:00Z","location":"+30.0+120.0/"}}})
            before = db.execute("SELECT revision FROM map_member_revision").fetchone()[0]
            assert publish_video_facts(db,asset_id=1,location_id=1,input_revision="a" * 64,observed_size=4,observed_mtime_ns=2,facts=facts,poster_time_ms=1000,now_ms=1)
            assert db.execute("SELECT revision FROM map_member_revision").fetchone()[0] == before + 1
            def change(sql, delta):
                current = db.execute("SELECT revision FROM map_member_revision").fetchone()[0]
                db.execute(sql)
                assert db.execute("SELECT revision FROM map_member_revision").fetchone()[0] == current + delta
            change("UPDATE asset_video_metadata SET capture_time_sort=capture_time_sort+1,capture_time_raw='2025-01-02T04:00:00Z',timezone_offset=0 WHERE asset_id=1",0)
            change("UPDATE asset_video_metadata SET time_source='FILE_MTIME',time_confidence='LOW',capture_time_sort=NULL,timezone_offset=NULL WHERE asset_id=1",0)
            change("UPDATE asset_video_metadata SET poster_time_ms=2000,video_codec='hevc',duration_ms=123,updated_at=7,raw_fields_checksum_sha256='" + "c" * 64 + "' WHERE asset_id=1",0)
            change("UPDATE asset_video_metadata SET latitude=latitude,longitude=longitude,raw_gps_json=raw_gps_json,geo_fact_id=geo_fact_id,fact_revision=fact_revision WHERE asset_id=1",0)
            change("UPDATE asset_video_metadata SET latitude=31 WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET geo_status='ABSENT',latitude=NULL,longitude=NULL,raw_gps_json=NULL,datum_status='ABSENT' WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET geo_status='VALID',latitude=31,longitude=120,raw_gps_json='{}',datum_status='ASSUMED_WGS84' WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET raw_gps_json='{\"x\":1}' WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET geo_fact_id='new-fact' WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET fact_revision=fact_revision+1 WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET location_id=2 WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET input_revision='" + "b" * 64 + "' WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET probe_status='UNSUPPORTED' WHERE asset_id=1",1)
            change("UPDATE asset_video_metadata SET asset_id=2 WHERE asset_id=1",1)
            change("DELETE FROM asset_video_metadata WHERE asset_id=2",1)


def test_five_thousand_video_time_repairs_do_not_move_map_revision(tmp_path, record_property):
    count = 5000
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,1,1)", ((i,f"{i:064x}") for i in range(1,count+1)))
            db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,capture_time_raw,capture_time_sort,time_source,time_confidence,timezone_offset,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) SELECT asset_id,sha256,'READY','2024-12-31T23:00:00Z',?,'VIDEO_CONTAINER','HIGH',0,'ABSENT','ABSENT',?,'synthetic',1,'video-poster@1',1 FROM assets", (civil_key(2024,12,31,23),"a"*64))
            initialize_state(db, offset_minutes=0)
            db.execute("UPDATE effective_time_backfill SET complete=1")
            db.execute("INSERT INTO asset_effective_times SELECT asset_id,?,'CAPTURE' FROM assets", (civil_key(2024,12,31,23),))
        before_map = catalog.read_one("SELECT revision FROM map_member_revision")[0]
        before_filter = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        started = time.perf_counter()
        changed = 0
        while True:
            result = run_background_batch(catalog,limit=300)
            changed += result["changed"]
            if result["complete"]:
                break
        elapsed_ms = round((time.perf_counter()-started)*1000,2)
        record_property("video_5000_repair_ms",elapsed_ms)
        assert changed == count
        assert catalog.read_one("SELECT revision FROM map_member_revision")[0] == before_map
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] > before_filter
        assert catalog.read_one("SELECT COUNT(*) FROM asset_effective_times WHERE effective_time_sort=?", (civil_key(2025,1,1,7),))[0] == count
        days = {r[0] for r in catalog.read_all("SELECT day FROM photo_event_day_revision")}
        assert {civil_key(2024,12,31,23)//86400000, civil_key(2025,1,1,7)//86400000} <= days


def test_video_display_context_covers_pending_offline_mixed_and_stale(tmp_path):
    from photo_search.taken_time.effective_catalog import video_display_context
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','OFFLINE')")
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,4,1)", [(i,f"{i:064x}") for i in range(1,6)])
            db.executemany("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,?,1,?,?,4,2,'MISSING')", [(1,1,'offline.MP4','offline.mp4'),(2,2,'mixed.jpg','mixed.jpg'),(3,2,'mixed.mp4','mixed.mp4'),(4,None,'pending.MP4','pending.mp4'),(5,4,'v.mp4','v.mp4'),(6,5,'old.jpg','old.jpg')])
            db.execute("INSERT INTO effective_time_pending_locations(location_id,asset_id,created_ns,mtime_ns) VALUES(4,3,NULL,2)")
            db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,capture_time_raw,capture_time_sort,time_source,time_confidence,timezone_offset,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) VALUES(4,?,'READY','2024-12-31T23:00:00Z',?,'VIDEO_CONTAINER','HIGH',0,'ABSENT','ABSENT',?,'g4',1,'test',1)", (f"{4:064x}",civil_key(2024,12,31,23),"a"*64))
            db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,time_source,time_confidence,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) VALUES(5,?,'FAILED','FILE_MTIME','LOW','ABSENT','ABSENT',?,'g5',1,'test',1)", ("b"*64,"a"*64))
        statements=[]
        catalog.connection.set_trace_callback(statements.append)
        try:
            contexts=video_display_context(catalog.connection,[1,2,3,4,5])
        finally:
            catalog.connection.set_trace_callback(None)
        assert contexts == {1:None,3:None,4:civil_key(2024,12,31,23)}
        assert len([sql for sql in statements if "v.capture_time_raw" in sql]) == 1
        with catalog.write() as db:
            db.execute("INSERT INTO metadata(key,value) VALUES('video_beijing_time_rules_version','1')")
        assert video_display_context(catalog.connection,[4]) == {4:None}


def test_video_detail_time_fields_use_one_snapshot_during_repair(tmp_path, monkeypatch):
    from photo_search.api.queries import asset_detail
    from photo_search.media.cache import MediaCache
    from photo_search.taken_time import effective_catalog

    root = tmp_path / "data"
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,4,1)", ("a"*64,))
            db.execute("INSERT INTO file_locations(location_id,asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,1,'a.mp4','a.mp4',4,2,'PRESENT')")
            facts=parse_probe({"streams":[{"codec_type":"video","codec_name":"h264"}],"format":{"tags":{"creation_time":"2024-12-31T23:00:00Z"}}})
            assert publish_video_facts(db,asset_id=1,location_id=1,input_revision="a"*64,observed_size=4,observed_mtime_ns=2,facts=facts,poster_time_ms=1000,now_ms=1)
            db.execute("UPDATE asset_video_metadata SET capture_time_sort=? WHERE asset_id=1",(civil_key(2024,12,31,23),))
            initialize_state(db,offset_minutes=0)
            db.execute("UPDATE effective_time_backfill SET complete=1")
            db.execute("INSERT INTO asset_effective_times VALUES(1,?,'CAPTURE')",(civil_key(2024,12,31,23),))
        with Catalog.open(data_root=root) as writer:
            original=effective_catalog.published_views
            writes=[]
            def interleaved(connection, ids, **kwargs):
                if not writes:
                    with writer.write() as db:
                        result=effective_catalog.video_migration_batch(db,limit=1,now_ms=2)
                    assert result["changed"] == 1
                    writes.append(True)
                return original(connection,ids,**kwargs)
            monkeypatch.setattr(effective_catalog,"published_views",interleaved)
            detail=asset_detail(catalog,MediaCache.open(root),1)
            assert detail["taken_time"]["taken_at"] == "2024-12-31T23:00:00.000"
            assert detail["effective_time"]["value"] == "2024-12-31T23:00:00.000"
            assert writer.read_one("SELECT capture_time_sort FROM asset_video_metadata WHERE asset_id=1")[0] == civil_key(2025,1,1,7)
            assert writer.read_one("SELECT effective_time_sort FROM asset_effective_times WHERE asset_id=1")[0] == civil_key(2025,1,1,7)
            assert writes == [True]


def test_video_display_classification_queries_grow_by_chunks_not_assets(tmp_path):
    from photo_search.taken_time.effective_catalog import video_display_context
    with Catalog.open(data_root=tmp_path / "data") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,1,1)", ((i,f"{i:064x}") for i in range(1,402)))
            db.executemany("INSERT INTO file_locations(asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,1,?,?,1,2,'PRESENT')", ((i,f"{i}.jpg",f"{i}.jpg") for i in range(1,402)))
        statements=[]
        catalog.connection.set_trace_callback(statements.append)
        try:
            assert video_display_context(catalog.connection,list(range(1,402))) == {}
        finally:
            catalog.connection.set_trace_callback(None)
        assert len([sql for sql in statements if "v.capture_time_raw" in sql]) == 2


def test_video_completion_notification_is_atomic_and_runs_once(tmp_path, monkeypatch):
    import pytest

    from photo_search import source_statistics
    from photo_search.taken_time.effective_catalog import (
        VIDEO_CURSOR_KEY,
        VIDEO_VERSION_KEY,
        video_migration_batch,
    )

    with Catalog.open(data_root=tmp_path / "video-completion") as catalog:
        with catalog.write() as db:
            initialize_state(db,offset_minutes=0)
            db.execute("UPDATE effective_time_backfill SET complete=1")
            db.execute("INSERT INTO metadata(key,value) VALUES(?,?)",(VIDEO_CURSOR_KEY,'locations:0'))
        before = catalog.read_one("SELECT revision FROM catalog_filter_revision")[0]
        original = source_statistics.invalidate_for_business_operation
        monkeypatch.setattr(source_statistics,'invalidate_for_business_operation',lambda connection: False)
        with pytest.raises(RuntimeError,match='invalidate'):
            with catalog.write() as db:
                video_migration_batch(db,now_ms=7)
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?",(VIDEO_VERSION_KEY,)) is None
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == before
        monkeypatch.setattr(source_statistics,'invalidate_for_business_operation',original)
        with catalog.write() as db:
            assert video_migration_batch(db,now_ms=8)['complete']
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == before+1
        assert catalog.read_one("SELECT value FROM metadata WHERE key=?",(VIDEO_VERSION_KEY,))[0] == '1'
        with catalog.write() as db:
            assert video_migration_batch(db,now_ms=9)['complete']
        assert catalog.read_one("SELECT revision FROM catalog_filter_revision")[0] == before+1


def test_video_publication_is_batched_and_does_not_rewrite_old_values(tmp_path):
    from photo_search.taken_time.effective_catalog import published_views_batched

    with Catalog.open(data_root=tmp_path / "video-batch") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.executemany("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,1,1)", ((i,f"{i:064x}") for i in range(1,402)))
            db.executemany("INSERT INTO file_locations(asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(?,1,?,?,1,2,'PRESENT')",((i,f'{i}.mp4',f'{i}.mp4') for i in range(1,402)))
            initialize_state(db,offset_minutes=0)
            db.execute("UPDATE effective_time_backfill SET complete=1")
            db.execute("INSERT INTO asset_effective_times SELECT asset_id,100,'FILE_MTIME' FROM assets")
        statements=[]
        catalog.connection.set_trace_callback(statements.append)
        try:
            views=published_views_batched(catalog.connection,list(range(1,402)))
        finally:
            catalog.connection.set_trace_callback(None)
        assert len(views)==401 and all(value['state']=='PENDING' and value['value'] is None for value in views.values())
        assert len([sql for sql in statements if 'v.capture_time_raw,v.capture_time_sort,v.timezone_offset' in sql]) == 2
        assert catalog.read_one("SELECT count(*) FROM asset_effective_times WHERE effective_time_sort=100")[0]==401


def test_completed_video_publication_uses_effective_time_index(tmp_path):
    from photo_search.taken_time.effective_catalog import VIDEO_VERSION_KEY, published_relation

    with Catalog.open(data_root=tmp_path / "video-query-plan") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO metadata(key,value) VALUES(?,?)",(VIDEO_VERSION_KEY,'1'))
        relation=published_relation(catalog.connection)
        assert relation == 'asset_effective_times e'
        for sql in (
            f"SELECT e.asset_id FROM {relation} JOIN assets a ON a.asset_id=e.asset_id WHERE e.effective_time_sort IS NOT NULL ORDER BY e.effective_time_sort DESC,e.asset_id DESC LIMIT 60",
            f"SELECT a.asset_id FROM {relation} JOIN assets a ON a.asset_id=e.asset_id WHERE e.effective_time_sort>=0 ORDER BY e.effective_time_sort,e.asset_id LIMIT 60",
        ):
            plan=' '.join(str(row[3]) for row in catalog.connection.execute('EXPLAIN QUERY PLAN '+sql))
            assert 'idx_effective_time_sort' in plan


def test_saved_search_time_predicate_registers_on_new_connection(tmp_path):
    from photo_search.api.routes import _search_time_condition
    from photo_search.search.retrieval import SearchScope, scope_condition

    root=tmp_path / "search-connection"
    with Catalog.open(data_root=root) as first:
        with first.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,1,1)",('a'*64,))
            db.execute("INSERT INTO file_locations(asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,'x.jpg','x.jpg',1,1,'PRESENT')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(2,?,1,1)",('b'*64,))
            db.execute("INSERT INTO file_locations(asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(2,1,'v.mp4','v.mp4',1,1,'PRESENT')")
            initialize_state(db,offset_minutes=0)
            db.execute("UPDATE effective_time_backfill SET complete=1")
            db.executemany("INSERT INTO asset_effective_times VALUES(?,100,'FILE_MTIME')",[(1,),(2,)])
        sql,params,_ = _search_time_condition(first,{'time_basis':'effective','capture_status':'estimated'})
        assert sql is not None and 'timeline_video_time_valid' in sql
        with Catalog.open(data_root=root) as second:
            scope=SearchScope(additional_condition_sql=sql,additional_condition_parameters=params)
            where, values=scope_condition(second.connection,scope)
            assert second.connection.execute('SELECT count(*) FROM assets a WHERE '+where,values).fetchone()[0] == 1
            with first.write() as db:
                db.execute("INSERT INTO metadata(key,value) VALUES('video_beijing_time_rules_version','1')")
            where, values=scope_condition(second.connection,scope)
            assert second.connection.execute('SELECT count(*) FROM assets a WHERE '+where,values).fetchone()[0] == 2


def test_initial_effective_search_status_keeps_untrusted_video_pending(tmp_path):
    from photo_search.api.routes import _search_time_condition
    from photo_search.search.retrieval import SearchScope, scope_condition

    with Catalog.open(data_root=tmp_path / "search-fallback") as catalog:
        with catalog.write() as db:
            db.execute("INSERT INTO source_roots(source_id,display_name,root_path,status) VALUES(1,'s','synthetic://s','ONLINE')")
            db.execute("INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(1,?,1,1)",('a'*64,))
            db.execute("INSERT INTO file_locations(asset_id,source_id,relative_path,path_key,size,mtime_ns,availability) VALUES(1,1,'v.mp4','v.mp4',1,1,'PRESENT')")
            db.execute("INSERT INTO asset_video_metadata(asset_id,input_revision,probe_status,capture_time_raw,capture_time_sort,time_source,time_confidence,timezone_offset,geo_status,datum_status,raw_fields_checksum_sha256,geo_fact_id,fact_revision,processor_id,updated_at) VALUES(1,?,'READY','invalid',100,'VIDEO_CONTAINER','HIGH',0,'ABSENT','ABSENT',?,'g',1,'test',1)",('a'*64,'b'*64))
            initialize_state(db,offset_minutes=0)
        for status,expected in (('capture',0),('pending',1)):
            sql,params,_=_search_time_condition(catalog,{'time_basis':'effective','capture_status':status})
            where,values=scope_condition(catalog.connection,SearchScope(additional_condition_sql=sql,additional_condition_parameters=params))
            assert catalog.read_one('SELECT count(*) FROM assets a WHERE '+where,values)[0]==expected
