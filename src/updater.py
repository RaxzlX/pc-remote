"""
Self-updater backed by GitHub Releases.

The repository is public, so no sign-in is needed. Only if GitHub refuses an
anonymous request (a private fork, or the hourly anonymous rate limit) does it
retry with a token from GH_TOKEN / GITHUB_TOKEN or the GitHub CLI's login.
Nothing is stored by this module.

Each release carries two builds plus checksums:

    PC-Remote-Setup-<version>.exe     used when the app was installed
    PC-Remote-<version>-portable.exe  used when the exe was just copied
    SHA256SUMS.txt

A download is only ever run after its SHA-256 matches the digest GitHub
reports for the asset (or, failing that, SHA256SUMS.txt).

Installed: the new setup runs silently, waits for this process to exit,
upgrades in place and starts the app again.
Portable: the running exe is renamed to *.old (Windows allows renaming a
running exe, just not overwriting it), the new one takes its name and is
started, and the leftover is removed on the next launch.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import paths
import version

API_ROOT = "https://api.github.com"
USER_AGENT = "PC-Remote-Updater/%s" % version.__version__
TIMEOUT = 20

SETUP_RE = re.compile(r"^PC-Remote-Setup-[\d.]+\.exe$", re.I)
PORTABLE_RE = re.compile(r"^PC-Remote-[\d.]+-portable\.exe$", re.I)
SUMS_NAME = "SHA256SUMS.txt"


class UpdateError(Exception):
    """A failure worth showing the user as-is."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


# -- versions ------------------------------------------------------------

def parse_version(text):
    """'v1.2.3' -> (1, 2, 3). Anything else (pre-releases too) -> None."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(p) for p in match.groups()) if match else None


def is_newer(remote, local=version.__version__):
    r, l = parse_version(remote), parse_version(local)
    return bool(r and l and r > l)


# -- auth ----------------------------------------------------------------

def _no_window():
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return info


def _gh_executable():
    found = shutil.which("gh")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles"),
                 os.environ.get("ProgramFiles(x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            candidate = os.path.join(base, "GitHub CLI", "gh.exe")
            if os.path.exists(candidate):
                return candidate
    return None


def find_token():
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    gh = _gh_executable()
    if not gh:
        return None
    try:
        result = subprocess.run([gh, "auth", "token"], capture_output=True,
                                text=True, timeout=10,
                                startupinfo=_no_window())
    except Exception:
        return None
    token = (result.stdout or "").strip()
    return token if result.returncode == 0 and token else None


# -- http ----------------------------------------------------------------

class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """
    Asset downloads redirect to a pre-signed storage URL. That host rejects
    a request carrying a second credential, and it has no business seeing
    the GitHub token anyway, so strip it whenever the host changes.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            old_host = urllib.parse.urlsplit(req.full_url).hostname
            new_host = urllib.parse.urlsplit(newurl).hostname
            if old_host != new_host:
                for key in list(new.headers):
                    if key.lower() == "authorization":
                        del new.headers[key]
                new.unredirected_hdrs.pop("Authorization", None)
        return new


_opener = urllib.request.build_opener(_DropAuthOnRedirect)


def _request(url, token, accept="application/vnd.github+json"):
    req = urllib.request.Request(url, headers={
        "Accept": accept,
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    if token:
        req.add_header("Authorization", "Bearer %s" % token)
    try:
        return _opener.open(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429) and not token:
            raise UpdateError("GitHub is limiting update checks from this "
                              "network. Try again in an hour.", exc.code)
        if exc.code in (401, 403):
            raise UpdateError("GitHub refused the request (%d)." % exc.code,
                              exc.code)
        if exc.code == 404:
            raise UpdateError("No published release was found on GitHub.",
                              exc.code)
        raise UpdateError("GitHub returned an error (%d)." % exc.code,
                          exc.code)
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UpdateError("Could not reach GitHub: %s" % reason)


# -- releases ------------------------------------------------------------

class Release:
    def __init__(self, data):
        self.tag = data.get("tag_name") or ""
        self.version = self.tag.lstrip("vV")
        self.name = data.get("name") or self.tag
        self.notes = (data.get("body") or "").strip()
        self.page_url = data.get("html_url") or ""
        self.assets = list(data.get("assets") or [])

    def asset(self, installed):
        pattern = SETUP_RE if installed else PORTABLE_RE
        for asset in self.assets:
            if pattern.match(asset.get("name") or ""):
                return asset
        return None

    def __repr__(self):
        return "Release(%s)" % self.tag


def latest_release(token):
    url = "%s/repos/%s/releases/latest" % (API_ROOT, version.REPO)
    with _request(url, token) as resp:
        data = json.load(resp)
    release = Release(data)
    if not parse_version(release.tag):
        raise UpdateError("The latest release tag (%r) isn't a version "
                          "number." % release.tag)
    return release


def check(token=None):
    """
    Returns (release, token) when a newer version is published, else
    (None, token). token is whatever the request needed (usually None) and
    should be passed on to download(). Raises UpdateError for anything the
    user should see.
    """
    try:
        release = latest_release(token)
    except UpdateError as exc:
        if token or exc.status not in (401, 403, 404, 429):
            raise
        token = find_token()
        if not token:
            raise
        release = latest_release(token)
    if not is_newer(release.version):
        return None, token
    return release, token


# -- download ------------------------------------------------------------

def _expected_sha256(release, asset, token):
    digest = (asset.get("digest") or "").strip()
    if digest.lower().startswith("sha256:"):
        return digest.split(":", 1)[1].lower()

    for other in release.assets:
        if (other.get("name") or "").lower() == SUMS_NAME.lower():
            with _request(other["url"], token, "application/octet-stream") as r:
                text = r.read().decode("utf-8", "replace")
            return parse_sums(text).get(asset["name"])
    return None


def parse_sums(text):
    """'<hex>  <name>' lines, as written by sha256sum, -> {name: hex}."""
    sums = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            sums[parts[1].lstrip("*").strip()] = parts[0].lower()
    return sums


def download(release, token, installed, progress=None):
    """
    Fetch the right build for this copy into a temp folder and verify it.
    progress(done_bytes, total_bytes) is called from this thread.
    """
    asset = release.asset(installed)
    if not asset:
        raise UpdateError("Release %s has no %s build." % (
            release.tag, "installer" if installed else "portable"))

    expected = _expected_sha256(release, asset, token)
    if not expected:
        raise UpdateError("Release %s has no checksum for %s, so it "
                          "can't be verified." % (release.tag, asset["name"]))

    folder = tempfile.mkdtemp(prefix="pcremote-update-")
    target = os.path.join(folder, asset["name"])
    total = int(asset.get("size") or 0)
    hasher = hashlib.sha256()
    done = 0

    with _request(asset["url"], token, "application/octet-stream") as resp, \
            open(target, "wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            hasher.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)

    if hasher.hexdigest() != expected:
        shutil.rmtree(folder, ignore_errors=True)
        raise UpdateError("The download didn't match its checksum and was "
                          "discarded. Try again later.")
    return target


# -- apply ---------------------------------------------------------------

def log(message):
    """Append to update.log in the data folder, for diagnosing field issues."""
    try:
        with open(paths.data("update.log"), "a", encoding="utf-8") as fh:
            fh.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                   message))
    except Exception:
        pass


def _spawn_detached(args):
    """
    Start a process that must outlive this one.

    A onefile build runs inside its launcher's job object, and anything we
    start inherits it, so the new process could be torn down with us. Ask to
    break away from the job first; if the job forbids that, start it plainly.
    """
    detached = 0x00000008 | 0x00000200      # DETACHED_PROCESS | NEW_PROCESS_GROUP
    breakaway = 0x01000000                  # CREATE_BREAKAWAY_FROM_JOB
    # PyInstaller marks its own processes through environment variables; a
    # fresh copy of the app (the relaunch) must not inherit them or it would
    # think it is part of this, soon-dead, instance.
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for key in list(env):
        if key.startswith("_PYI_") or key == "_MEIPASS2":
            del env[key]
    try:
        return subprocess.Popen(args, creationflags=detached | breakaway,
                                close_fds=True, env=env)
    except OSError as exc:
        log("breakaway refused (%s); starting without it" % exc)
        return subprocess.Popen(args, creationflags=detached, close_fds=True,
                                env=env)

def can_apply():
    """Only a built exe can replace itself; a source checkout uses git."""
    return paths.is_frozen()


def apply(downloaded, installed):
    """
    Start the swap. The caller must quit the app straight afterwards.
    """
    if not can_apply():
        raise UpdateError("Running from source: update with git instead.")

    if installed:
        args = [downloaded, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                "/RELAUNCH", "/LOG=%s" % paths.data("update-setup.log")]
        try:
            proc = _spawn_detached(args)
        except OSError as exc:
            log("could not start installer: %s" % exc)
            raise UpdateError("Couldn't start the installer: %s" % exc)
        log("started installer %s (pid %d)" % (os.path.basename(downloaded),
                                              proc.pid))
        return

    current = os.path.abspath(sys.executable)
    backup = current + ".old"
    try:
        if os.path.exists(backup):
            os.remove(backup)
    except OSError:
        backup = "%s.%d.old" % (current, os.getpid())
    try:
        os.replace(current, backup)
    except OSError as exc:
        raise UpdateError("Couldn't replace the running app: %s" % exc)
    try:
        shutil.move(downloaded, current)
    except Exception as exc:
        os.replace(backup, current)       # put the old one back
        raise UpdateError("Couldn't install the new version: %s" % exc)
    log("swapped portable exe; relaunching")
    _spawn_detached([current])


def cleanup_old_versions():
    """Remove the *.old left behind by a portable update."""
    if not paths.is_frozen():
        return
    folder = os.path.dirname(os.path.abspath(sys.executable))
    base = os.path.basename(sys.executable).lower()
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        lower = name.lower()
        if lower.startswith(base) and lower.endswith(".old"):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
