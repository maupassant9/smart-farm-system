#!/usr/bin/env bash
set -Eeuo pipefail
if [[ $EUID -ne 0 ]]; then echo '请使用 sudo 运行'; exit 1; fi
SRC="${1:-$(pwd)}"
SRC="$(realpath "$SRC")"
[[ -f "$SRC/app.py" && -f "$SRC/requirements.txt" && -f "$SRC/templates/index.html" ]] || { echo '缺少 app.py、requirements.txt 或 templates/index.html'; exit 1; }
APP_DIR=/opt/smart-farm
DATA_DIR=/var/lib/smart-farm
ENV_FILE=/etc/smart-farm.env
SERVICE_USER=smartfarm
PORT=8000
read -r -p '管理员用户名 [admin]: ' ADMIN_USERNAME
ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
read -r -s -p '管理员密码: ' ADMIN_PASSWORD; echo
[[ -n "$ADMIN_PASSWORD" ]] || { echo '密码不能为空'; exit 1; }
dnf install -y python3 python3-pip python3-devel gcc openssl curl policycoreutils-python-utils
id "$SERVICE_USER" &>/dev/null || useradd --system --home-dir "$DATA_DIR" --shell /sbin/nologin "$SERVICE_USER"
install -d -m 0755 "$APP_DIR"; install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR"
cp -a "$SRC/app.py" "$SRC/requirements.txt" "$APP_DIR/"
cp -a "$SRC/templates" "$APP_DIR/"
[[ ! -d "$SRC/static" ]] || cp -a "$SRC/static" "$APP_DIR/"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/python" -m pip install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"
"$APP_DIR/.venv/bin/python" -c 'import flask, gunicorn, werkzeug'
SECRET_KEY="$(openssl rand -hex 32)"
API_KEY="$(openssl rand -hex 32)"
export ADMIN_PASSWORD
ADMIN_PASSWORD_HASH="$("$APP_DIR/.venv/bin/python" -c 'import os; from werkzeug.security import generate_password_hash; print(generate_password_hash(os.environ["ADMIN_PASSWORD"]))')"
unset ADMIN_PASSWORD
if [[ -e "$ENV_FILE" ]]; then cp -a "$ENV_FILE" "${ENV_FILE}.bak.$(date +%s)"; fi
{
  printf 'SECRET_KEY=%s\n' "$SECRET_KEY"
  printf 'ADMIN_USERNAME=%s\n' "$ADMIN_USERNAME"
  printf 'ADMIN_PASSWORD_HASH=%s\n' "$ADMIN_PASSWORD_HASH"
  printf 'API_KEY=%s\n' "$API_KEY"
  printf 'DATA_DIR=%s\n' "$DATA_DIR"
  printf 'KEEP_DAYS=30\n'
  printf 'COOKIE_SECURE=0\n'
  printf 'PORT=%s\n' "$PORT"
} > "$ENV_FILE"
chmod 0600 "$ENV_FILE"
chown -R root:root "$APP_DIR"
cat > /etc/systemd/system/smart-farm.service <<SERVICE
[Unit]
Description=Smart Farm Flask service
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/.venv/bin/gunicorn --workers 2 --bind 0.0.0.0:$PORT app:app
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA_DIR
PrivateTmp=true
[Install]
WantedBy=multi-user.target
SERVICE
systemctl daemon-reload
systemctl enable --now smart-farm
if command -v firewall-cmd >/dev/null && systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-port="${PORT}/tcp"
  firewall-cmd --reload
fi
sleep 2
systemctl --no-pager --full status smart-farm || true
printf '\n部署完成。访问 http://服务器IP:%s/\nESP32 API_KEY: %s\n配置文件: %s\n' "$PORT" "$API_KEY" "$ENV_FILE"
printf '警告：当前是 HTTP 模式，公网部署请配置 HTTPS 反向代理并将 COOKIE_SECURE 改为 1。\n'
