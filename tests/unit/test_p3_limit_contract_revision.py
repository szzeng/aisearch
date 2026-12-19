"""The approved limit revision cannot mask other frozen contract changes."""

from __future__ import annotations

from pathlib import Path

import pytest
from p3_limit_contract_fixtures import P3_HISTORICAL_NAME, assert_p3_approved_limit_revision

from photo_search.search.retrieval import AUTHORITY_PAGE_LIMIT
from photo_search.search.sessions import MAX_SESSION_IDS

CONTRACTS = Path(__file__).resolve().parents[2] / "docs" / "decisions" / "contracts"


def test_only_the_user_confirmed_limit_changes(tmp_path: Path) -> None:
    historical = (CONTRACTS / P3_HISTORICAL_NAME).read_bytes()
    current = (CONTRACTS / "p3-person-search-contracts.v1.json").read_bytes()
    (tmp_path / P3_HISTORICAL_NAME).write_bytes(historical)
    assert AUTHORITY_PAGE_LIMIT == MAX_SESSION_IDS == 5000
    assert_p3_approved_limit_revision(tmp_path, current)
    with pytest.raises(AssertionError):
        assert_p3_approved_limit_revision(tmp_path, current.replace(b'"MaxTopUpEntries": { "const": 200 }', b'"MaxTopUpEntries": { "const": 201 }'))
    (tmp_path / P3_HISTORICAL_NAME).write_bytes(historical + b" ")
    with pytest.raises(AssertionError):
        assert_p3_approved_limit_revision(tmp_path, current)
