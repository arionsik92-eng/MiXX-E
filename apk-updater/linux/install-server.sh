#!/usr/bin/env bash
# MiXX-E: агент обновления APK на домашнем сервере Ubuntu (ноутбук).
# Запуск: bash install-server.sh   (от обычного пользователя; sudo спросит пароль сам)
# Что делает: ставит python3/java/aapt/apksigner, создаёт ~/mixx-e, таймер systemd «каждый час»
# и раздачу папки current/ только на адрес Tailscale (порт 8088) для синхронизации на ПК.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="${MIXXE_DATA:-$HOME/mixx-e}"
PORT="${MIXXE_PORT:-8088}"
RUN_USER="$(id -un)"

echo "== Пакеты"
sudo apt-get update -q
sudo apt-get install -y -q python3 default-jre-headless aapt apksigner

echo "== Папки: $DATA_DIR"
mkdir -p "$DATA_DIR"/{current,archive,staging,logs,checks,reports}
if [ ! -f "$DATA_DIR/config.json" ]; then
  echo "!! Нет $DATA_DIR/config.json."
  echo "   Скопируйте config.json с ПК (C:\\Users\\User\\Desktop\\mixx-e\\apk-updater\\config.json) и выполните:"
  echo "   python3 $APP_DIR/make_linux_config.py config.json $DATA_DIR/config.json --output-dir $DATA_DIR"
  echo "   Потом запустите этот скрипт ещё раз."
  exit 1
fi
if [ ! -f "$DATA_DIR/telegram.env" ]; then
  printf 'TELEGRAM_BOT_TOKEN=\nTELEGRAM_CHAT_ID=\n' > "$DATA_DIR/telegram.env"
  echo "   Создан $DATA_DIR/telegram.env — впишите токен бота и chat id (необязательно)."
fi
chmod 600 "$DATA_DIR/telegram.env"

python3 "$APP_DIR/updater.py" --config "$DATA_DIR/config.json" --check-config

echo "== systemd"
sudo tee /etc/systemd/system/mixx-e-updater.service >/dev/null <<UNIT
[Unit]
Description=MiXX-E: проверка и скачивание новых версий APK
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=$RUN_USER
EnvironmentFile=-$DATA_DIR/telegram.env
ExecStart=/usr/bin/python3 $APP_DIR/updater.py --config $DATA_DIR/config.json --once
# Код 1 = часть источников не ответила; это не сбой службы.
SuccessExitStatus=1
TimeoutStartSec=55min
Nice=10
UNIT

sudo tee /etc/systemd/system/mixx-e-updater.timer >/dev/null <<UNIT
[Unit]
Description=MiXX-E: проверка APK каждый час

[Timer]
OnBootSec=3min
OnUnitActiveSec=1h
RandomizedDelaySec=120
Persistent=true

[Install]
WantedBy=timers.target
UNIT

sudo tee /usr/local/bin/mixx-e-share >/dev/null <<'SH'
#!/bin/sh
# Раздаёт папку current/ только на адрес Tailscale; без Tailscale не стартует.
IP="$(tailscale ip -4 2>/dev/null | head -n1)"
[ -n "$IP" ] || { echo "Tailscale не подключён" >&2; exit 1; }
exec /usr/bin/python3 -m http.server "$1" --bind "$IP" --directory "$2"
SH
sudo chmod 755 /usr/local/bin/mixx-e-share

sudo tee /etc/systemd/system/mixx-e-share.service >/dev/null <<UNIT
[Unit]
Description=MiXX-E: раздача актуальных APK для ПК (только через Tailscale)
After=tailscaled.service network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
ExecStart=/usr/local/bin/mixx-e-share $PORT $DATA_DIR/current
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now mixx-e-updater.timer
sudo systemctl enable --now mixx-e-share.service || true

# Ноутбук-сервер не должен засыпать при закрытой крышке.
if ! grep -q '^HandleLidSwitch=ignore' /etc/systemd/logind.conf 2>/dev/null; then
  echo "Совет: чтобы ноутбук не засыпал с закрытой крышкой, в /etc/systemd/logind.conf задайте"
  echo "      HandleLidSwitch=ignore и HandleLidSwitchExternalPower=ignore, затем: sudo systemctl restart systemd-logind"
fi

IP="$(tailscale ip -4 2>/dev/null | head -n1 || true)"
echo
echo "Готово. Первая проверка через ~3 минуты. Запустить сейчас: sudo systemctl start mixx-e-updater.service"
echo "Журнал:   journalctl -u mixx-e-updater -n 50   или   $DATA_DIR/logs/updater.log"
echo "Отчёт:    $DATA_DIR/reports/updates.jsonl"
if [ -n "$IP" ]; then
  echo "Для ПК:   http://$IP:$PORT/manifest.json"
else
  echo "Tailscale не найден: раздача для ПК заработает после 'sudo tailscale up'."
fi
