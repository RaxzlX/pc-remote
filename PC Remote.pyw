"""
Double-click launcher for running from source (the app lives in src/).

Windows runs .pyw files with pythonw.exe, which has no console. That also
means sys.stdout and sys.stderr are None and an uncaught exception vanishes
without a trace, so this wrapper gives both somewhere to go and shows any
fatal error instead of just failing to open.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "src"))

LOG_PATH = os.path.join(HERE, "error.log")


def _attach_streams():
    """Give print() and traceback somewhere safe to write."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")


def _report(exc_text):
    try:
        with open(LOG_PATH, "w", encoding="utf-8") as fh:
            fh.write(exc_text)
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None,
            "PC Remote could not start.\n\n%s\n\nFull details were written to:\n%s"
            % (exc_text.strip().splitlines()[-1][:300], LOG_PATH),
            "PC Remote", 0x10)
    except Exception:
        pass


def main():
    _attach_streams()
    try:
        import gui
        return gui.main()
    except BaseException:
        import traceback
        _report(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
