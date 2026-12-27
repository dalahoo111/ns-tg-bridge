#!/usr/bin/env bash
# 安装 / 升级（Debian / Ubuntu，需 root）。可重复执行：保留 data/ 与 venv/。
#   git clone https://github.com/dalahoo111/ns-tg-bridge && cd ns-tg-bridge && sudo bash deploy/install.sh
# 要用自动登录（可选）就加 --login，会多装 Chromium、Xvfb 和 nodriver。
set -euo pipefail

APP_DIR=/opt/ns-tg-bridge
APP_USER=ns-tg-bridge
WITH_LOGIN=no; [ "${1:-}" = "--login" ] && WITH_LOGIN=yes
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

say() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { echo "请用 root 执行"; exit 1; }

say "1. 依赖"
if ! /usr/bin/python3 -c "import ensurepip" 2>/dev/null; then
  apt-get update -qq && apt-get install -y -qq python3-venv
fi
/usr/bin/python3 -c "import sys; sys.exit(sys.version_info < (3, 11))" || { echo "需要 Python 3.11 或更新版本"; exit 1; }

if [ "$WITH_LOGIN" = yes ]; then
  # Ubuntu 的 chromium 是 snap 壳，在 systemd 服务里用不了，要自己装 Google Chrome
  . /etc/os-release
  pkgs="xvfb xauth libgl1-mesa-dri"
  if ! command -v google-chrome-stable >/dev/null && [ "$ID" = debian ]; then pkgs="$pkgs chromium"; fi
  apt-get update -qq && apt-get install -y -qq $pkgs
  command -v google-chrome-stable >/dev/null || command -v chromium >/dev/null \
    || echo "注意：没有找到浏览器，自动登录还需要安装 Google Chrome，见 docs/auto-login.md"
fi

say "2. 用户与目录"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_DIR/data"

say "3. 同步代码（保留 data/ 与 venv/）"
rm -rf "$APP_DIR/ns_tg_bridge" "$APP_DIR/tools"
cp -r "$SRC_DIR/ns_tg_bridge" "$SRC_DIR/tools" "$APP_DIR/"
install -m 644 "$SRC_DIR/requirements.txt" "$SRC_DIR/requirements-login.txt" "$APP_DIR/"

say "4. Python 虚拟环境"
# 用系统 python 建 venv：systemd 单元开了 ProtectHome，venv 不能指向 /home 或 /root 下的解释器
[ -x "$APP_DIR/venv/bin/python" ] || /usr/bin/python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade pip
"$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
if [ "$WITH_LOGIN" = yes ]; then "$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements-login.txt"; fi

say "5. 权限"
chown -R root:"$APP_USER" "$APP_DIR"
chmod 750 "$APP_DIR"
chown -R "$APP_USER":"$APP_USER" "$APP_DIR/data"
chmod 700 "$APP_DIR/data"

say "6. systemd"
install -m 644 "$SRC_DIR/deploy/ns-tg-bridge.service" /etc/systemd/system/ns-tg-bridge.service
systemctl daemon-reload
systemctl enable ns-tg-bridge >/dev/null

cd "$APP_DIR"
if ! runuser -u "$APP_USER" -- ./venv/bin/python tools/bridge_setup.py --show; then
  echo "代码已装好，还没配置。按 docs/telegram-bridge.md 第 3 节配置后执行：systemctl start ns-tg-bridge"
  exit 0
fi
systemctl restart ns-tg-bridge
sleep 3
systemctl is-active --quiet ns-tg-bridge || { journalctl -u ns-tg-bridge -n 40 --no-pager; exit 1; }
echo "完成。健康检查：curl http://127.0.0.1:8791/healthz"
