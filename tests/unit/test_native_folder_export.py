"""Resume identities retain original paths and reject unsafe changes."""
from copy import deepcopy

import pytest

from photo_search.api.native_folder_export import _identity


def _entry(**changes):
    return {'asset_id': 1, 'kind': 'original', 'size': 3, 'sha256': 'a' * 64,
            'relative_path': '旧图库/2025/照片.jpg'} | changes


@pytest.mark.parametrize('source', ['新图库', '图库 (14)', '图库 (3) (2)'])
def test_identity_accepts_only_source_label_changes(source):
    assert _identity(_entry(), _entry(relative_path=f'{source}/2025/照片.jpg'))


@pytest.mark.parametrize('change', [
    {'asset_id': 2}, {'kind': 'apple_motion'}, {'size': 4}, {'sha256': 'b' * 64},
    {'relative_path': '新图库/2026/照片.jpg'}, {'relative_path': '新图库/2025/别名.jpg'},
    {'relative_path': '新图库/照片.jpg'},
])
def test_identity_rejects_changed_original(change):
    assert not _identity(_entry(), _entry(**change))


def test_live_pair_identity_is_required():
    original = _entry(kind='apple_motion', pair_identity='a' * 64)
    fresh = deepcopy(original)
    fresh['pair_identity'] = 'b' * 64
    assert not _identity(original, fresh)


def test_copy_numbers_remain_tied_to_saved_base():
    original = _entry(base_relative_path='旧图库/2025/照片.jpg',
                      relative_path='旧图库/2025 (2)/照片 (3).jpg')
    assert _identity(original, _entry(relative_path='新图库/2025/照片.jpg'))
    original['relative_path'] = '任意图库/2025 (2)/照片 (3).jpg'
    assert not _identity(original, _entry(relative_path='新图库/2025/照片.jpg'))
    original['relative_path'] = '旧图库/2025 (2)/其他.jpg'
    assert not _identity(original, _entry(relative_path='新图库/2025/照片.jpg'))


@pytest.mark.parametrize('field', ['relative_path', 'base_relative_path'])
def test_invalid_paths_are_rejected(field):
    saved = _entry()
    saved[field] = '../越界.jpg'
    with pytest.raises(ValueError):
        _identity(saved, _entry(relative_path='新图库/2025/照片.jpg'))


def test_invalid_fresh_path_is_rejected():
    with pytest.raises(ValueError):
        _identity(_entry(), _entry(relative_path='新图库/../越界.jpg'))
