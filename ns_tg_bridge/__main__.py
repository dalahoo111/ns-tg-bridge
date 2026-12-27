"""入口：``python -m ns_tg_bridge`` 启动桥；``python -m ns_tg_bridge login`` 立即用账号密码登录一次。

先用 tools/bridge_setup.py 写好配置。

环境变量：

- ``NS_BRIDGE_DATA``  数据目录（默认 ``./data``），内含 ``bridge.db`` 与 ``master.key``
- ``NS_BRIDGE_HOST`` / ``NS_BRIDGE_PORT``  健康检查监听地址（默认 ``127.0.0.1:8791``）
- ``NS_BRIDGE_BROWSER_UNIT``  可选：浏览器服务的 systemd 单元名，设了就按需启动它
- ``NS_BRIDGE_CHROME``  可选：自动登录用的 Chrome / Chromium 路径，默认自动查找
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import bridge, browser, core, login
from .store import Store

DATA_DIR = os.environ.get("NS_BRIDGE_DATA", os.path.join(os.getcwd(), "data"))
HOST = os.environ.get("NS_BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("NS_BRIDGE_PORT", "8791"))
BROWSER_UNIT = os.environ.get("NS_BRIDGE_BROWSER_UNIT", "")


class Health(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.split("?")[0] != "/healthz":
            self.send_error(404)
            return
        state, detail = bridge.health()
        body = json.dumps({"ok": True, "bridge": state, "bridge_detail": detail,
                           "browser_sticky": core.browser_sticky()}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):  # 健康检查不刷日志
        pass


def use_browser(store: Store) -> bool:
    base = store.get("browser_url") or ""
    if not base:
        return False

    def fetch(method, url, headers, body, cookie, binary=False):
        browser.ensure_started(base, BROWSER_UNIT)
        return browser.fetch(base, store.get_secret("browser_token"), method, url, headers, body, cookie, binary=binary)

    core.set_browser_fetch(fetch)
    return True


def login_once(store: Store) -> int:
    print("正在登录，大约需要半分钟……", flush=True)
    try:
        n = login.login(store)
    except login.LoginError as exc:
        print(f"没有成功：{exc}")
        return 1
    print(f"登录成功，新 Cookie 已保存（私信列表正常，{n} 个会话）。桥在运行的话会自动用上，不用重启。")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    store = Store.open(DATA_DIR)
    has_browser = use_browser(store)
    if sys.argv[1:] == ["login"]:
        return login_once(store)
    b = bridge.maybe_start(store)
    if b is None:
        logging.error("桥还没配置或已停用，先运行 tools/bridge_setup.py（数据目录 %s）", DATA_DIR)
        return 2
    threading.Thread(target=login.loop, args=(store, b.say), name="auto-login", daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Health)
    logging.info("健康检查 http://%s:%d/healthz；浏览器服务：%s", HOST, PORT, "已配置" if has_browser else "未配置，只用直连")
    logging.info("自动登录：%s", "已启用" if login.enabled(store) else "未启用")
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
