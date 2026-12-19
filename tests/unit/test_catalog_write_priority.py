"""Admission and ordering for optional statistics and user writes."""
import threading

import pytest

from photo_search.api import person_writes
from photo_search.api.errors import ApiError


def test_statistics_leave_user_capacity_and_do_not_jump_ahead(monkeypatch):
    started, release = threading.Event(), threading.Event()
    order = []

    class Service:
        def close(self):
            pass

    def dispatch(_service, operation, parameters):
        order.append(parameters['label'])
        if parameters['label'] == 'active':
            started.set()
            assert release.wait(5)
        return {'label': parameters['label']}

    monkeypatch.setattr(person_writes, '_dispatch', dispatch)
    worker = person_writes.PersonWriteWorker(Service)
    futures = []
    try:
        futures.append(worker.submit('source_statistics_save', label='active'))
        assert started.wait(5)
        for i in range(3):
            futures.append(worker.submit('source_statistics_save', label=f'stats{i}'))
        with pytest.raises(ApiError):
            worker.submit('source_statistics_reserve', label='overflow')
        futures.append(worker.submit('favorite', label='user'))
    finally:
        release.set()
        assert worker.close(timeout=5)
    assert all(f.result()['label'] for f in futures)
    assert order == ['active', 'user', 'stats0', 'stats1', 'stats2']


def test_statistics_progress_during_a_stream_of_user_writes(monkeypatch):
    started, release = threading.Event(), threading.Event()
    order = []

    class Service:
        def close(self):
            pass

    def dispatch(_service, operation, parameters):
        order.append(parameters['label'])
        if parameters['label'] == 'active':
            started.set()
            assert release.wait(5)
        return {}

    monkeypatch.setattr(person_writes, '_dispatch', dispatch)
    worker = person_writes.PersonWriteWorker(Service)
    try:
        worker.submit('favorite', label='active')
        assert started.wait(5)
        worker.submit('source_statistics_save', label='stats')
        for i in range(3):
            worker.submit('favorite', label=f'user{i}')
    finally:
        release.set()
        assert worker.close(timeout=5)
    assert order == ['active', 'user0', 'stats', 'user1', 'user2']
    assert order.index('user0') < order.index('stats')


def test_statistics_progress_when_user_requests_keep_arriving(monkeypatch):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    order = []

    class Service:
        def close(self):
            pass

    def dispatch(_service, operation, parameters):
        label = parameters['label']
        order.append(label)
        if label == 'active':
            started.set()
            assert release.wait(5)
        elif label.startswith('user'):
            index = int(label[4:])
            if index < 3:
                worker.submit('favorite', label=f'user{index + 1}')
            else:
                finished.set()
        return {}

    monkeypatch.setattr(person_writes, '_dispatch', dispatch)
    worker = person_writes.PersonWriteWorker(Service)
    try:
        worker.submit('favorite', label='active')
        assert started.wait(5)
        worker.submit('source_statistics_save', label='stats')
        worker.submit('favorite', label='user0')
        release.set()
        assert finished.wait(5)
    finally:
        release.set()
        assert worker.close(timeout=5)
    assert order == ['active', 'user0', 'stats', 'user1', 'user2', 'user3']
