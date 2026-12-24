# 浏览器服务（可选）

桥默认用 curl_cffi 直连 NodeSeek，平时够用。但 NodeSeek 会间歇性给机房 IP 弹安全验证，这时只有真浏览器能过；把浏览器拿到的 `cf_clearance` 转交给 curl_cffi 也不被认，因为 TLS 指纹对不上。

配了浏览器服务之后，直连被拦时，桥会把同一个请求交给它在真浏览器里重发，之后 10 分钟内都走浏览器，过后再试直连。

**本仓库不包含这个服务**，需要自己实现。没配时桥照样能用，只是被拦期间拉不到消息，解除后自动续上。

## 接口

`POST {base}/fetch`，请求头 `X-Auth-Token: <BROWSER_TOKEN>`。

请求体：

| 字段 | 说明 |
|---|---|
| `url` · `method` · `headers` · `body` | 要代发的请求。`body` 是 JSON 字符串或 `null`，`headers` 里不含 Cookie |
| `cookie` | 账号 Cookie，可能为空 |
| `binary` | `true` 时用于取图片，见下 |

返回：

| 情况 | 返回 |
|---|---|
| 拿到响应 | `{"ok": true, "status": 200, "text": "..."}` |
| `binary: true` 且响应不是网页 | `{"ok": true, "status": 200, "text": "<base64>", "b64": true, "content_type": "image/png"}` |
| 不带账号也过不了验证 | `{"ok": false, "error": "……安全验证页……"}`，`error` 里要含「安全验证页」四个字，桥据此判为服务器 IP 被拦 |
| 其它失败 | `{"ok": false, "error": "原因"}`，桥判为浏览器服务故障 |

## 实现要点

- **先匿名、后带账号**：先不带 Cookie 打开首页过验证，再把 Cookie 注入一个独立的浏览器上下文，在页面里用 `fetch(url, {credentials: 'include'})` 发请求。
- 匿名能过、带上账号仍是验证页时，把那个 403 页面原样放进 `text` 返回。桥据此判为登录失效，所以顺序不能反。
- 只监听本机或内网。这个接口会经手账号 Cookie。

## 配置

```bash
cd /opt/ns-tg-bridge
read -rsp 'Browser Token: ' BROWSER_TOKEN; echo
printf 'BROWSER_TOKEN=%s\n' "$BROWSER_TOKEN" \
  | runuser -u ns-tg-bridge -- ./venv/bin/python tools/bridge_setup.py --browser-url http://127.0.0.1:8792
unset BROWSER_TOKEN
systemctl restart ns-tg-bridge
```

## 按需启动

浏览器常驻比较占内存。如果你的服务会在空闲后自行退出，可以给桥设环境变量 `NS_BRIDGE_BROWSER_UNIT=<systemd 单元名>`：需要浏览器而它没在监听时，桥会执行 `systemctl start` 拉起它，最多等 45 秒。

运行桥的用户要有权限启动这个单元。安装脚本建的 `ns-tg-bridge` 用户默认没有，需要自行授权。
