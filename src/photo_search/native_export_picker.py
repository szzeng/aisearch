"""User-authorized native directory selection on the desktop host."""
from __future__ import annotations


def choose_directory(*, resume: bool = False, cancel_event=None):
    """Show a native Windows directory dialog; do not expose the result to the web UI."""
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            root.destroy()
        else:
            root.after(100, check_cancel)

    root.after(100, check_cancel)
    try:
        value = filedialog.askdirectory(parent=root, mustexist=True,
                                        title='选择之前的导出目录' if resume else '选择导出的父目录')
        if not value:
            return None
        from photo_search.native_export_files import acquire_directory
        return acquire_directory(value)
    except tkinter.TclError:
        if cancel_event is not None and cancel_event.is_set():
            return None
        raise
    finally:
        try:
            root.destroy()
        except tkinter.TclError:
            pass
