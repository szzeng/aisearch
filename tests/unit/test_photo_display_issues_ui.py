import subprocess
from pathlib import Path


def test_display_issues_entry_opens_on_demand_and_returns_to_timeline():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', 'tests/unit/photo_display_issues_probe.cjs'], cwd=root, check=True, timeout=20)
