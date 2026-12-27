# 自动登录（可选）

NodeSeek 的登录态实测大约 30 天到期。默认情况下，到期后需要你重新取一次 Cookie。启用自动登录后，桥会自己用账号密码换新 Cookie。

**默认关闭**，填了账号密码才启用。

## 适用条件

- 账号能用**用户名 + 密码**登录。
- **没有开两步验证**，登录时也不要求邮箱验证码。遇到这两种情况桥会停手并通知你，不会反复尝试。
- 服务器能装 Chrome / Chromium。登录时临时占用几百 MB 内存，半分钟左右，平时不占。

启用前请想清楚：密码加密后存在你的服务器上，密钥 `master.key` 也在同一台机器，能拿到 root 权限的人就能解开。为了自动登录而关掉两步验证，也会降低账号安全性。

## 启用

**1. 安装依赖**

Debian：

```bash
sudo bash deploy/install.sh --login     # 多装 Chromium、Xvfb、mesa 和 nodriver
```

Ubuntu 自带的 `chromium` 是 snap 包，在 systemd 服务里用不了。请先从 [Google 官网](https://www.google.com/chrome/) 下载 Google Chrome 的 `.deb` 装好，再执行上面的命令。浏览器装在别处时，给服务设环境变量 `NS_BRIDGE_CHROME=<路径>`。

**2. 写入账号密码**

用 root 执行，密码不会出现在命令历史和进程列表里：

```bash
cd /opt/ns-tg-bridge
read -rp  'NodeSeek 用户名: ' NS_USERNAME
read -rsp 'NodeSeek 密码: ' NS_PASSWORD; echo
printf 'NS_USERNAME=%s\nNS_PASSWORD=%s\n' "$NS_USERNAME" "$NS_PASSWORD" \
  | runuser -u ns-tg-bridge -- ./venv/bin/python tools/bridge_setup.py
unset NS_USERNAME NS_PASSWORD
```

**3. 马上登录一次，确认能用**

```bash
runuser -u ns-tg-bridge -- env NS_BRIDGE_DATA=/opt/ns-tg-bridge/data ./venv/bin/python -m ns_tg_bridge login
systemctl restart ns-tg-bridge
```

看到「登录成功，新 Cookie 已保存」就好了，之后不用管。第一次安装时也可以用这种方式取得 Cookie，不必去浏览器里复制。

**关闭**：`runuser -u ns-tg-bridge -- ./venv/bin/python tools/bridge_setup.py --no-login`，已保存的账号密码会被删除。

## 什么时候登录

桥每半小时检查一次，只在两种情况下登录：

| 情况 | 条件 |
|---|---|
| 提前换新 | 当前 Cookie 用满 25 天 |
| 失效补登 | 桥已经确认登录失效（`bridge_detail` 为 `login-bad`） |

服务器 IP 被拦、网络故障、浏览器服务故障都与登录无关，不会触发登录。

**过程**：临时开一个 Chrome 打开登录页，通过页面自带的人机验证 → 提交账号密码 → 用新 Cookie 实际拉一次私信列表 → 能用才保存。

**失败时**：旧 Cookie 原样不动，还没到期就继续用。12 小时后再试，同一份 Cookie 连续失败 3 次就停手，避免反复提交密码。更新 Cookie、更换账号密码，或手动登录成功后，会重新开始计数。

**通知**：成功不出声；失败会在 Telegram 里说明原因、桥现在能不能用，以及要不要你处理。

## 排错

手动运行第 3 步的命令会直接显示原因，更详细的输出在 `journalctl -u ns-tg-bridge`。

| 提示 | 原因与处理 |
|---|---|
| 没找到 Chrome / Chromium 或 xvfb-run | 依赖没装齐，重新执行第 1 步 |
| 人机验证没通过 | 看日志里的 `WebGL：` 一行。显示「无」说明缺软件渲染，安装 `libgl1-mesa-dri`；有 WebGL 仍然不过，多半是服务器 IP 的问题，过一阵再试或改用手动 Cookie |
| 登录请求被安全验证页拦住 | 服务器 IP 当时被拦，过一阵会自动再试 |
| 账号开了两步验证 / 要求补充验证 | 自动登录做不了，请手动更新 Cookie |
| 登录成功了，但用新 Cookie 拉不到私信 | 多半是 IP 当时被拦，旧 Cookie 没动，之后会自动再试 |

没有显卡的服务器上，Chrome 默认没有 WebGL，登录页的验证会直接失败。桥启动 Chrome 时会指定用 mesa 软件渲染，所以 `libgl1-mesa-dri` 是必需的。

## 许可说明

自动登录用到的 [nodriver](https://github.com/ultrafunkamsterdam/nodriver) 以 AGPL-3.0 发布。它是可选依赖，由你自行安装，本仓库不包含它的代码。
