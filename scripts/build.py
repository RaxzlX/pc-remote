"""
Build PC Remote.

    python scripts/build.py              # dist/PC Remote.exe
    python scripts/build.py --release    # + installer, portable exe, checksums

Nothing needs Python on the target machine. The plain build is a single
self-contained exe (PyInstaller --onefile). --release also builds a folder
version (--onedir) for the installer, runs Inno Setup, and writes everything a
GitHub Release needs into dist/release/:

    PC-Remote-Setup-<version>.exe
    PC-Remote-<version>-portable.exe
    SHA256SUMS.txt

Requires: pip install -r requirements-dev.txt, plus Inno Setup 6 for --release.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
DIST = os.path.join(ROOT, "dist")
BUILD = os.path.join(ROOT, "build")
RELEASE = os.path.join(DIST, "release")
NAME = "PC Remote"


def read_version():
    with open(os.path.join(SRC, "version.py"), encoding="utf-8") as fh:
        match = re.search(r'__version__\s*=\s*"([^"]+)"', fh.read())
    if not match:
        sys.exit("Could not find __version__ in src/version.py")
    return match.group(1)


def write_version_info(version, path):
    """Windows file properties (Details tab) for the exe."""
    parts = [int(p) for p in version.split(".")] + [0]
    tup = tuple(parts[:4])
    text = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=%(tup)r, prodvers=%(tup)r, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'RaxzlX'),
      StringStruct('FileDescription', 'PC Remote'),
      StringStruct('FileVersion', '%(v)s'),
      StringStruct('InternalName', 'PC Remote'),
      StringStruct('OriginalFilename', 'PC Remote.exe'),
      StringStruct('ProductName', 'PC Remote'),
      StringStruct('ProductVersion', '%(v)s')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""" % {"tup": tup, "v": version}
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def build_exe(version, onedir=False):
    """
    onefile: one portable exe, dist/PC Remote.exe.
    onedir:  dist/onedir/PC Remote/ with the exe and an _internal folder.
             Installed copies use this: it runs as a single process (onefile
             adds a launcher process that keeps the exe locked, which blocks
             in-place upgrades) and starts faster.
    """
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        sys.exit("PyInstaller is missing: pip install -r requirements-dev.txt")

    work = os.path.join(BUILD, "onedir" if onedir else "onefile")
    dist = os.path.join(DIST, "onedir") if onedir else DIST
    os.makedirs(work, exist_ok=True)
    version_file = os.path.join(work, "version_info.txt")
    write_version_info(version, version_file)
    icon = os.path.join(SRC, "icon.ico")

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onedir" if onedir else "--onefile",
        "--windowed",                 # no console window behind the app
        "--name", NAME,
        "--icon", icon,
        "--version-file", version_file,
        "--paths", SRC,
        "--distpath", dist,
        "--workpath", work,
        "--specpath", work,
        # The phone-side app is data, not code, so it has to be bundled
        # explicitly; paths.resource() finds it again at runtime.
        "--add-data", "%s%s%s" % (os.path.join(SRC, "www"), os.pathsep, "www"),
        "--add-data", "%s%s%s" % (icon, os.pathsep, "."),
        "--exclude-module", "PyInstaller",
        "--exclude-module", "pytest",
        "--exclude-module", "numpy",
        os.path.join(SRC, "app_main.py"),
    ]
    print("Building %s %s (%s)... this takes a minute."
          % (NAME, version, "folder" if onedir else "single exe"))
    if subprocess.run(args, cwd=ROOT).returncode != 0:
        sys.exit("PyInstaller failed")

    if onedir:
        folder = os.path.join(dist, NAME)
        if not os.path.exists(os.path.join(folder, NAME + ".exe")):
            sys.exit("Build reported success but no exe appeared.")
        print("Built %s" % folder)
        return folder
    exe = os.path.join(dist, NAME + ".exe")
    if not os.path.exists(exe):
        sys.exit("Build reported success but no exe appeared.")
    print("Built %s (%.1f MB)" % (exe, os.path.getsize(exe) / 1048576))
    return exe


def find_iscc():
    candidates = [
        shutil.which("iscc"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs",
                     "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""),
                     "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""),
                     "Inno Setup 6", "ISCC.exe"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    sys.exit("Inno Setup 6 not found. Install it: "
             "winget install JRSoftware.InnoSetup")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_release(version, exe, folder):
    shutil.rmtree(RELEASE, ignore_errors=True)
    os.makedirs(RELEASE)

    portable = os.path.join(RELEASE, "PC-Remote-%s-portable.exe" % version)
    shutil.copy2(exe, portable)

    iss = os.path.join(ROOT, "installer", "PCRemote.iss")
    result = subprocess.run([
        find_iscc(), "/Q",
        "/DAppVersion=%s" % version,
        "/DSourceDir=%s" % folder,
        "/DOutputDir=%s" % RELEASE,
        iss,
    ], cwd=os.path.dirname(iss))
    if result.returncode != 0:
        sys.exit("Inno Setup failed")

    files = sorted(f for f in os.listdir(RELEASE) if f.endswith(".exe"))
    with open(os.path.join(RELEASE, "SHA256SUMS.txt"), "w",
              encoding="utf-8", newline="\n") as fh:
        for name in files:
            fh.write("%s  %s\n" % (sha256(os.path.join(RELEASE, name)), name))

    print()
    for name in files + ["SHA256SUMS.txt"]:
        path = os.path.join(RELEASE, name)
        print("  %-40s %6.1f MB" % (name, os.path.getsize(path) / 1048576))


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--release", action="store_true",
                        help="also build the installer and checksums")
    args = parser.parse_args()

    version = read_version()
    exe = build_exe(version)
    if args.release:
        build_release(version, exe, build_exe(version, onedir=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
