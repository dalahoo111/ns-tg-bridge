"""发往 NodeSeek 的 HTTP 传输：curl_cffi 直连优先，被安全验证页拦住时交给浏览器服务代发。

- 直连用 curl_cffi 模拟浏览器 TLS 指纹，平时够用，也不需要开浏览器。
- NodeSeek 会间歇性给机房 IP 弹安全验证，这时只有真浏览器能过（把 cf_clearance 转交给 curl_cffi
  也不被认，TLS 指纹对不上）。配置了浏览器服务就由它在页面里重发请求；没配就把拦截页原样交回。
- 拦截页由边缘节点返回，请求没到源站，所以重发（含 POST）不会重复执行。
  网络错误则结果不明，一律不重发。
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
import urllib.parse
from typing import Any, Callable

from curl_cffi import requests as cffi

log = logging.getLogger(__name__)

SITE = "www.nodeseek.com"
HOME_PAGE = f"https://{SITE}/"
IMPERSONATE = "chrome"
REQUEST_TIMEOUT = 25
BROWSER_STICKY_S = 600       # 直连被拦后，这么久之内直接走浏览器，过后再试直连
IP_BLOCKED = "服务器 IP 被风控"      # 错误信息前缀：浏览器匿名也过不了验证
BROWSER_FAILED = "浏览器代发失败"    # 错误信息前缀：浏览器服务本身出错

BrowserFetch = Callable[..., dict]   # (method, url, headers, body, cookie, binary=False) -> dict

_browser_fetch: BrowserFetch | None = None
_browser_until = 0.0


class BrowserBlocked(RuntimeError):
    """浏览器匿名也过不了安全验证：服务器 IP 被风控。"""


class Resp:
    __slots__ = ("status", "text")

    def __init__(self, status: int, text: str) -> None:
        self.status, self.text = status, text

    def json(self) -> Any:
        return json.loads(self.text)


class CffiClient:
    """真实客户端；测试替换 core.CLIENT 即可离线跑。"""

    def __init__(self) -> None:
        self._sess = cffi.Session(impersonate=IMPERSONATE)

    def request(self, method: str, url: str, *, headers: dict[str, str], json_data: Any = None,
                timeout: int = REQUEST_TIMEOUT) -> Resp:
        r = self._sess.request(method, url, headers=headers, json=json_data, timeout=timeout, allow_redirects=True)
        return Resp(r.status_code, r.text)

    def get_bytes(self, url: str, *, headers: dict[str, str], timeout: int = REQUEST_TIMEOUT) -> tuple[int, str, bytes]:
        r = self._sess.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        return r.status_code, str(r.headers.get("content-type") or ""), r.content

    def anonymous_get(self, url: str, timeout: int = REQUEST_TIMEOUT) -> Resp:
        """全新会话，不带任何 Cookie（常用会话的 Cookie 罐里可能留有账号 Cookie）。"""
        with cffi.Session(impersonate=IMPERSONATE) as s:
            r = s.get(url, timeout=timeout, allow_redirects=True)
            return Resp(r.status_code, r.text)


CLIENT = CffiClient()


def is_block_page(text: str) -> bool:
    """403 响应的内容是不是安全验证 / 拦截页（只用于 403，正常页面也可能含这些字样）。

    NodeSeek 自己的拦截页标题是「NodeSeek | security check」，接口路径上的版本不含任何 Cloudflare 字样；
    只认 <title> 结尾，免得把正文或 JSON 里的同名文字当成拦截页。
    """
    t = (text or "").lower()
    return ("just a moment" in t or "cf-chl" in t or ("challenge" in t and "cloudflare" in t)
            or "security check</title>" in t[:4000])


def set_browser_fetch(fn: BrowserFetch | None) -> None:
    global _browser_fetch
    _browser_fetch = fn


def browser_sticky() -> bool:
    return _browser_fetch is not None and time.time() < _browser_until


def _host(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower()


def _via_browser(method: str, url: str, headers: dict[str, str], json_data: Any) -> tuple[Resp | None, str | None]:
    cookie = next((v for k, v in headers.items() if k.lower() == "cookie"), "")
    hdrs = {k: v for k, v in headers.items() if k.lower() != "cookie"}
    body = None if json_data is None else json.dumps(json_data, ensure_ascii=False)
    try:
        out = _browser_fetch(method, url, hdrs, body, cookie)
    except BrowserBlocked as exc:
        return None, f"{IP_BLOCKED}：{str(exc)[:200]}"
    except Exception as exc:  # noqa: BLE001
        return None, f"{BROWSER_FAILED}：{type(exc).__name__}: {str(exc)[:200]}"
    return Resp(int(out.get("status") or 0), str(out.get("text") or "")), None


def request(method: str, url: str, *, headers: dict[str, str], json_data: Any = None,
            timeout: int = REQUEST_TIMEOUT) -> tuple[Resp | None, str, str | None]:
    """返回 (响应, 通道, 错误)；通道是 "direct" 或 "browser"，响应为 None 表示没拿到结果。"""
    global _browser_until
    can_browser = _browser_fetch is not None and _host(url) == SITE
    if not (can_browser and browser_sticky()):
        try:
            resp = CLIENT.request(method, url, headers=headers, json_data=json_data, timeout=timeout)
        except Exception as exc:  # noqa: BLE001  网络异常：结果不明，不转交浏览器重发
            return None, "direct", f"{type(exc).__name__}: {exc}"
        if not (can_browser and resp.status == 403 and is_block_page(resp.text)):
            return resp, "direct", None
        _browser_until = time.time() + BROWSER_STICKY_S
        title = re.search(r"<title[^>]*>(.*?)</title>", resp.text[:4000], re.S | re.I)
        log.warning("直连被拦（页面标题：%s），转由浏览器代发（%d 秒内保持）",
                    title.group(1).strip()[:80] if title else "无", BROWSER_STICKY_S)
    resp, err = _via_browser(method, url, headers, json_data)
    return resp, "browser", err


def anonymous_blocked() -> bool | None:
    """不带账号直连首页：True = 也被拦（服务器 IP 被风控），False = 能正常访问，None = 判断不了。"""
    try:
        resp = CLIENT.anonymous_get(HOME_PAGE)
    except Exception:  # noqa: BLE001
        return None
    # 只看状态码：正常首页本身就带 Cloudflare 的脚本，用 is_block_page 会误判
    return {403: True, 200: False}.get(resp.status)


def site_bytes(url: str, cookie: str = "") -> bytes:
    """取主站二进制资源（表情图片）：直连优先，被拦再走浏览器。失败抛异常，调用方自行降级。"""
    global _browser_until
    if _host(url) != SITE:
        raise ValueError(f"只代取 {SITE} 的资源")
    accept = {"Accept": "image/avif,image/webp,image/png,image/*;q=0.8"}
    if not browser_sticky():
        try:
            status, ctype, blob = CLIENT.get_bytes(url, headers={**accept, "Cookie": cookie} if cookie else accept)
        except Exception as exc:  # noqa: BLE001
            status, ctype, blob = 0, type(exc).__name__, b""
        if status == 200 and blob and "text/html" not in ctype.lower():
            return blob
        if _browser_fetch is None:
            raise RuntimeError(f"取资源失败 HTTP {status} {ctype[:40]}")
        if status == 403:
            _browser_until = time.time() + BROWSER_STICKY_S
    out = _browser_fetch("GET", url, accept, None, cookie, binary=True)
    if int(out.get("status") or 0) != 200 or not out.get("b64"):
        raise RuntimeError(f"取资源失败 HTTP {out.get('status')} {str(out.get('content_type') or '')[:40]}")
    return base64.b64decode(out.get("text") or "")
