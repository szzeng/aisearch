"""CLI checks for recognition controls; visual acceptance is separate."""

import subprocess


def test_recognition_controller():
    result = subprocess.run(
        ["node", "tests/unit/fixtures/tag_recognition_probe.js"],
        check=True,
        stdout=subprocess.PIPE,
        timeout=15,
    )
    assert b"recognition controller complete" in result.stdout
