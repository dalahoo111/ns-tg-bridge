# 配置与使用

桥同一时间只服务一个 NodeSeek 账号、一个 Telegram 用户。

## 1. 准备 bot

1. 在 [@BotFather](https://t.me/BotFather) 用 `/newbot` 新建一个**专用** bot。不要复用已配了 Webhook 或被别的程序轮询的 bot：桥用 `getUpdates` 长轮询，同一个 bot 只能有一个轮询者。
2. 打开 BotFather **小程序**（在 Telegram 搜索 `botfather`，点结果上的 *Open*）→ My bots → 你的 bot → Bot Settings → Threads Settings → 打开 **Threaded Mode**。`/mybots` 文字菜单里没有这个开关。
3. 给 bot 发一条 `/start`。
4. 查到你自己的 Telegram 数字 user id（例如问 [@userinfobot](https://t.me/userinfobot)）。

如果没开 Threaded Mode，桥会退回到在主对话里推送，回私信时需要对转发过来的消息点「回复」。

## 2. 取 NodeSeek Cookie

1. 在浏览器登录 NodeSeek，按 F12 打开开发者工具，切到 Network（网络），刷新页面。
2. 点第一个 `www.nodeseek.com` 请求，在 Request Headers（请求标头）里复制 `Cookie` 的完整值，里面应当有 `session=`。
3. 你的 uid 是个人主页地址 `/space/` 后面的数字。

Cookie 等同于登录凭据，不要发给别人。取完后在那个浏览器里点「退出登录」，可能会让这份 Cookie 一起失效。

## 3. 写入配置

密钥从标准输入传入，不出现在命令历史和进程列表里。用 root 执行：

```bash
cd /opt/ns-tg-bridge
read -rsp 'Bot Token: ' BOT_TOKEN; echo
read -rsp 'NodeSeek Cookie: ' NS_COOKIE; echo
printf 'BOT_TOKEN=%s\nNS_COOKIE=%s\n' "$BOT_TOKEN" "$NS_COOKIE" \
  | runuser -u ns-tg-bridge -- ./venv/bin/python tools/bridge_setup.py \
      --my-uid <你的 NS uid> --owner <你的 TG user id>
unset BOT_TOKEN NS_COOKIE
systemctl restart ns-tg-bridge
```

一定要用 `ns-tg-bridge` 用户运行配置工具，否则数据库文件会变成 root 所有，桥写不进去。

| 参数 | 作用 |
|---|---|
| `--my-uid` · `--owner` | NodeSeek uid · Telegram user id |
| `--interval` | 私信轮询间隔，单位秒，最小 15，默认 30 |
| `--browser-url` | 浏览器服务地址，见 [browser-service.md](browser-service.md) |
| `--no-login` | 关闭自动登录并删除已保存的账号密码，见 [auto-login.md](auto-login.md) |
| `--show` | 看当前配置，密钥只显示「已设 / 未设」 |
| `--disable` · `--enable` | 停用 / 启用，改完重启服务 |

标准输入还可以加一行 `NODEIMAGE_API_KEY=`：从 Telegram 往 NodeSeek 发图时，图片会先传到 [NodeImage](https://www.nodeimage.com) 图床。不配也能用，只是不能发图。没给的项保持原值。

### 登录失效后换 Cookie

登录态大约 30 天到期。不想每次手动换，可以启用 [自动登录](auto-login.md)。

重新取一份 Cookie，只传这一项。**不用重启**，下一轮自动生效：

```bash
cd /opt/ns-tg-bridge
read -rsp 'NodeSeek Cookie: ' NS_COOKIE; echo
printf 'NS_COOKIE=%s\n' "$NS_COOKIE" | runuser -u ns-tg-bridge -- ./venv/bin/python tools/bridge_setup.py
unset NS_COOKIE
```

## 4. 命令

在和 bot 的任意话题里发：

| 命令 | 作用 |
|---|---|
| `/help` | 帮助 |
| `/status` | 运行状态 |
| `/to <uid> [内容]` | 主动和某人开对话（建话题，可直接带上第一条消息） |
| `/kw` · `/kw add <规则>` · `/kw del <序号>` | 关键词监控规则。空格 = 且，`\|` = 或，`-词` = 排除，例：`/kw add 香港\|HK 便宜 -测试` |
| `/block add\|del <词>` | 屏蔽词（命中就不推） |
| `/board add\|del <版块>` | 只看某些版块，如 `trade` / `交易`；为空表示全部 |
| `/rss on\|off` | 开关关键词监控 |
| `/lucky <抽奖链接>` · `/lucky` · `/lucky del <序号>` | 订阅抽奖 / 列表 / 删除 |
| `/pause` · `/resume` | 暂停 / 恢复（暂停期间不拉取也不发送） |
| `/silent on\|off` | 推送静音 |
| `/topics` | 列出话题 |
| `/close` | 在某个话题里发，删除该话题 |

## 5. 行为说明

**私信**

- 在好友的话题里发文字或图片就是回他，发出成功时你的消息会加上 👍。
- 你在 NodeSeek 网页上发的私信也会同步过来，前面带「📤 我：」。
- 话题名是「用户名 (LV x xxx天)」，等级和注册天数取自对方的公开资料，每个话题最多每天刷新一次。
- 话题名带 👀 表示对方还没读，读了自动去掉。

**回复、提及里的图片和表情**

- 先发文字，再把这一楼的图片和表情逐张发出。每条最多 6 张，多出的会注明数量。被引用的那段话里的图不会重复发送。
- 文字里表情的位置记为 `[表情]`，图片记为 `[图片]`。
- 表情取到后缓存在数据目录的 `ns-static/`，每个只取一次；取不到时以链接的形式发出。

**正文取不到时**

帖子页还没有这一楼、抓取失败或本轮额度用完时，这一条先不推送，下一轮再试。等满 30 分钟仍然取不到，才只推标题并注明原因。

## 6. 告警与健康检查

连续 3 轮拉取失败才告警一次，恢复后再通知一次。告警会区分原因：

| 告警 | 依据 | 要不要处理 |
|---|---|---|
| 登录失效 | 不带账号能访问、带上账号就被拦，或返回 401 | 要，换 Cookie；启用了自动登录就不用 |
| 自动登录没成功 | 换新 Cookie 失败，会附上原因 | 看告警里的说明，见 [auto-login.md](auto-login.md) |
| 风控了服务器 IP | 不带账号也被拦 | 不用，每 5 分钟探测一次，解除后自动续上 |
| 浏览器服务不可用 | 代发请求失败 | 检查浏览器服务 |
| 拉取失败 | 其它原因，会附上错误 | 先观察，每 5 分钟自动再试 |

`GET http://127.0.0.1:8791/healthz` 返回 `{"ok": true, "bridge": "up", "bridge_detail": "ok", ...}`。`bridge` 为 `down` 时，`bridge_detail` 是原因：

`login-bad` 登录失效 · `cf-blocked` IP 被拦 · `browser-down` 浏览器服务故障 · `alerted` 其它拉取失败 · `ns-stale` / `tg-stale` 太久没有成功访问 NodeSeek / Telegram

## 7. 用到的 NodeSeek 接口

| 接口 | 用途 |
|---|---|
| `GET /api/notification/message/list` | 会话列表（每个会话只给最后一条，**不会**改变已读状态） |
| `GET /api/notification/message/with/{uid}` | 与某人的完整会话 |
| `POST /api/notification/message/send` `{receiverUid, content, markdown}` | 发私信 |
| `GET /api/notification/at-me/list` · `reply-to-me/list` | 提及 / 回复 |
| `GET /api/account/getInfo/{uid}` | 对方的用户名、等级、注册时间 |
| `GET /post-{id}-{page}` | 帖子页，用于取标题、正文、引用和楼层内容（每页 10 楼） |
| `GET https://rss.nodeseek.com/` | 新帖 RSS |
| `POST /api/account/signIn` | 仅自动登录：用账号密码换新 Cookie |
| `GET /api/content/floor-data` + drand 公开随机数 | 计算抽奖结果 |

## 8. 数据与备份

全部在数据目录（默认安装为 `/opt/ns-tg-bridge/data`）：`bridge.db` 是配置和状态，`master.key` 是加密密钥，`ns-static/` 是表情缓存。

备份时 `bridge.db` 和 `master.key` 要一起备。只丢了 `master.key` 的话，已保存的 Cookie 和 Token 解不开，桥会拒绝启动；删掉 `bridge.db` 重新配置即可。
