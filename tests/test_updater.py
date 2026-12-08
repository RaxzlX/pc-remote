import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

import updater  # noqa: E402
import version  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _release(tag, assets):
    return {"tag_name": tag, "name": tag, "body": "notes",
            "html_url": "https://example/rel", "assets": assets}


class VersionTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("10.0.1"), (10, 0, 1))
        self.assertIsNone(updater.parse_version("v1.2"))
        self.assertIsNone(updater.parse_version("v1.2.3-beta"))
        self.assertIsNone(updater.parse_version(None))

    def test_is_newer_compares_numerically(self):
        self.assertTrue(updater.is_newer("1.10.0", "1.9.9"))
        self.assertFalse(updater.is_newer("1.0.0", "1.0.0"))
        self.assertFalse(updater.is_newer("0.9.0", "1.0.0"))
        self.assertFalse(updater.is_newer("garbage", "1.0.0"))

    def test_app_version_is_valid(self):
        self.assertIsNotNone(updater.parse_version(version.__version__))


class AssetTests(unittest.TestCase):
    ASSETS = [
        {"name": "PC-Remote-Setup-1.2.0.exe"},
        {"name": "PC-Remote-1.2.0-portable.exe"},
        {"name": "SHA256SUMS.txt"},
    ]

    def test_picks_build_for_install_type(self):
        rel = updater.Release(_release("v1.2.0", self.ASSETS))
        self.assertEqual(rel.asset(True)["name"], "PC-Remote-Setup-1.2.0.exe")
        self.assertEqual(rel.asset(False)["name"],
                         "PC-Remote-1.2.0-portable.exe")

    def test_missing_build(self):
        rel = updater.Release(_release("v1.2.0", self.ASSETS[2:]))
        self.assertIsNone(rel.asset(True))

    def test_parse_sums(self):
        h = "a" * 64
        sums = updater.parse_sums("%s  one.exe\n%s *two.exe\nnot a line\n"
                                  % (h, h.upper()))
        self.assertEqual(sums, {"one.exe": h, "two.exe": h})


class CheckTests(unittest.TestCase):
    def test_anonymous_first(self):
        data = json.dumps(_release("v99.0.0", [])).encode()
        with mock.patch.object(updater, "_request",
                               return_value=_Resp(data)) as req,                 mock.patch.object(updater, "find_token") as find:
            release, token = updater.check()
        self.assertEqual(release.version, "99.0.0")
        self.assertIsNone(token)
        self.assertIsNone(req.call_args[0][1])
        find.assert_not_called()

    def test_falls_back_to_token_when_refused(self):
        data = json.dumps(_release("v99.0.0", [])).encode()
        calls = []

        def fake(url, token, accept=None):
            calls.append(token)
            if not token:
                raise updater.UpdateError("nope", 404)
            return _Resp(data)

        with mock.patch.object(updater, "_request", side_effect=fake),                 mock.patch.object(updater, "find_token", return_value="t"):
            release, token = updater.check()
        self.assertEqual(calls, [None, "t"])
        self.assertEqual(token, "t")

    def test_refused_without_token_reports_error(self):
        with mock.patch.object(updater, "_request",
                               side_effect=updater.UpdateError("x", 404)),                 mock.patch.object(updater, "find_token", return_value=None):
            with self.assertRaises(updater.UpdateError):
                updater.check()

    def test_newer_release_found(self):
        data = json.dumps(_release("v99.0.0", [])).encode()
        with mock.patch.object(updater, "_request",
                               return_value=_Resp(data)):
            release, token = updater.check("tok")
        self.assertEqual(release.version, "99.0.0")
        self.assertEqual(token, "tok")

    def test_same_version_is_not_an_update(self):
        data = json.dumps(_release("v" + version.__version__, [])).encode()
        with mock.patch.object(updater, "_request",
                               return_value=_Resp(data)):
            release, _ = updater.check("tok")
        self.assertIsNone(release)


class DownloadTests(unittest.TestCase):
    PAYLOAD = b"new build" * 1000

    def _release(self, digest):
        asset = {"name": "PC-Remote-1.2.0-portable.exe", "url": "u",
                 "size": len(self.PAYLOAD), "digest": digest}
        return updater.Release(_release("v1.2.0", [asset]))

    def test_verified_download(self):
        good = "sha256:" + hashlib.sha256(self.PAYLOAD).hexdigest()
        seen = []
        with mock.patch.object(updater, "_request",
                               return_value=_Resp(self.PAYLOAD)):
            path = updater.download(self._release(good), "tok", False,
                                    lambda d, t: seen.append((d, t)))
        try:
            with open(path, "rb") as fh:
                self.assertEqual(fh.read(), self.PAYLOAD)
            self.assertEqual(seen[-1], (len(self.PAYLOAD), len(self.PAYLOAD)))
        finally:
            os.remove(path)
            os.rmdir(os.path.dirname(path))

    def test_bad_checksum_is_rejected_and_deleted(self):
        bad = "sha256:" + "0" * 64
        folder = tempfile.mkdtemp()
        with mock.patch.object(updater, "_request",
                               return_value=_Resp(self.PAYLOAD)),                 mock.patch.object(updater.tempfile, "mkdtemp",
                                  return_value=folder):
            with self.assertRaises(updater.UpdateError):
                updater.download(self._release(bad), "tok", False)
        self.assertFalse(os.path.exists(folder))

    def test_no_checksum_refuses(self):
        with self.assertRaises(updater.UpdateError):
            updater.download(self._release(""), "tok", False)


class PortableApplyTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.exe = os.path.join(self.dir, "PC Remote.exe")
        self.new = os.path.join(self.dir, "download.exe")
        with open(self.exe, "w") as fh:
            fh.write("old")
        with open(self.new, "w") as fh:
            fh.write("new")
        self.patches = [
            mock.patch.object(updater.paths, "is_frozen", return_value=True),
            mock.patch.object(updater.sys, "executable", self.exe),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def _read(self, path):
        with open(path) as fh:
            return fh.read()

    def test_swaps_and_relaunches(self):
        with mock.patch.object(updater.subprocess, "Popen") as popen:
            updater.apply(self.new, installed=False)
        self.assertEqual(self._read(self.exe), "new")
        self.assertEqual(self._read(self.exe + ".old"), "old")
        popen.assert_called_once()
        updater.cleanup_old_versions()
        self.assertFalse(os.path.exists(self.exe + ".old"))

    def test_rolls_back_when_move_fails(self):
        with mock.patch.object(updater.shutil, "move",
                               side_effect=OSError("disk full")),                 mock.patch.object(updater.subprocess, "Popen") as popen:
            with self.assertRaises(updater.UpdateError):
                updater.apply(self.new, installed=False)
        self.assertEqual(self._read(self.exe), "old")
        popen.assert_not_called()

    def test_installed_runs_setup_silently(self):
        with mock.patch.object(updater.subprocess, "Popen") as popen:
            updater.apply(self.new, installed=True)
        args = popen.call_args[0][0]
        self.assertEqual(args[0], self.new)
        self.assertTrue(popen.call_args[1]["creationflags"] & 0x01000000)
        self.assertIn("/VERYSILENT", args)
        self.assertIn("/RELAUNCH", args)


class RedirectTests(unittest.TestCase):
    def test_token_not_sent_to_other_host(self):
        handler = updater._DropAuthOnRedirect()
        req = urllib.request.Request(
            "https://api.github.com/repos/x/y/releases/assets/1",
            headers={"Authorization": "Bearer secret", "Accept": "a"})
        new = handler.redirect_request(
            req, None, 302, "Found", {},
            "https://objects.githubusercontent.com/signed")
        self.assertNotIn("Authorization", new.headers)

    def test_token_kept_on_same_host(self):
        handler = updater._DropAuthOnRedirect()
        req = urllib.request.Request(
            "https://api.github.com/a", headers={"Authorization": "Bearer s"})
        new = handler.redirect_request(req, None, 302, "Found", {},
                                       "https://api.github.com/b")
        self.assertIn("Authorization", new.headers)


if __name__ == "__main__":
    unittest.main()
