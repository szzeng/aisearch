"""Child process used to exercise abrupt native export termination."""
import sys
import time
from pathlib import Path

from photo_search.native_export_files import publish_new

root = Path(sys.argv[1])
def chunks():
    yield b'partial data'
    (root / 'child-started').write_text('started', encoding='utf-8')
    time.sleep(300)

publish_new(root, 'photo.jpg', chunks())
