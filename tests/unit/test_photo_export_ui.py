import subprocess
from pathlib import Path


def test_native_folder_and_zip_controls_and_poll_retry():
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(['node', str(root / 'tests/fixtures/photo_export/folder_flow.js'),
                             str(root / 'src/photo_search/web/photo-export.js')],
                            capture_output=True, text=True, timeout=15, check=False)
    assert result.returncode == 0, result.stderr
    assert 'native folder and ZIP UI passed' in result.stdout
