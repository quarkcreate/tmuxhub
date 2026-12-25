"""1.1.9 图片上传：魔数、大小、权限、路径穿越、清理与口令。"""
import http.client
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import util

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 32
NAME_RE = __import__("re").compile(r"^\d{8}-\d{6}-[0-9a-f]{8}\.(png|jpg|gif|webp)$")


class UploadTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        self.tmpdir = self.tmp / "tmpdir"
        self.tmpdir.mkdir(parents=True)
        for k, v in env.items():
            os.environ[k] = str(v)
        os.environ["HUB_TMP_DIR"] = str(self.tmpdir)
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.MULTI = True
        self.ui.PROJECT = "alpha"
        self.ui.HOME = self.tmp / "projects" / "alpha"
        self.ui.HOME.mkdir(parents=True)
        (self.tmp / "projects.json").write_text(json.dumps(
            {"projects": {"alpha": {"name": "alpha", "dir": str(self.ui.HOME)}}}))
        self.ui.TOKEN = "test-token"
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.th.join(timeout=2)
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def post(self, data, token="test-token", headers=None):
        h = {"Origin": "http://127.0.0.1"}
        if token is not None:
            h["X-UI-Token"] = token
        if headers:
            h.update(headers)
        req = urllib.request.Request(self.base + "/api/upload?project=alpha",
                                     data=data, method="POST", headers=h)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                body = json.loads(body)
            except ValueError:
                pass
            return e.code, body

    def files(self):
        root = self.tmpdir / "attachments"
        return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []

    def test_png_upload_generated_name_permissions_and_traversal_header_ignored(self):
        code, j = self.post(PNG, headers={"X-Filename": "../../evil.png", "Content-Type": "text/plain"})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["ok"])
        p = Path(j["path"])
        self.assertTrue(p.is_absolute())
        self.assertEqual(p.parent, self.tmpdir / "attachments" / "alpha")
        self.assertRegex(j["name"], NAME_RE)
        self.assertEqual(j["name"], p.name)
        self.assertEqual(j["size"], len(PNG))
        self.assertEqual(p.read_bytes(), PNG)
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.tmpdir / "attachments").stat().st_mode & 0o777, 0o700)
        self.assertEqual(p.parent.stat().st_mode & 0o777, 0o700)
        self.assertFalse(any("evil" in str(x) for x in self.files()))

    def test_accepts_jpg_gif_webp_by_magic(self):
        for data, ext in ((JPG, "jpg"), (GIF, "gif"), (WEBP, "webp")):
            code, j = self.post(data)
            self.assertEqual(code, 200, (ext, j))
            self.assertTrue(j["path"].endswith("." + ext))

    def test_rejects_spoofed_magic_svg_and_non_images(self):
        before = set(self.files())
        for data in (b"MZ\x90\x00" + b"x" * 20,
                     b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
                     b"not an image",
                     b"\x89PNG\r\n\x1a\n"[:4]):
            code, j = self.post(data, headers={"Content-Type": "image/png", "X-Filename": "x.png"})
            self.assertEqual(code, 415, (data[:12], j))
            self.assertFalse(j["ok"])
        self.assertEqual(set(self.files()), before)

    def test_rejects_oversize_without_reading_full_body(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=5)
        try:
            conn.putrequest("POST", "/api/upload?project=alpha")
            conn.putheader("X-UI-Token", "test-token")
            conn.putheader("Origin", "http://127.0.0.1")
            conn.putheader("Content-Length", str(10 * 1024 * 1024 + 1))
            conn.endheaders()
            r = conn.getresponse()
            self.assertEqual(r.status, 413)
            d = json.loads(r.read().decode())
            self.assertFalse(d["ok"])
        finally:
            conn.close()
        self.assertEqual(self.files(), [])

    def test_requires_token_and_origin(self):
        code, _ = self.post(PNG, token=None)
        self.assertEqual(code, 403)
        req = urllib.request.Request(self.base + "/api/upload?project=alpha", data=PNG, method="POST",
                                     headers={"X-UI-Token": "test-token"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(e.exception.code, 403)
        self.assertEqual(self.files(), [])

    def test_cleanup_only_removes_old_generated_files(self):
        root = self.tmpdir / "attachments"
        d = root / "alpha"
        d.mkdir(parents=True)
        old = d / "20200101-000000-abcdef12.png"
        new = d / "20200101-000000-1234abcd.png"
        unknown = d / "keep.txt"
        other = d / "20200101-000000-deadbeef.exe"
        for p in (old, new, unknown, other):
            p.write_bytes(b"x")
        now = 1_800_000_000
        old_ts = now - 8 * 86400
        for p in (old, unknown, other):
            os.utime(p, (old_ts, old_ts))
        os.utime(new, (now - 60, now - 60))
        n = self.ui.cleanup_attachments(root, now=now)
        self.assertEqual(n, 1)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertTrue(unknown.exists())
        self.assertTrue(other.exists())

    def test_maybe_cleanup_is_throttled_daily(self):
        root = self.tmpdir / "attachments" / "alpha"
        root.mkdir(parents=True)
        old = root / "20200101-000000-abcdef12.png"
        old.write_bytes(b"x")
        now = 1_800_000_000
        os.utime(old, (now - 8 * 86400, now - 8 * 86400))
        self.ui._ATTACH_CLEAN.update({"ts": 0, "root": ""})
        self.assertEqual(self.ui.maybe_cleanup_attachments(now=now), 1)
        self.assertFalse(old.exists())

    def test_images_support_metadata(self):
        self.assertIs(self.ui._images_support("claude", self.ui.provider_config("claude")), True)
        self.assertIs(self.ui._images_support("agy", self.ui.provider_config("agy")), False)
        self.assertEqual(self.ui._images_support("codex", {}), True)

    def test_rejects_symlink_project_dir_and_attachment_root(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        root = self.tmpdir / "attachments"
        root.mkdir(parents=True)
        (root / "alpha").symlink_to(outside, target_is_directory=True)
        code, j = self.post(PNG)
        self.assertEqual(code, 400, j)
        self.assertFalse(j["ok"])
        self.assertEqual(list(outside.iterdir()), [])
        (root / "alpha").unlink()
        root.rmdir()
        outside2 = self.tmp / "outside2"
        outside2.mkdir()
        root.symlink_to(outside2, target_is_directory=True)
        code, j = self.post(PNG)
        self.assertEqual(code, 400, j)
        self.assertFalse(j["ok"])
        self.assertEqual(list(outside2.iterdir()), [])

    def test_tmp_dir_symlink_allowed_and_resolved_parent(self):
        real = self.tmp / "real-tmp"
        real.mkdir()
        link = self.tmp / "link-tmp"
        link.symlink_to(real, target_is_directory=True)
        p = self.ui.save_attachment(PNG, root=link / "attachments", project="alpha")
        self.assertTrue(p.is_absolute())
        self.assertEqual(p.parent, real.resolve() / "attachments" / "alpha")
        self.assertEqual(p.read_bytes(), PNG)


if __name__ == "__main__":
    unittest.main()
