"""CLI controller checks for D1. These do not assess browser layout."""

import subprocess


def test_preview_controller_navigation_and_cancellation():
    result = subprocess.run(
        ["node", "tests/unit/fixtures/tag_albums_probe.js"],
        check=True,
        stdout=subprocess.PIPE,
        timeout=15,
    )
    assert b"theme controller complete" in result.stdout
