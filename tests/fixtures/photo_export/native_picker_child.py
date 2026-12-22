"""Exercise native picker isolation on a separate Windows desktop."""
import gc
import multiprocessing
import threading
import time

from photo_search import native_export_picker


def main():
    context = multiprocessing.get_context('spawn')
    for _ in range(3):
        cancel = threading.Event()
        ready = context.Event()

        def cancel_after_show():
            assert ready.wait(20), 'native Show was not reached'
            time.sleep(.6)
            cancel.set()

        thread = threading.Thread(target=cancel_after_show, daemon=True)
        thread.start()
        started = time.monotonic()
        result = native_export_picker._choose_directory(cancel_event=cancel, ready_event=ready)
        thread.join(timeout=2)
        assert ready.is_set() and cancel.is_set() and result is None
        assert time.monotonic() - started < 25
        gc.collect()
    print('three native picker cancellations survived', flush=True)


if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
