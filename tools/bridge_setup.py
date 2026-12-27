#!/usr/bin/env python3
"""写入桥的配置。密钥从标准输入读（不上命令行、不进进程列表），加密后入库。

首次配置：
  printf 'BOT_TOKEN=%s\\nNS_COOKIE=%s\\n' "$BOT_TOKEN" "$NS_COOKIE" | python tools/bridge_setup.py --my-uid <NS uid> --owner <TG user id>
只换 Cookie（登录失效后，不用重启桥）：
  printf 'NS_COOKIE=%s\\n' "$NS_COOKIE" | python tools/bridge_setup.py
启用自动登录（可选，见 docs/auto-login.md）：标准输入加 NS_USERNAME 和 NS_PASSWORD；--no-login 删掉它们。
其它：--show 看当前配置（不显示密钥），--disable / --enable 停用 / 启用。

标准输入每行一个 KEY=VALUE：BOT_TOKEN、NS_COOKIE、NODEIMAGE_API_KEY（可选）、BROWSER_TOKEN（可选）、
NS_USERNAME 与 NS_PASSWORD（可选）。
没给的键保持原值。
"""
import argparse
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from ns_tg_bridge.bridge import Bridge  # noqa: E402
from ns_tg_bridge.store import Store  # noqa: E402

SECRETS = {"BOT_TOKEN": "dm_bot_token", "NS_COOKIE": "ns_cookie",
           "NODEIMAGE_API_KEY": "dm_nodeimage_key", "BROWSER_TOKEN": "browser_token",
           "NS_USERNAME": "ns_username", "NS_PASSWORD": "ns_password"}


def read_secrets(ap: argparse.ArgumentParser) -> dict[str, str]:
    if sys.stdin.isatty():
        return {}
    vals: dict[str, str] = {}
    for n, line in enumerate(sys.stdin.read().splitlines(), 1):
        if not line.strip():
            continue
        key, sep, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if not sep or key not in SECRETS:
            ap.error(f"标准输入第 {n} 行看不懂，应为 KEY=VALUE，KEY 可用：{'、'.join(SECRETS)}")   # 不回显内容
        if val:
            vals[key] = val
    tok = vals.get("BOT_TOKEN")
    if tok and (":" not in tok or len(tok) < 30):
        ap.error("BOT_TOKEN 格式不对")
    cookie = vals.get("NS_COOKIE")
    if cookie:
        # Cloudflare 自己的 cookie 绑定签发它的浏览器，带到服务器上没用
        parts = [c.strip() for c in cookie.removeprefix("Cookie:").split(";")]
        vals["NS_COOKIE"] = "; ".join(c for c in parts if c and not c.startswith(("cf_clearance=", "__cf")))
        if not any(c.startswith("session=") for c in parts):
            ap.error("NS_COOKIE 里没有 session=，请复制登录后请求头里完整的 Cookie 值")
    return vals


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--my-uid", type=int, help="你的 NodeSeek uid（个人主页 /space/ 后面的数字）")
    ap.add_argument("--owner", type=int, help="你的 Telegram 数字 user id，桥只认这一个人")
    ap.add_argument("--interval", type=int, help="私信轮询间隔秒数，最小 15，默认 30")
    ap.add_argument("--browser-url", help="浏览器服务地址，如 http://127.0.0.1:8792；传空串表示不用")
    ap.add_argument("--no-login", action="store_true", help="删掉已保存的账号密码，关闭自动登录")
    ap.add_argument("--enable", action="store_true")
    ap.add_argument("--disable", action="store_true")
    ap.add_argument("--show", action="store_true", help="显示当前配置，不显示密钥")
    a = ap.parse_args()
    s = Store.open(os.environ.get("NS_BRIDGE_DATA", os.path.join(BASE, "data")))

    if not (a.show or a.disable):
        vals = read_secrets(ap)
        for key, val in vals.items():
            s.set_secret(SECRETS[key], val)
        if "NS_COOKIE" in vals:
            s.set("ns_cookie_at", str(int(time.time())))      # 自动登录据此判断什么时候换新
        if vals.keys() & {"NS_USERNAME", "NS_PASSWORD"}:
            s.set("login_state", "{}")                        # 换了账号密码，之前的失败次数不再算
        if a.no_login:
            s.set_secret("ns_username", "")
            s.set_secret("ns_password", "")
        for key, val in (("dm_my_uid", a.my_uid), ("dm_owner_chat_id", a.owner), ("browser_url", a.browser_url),
                         ("dm_interval", None if a.interval is None else max(15, a.interval))):
            if val is not None:
                s.set(key, str(val))
        if a.enable or s.get("dm_enabled") is None:
            s.set("dm_enabled", "1")
    elif a.disable:
        s.set("dm_enabled", "0")

    print(f"启用={'是' if s.get('dm_enabled') == '1' else '否'} my_uid={s.get('dm_my_uid') or '未设'} "
          f"owner={s.get('dm_owner_chat_id') or '未设'} interval={s.get('dm_interval') or 30} "
          f"browser_url={s.get('browser_url') or '未设'}")
    print("密钥：" + " ".join(f"{k}={'已设' if s.get_secret(v) else '未设'}" for k, v in SECRETS.items()))
    if not a.disable and not Bridge.configured(s):
        print("还不能启动：--my-uid、--owner、BOT_TOKEN、NS_COOKIE 四项都要有，且处于启用状态")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
