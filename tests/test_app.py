"""存储、配置工具、浏览器服务客户端、入口。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ns_tg_bridge import browser, core  # noqa: E402
from ns_tg_bridge.store import Store  # noqa: E402

TOKEN = "123456789:" + "A" * 35
COOKIE = "session=s3cr3t; pjwt=x"


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def test_secrets_encrypted_and_files_private(self):
        s = Store.open(self.dir)
        s.set_secret("ns_cookie", COOKIE)
        self.assertEqual(Store.open(self.dir).get_secret("ns_cookie"), COOKIE)
        for name in os.listdir(self.dir):
            with open(os.path.join(self.dir, name), "rb") as fh:
                self.assertNotIn(b"s3cr3t", fh.read())
        for name in ("bridge.db", "master.key"):
            self.assertEqual(os.stat(os.path.join(self.dir, name)).st_mode & 0o777, 0o600)

    def test_lost_key_refuses_to_start(self):
        s = Store.open(self.dir)
        s.set("plain", "1")
        os.unlink(s.key_path)
        s = Store.open(self.dir)                         # 还没有密文：可以生成新密钥
        s.set_secret("ns_cookie", COOKIE)
        os.unlink(s.key_path)
        with self.assertRaises(RuntimeError):
            Store.open(self.dir)

    def test_empty_secret_removes_key(self):
        s = Store.open(self.dir)
        s.set_secret("x", "1")
        s.set_secret("x", "")
        self.assertIsNone(s.get("x"))


class SetupToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {**os.environ, "NS_BRIDGE_DATA": self.tmp.name}

    def run_tool(self, *args, stdin=""):
        return subprocess.run([sys.executable, os.path.join(ROOT, "tools", "bridge_setup.py"), *args], input=stdin,
                              capture_output=True, text=True, env=self.env, timeout=60)

    def test_full_setup_then_update_cookie_only(self):
        r = self.run_tool("--my-uid", "100", "--owner", "999", stdin=f"BOT_TOKEN={TOKEN}\nNS_COOKIE={COOKIE}\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("s3cr3t", r.stdout)
        self.assertNotIn(TOKEN, r.stdout)
        r = self.run_tool(stdin="NS_COOKIE=Cookie: session=new; cf_clearance=zz; smac=1\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = Store.open(self.tmp.name)
        self.assertEqual(s.get_secret("ns_cookie"), "session=new; smac=1")
        self.assertEqual((s.get_secret("dm_bot_token"), s.get("dm_my_uid"), s.get("dm_owner_chat_id")), (TOKEN, "100", "999"))

    def test_disable_survives_later_updates(self):
        self.run_tool("--my-uid", "100", "--owner", "999", stdin=f"BOT_TOKEN={TOKEN}\nNS_COOKIE={COOKIE}\n")
        self.assertEqual(self.run_tool("--disable").returncode, 0)
        self.assertEqual(self.run_tool(stdin="NS_COOKIE=session=2\n").returncode, 1)
        self.assertEqual(Store.open(self.tmp.name).get("dm_enabled"), "0")
        self.assertEqual(self.run_tool("--enable").returncode, 0)

    def test_bad_input_rejected_without_echo(self):
        for stdin in ("NS_COOKIE=s3cr3t", "WRONG=s3cr3t", "s3cr3t", "BOT_TOKEN=s3cr3t"):
            r = self.run_tool(stdin=stdin)
            self.assertEqual(r.returncode, 2, stdin)
            self.assertNotIn("s3cr3t", r.stdout + r.stderr)

    def test_login_credentials_encrypted_and_removable(self):
        r = self.run_tool(stdin="NS_USERNAME=demo_user\nNS_PASSWORD=p=s3cr3t\n")
        self.assertNotIn("s3cr3t", r.stdout + r.stderr)
        s = Store.open(self.tmp.name)
        self.assertEqual((s.get_secret("ns_username"), s.get_secret("ns_password")), ("demo_user", "p=s3cr3t"))
        self.assertTrue(s.get("ns_password").startswith("gAAAA"))
        self.run_tool("--no-login")
        self.assertIsNone(s.get("ns_username"))
        self.assertIsNone(s.get("ns_password"))

    def test_unconfigured_bridge_exits_2(self):
        r = subprocess.run([sys.executable, "-m", "ns_tg_bridge"], cwd=ROOT, env=self.env, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 2, r.stderr)


class BrowserServiceTests(unittest.TestCase):
    """对着一个真的本地 HTTP 服务验证接口约定。"""

    def setUp(self):
        self.seen, self.reply = [], {"ok": True, "status": 200, "text": "{}"}
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.seen.append((self.path, self.headers["X-Auth-Token"], body))
                out = json.dumps(outer.reply).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def test_fetch_contract(self):
        out = browser.fetch(self.base + "/", "tok", "GET", "https://x/", {"Accept": "a"}, None, "c=1", binary=True)
        self.assertEqual(out["status"], 200)
        self.assertEqual(self.seen, [("/fetch", "tok", {"url": "https://x/", "method": "GET", "headers": {"Accept": "a"},
                                                       "body": None, "cookie": "c=1", "binary": True})])

    def test_errors_mapped(self):
        self.reply = {"ok": False, "error": "超时仍停在安全验证页"}
        with self.assertRaises(core.BrowserBlocked):
            browser.fetch(self.base, "t", "GET", "https://x/", {}, None, "")
        self.reply = {"ok": False, "error": "browser crashed"}
        with self.assertRaises(RuntimeError) as cm:
            browser.fetch(self.base, "t", "GET", "https://x/", {}, None, "")
        self.assertNotIsInstance(cm.exception, core.BrowserBlocked)

    def test_started_on_demand_only_when_down(self):
        with mock.patch.object(browser.subprocess, "run") as run:
            browser.ensure_started(self.base, "browser.service")      # 已在监听
            browser.ensure_started(self.base, "")                     # 没配单元名
            self.assertFalse(run.called)
            with socket.socket() as s:                                # 找一个没人监听的端口
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            browser.ensure_started(f"http://127.0.0.1:{port}", "browser.service", wait_s=0)
            self.assertEqual(run.call_args.args[0], ["systemctl", "start", "--no-block", "browser.service"])


if __name__ == "__main__":
    unittest.main()
