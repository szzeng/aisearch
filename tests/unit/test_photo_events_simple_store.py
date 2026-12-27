import sqlite3

import pytest

from photo_search.api.photo_events_day_store import DayStoreError
from photo_search.api.photo_events_revisions import RevisionHead
from photo_search.api.photo_events_simple_store import initialize, publish, read


def catalog():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE photo_event_tracking(singleton INTEGER PRIMARY KEY,generation TEXT,revision INTEGER)')
    db.execute("INSERT INTO photo_event_tracking VALUES(1,'0123456789abcdef0123456789abcdef',1)")
    db.commit()
    return db


def test_snapshot_survives_restart_and_changes_are_pending(tmp_path):
    path = tmp_path / 'cache.db'
    source = catalog()
    head = RevisionHead('0123456789abcdef0123456789abcdef', 1)
    source.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        initialize(cache, binding={'library': 'x'})
        publish(cache, source, head=head, state={'events': [{'count': 30}]})
    source.rollback()
    source.execute('UPDATE photo_event_tracking SET revision=2')
    source.commit()
    source.execute('BEGIN')
    with sqlite3.connect(path) as cache:
        cache.execute('BEGIN')
        initialize(cache, binding={'library': 'x'})
        assert read(cache, source) == ('pending', {'events': [{'count': 30}]})
        with pytest.raises(DayStoreError, match='changed before'):
            publish(cache, source, head=head, state={'events': []})
        assert read(cache, source)[1]['events'][0]['count'] == 30
        with pytest.raises(DayStoreError, match='identity mismatch'):
            initialize(cache, binding={'library': 'other'})
    source.close()


def test_snapshot_detects_tracking_regression(tmp_path):
    source = catalog()
    source.execute('BEGIN')
    with sqlite3.connect(tmp_path / 'cache.db') as cache:
        cache.execute('BEGIN')
        initialize(cache, binding={'library': 'x'})
        publish(cache, source, head=RevisionHead('0123456789abcdef0123456789abcdef', 1), state={})
        source.execute('UPDATE photo_event_tracking SET revision=0')
        with pytest.raises(DayStoreError, match='regressed'):
            read(cache, source)
    source.close()
