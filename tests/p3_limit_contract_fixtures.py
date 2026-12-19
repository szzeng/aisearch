"""Verify ADR-0021's limited successor without losing the frozen P3 bytes."""

from __future__ import annotations

import hashlib
from pathlib import Path

P3_HISTORICAL_SHA256 = "0b49b786fcba08e099cc57b09b53918b9eb91373217a2efd485bb21cf0bdcfbe"
P3_CURRENT_SHA256 = "2ae7620431fc9c50c37b34704da0495432b81fb60087867e53253ffaefb0d87e"
P3_HISTORICAL_NAME = "p3-person-search-contracts.v1-historical-1000.json"


def assert_p3_approved_limit_revision(contracts: Path, payload: bytes) -> None:
    historical = (contracts / P3_HISTORICAL_NAME).read_bytes().replace(b"\r\n", b"\n")
    current = payload.replace(b"\r\n", b"\n")
    assert hashlib.sha256(historical).hexdigest() == P3_HISTORICAL_SHA256
    assert hashlib.sha256(current).hexdigest() == P3_CURRENT_SHA256
    old = b'"MaxAuthorityPageAssets": { "const": 1000 }'
    new = b'"MaxAuthorityPageAssets": { "const": 5000 }'
    assert historical.count(old) == 1
    assert current == historical.replace(old, new, 1)
