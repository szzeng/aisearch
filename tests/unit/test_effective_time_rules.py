from photo_search.taken_time import contract
from photo_search.taken_time.effective import select_effective_time


def select(**kwargs):
    return select_effective_time(**({"capture_source": None, "capture_sort": None, "capture_trusted": True,
        "metadata_processed": True, "locations": [], "offset_minutes": 480} | kwargs))


def test_capture_priority_and_exif_root_exclusion():
    assert select(capture_source="EXIF_ORIGINAL", capture_sort=123, locations=[(1, 2)]).source == "CAPTURE"
    assert select(capture_source="VIDEO_CONTAINER", capture_sort=456).sort_key == 456
    assert select(capture_source="EXIF_ROOT", capture_sort=123, locations=[(1_000_000_000, None)]).source == "FILE_CREATION"


def test_earliest_instant_across_copies_and_tie():
    result = select(locations=[(4_000_000_000, 3_000_000_000), (2_000_000_000, 5_000_000_000)])
    assert result.source == "FILE_CREATION"
    assert result.sort_key == contract.civil_key(1970, 1, 1, 8, 0, 2)
    assert select(locations=[(None, 2_000_000_000)]).source == "FILE_MTIME"
    assert select(locations=[(2_000_000_000, 2_000_000_000)]).source == "FILE_CREATION"


def test_invalid_unknown_pending_and_fixed_timezone_cross_day():
    assert select(locations=[(0, -1), (10**40, None)]).source == "UNKNOWN"
    assert select(metadata_processed=False).source == "UNKNOWN"
    assert not select(metadata_processed=False).processed
    assert select(metadata_processed=False, locations=[(None, 1_000_000_000)]).source == "FILE_MTIME"
    assert select(offset_minutes=-60, locations=[(None, 1_000_000_000)]).sort_key == contract.civil_key(1969, 12, 31, 23, 0, 1)




def test_untrusted_capture_and_earlier_mtime():
    result = select(capture_source="VIDEO_CONTAINER", capture_sort=20, capture_trusted=False,
                    locations=[(3_000_000_000, 2_000_000_000)])
    assert result.source == "FILE_MTIME"
    assert result.sort_key == contract.civil_key(1970, 1, 1, 8, 0, 2)


def test_reject_invalid_offsets():
    import pytest

    for offset in (True, 0.5, -721, 841):
        with pytest.raises(ValueError):
            select(offset_minutes=offset)
