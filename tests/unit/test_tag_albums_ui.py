"""CLI controller checks for D1. These do not assess browser layout."""

import subprocess


def test_preview_controller_navigation_and_cancellation():
    subprocess.run(["node", "tests/unit/fixtures/tag_albums_probe.js"], check=True, timeout=15)
