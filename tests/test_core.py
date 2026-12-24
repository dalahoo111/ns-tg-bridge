"""传输层：直连优先、被拦转浏览器、分清「IP 被拦」与「登录失效」。"""

from __future__ import annotations

import base64
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ns_tg_bridge import bridge, core  # noqa: E402

API = "https://www.nodeseek.com/api/notification/unread-count"
PNG = "https://www.nodeseek.com/static/image/sticker/a/1.png"
CF_PAGE = "<html><title>Just a moment...</title>cf-chl</html>"
# NodeSeek 自己的拦截页，接口路径上的版本不含任何 Cloudflare 字样
SEC_PAGE = ('<!doctype html> <html lang="en"> <head> <meta charset="UTF-8" /> '
            '<title>NodeSeek | security check</title> <script type="module" src="https://example.com/loader.js"></script>')


# 正常首页也引用了 Cloudflare 的脚本
HOME = ('<title>NodeSeek</title><script src="/cdn-cgi/challenge-platform/scripts/main.js"></script>'
        '<script src="https://static.cloudflareinsights.com/beacon.min.js"></script>')


class Direct:
    """curl_cffi 替身：按队列返回 (status, text) 或抛异常。"""

    def __init__(self, *answers, binary=None, anonymous=None):
        self.answers, self.binary, self.anonymous = list(answers), binary, anonymous
        self.calls, self.anonymous_calls = [], 0

    @staticmethod
    def _give(a):
        if isinstance(a, Exception):
            raise a
        return a

    def request(self, method, url, *, headers, json_data=None, timeout=0):
        self.calls.append((method, url, dict(headers), json_data))
        return core.Resp(*self._give(self.answers.pop(0)))

    def get_bytes(self, url, *, headers, timeout=0):
        self.calls.append(("GET-bytes", url, dict(headers), None))
        return self._give(self.binary)

    def anonymous_get(self, url, timeout=0):
        self.anonymous_calls += 1
        return core.Resp(*self._give(self.anonymous))


class Browser:
    """浏览器服务替身。"""

    def __init__(self, status=200, text='{"ok":1}', error=None):
        self.status, self.text, self.error = status, text, error
        self.calls = []

    def __call__(self, method, url, headers, body, cookie, binary=False):
        self.calls.append((method, url, dict(headers), body, cookie, binary))
        if self.error:
            raise self.error
        if binary:
            return {"status": 200, "text": base64.b64encode(b"PNGDATA").decode(), "b64": True}
        return {"status": self.status, "text": self.text}


class Base(unittest.TestCase):
    def setUp(self):
        self._orig = (core.CLIENT, core._browser_fetch, core._browser_until)
        core._browser_until = 0.0
        self.browser = Browser()
        core.set_browser_fetch(self.browser)

    def tearDown(self):
        core.CLIENT, core._browser_fetch, core._browser_until = self._orig


class RequestTests(Base):
    def test_direct_ok_never_touches_browser(self):
        core.CLIENT = Direct((200, '{"unread":0}'))
        resp, via, err = core.request("GET", API, headers={"Cookie": "a=b"})
        self.assertEqual((resp.status, via, err), (200, "direct", None))
        self.assertEqual(self.browser.calls, [])

    def test_block_page_resent_via_browser_with_same_body(self):
        for page in (CF_PAGE, SEC_PAGE):
            core._browser_until = 0.0
            self.browser.calls.clear()
            core.CLIENT = Direct((403, page))
            resp, via, err = core.request("POST", API, headers={"Cookie": "a=b", "X": "1"}, json_data={"content": "hi"})
            self.assertEqual((resp.status, via, err), (200, "browser", None))
            self.assertEqual(len(self.browser.calls), 1)
            method, url, hdrs, body, cookie, _ = self.browser.calls[0]
            self.assertEqual((method, url, cookie, body), ("POST", API, "a=b", '{"content": "hi"}'))
            self.assertNotIn("Cookie", hdrs)             # Cookie 单独交给浏览器上下文

    def test_sticky_window_skips_direct_then_expires(self):
        core.CLIENT = Direct((403, CF_PAGE), (200, "{}"))
        core.request("GET", API, headers={})
        core.request("GET", API, headers={})             # 窗口内：不再试直连
        self.assertEqual((len(core.CLIENT.calls), len(self.browser.calls)), (1, 2))
        with mock.patch.object(core.time, "time", return_value=core._browser_until + 1):
            resp, via, _ = core.request("GET", API, headers={})
        self.assertEqual((resp.status, via), (200, "direct"))

    def test_network_error_never_resent(self):
        core.CLIENT = Direct(TimeoutError("read timed out"))
        resp, _via, err = core.request("POST", API, headers={}, json_data={"x": 1})
        self.assertIsNone(resp)
        self.assertIn("TimeoutError", err)
        self.assertEqual(self.browser.calls, [])

    def test_origin_403_returned_as_is(self):
        for text in ('{"success":false,"message":"forbidden"}', '{"success":false,"message":"security check failed"}'):
            core.CLIENT = Direct((403, text))
            resp, via, _ = core.request("POST", API, headers={}, json_data={"x": 1})
            self.assertEqual((resp.status, via), (403, "direct"))
        self.assertEqual(self.browser.calls, [])         # 源站自己的 403 不许重发

    def test_other_hosts_never_use_browser(self):
        core.CLIENT = Direct((403, CF_PAGE))
        resp, via, _ = core.request("GET", "https://rss.nodeseek.com/", headers={})
        self.assertEqual((resp.status, via), (403, "direct"))
        self.assertEqual(self.browser.calls, [])

    def test_without_browser_block_page_sent_once(self):
        core.set_browser_fetch(None)
        core.CLIENT = Direct((403, SEC_PAGE))
        resp, via, _ = core.request("POST", API, headers={}, json_data={"x": 1})
        self.assertEqual((resp.status, via), (403, "direct"))
        self.assertEqual(len(core.CLIENT.calls), 1)
        self.assertFalse(core.browser_sticky())


class ReasonTests(Base):
    """ns_request 必须分清：登录失效 / IP 被拦 / 浏览器服务坏了 / 网络错误。"""

    def ask(self):
        return bridge.ns_request("GET", "message/list", "a=b")

    def test_browser_account_blocked_is_login_bad(self):
        for page in (CF_PAGE, SEC_PAGE):
            core._browser_until = 0.0
            core.CLIENT = Direct((403, page))
            self.browser.status, self.browser.text = 403, page
            self.assertEqual(self.ask(), (403, bridge.LOGIN_BAD))
            self.assertEqual(core.CLIENT.anonymous_calls, 0)   # 浏览器已经匿名验证过，不用再探

    def test_browser_anonymous_blocked_is_ip_block(self):
        core.CLIENT = Direct((403, SEC_PAGE))
        self.browser.error = core.BrowserBlocked("超时仍停在安全验证页")
        self.assertEqual(self.ask(), (403, bridge.CF_BLOCK))

    def test_browser_failure_is_browser_down(self):
        core.CLIENT = Direct((403, SEC_PAGE))
        self.browser.error = ConnectionError("refused")
        self.assertEqual(self.ask(), (None, bridge.BROWSER_DOWN))

    def test_network_error_is_passed_through(self):
        core.CLIENT = Direct(TimeoutError("t"))
        status, data = self.ask()
        self.assertIsNone(status)
        self.assertIn("TimeoutError", data)

    def test_without_browser_anonymous_probe_tells_reason(self):
        core.set_browser_fetch(None)
        for anonymous, want in (((200, HOME), bridge.LOGIN_BAD),
                                ((403, SEC_PAGE), bridge.CF_BLOCK),
                                ((502, "bad gateway"), None),           # 判断不了就不下结论
                                (TimeoutError("t"), None)):
            core.CLIENT = Direct((403, SEC_PAGE), anonymous=anonymous)
            self.assertEqual(self.ask(), (403, want))
            self.assertEqual(core.CLIENT.anonymous_calls, 1)

    def test_no_probe_when_source_site_says_403(self):
        core.set_browser_fetch(None)
        core.CLIENT = Direct((403, '{"success":false}'))
        self.assertEqual(self.ask(), (403, {"success": False}))
        self.assertEqual(core.CLIENT.anonymous_calls, 0)


class BytesTests(Base):
    def test_direct_ok(self):
        core.CLIENT = Direct(binary=(200, "image/png", b"PNG"))
        self.assertEqual(core.site_bytes(PNG, "c=d"), b"PNG")
        self.assertEqual(self.browser.calls, [])

    def test_blocked_falls_back_to_browser(self):
        core.CLIENT = Direct(binary=(403, "text/html", b"<html>"))
        self.assertEqual(core.site_bytes(PNG, "c=d"), b"PNGDATA")
        self.assertEqual(self.browser.calls[0][4:], ("c=d", True))
        self.assertTrue(core.browser_sticky())

    def test_failures_raise(self):
        core.set_browser_fetch(None)
        for answer in ((403, "text/html", b"<html>"), OSError("x")):
            core.CLIENT = Direct(binary=answer)
            with self.assertRaises(RuntimeError):
                core.site_bytes(PNG)
        with self.assertRaises(ValueError):
            core.site_bytes("https://evil.example.com/x.png")


if __name__ == "__main__":
    unittest.main()
