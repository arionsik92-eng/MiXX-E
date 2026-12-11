# Агент обновления APK на домашнем сервере (Ubuntu)

Ноутбук работает круглосуточно: раз в час проверяет все источники из `config.json`, скачивает
новые версии, проверяет подпись и складывает их в `~/mixx-e/current`. ПК раз в час забирает
оттуда готовые APK через Tailscale. О каждом обновлении и о сломавшихся источниках приходит
сообщение в Telegram.

```
tvbox.one / GitHub / сайты ──► ноутбук (updater.py, таймер systemd)
                                  ├─ current/*.apk + manifest.json ──► ПК (sync_from_server.py) ──► MiXX-E
                                  ├─ reports/updates.jsonl  (что, когда, с какой на какую версию)
                                  └─ Telegram: сводка, только когда что-то изменилось
```

## 1. Ноутбук (Ubuntu)

Tailscale на ноутбуке и на ПК должен быть подключён к одной сети (`tailscale status`).

```bash
git clone https://github.com/arionsik92-eng/MiXX-E.git ~/MiXX-E
mkdir -p ~/mixx-e
```

Скопируйте с ПК на ноутбук (флешкой или `scp` по адресу Tailscale):
- `C:\Users\User\Desktop\mixx-e\apk-updater\config.json` → `~/config-windows.json`;
- папку `C:\Users\User\Desktop\mixx-e\current` → `~/mixx-e/current`. Так сервер начнёт
  с уже проверенных версий, а приложения без источника (Filmix TV, OTT-play, Tailscale) не потеряются.

```bash
cd ~/MiXX-E/apk-updater
python3 make_linux_config.py ~/config-windows.json ~/mixx-e/config.json --output-dir ~/mixx-e
bash linux/install-server.sh
sudo systemctl start mixx-e-updater.service      # первая проверка сразу
journalctl -u mixx-e-updater -n 50
```

`make_linux_config.py` убирает пути Windows, отключает на сервере MixFilm (его APK собирается на ПК),
включает для DRM-Play поиск новых номеров версий и ограничивает поиск источников одним разом в сутки.

Чтобы ноутбук не засыпал с закрытой крышкой: в `/etc/systemd/logind.conf` задайте
`HandleLidSwitch=ignore` и `HandleLidSwitchExternalPower=ignore`, затем `sudo systemctl restart systemd-logind`.

## 2. Telegram (по желанию)

1. В Telegram откройте @BotFather → `/newbot` → получите токен.
2. Напишите своему боту любое сообщение, затем откройте в браузере
   `https://api.telegram.org/bot<ТОКЕН>/getUpdates` и найдите `"chat":{"id":...}`.
3. Впишите оба значения в `~/mixx-e/telegram.env`:
   ```
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=123456789
   ```
4. Проверка: `set -a; . ~/mixx-e/telegram.env; set +a; python3 updater.py --config ~/mixx-e/config.json --test-telegram`

Сообщение приходит только если что-то скачалось, источник перестал отвечать или снова заработал.
Если не ответил ни один источник, придёт одна строка «нет интернета» вместо списка.

## 3. ПК (Windows)

Скопируйте из репозитория в `C:\Users\User\Desktop\mixx-e\apk-updater` новые файлы
`updater.py`, `sync_from_server.py`, `install-sync.ps1` и выполните в PowerShell:

```powershell
cd C:\Users\User\Desktop\mixx-e\apk-updater
.\install-sync.ps1 -Server http://100.x.y.z:8088     # адрес ноутбука из `tailscale ip -4`
```

Скрипт сразу синхронизирует папку, создаёт задание «MiXX-E APK Sync» (раз в час) и **отключает**
старое задание «MiXX-E APK AutoUpdater», чтобы ПК и сервер не качали APK одновременно.
Включить старый режим обратно: Планировщик Windows → задание → «Включить».

Каждый APK с сервера на ПК проходит ту же проверку, что и при скачивании: SHA-256 из манифеста,
имя пакета, сертификат из `config.json` ПК, запрет отката версии. Ключ `--local` дополнительно
подхватывает локальные APK (MixFilm). Журнал: `logs\sync.log`.

## Файлы на сервере

| Путь | Что там |
|---|---|
| `current/ID.apk` | актуальные проверенные APK |
| `current/manifest.json` | список APK с версиями, SHA-256 и статусом проверки (его читает ПК) |
| `archive/ID/` | предыдущие версии |
| `checks/ID.json` | результат последней проверки источника |
| `reports/updates.jsonl` | журнал обновлений: время, приложение, старая → новая версия |
| `logs/updater.log` | подробный журнал |

Раздача `current/` идёт только на адрес Tailscale (порт 8088); из домашней сети и интернета она не видна.

## DRM-Play

Разработчик публикует APK по адресу с номером версии внутри (`drm-play.com_v.1.55.apk`).
Для такого источника заданы `url_template` и `probe_start`: агент каждый час пробует следующие
номера (1.56, 1.57, 2.00, 2.0) и запоминает найденный в `current/drm-play.probe.json`.

## Несколько источников у одного приложения (`mirrors`)

Каждый час агент проверяет основной источник и все дополнительные, а в `current` кладёт
самую новую версию с правильным пакетом и подписью. Например, OttPlayer с официального сайта и с tvbox.one:

```json
{"id": "ottplayer", "type": "webpage", "page_url": "https://ottplayer.tv/soft/android",
 "allowed_download_hosts": ["ottplayer.tv"],
 "download_url_regex": "https://ottplayer\\.tv/public/soft/OttPlayer_[0-9]+(?:\\.[0-9]+)+\\.apk", "pick": "newest",
 "package": "es.ottplayer.tv", "certificate_sha256": ["..."],
 "mirrors": [{"type": "tvbox", "page_url": "https://tvbox.one/apps/ottplayer.html",
              "filename_regex": "OttPlayer-[0-9]+(?:\\.[0-9]+)+\\.apk"}]}
```

Дополнительный источник скачивается, только когда у него поменялась ссылка на APK (обычно это новая
версия), поэтому лишнего трафика нет. Если APK оттуда подписан чужим ключом, ссылка запоминается в
`current/ID.mirrors.json` и повторно не качается. Ошибка одного источника не мешает остальным;
приложение считается сломанным, только когда не ответил ни один.
