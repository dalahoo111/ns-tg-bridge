"""浏览器服务客户端（可选）。服务本身不在本仓库里，接口约定见 docs/browser-service.md。"""

from __future__ import annotations

import logging
import socket
import subprocess
import threading
import time
import urllib.parse

import requests

from .core import BrowserBlocked

log = logging.getLogger(__name__)

FETCH_TIMEOUT = 180
_start_lock = threading.Lock()


def fetch(base: str, token: str, method: str, url: str, headers: dict[str, str], body: str | None,
          cookie: str, *, binary: bool = False, timeout: int = FETCH_TIMEOUT) -> dict:
    """POST {base}/fetch，返回 {status, text, b64, content_type, ...}。"""
    payload = {"url": url, "method": method, "headers": headers, "body": body, "cookie": cookie}
    if binary:
        payload["binary"] = True
    resp = requests.post(f"{base.rstrip('/')}/fetch", json=payload, headers={"X-Auth-Token": token}, timeout=timeout)
    try:
        data = resp.json()
    except ValueError as exc:
        raise RuntimeError(f"浏览器服务返回非 JSON（HTTP {resp.status_code}）") from exc
    if not data.get("ok"):
        err = str(data.get("error") or "未知错误")
        if "安全验证页" in err:
            raise BrowserBlocked(err)
        raise RuntimeError(err)
    return data


def _listening(base: str) -> bool:
    u = urllib.parse.urlparse(base)
    try:
        with socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=2):
            return True
    except OSError:
        return False


def ensure_started(base: str, unit: str, wait_s: int = 45) -> None:
    """按需启动：浏览器服务没在监听就 systemctl start 它的单元（服务可以空闲后自行退出，平时不占内存）。"""
    if not unit or _listening(base):
        return
    with _start_lock:
        if _listening(base):
            return
        log.info("按需启动浏览器服务 %s", unit)
        subprocess.run(["systemctl", "start", "--no-block", unit], timeout=20, check=False)
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            if _listening(base):
                return
            time.sleep(1)
        log.error("浏览器服务 %s 在 %d 秒内没有就绪", unit, wait_s)
