"""MiXX-E: забрать свежие APK с домашнего сервера (ноутбука) в папку установщика на ПК.

Сервер раздаёт папку current/ и current/manifest.json по адресу Tailscale (http://100.x.y.z:8088).
Каждый APK скачивается во временный файл, сверяется SHA-256 из манифеста, затем проходит ту же
проверку, что и у updater.py: имя пакета, сертификат из config.json и запрет отката versionCode.
"""
import argparse
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.request
from urllib.parse import urlsplit, quote
import updater

PRIVATE = [ipaddress.ip_network(n) for n in ('100.64.0.0/10', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8')]


def server_url(value):
    """http is allowed only to Tailscale/LAN addresses (the tunnel is already encrypted)."""
    p = urlsplit(value.rstrip('/'))
    if p.username or p.password or not p.hostname:
        raise updater.UpdateError('Адрес сервера: http(s)://IP:порт без логина')
    if p.scheme == 'https':
        return value.rstrip('/')
    try:
        ip = ipaddress.ip_address(p.hostname)
    except ValueError:
        ip = None
    if p.scheme != 'http' or ip is None or not any(ip in n for n in PRIVATE):
        raise updater.UpdateError('http разрешён только для IP Tailscale (100.x) или локальной сети')
    return value.rstrip('/')


def open_url(url, timeout):
    req = urllib.request.Request(url, headers={'User-Agent': 'MiXX-E-sync/1'})
    return urllib.request.build_opener().open(req, timeout=timeout)


def fetch_json(url, timeout=30):
    with open_url(url, timeout) as r:
        raw = r.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise updater.UpdateError('Слишком большой манифест')
    return json.loads(raw.decode('utf-8'))


def fetch_file(url, target, timeout, limit):
    with open_url(url, timeout) as r, target.open('wb') as f:
        total = 0
        for chunk in iter(lambda: r.read(1024 * 1024), b''):
            total += len(chunk)
            if total > limit:
                raise updater.UpdateError('APK превышает лимит размера')
            f.write(chunk)
        f.flush()
        os.fsync(f.fileno())


def write_status(root, ident, status):
    folder = root / 'checks'
    folder.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.check-', suffix='.tmp', dir=folder)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(status, f, ensure_ascii=False)
        os.replace(temp, folder / (ident + '.json'))
    finally:
        temp.unlink(missing_ok=True)


def sync(server, root, cfg, tools, timeout=120, max_mb=1024):
    server = server_url(server)
    root = Path(root)
    for name in ('current', 'archive', 'staging', 'checks'):
        (root / name).mkdir(parents=True, exist_ok=True)
    manifest = fetch_json(server + '/manifest.json')
    sources = {s['id']: s for s in cfg['sources']}
    result = dict(updated=[], same=[], skipped=[], failed=[])
    for ident, info in sorted(manifest.get('apps', {}).items()):
        try:
            source = sources.get(ident)
            if source is None or source.get('enabled', True) is False:
                result['skipped'].append(ident)
                continue
            if info.get('file') != ident + '.apk' or not re.fullmatch(r'[0-9a-f]{64}', info.get('sha256', '')):
                raise updater.UpdateError('Некорректная запись манифеста')
            current = root / 'current' / (ident + '.apk')
            if current.is_file() and updater.sha256(current) == info['sha256']:
                result['same'].append(ident)
            else:
                fd, name = tempfile.mkstemp(prefix=ident + '-', suffix='.part', dir=root / 'staging')
                os.close(fd)
                staged = Path(name)
                try:
                    fetch_file(server + '/' + quote(info['file']), staged, timeout, max_mb * 1024 * 1024)
                    if updater.sha256(staged) != info['sha256']:
                        raise updater.UpdateError('SHA-256 не совпадает с манифестом сервера')
                    changed = updater.promote_apk(staged, current, root / 'archive' / ident, source, tools)
                finally:
                    staged.unlink(missing_ok=True)
                (result['updated'] if changed else result['same']).append(ident)
                logging.info('%s: %s', ident, 'получена новая версия с сервера' if changed else 'без изменений')
            if isinstance(info.get('status'), dict):
                write_status(root, ident, info['status'])
        except Exception as exc:
            detail = str(exc) if isinstance(exc, updater.UpdateError) else type(exc).__name__
            logging.error('%s: %s', ident, detail)
            result['failed'].append((ident, detail))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', required=True, help='Например http://100.101.102.103:8088')
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('config.json'))
    parser.add_argument('--local', action='store_true',
                        help='После синхронизации проверить локальные источники (local_apk), например MixFilm')
    args = parser.parse_args()
    try:
        cfg = updater.load_config(args.config)
        tools = updater.sdk_tools(cfg)
        root = Path(cfg['output_dir'])
        (root / 'logs').mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(root / 'logs' / 'sync.log', maxBytes=2 * 1024 * 1024, backupCount=3, encoding='utf-8')
        logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                            handlers=[handler, logging.StreamHandler()])
        with updater.single_instance(root):
            result = sync(args.server, root, cfg, tools, cfg.get('timeout_seconds', 120), cfg.get('max_apk_mb', 1024))
            if args.local:
                for source in cfg['sources']:
                    if source.get('type') == 'local_apk' and source.get('enabled', True):
                        status = updater.check_source(source, cfg, tools, args.config)
                        if not status.get('ok'):
                            result['failed'].append((source['id'], status.get('detail', '')))
                            logging.error('%s: локальный APK: %s', source['id'], status.get('detail', ''))
        logging.info('Синхронизация: новых %d, без изменений %d, пропущено %d, ошибок %d',
                     len(result['updated']), len(result['same']), len(result['skipped']), len(result['failed']))
        return 1 if result['failed'] else 0
    except Exception as exc:
        print(f'Ошибка: {exc}', file=sys.stderr)
        logging.error('Синхронизация не выполнена: %s', exc)
        return 2


if __name__ == '__main__':
    sys.exit(main())
