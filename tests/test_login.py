"""自动登录：何时登录、登录结果怎么判、失败后怎么收场。全程离线。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ns_tg_bridge import login, turnstile  # noqa: E402
from ns_tg_bridge.store import Store  # noqa: E402

DAY = 86400
AT = 1_800_000_000
OK_LIST = (200, {"success": True, "msgArray": [1, 2]})


class DecideTests(unittest.TestCase):
    def test_when_to_login(self):
        self.assertEqual(login.decide(AT + 24.9 * DAY, AT, "ok", {}), "")
        self.assertEqual(login.decide(AT + 25 * DAY, AT, "ok", {}), "renew")
        self.assertEqual(login.decide(AT, 0, "ok", {}), "renew")                       # 不知道 Cookie 多旧
        self.assertEqual(login.decide(AT + DAY, AT, "login-bad", {}), "expired")
        for other in ("cf-blocked", "browser-down", "alerted", "ns-stale", "tg-stale"):  # 与登录无关
            self.assertEqual(login.decide(AT + DAY, AT, other, {}), "", other)

    def test_gap_and_stop(self):
        now = AT + 26 * DAY
        st = {"cookie_at": AT, "reason": "renew", "fails": 1, "last_try": now - login.GAP + 60}
        self.assertEqual(login.decide(now, AT, "ok", st), "")
        self.assertEqual(login.decide(now + 120, AT, "ok", st), "renew")
        st["fails"] = login.MAX_FAILS
        self.assertEqual(login.decide(now + DAY, AT, "ok", st), "")
        self.assertEqual(login.decide(now + DAY, AT, "login-bad", st), "expired")       # 真失效了再给一轮机会
        self.assertEqual(login.decide(now + 60 * DAY, AT + 30 * DAY, "ok", st), "renew")  # 换过 Cookie 重新计


class SignInTests(unittest.TestCase):
    def run_with(self, status, body, cookies=None):
        text = body if isinstance(body, str) else json.dumps(body)
        with mock.patch.object(login, "_post", return_value=(status, text, cookies or {})):
            return login.sign_in("u", "p", "t")

    def test_success_drops_cloudflare_cookies(self):
        ck = self.run_with(200, {"success": True}, {"session": "a", "pjwt": "b", "cf_clearance": "x", "__cf_bm": "y"})
        self.assertEqual(ck, "session=a; pjwt=b")

    def test_failures(self):
        for final, args in (
            (True, (200, {"success": True, "need2FA": True, "otpSession": "x"}, {"session": "a"})),
            (True, (200, {"success": True, "redirect": "/emailSignIn.html?email=demo%40example.com"})),
            (False, (200, {"success": False, "message": "用户名/邮箱或密码错误"})),
            (False, (403, "<title>NodeSeek | security check</title>")),
            (False, (502, "bad gateway")),
        ):
            with self.assertRaises(login.LoginError) as cm:
                self.run_with(*args)
            self.assertEqual(cm.exception.final, final, args)
            self.assertNotIn("example.com", str(cm.exception))

    def test_network_error_hides_details(self):
        with mock.patch.object(login, "_post", side_effect=OSError("password=s3cr3t")):
            with self.assertRaises(login.LoginError) as cm:
                login.sign_in("u", "p", "t")
        self.assertNotIn("s3cr3t", str(cm.exception))


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = Store.open(self.tmp.name)
        for k, v in (("ns_username", "demo_user"), ("ns_password", "pw"), ("ns_cookie", "session=old")):
            self.s.set_secret(k, v)
        self.s.set("ns_cookie_at", str(int(time.time() - 26 * DAY)))
        self.said = []

    def state(self):
        return json.loads(self.s.get("login_state") or "{}")

    def auto(self, detail="ok", sign_in=None, listing=OK_LIST, token=None):
        with mock.patch.object(login, "get_token", **(token or {"return_value": "t"})), \
                mock.patch.object(login, "sign_in", **(sign_in or {"return_value": "session=new"})) as si, \
                mock.patch.object(login.bridge, "ns_request", return_value=listing):
            login.auto(self.s, detail, self.said.append)
        return si


class AutoTests(StoreCase):
    def test_success_is_silent(self):
        self.auto()
        self.assertEqual((self.s.get_secret("ns_cookie"), self.said, self.state()["fails"]), ("session=new", [], 0))
        self.assertLess(time.time() - int(self.s.get("ns_cookie_at")), 5)
        self.assertFalse(self.auto().called)                                          # 刚换过，不再登录

    def test_disabled_without_password(self):
        self.s.set_secret("ns_password", "")
        self.assertFalse(self.auto("login-bad").called)
        self.assertEqual(self.said, [])

    def test_failure_keeps_old_cookie_and_waits(self):
        fail = {"side_effect": login.LoginError("密码 <错误>")}
        self.auto(sign_in=fail)
        self.assertEqual((self.s.get_secret("ns_cookie"), self.state()["fails"]), ("session=old", 1))
        self.assertIn("密码 &lt;错误&gt;", self.said[0])
        self.assertIn("12 小时后自动再试", self.said[0])
        self.assertFalse(self.auto(sign_in=fail).called)                              # 12 小时内不再试
        self.assertEqual(len(self.said), 1)

    def test_unusable_new_cookie_not_saved(self):
        self.auto("login-bad", listing=(403, login.bridge.CF_BLOCK))
        self.assertEqual(self.s.get_secret("ns_cookie"), "session=old")
        self.assertIn("没有保存", self.said[0])

    def test_final_error_stops_at_once(self):
        self.auto(sign_in={"side_effect": login.LoginError("开了两步验证", final=True)})
        self.assertEqual(self.state()["fails"], login.MAX_FAILS)
        self.assertNotIn("自动再试", self.said[0])

    def test_unexpected_error_is_reported(self):
        with self.assertLogs(login.log, "ERROR"):
            self.auto(sign_in={"side_effect": KeyError("x")})
        self.assertIn("KeyError", self.said[0])

    def test_attempt_recorded_before_login(self):
        """登录中途进程被杀，也要算试过一次，否则重启后会不停重试。"""
        with self.assertRaises(KeyboardInterrupt):
            self.auto(sign_in={"side_effect": KeyboardInterrupt})
        self.assertEqual(self.state()["fails"], 1)


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def fake(self, body):
        """假的 xvfb-run：最后一个参数是工作目录。"""
        path = os.path.join(self.dir, "xvfb-run")
        with open(path, "w") as fh:
            fh.write('#!/bin/bash\nW="${@: -1}"\n' + body + "\n")
        os.chmod(path, 0o755)
        return mock.patch.dict(os.environ, {"PATH": f"{self.dir}:{os.environ['PATH']}", "NS_BRIDGE_CHROME": "/x/chrome"})

    def test_token_returned_on_second_try(self):
        with self.fake(f'if [ -e {self.dir}/once ]; then echo tok > "$W/token"; else touch {self.dir}/once; echo 没过; fi'):
            with self.assertLogs(login.log, "WARNING"):
                self.assertEqual(login.get_token(), "tok")

    def test_no_token_means_password_not_sent(self):
        with self.fake("echo 点击后没有拿到 token; exit 1"), self.assertLogs(login.log, "WARNING"):
            with self.assertRaises(login.LoginError) as cm:
                login.get_token()
        self.assertIn("密码没有提交", str(cm.exception))
        self.assertFalse(cm.exception.final)

    def test_missing_tools_are_final(self):
        with mock.patch.dict(os.environ, {"PATH": self.dir, "NS_BRIDGE_CHROME": ""}):
            with self.assertRaises(login.LoginError) as cm:
                login.get_token()
        self.assertTrue(cm.exception.final)

    def test_leftover_processes_killed(self):
        with self.fake(f"sleep 300 >/dev/null 2>&1 & echo $! > {self.dir}/pid; echo tok > \"$W/token\""):
            login.get_token()
        with open(f"{self.dir}/pid") as fh:
            pid = fh.read().strip()
        for _ in range(50):
            stat = subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True).stdout.strip()
            if not stat or stat.startswith("Z"):
                return
            time.sleep(.1)
        self.fail("残留进程没有被清掉")

    def test_waits_until_widget_has_size(self):
        """组件刚插入时没有尺寸（null），要等排好版，不能拿 0×0 的位置去点。"""
        box = {"x": 200, "y": 260, "w": 700, "h": 70}
        replies = iter(["null", "null", json.dumps(box)])

        async def evaluate(_js):
            return next(replies)

        self.assertEqual(asyncio.run(turnstile.wait_widget(evaluate, 5, step=0)), box)

        async def never(_js):
            return "null"

        with self.assertRaises(RuntimeError):
            asyncio.run(turnstile.wait_widget(never, .05, step=.01))


if __name__ == "__main__":
    unittest.main()
