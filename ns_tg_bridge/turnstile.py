"""用真浏览器打开登录页，通过页面自带的人机验证（Turnstile），取回 token。

由 login.py 在独立进程里调用：``xvfb-run python -m ns_tg_bridge.turnstile <chrome> <工作目录> [url]``，
token 写到 <工作目录>/token。需要可选依赖 nodriver，见 docs/auto-login.md。
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import sys
import time

SIGNIN_PAGE = "https://www.nodeseek.com/signIn.html"
DEADLINE = 110

# 服务器没有显卡，Chrome 默认没有 WebGL，验证会直接失败；这几个参数让它用 mesa 软件渲染
CHROME_ARGS = ["--window-size=1440,900", "--lang=zh-CN", "--use-gl=angle", "--use-angle=gl", "--ignore-gpu-blocklist"]

JS_WEBGL = """(() => {
  const g = document.createElement('canvas').getContext('webgl');
  if (!g) return '无';
  const e = g.getExtension('WEBGL_debug_renderer_info');
  return e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : '有';
})()"""
# 组件容器：从隐藏的 token 输入框往上找第一个尺寸合理的祖先
JS_WIDGET = """JSON.stringify((() => {
  let el = document.querySelector('input[name="cf-turnstile-response"]');
  for (let i = 0; i < 6 && el; i++, el = el.parentElement) {
    const r = el.getBoundingClientRect();
    if (r.width > 100 && r.height > 30 && r.height < 200) return {x: r.left, y: r.top, w: r.width, h: r.height};
  }
  return null;
})())"""
JS_TOKEN = """(document.querySelector('input[name="cf-turnstile-response"]') || {}).value || ''"""


async def wait_widget(evaluate, wait: float, step: float = 1) -> dict:
    """等组件排好版再返回位置：刚插进页面时尺寸是 0，照着点会点空。"""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        box = json.loads(await evaluate(JS_WIDGET) or "null")
        if box:
            return box
        await asyncio.sleep(step)
    raise RuntimeError(f"登录页的验证组件 {wait:g} 秒内没有出现")


async def click(tab, x: float, y: float) -> None:
    """移动过去、停一下、按住片刻再松开。瞬间按下又松开的点击可能不被接受。"""
    from nodriver import cdp

    async def send(kind, px, py, **kw):
        await tab.send(cdp.input_.dispatch_mouse_event(kind, x=px, y=py, **kw))

    sx, sy, n = x + random.uniform(260, 420), y + random.uniform(120, 240), random.randint(28, 40)
    for i in range(1, n + 1):
        k = i / n
        k = k * k * (3 - 2 * k)
        await send("mouseMoved", sx + (x - sx) * k, sy + (y - sy) * k)
        await asyncio.sleep(random.uniform(.008, .025))
    await asyncio.sleep(random.uniform(.3, .6))
    left = cdp.input_.MouseButton("left")
    await send("mousePressed", x, y, button=left, buttons=1, click_count=1)
    await asyncio.sleep(random.uniform(.07, .14))
    await send("mouseReleased", x, y, button=left, buttons=0, click_count=1)


async def solve(chrome: str, workdir: str, url: str) -> str:
    import nodriver

    browser = await nodriver.start(browser_executable_path=chrome, headless=False, sandbox=False,
                                   user_data_dir=os.path.join(workdir, "profile"), browser_args=CHROME_ARGS)
    try:
        tab = await browser.get(url)
        await wait_widget(tab.evaluate, 40)
        print("WebGL：", await tab.evaluate(JS_WEBGL), flush=True)
        await asyncio.sleep(8)                                  # 组件自己的脚本初始化完之前，点击不起作用
        token = await tab.evaluate(JS_TOKEN)                    # 有时不用点就已通过
        if not token:
            box = await wait_widget(tab.evaluate, 15)           # 等待期间位置可能变，点之前重新取
            await click(tab, box["x"] + 28 + random.uniform(-2, 2), box["y"] + box["h"] / 2 + random.uniform(-2, 2))
            end = time.monotonic() + 25
            while not token and time.monotonic() < end:
                await asyncio.sleep(1)
                token = await tab.evaluate(JS_TOKEN)
        return token or ""
    finally:
        browser.stop()
        await asyncio.sleep(1)


async def main(chrome: str, workdir: str, url: str = SIGNIN_PAGE) -> int:
    token = await asyncio.wait_for(solve(chrome, workdir, url), DEADLINE)
    if not token:
        print("点击后没有拿到 token", flush=True)
        return 1
    with open(os.path.join(workdir, "token"), "w") as fh:
        fh.write(token)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(*sys.argv[1:])))
