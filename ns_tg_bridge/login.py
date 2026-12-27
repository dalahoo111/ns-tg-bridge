"""用账号密码登录换新 Cookie（可选，填了账号密码才启用）。

- 提前换新：Cookie 用满 RENEW_DAYS 天（实测约 30 天到期）。
- 失效补登：桥已坐实登录失效（health 为 login-bad）。IP 被拦、网络故障等与登录无关的情况不登录。
- 新 Cookie 先实际拉一次私信列表，能用才保存；登录没成功时旧 Cookie 原样不动。
- 两次尝试至少隔 GAP；同一份 Cookie、同一种原因连续失败 MAX_FAILS 次就停手，不拿密码反复试。
- 成功不出声，失败才通知。

开了两步验证、或登录要收邮箱验证码的账号做不了自动登录，会停手并通知。
"""

from __future__ import annotations

import html
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime

from curl_cffi import requests as cffi

from . import bridge, core
from .store import SHANGHAI, Store
from .turnstile import DEADLINE, SIGNIN_PAGE

log = logging.getLogger(__name__)

SIGNIN_API = f"{core.HOME_PAGE}api/account/signIn"
LIFE_DAYS, RENEW_DAYS = 30, 25
GAP = 12 * 3600
MAX_FAILS = 3
CHECK_EVERY = 1800
CHROMES = ("google-chrome-stable", "google-chrome", "chromium")
PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LoginError(Exception):
    """final=True：再试也没用，要人处理。"""

    def __init__(self, message: str, final: bool = False) -> None:
        super().__init__(message)
        self.final = final


def enabled(store: Store) -> bool:
    return bool(store.get_secret("ns_username") and store.get_secret("ns_password"))


# ---------------------------------------------------------------- 登录
def _run_browser(chrome: str, workdir: str) -> str:
    """跑一次浏览器，返回它的输出。整组一起收尾，不留下孤儿 Chrome / Xvfb。"""
    env = {**os.environ, "HOME": workdir, "PYTHONPATH": PKG_ROOT}
    p = subprocess.Popen(["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24 -nolisten tcp",
                          sys.executable, "-m", "ns_tg_bridge.turnstile", chrome, workdir],
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, errors="replace", start_new_session=True)
    try:
        return p.communicate(timeout=DEADLINE + 20)[0]
    except subprocess.TimeoutExpired:
        return "浏览器超时没有结束"
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()


def get_token() -> str:
    chrome = os.environ.get("NS_BRIDGE_CHROME") or next(filter(None, map(shutil.which, CHROMES)), None)
    if not chrome or not shutil.which("xvfb-run"):
        raise LoginError("没找到 Chrome / Chromium 或 xvfb-run，安装方法见 docs/auto-login.md", final=True)
    out = ""
    for _ in range(2):      # 没拿到 token 就还没交密码，换个全新的浏览器再试一次是安全的
        with tempfile.TemporaryDirectory(prefix="ns-login-", ignore_cleanup_errors=True) as d:
            out = _run_browser(chrome, d)
            try:
                with open(os.path.join(d, "token")) as fh:
                    return fh.read().strip()
            except FileNotFoundError:
                log.warning("登录页验证没通过：%s", out.strip()[-600:])
        if "No module named 'nodriver'" in out:
            raise LoginError("没装 nodriver，安装方法见 docs/auto-login.md", final=True)
    last = (out.strip().splitlines() or ["没有输出"])[-1]
    raise LoginError(f"登录页的人机验证没通过，密码没有提交（{last[:120]}）")


def _post(username: str, password: str, token: str) -> tuple[int, str, dict[str, str]]:
    """提交登录，返回 (状态码, 正文, 会话 Cookie)。只发一次，不重试。"""
    headers = {"Origin": core.HOME_PAGE.rstrip("/"), "Referer": SIGNIN_PAGE, "Accept": "application/json",
               "x-captcha-token": token, "x-captcha-source": "turnstile"}      # token 只能放请求头，放正文会 422
    with cffi.Session(impersonate=core.IMPERSONATE) as s:
        s.get(SIGNIN_PAGE, timeout=core.REQUEST_TIMEOUT)
        r = s.post(SIGNIN_API, json={"username": username, "password": password}, headers=headers,
                   timeout=core.REQUEST_TIMEOUT)
        return r.status_code, r.text, dict(s.cookies.get_dict())


def sign_in(username: str, password: str, token: str) -> str:
    try:
        status, text, cookies = _post(username, password, token)
    except Exception as exc:  # noqa: BLE001
        raise LoginError(f"登录请求没有结果（{type(exc).__name__}）") from None
    if status == 403 and core.is_block_page(text):
        raise LoginError("登录请求被安全验证页拦住")
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise LoginError(f"登录接口返回了看不懂的内容（HTTP {status}）")
    if data.get("need2FA"):                 # 这时 success 也是 true，要先判断
        raise LoginError("账号开了两步验证，做不了自动登录", final=True)
    if not data.get("success"):
        raise LoginError(f"NodeSeek 拒绝了登录：{str(data.get('message') or f'HTTP {status}')[:120]}")
    if "session" not in cookies:            # 要求补邮箱验证码时，返回 success 但不发登录 Cookie
        raise LoginError("NodeSeek 要求补充验证（多半是邮箱验证码），做不了自动登录", final=True)
    return "; ".join(f"{k}={v}" for k, v in cookies.items() if not k.startswith(("cf_clearance", "__cf")))


def login(store: Store) -> int:
    """登录、验证、保存，返回私信会话数；没成功就抛 LoginError，旧 Cookie 不变。"""
    if not enabled(store):
        raise LoginError("还没填 NS_USERNAME 和 NS_PASSWORD", final=True)
    cookie = sign_in(store.get_secret("ns_username"), store.get_secret("ns_password"), get_token())
    status, data = bridge.ns_request("GET", "message/list", cookie)
    if status != 200 or not (isinstance(data, dict) and data.get("success")):
        raise LoginError(f"登录成功了，但用新 Cookie 拉不到私信（HTTP {status}），没有保存")
    store.set_secret("ns_cookie", cookie)
    store.set("ns_cookie_at", str(int(time.time())))
    return len(data.get("msgArray") or [])


# ---------------------------------------------------------------- 自动
def decide(now: float, cookie_at: int, detail: str, st: dict) -> str:
    """这一轮要不要登录：'expired' / 'renew' / ''。cookie_at 为 0（不知道多旧）按该换处理。"""
    reason = "expired" if detail == "login-bad" else "renew" if now - cookie_at >= RENEW_DAYS * 86400 else ""
    if not reason or now - st.get("last_try", 0) < GAP:
        return ""
    if (st.get("cookie_at"), st.get("reason")) == (cookie_at, reason) and st.get("fails", 0) >= MAX_FAILS:
        return ""
    return reason


def alert_text(reason: str, why: str, fails: int, cookie_at: int) -> str:
    lines = ["🚨 <b>哎呀，NodeSeek 自动登录没成功 (;´༎ຶД༎ຶ`)</b>", f"原因：{html.escape(why)}"]
    if reason == "expired":
        lines.append("登录态已经失效，桥现在拉不到消息。")
    elif cookie_at:
        due = datetime.fromtimestamp(cookie_at + LIFE_DAYS * 86400, SHANGHAI)
        lines.append(f"现在的登录态还在用，预计 {due.month} 月 {due.day} 日到期。")
    else:
        lines.append("现在的登录态没有动。")
    if fails >= MAX_FAILS:
        lines.append("先不自动试了：请处理后手动登录一次，或更新 NS_COOKIE。")
    else:
        lines.append(f"先不用动手，{GAP // 3600} 小时后自动再试（已失败 {fails}/{MAX_FAILS} 次）。")
    return "\n".join(lines)


def auto(store: Store, detail: str, say) -> None:
    """桥每 CHECK_EVERY 秒调一次；detail 是 bridge.health() 的原因，say 用来发告警。"""
    if not enabled(store):
        return
    now, cookie_at = time.time(), int(store.get("ns_cookie_at") or 0)
    st = json.loads(store.get("login_state") or "{}")
    reason = decide(now, cookie_at, detail, st)
    if not reason:
        return
    fails = st.get("fails", 0) if (st.get("cookie_at"), st.get("reason")) == (cookie_at, reason) else 0
    st = {"last_try": now, "reason": reason, "cookie_at": cookie_at, "fails": fails + 1}
    store.set("login_state", json.dumps(st))        # 先记账再登录：中途被杀也算试过一次
    log.info("开始自动登录：%s", reason)
    try:
        login(store)
    except LoginError as exc:
        why, final = str(exc), exc.final
    except Exception as exc:  # noqa: BLE001
        log.exception("自动登录出错")
        why, final = f"程序出错（{type(exc).__name__}），详见日志", False
    else:
        store.set("login_state", json.dumps({**st, "fails": 0}))
        log.info("自动登录成功")
        return
    if final:
        st["fails"] = MAX_FAILS
        store.set("login_state", json.dumps(st))
    log.warning("自动登录失败（%d/%d）：%s", st["fails"], MAX_FAILS, why)
    say(alert_text(reason, why, st["fails"], cookie_at))


def loop(store: Store, say) -> None:
    time.sleep(60)
    while True:
        try:
            auto(store, bridge.health()[1], say)
        except Exception:  # noqa: BLE001
            log.exception("自动登录检查出错")
        time.sleep(CHECK_EVERY)
