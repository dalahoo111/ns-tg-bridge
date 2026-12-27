# ns-tg-bridge

自托管的 **NodeSeek ↔ Telegram 双向桥**。NodeSeek 的私信、回复、提及、系统通知、关键词新帖和抽奖结果，按话题分窗口推到 Telegram；在 Telegram 里直接回私信，支持图片。

跑在你自己的服务器上，不需要开着浏览器，也不经过第三方中转。

> 非 NodeSeek 官方项目。请遵守 NodeSeek 社区规则，合理设置轮询间隔，风险自担。

## 功能

给 bot 开启 Threaded Mode 后，所有内容在你和 bot 的私聊里按**话题**分开：

| 话题 | 内容 |
|---|---|
| 每个好友一个 | 私信双向同步，文字和图片都行。在话题里直接发就是回给对方；你在网页上发的私信也会同步过来。话题名是「用户名 (LV x xxx天)」，带 👀 表示对方还没读 |
| 📢 系统 | 系统通知；关注的用户发新帖时附标题和正文摘要 |
| 📣 提及 / 💬 回复 | 谁、哪个帖子、第几楼、引用的原文、回复正文，以及其中的图片和表情 |
| 🔎 监控 | 新帖关键词监控：且 / 或 / 排除、屏蔽词、限定版块 |
| 🎁 抽奖 | 订阅抽奖链接，开奖后用与官方抽奖页相同的算法算出你是否中奖 |
| ⚙️ 设置 | 命令入口，发 `/help` 查看 |

**可靠性**

- 发私信只发一次，结果不明时如实提示，绝不自动重发。
- 推送失败不跳过，下一轮重推；首次启用只建基线，不补发历史。
- 告警说清原因：登录失效、服务器 IP 被拦、浏览器服务故障各有各的提示，只有拿到证据才会叫你重新登录。连续 3 轮失败才报一次，恢复后再报一次。
- 登录态大约 30 天到期。可以手动换 Cookie，也可以启用[自动登录](docs/auto-login.md)（可选，默认关闭）。

**安全**

- 只处理 bot 主人本人的私聊消息，其他人发给 bot 的一律忽略。
- Cookie、Bot Token、图床密钥加密存储。默认不需要账号密码；启用自动登录才会保存，同样加密。
- 除了只监听本机的健康检查，不开放任何端口。

## 安装

需要 Debian 12+ / Ubuntu 24.04+（Python 3.11 以上）。

```bash
git clone https://github.com/dalahoo111/ns-tg-bridge.git
cd ns-tg-bridge
sudo bash deploy/install.sh     # 装到 /opt/ns-tg-bridge，创建同名系统用户和 systemd 服务
```

然后按 **[配置与使用](docs/telegram-bridge.md)** 建 bot、取 Cookie、写入配置并启动。命令列表、告警含义和备份方法也在那里。

升级：`git pull` 后重新执行 `sudo bash deploy/install.sh`，配置和数据会保留。

想让桥自己续登录态，安装时加 `--login`，再按 [自动登录](docs/auto-login.md) 写入账号密码。开了两步验证的账号用不了。

## 被安全验证拦住时

NodeSeek 会间歇性给机房 IP 弹安全验证。默认的直连方式这时拉不到消息，解除后自动续上。

想在被拦期间也能用，可以接一个自己实现的浏览器服务，由真浏览器代发请求。本仓库不包含这个服务，接口约定见 [docs/browser-service.md](docs/browser-service.md)。

## 开发

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q                 # 全部离线，不访问 NodeSeek 和 Telegram
```

```
ns_tg_bridge/
├── __main__.py    # 入口：python -m ns_tg_bridge，含 /healthz
├── bridge.py      # 桥本体：私信、提及、回复、RSS、抽奖、命令、告警
├── core.py        # 访问 NodeSeek：直连优先，被拦转浏览器
├── browser.py     # 浏览器服务客户端（可选）
├── login.py       # 自动登录（可选）：何时登录、验证并保存新 Cookie
├── turnstile.py   # 自动登录用：开 Chrome 通过登录页的人机验证
└── store.py       # SQLite + 加密存储
tools/bridge_setup.py    # 写入配置、更换 Cookie
deploy/                  # 安装脚本、systemd 单元
```

环境变量：`NS_BRIDGE_DATA` 数据目录（默认 `./data`），`NS_BRIDGE_HOST` / `NS_BRIDGE_PORT` 健康检查地址（默认 `127.0.0.1:8791`），`NS_BRIDGE_BROWSER_UNIT` 按需启动的浏览器服务单元名，`NS_BRIDGE_CHROME` 自动登录用的浏览器路径（默认自动查找）。

## 与 1.x 的关系

1.x 名为 `nscheckin`，是带这个桥的签到面板。2.0 起只保留桥，签到和网页面板已移除，数据库格式也不兼容，需要全新安装。

## 致谢

功能设计与 NodeSeek 接口用法，参考了浏览器扩展 **[NodeSeeker](https://github.com/NodeSeekers/NodeSeeker)**（[NodeSeek 介绍帖](https://www.nodeseek.com/post-1053925-1)），它又基于 zhu0823 的 **[NodeSeek Helper](https://www.nodeseek.com/post-810553-1)**。感谢两位作者的创作与分享。

本项目用 Python 在服务端重新实现了其中 Telegram 相关的功能，没有复制它的源代码。扩展里依赖浏览器页面的功能（用户标签、自动翻页、编辑器增强等）不在本项目范围内；如果你更习惯在浏览器里使用，推荐直接装原扩展。

自动登录里「没有 WebGL 会过不了验证」这条线索，来自 [nodeseek-autosign](https://github.com/EmersonLopez2005/nodeseek-autosign) 的排错记录，代码是独立实现的。

## 许可

[MIT](LICENSE)
