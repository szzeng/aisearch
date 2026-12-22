"""Start a parent watcher and exit without multiprocessing cleanup."""
import multiprocessing
import os
import sys
from pathlib import Path

from photo_search.native_export_picker import _watch_parent


def watcher(pid, ready):
    ready.set()
    _watch_parent(pid)


if __name__ == '__main__':
    multiprocessing.freeze_support()
    ctx = multiprocessing.get_context('spawn')
    ready = ctx.Event()
    child = ctx.Process(target=watcher, args=(os.getpid(), ready))
    child.start()
    if not ready.wait(10):
        os._exit(2)
    Path(sys.argv[1]).write_text(str(child.pid), encoding='ascii')
    os._exit(0)
