from photo_search.api.photo_events_cache import MAX_CACHE_BYTES, EventCacheFile


def test_cache_binding_and_atomic_write_failure(tmp_path, monkeypatch):
    cache = EventCacheFile(tmp_path / 'one')
    binding = {'workspace': 'one', 'revision': 1}
    assert cache.save(binding, {'cursor': [10, 2]})
    assert cache.load(binding) == {'cursor': [10, 2]}
    assert cache.load({'workspace': 'two', 'revision': 1}) is None
    assert cache.load({'workspace': 'one', 'revision': 2}) is None
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError('injected replacement failure')
        patch.setattr('photo_search.api.photo_events_cache.os.replace', fail)
        assert not cache.save(binding, {'cursor': [1, 1]})
    assert cache.load(binding) == {'cursor': [10, 2]}
    assert not list(cache.path.parent.glob('*.tmp'))


def test_cache_corruption_and_size_limit(tmp_path):
    cache = EventCacheFile(tmp_path)
    cache.path.parent.mkdir(parents=True)
    cache.path.write_bytes(b'{broken')
    assert cache.load({}) is None
    cache.path.write_bytes(b'x' * (MAX_CACHE_BYTES + 1))
    assert cache.load({}) is None
    assert not cache.save({}, {'large': 'x' * MAX_CACHE_BYTES})
    assert cache.last_save_too_large
    assert cache.save({}, {'small': True})
    assert not cache.last_save_too_large
