"""
Entry point for the built exe.

Mirrors "PC Remote.pyw" but as a plain .py, which is what PyInstaller expects.
Fatal errors are shown in a message box, since a windowed build has nowhere
else to put them.
"""

import os
import sys


def _attach_streams():
    # A --windowed build has no stdout/stderr; print() would explode.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")


def main():
    _attach_streams()
    try:
        import paths
        import gui
    except BaseException:
        import traceback
        _fatal(traceback.format_exc(), None)
        return 1

    try:
        return gui.main()
    except BaseException:
        import traceback
        _fatal(traceback.format_exc(), paths.data("error.log"))
        return 1


def _fatal(text, log_path):
    if log_path:
        try:
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write(text)
        except Exception:
            log_path = None
    try:
        import ctypes
        detail = text.strip().splitlines()[-1][:300]
        message = "PC Remote could not start.\n\n" + detail
        if log_path:
            message += "\n\nDetails written to:\n" + log_path
        ctypes.windll.user32.MessageBoxW(None, message, "PC Remote", 0x10)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
