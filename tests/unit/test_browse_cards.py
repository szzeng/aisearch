"""CLI rendering checks for the real card builders with a synthetic DOM."""
import re
import shutil
import subprocess
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "src" / "photo_search" / "web"


def test_browse_card_content_and_confirmation():
    node = shutil.which("node")
    assert node
    result = subprocess.run(
        [node, "tests/unit/fixtures/browse_cards_probe.js"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True,
        text=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "cards checked" in result.stdout


def test_card_layout_keeps_ranks_out_of_flow_and_map_rows_bounded():
    shared = (WEB / "styles.css").read_text(encoding="utf-8")
    rank = shared.split(".photo-rank {", 1)[1].split("}", 1)[0]
    assert "position: absolute" in rank and "pointer-events: none" in rank
    assert ":focus-within .photo-rank" in shared and ":hover .photo-rank" in shared
    assert ".photo-selecting .thumbnail-container > .photo-rank" in shared
    assert ":has(.badge-original-missing)" in shared and ":has(.media-original-offline:not([hidden]))" in shared
    timeline = (WEB / "photo-timeline.css").read_text(encoding="utf-8")
    assert re.search(r"(?m)^\.photo-timeline__item\s*\{[^}]*align-self:\s*stretch", timeline)
    assert re.search(r"\.memory-asset__open[^{}]*>\s*\.card-path\s*\{[^}]*margin-top:\s*auto", shared)
    search = (WEB / "search.css").read_text(encoding="utf-8")
    assert re.search(r"\.thumb-frame\s*\{[^}]*min-height:\s*10rem", search)
    grid = (WEB / "map.css").read_text(encoding="utf-8")
    for selector in (".tile > small", ".tile > .map-photo-date", ".tile > .card-place"):
        rule = grid.split(selector + " {", 1)[1].split("}", 1)[0]
        assert re.search(r"height: [^;]*var\(--photo-caption-line\)", rule)
    assert ".tile .media-thumbnail-placeholder { aspect-ratio: 1;" in grid


def test_card_pages_load_updated_styles_and_builders_together():
    changed = {"styles.css", "search.css", "photo-timeline.css", "map.css", "places.css",
               "persons.css", "memories.css", "search.js", "app.js", "persons-albums.js", "memories.js"}
    seen = set()
    for page in WEB.glob("*.html"):
        for name, version in re.findall(r'/web/([\w.-]+)\?v=([^"]+)', page.read_text(encoding="utf-8")):
            if name in changed:
                assert "-cards-c1" in version, (page.name, name, version)
                seen.add(name)
    assert seen == changed
