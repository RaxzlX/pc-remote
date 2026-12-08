"""
Where the app reads its payload and writes its state.

Running from source these are the same folder. Frozen into an exe they are
not: PyInstaller unpacks the bundled www/ into a throwaway temp directory that
is wiped on exit, so anything we need to keep -- certificates, config, trusted
devices -- has to live somewhere else.
"""

import os
import sys

APP_NAME = "PC Remote"


def is_frozen():
    return bool(getattr(sys, "frozen", False))


SRC_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SRC_DIR)


def app_dir():
    """Folder holding the exe (frozen) or the project checkout (source)."""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return PROJECT_DIR


def is_installed():
    """
    True when this exe was put here by the installer rather than copied.

    Inno Setup always drops its uninstaller beside the app, which is a more
    reliable tell than guessing from the folder name.
    """
    return is_frozen() and os.path.exists(os.path.join(app_dir(), "unins000.exe"))


def _local_appdata_dir():
    return os.path.join(
        os.environ.get("LOCALAPPDATA")
        or os.path.expanduser(r"~\AppData\Local"), APP_NAME)


def resource_dir():
    """Read-only files shipped with the app (www/, icon.ico)."""
    if is_frozen():
        # PyInstaller sets _MEIPASS to the unpacked bundle.
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return SRC_DIR


def _writable(directory):
    try:
        os.makedirs(directory, exist_ok=True)
        probe = os.path.join(directory, ".write-test")
        with open(probe, "w") as fh:
            fh.write("x")
        os.remove(probe)
        return True
    except Exception:
        return False


_data_dir = None


def data_dir():
    """
    Somewhere durable and writable for config, certificates and devices.

    Installed copies keep their state in %LOCALAPPDATA%/PC Remote, so
    upgrading or uninstalling never touches certificates or paired phones.
    A portable exe (or a source checkout) keeps it beside itself so a copied
    folder keeps working, falling back to LocalAppData if that folder is
    read-only.
    """
    global _data_dir
    if _data_dir:
        return _data_dir

    if is_installed():
        candidate = _local_appdata_dir()
    else:
        candidate = app_dir()

    if _writable(candidate):
        _data_dir = candidate
    else:
        fallback = _local_appdata_dir()
        os.makedirs(fallback, exist_ok=True)
        _data_dir = fallback
    return _data_dir


def resource(*parts):
    return os.path.join(resource_dir(), *parts)


def data(*parts):
    return os.path.join(data_dir(), *parts)


def launcher_target():
    """(command, args) that re-launches this app, frozen or not."""
    if is_frozen():
        return os.path.abspath(sys.executable), ""
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pythonw):
        pythonw = sys.executable
    script = os.path.join(PROJECT_DIR, "PC Remote.pyw")
    return pythonw, '"%s"' % script
