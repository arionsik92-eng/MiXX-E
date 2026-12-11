"""MiXX-E APK AutoUpdater 0.1 — Python 3.10+, standard library only."""
import argparse
from datetime import datetime
import contextlib
import fnmatch
import hashlib
from html.parser import HTMLParser
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from urllib.parse import urlsplit, urljoin, quote, unquote


class UpdateError(Exception):
    pass


class NotModified(Exception):
    pass


def https_url(value):
    p = urlsplit(value)
    if p.scheme != 'https' or not p.hostname or p.username or p.password:
        raise UpdateError('Источник должен быть HTTPS URL без логина и пароля')
    return value


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        https_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url, timeout, headers=None):
    req = urllib.request.Request(https_url(url), headers={
        'User-Agent': 'Mozilla/5.0 MiXX-E-APK-AutoUpdater/0.1',
        'Accept': '*/*', **(headers or {})})
    return urllib.request.build_opener(SafeRedirect()).open(req, timeout=timeout)


class TvboxLinks(HTMLParser):
    """Read APK buttons outside the site's archived-version spoiler blocks."""
    def __init__(self):
        super().__init__()
        self.divs = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        if tag == 'div':
            self.divs.append('su-spoiler' in classes)
        if tag == 'a' and not any(self.divs) and 'su-button' in classes:
            href = attrs.get('href', '')
            if urlsplit(href).path.lower().endswith('.apk'):
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag == 'div' and self.divs:
            self.divs.pop()


def tvbox_url(source, html):
    parser = TvboxLinks()
    parser.feed(html)
    matches = set()
    for href in parser.links:
        url = urljoin(source['page_url'], href)
        parsed = urlsplit(url)
        if parsed.hostname not in ('tvbox.one', 'www.tvbox.one'):
            continue
        if re.fullmatch(source['filename_regex'], unquote(parsed.path.rsplit('/', 1)[-1])):
            matches.add(quote(https_url(url), safe=':/?=&%+-_.~'))
    if len(matches) != 1:
        raise UpdateError(f'tvbox.one: ожидается один актуальный APK, найдено {len(matches)}')
    return matches.pop()


class PageLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a' and dict(attrs).get('href'):
            self.links.append(dict(attrs)['href'])


def webpage_url(source, html):
    parser = PageLinks()
    parser.feed(html)
    matches = set()
    for href in parser.links:
        url = urljoin(source['page_url'], href)
        if (urlsplit(url).hostname in source['allowed_download_hosts']
                and re.fullmatch(source['download_url_regex'], url)):
            matches.add(https_url(url))
    if len(matches) != 1:
        raise UpdateError(f'Страница загрузки: ожидается один APK, найдено {len(matches)}')
    return matches.pop()


def resolve_url(source, timeout):
    if source['type'] == 'direct':
        return source['url']
    if source['type'] == 'webpage':
        with request(source['page_url'], timeout) as r:
            raw = r.read(8 * 1024 * 1024 + 1)
            charset = r.headers.get_content_charset() or 'utf-8'
        if len(raw) > 8 * 1024 * 1024:
            raise UpdateError('Слишком большая страница загрузки')
        return webpage_url(source, raw.decode(charset))
    if source['type'] == 'tvbox':
        with request(source['page_url'], timeout) as r:
            raw = r.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise UpdateError('Слишком большая страница tvbox.one')
        return tvbox_url(source, raw.decode('utf-8'))
    repo = source['repo']
    with request(f'https://api.github.com/repos/{repo}/releases/latest', timeout) as r:
        raw = r.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise UpdateError('Слишком большой ответ GitHub')
        release = json.loads(raw)
    matches = [a for a in release.get('assets', [])
               if a['name'].lower().endswith('.apk')
               and fnmatch.fnmatchcase(a['name'], source['asset_pattern'])]
    if len(matches) != 1:
        raise UpdateError(f'GitHub: ожидается ровно один APK, найдено {len(matches)}')
    return https_url(matches[0]['browser_download_url'])


def download(url, target, timeout, max_bytes, headers=None):
    try:
        response = request(url, timeout, headers)
    except urllib.error.HTTPError as e:
        if e.code == 304 and headers:
            e.close()
            raise NotModified() from None
        raise
    with response, target.open('wb') as f:
        length = response.headers.get('Content-Length')
        expected = int(length) if length else None
        if expected is not None and expected > max_bytes:
            raise UpdateError('APK превышает лимит размера')
        count = 0
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            count += len(chunk)
            if count > max_bytes:
                raise UpdateError('APK превышает лимит размера')
            f.write(chunk)
        if not count or (expected is not None and expected != count):
            raise UpdateError('Неполное скачивание APK')
        f.flush()
        os.fsync(f.fileno())
        return {key: response.headers[key] for key in ('ETag', 'Last-Modified') if response.headers.get(key)}


def run_tool(args):
    result = subprocess.run([str(a) for a in args], capture_output=True,
                            text=True, encoding='utf-8', errors='replace', timeout=120,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        # Do not log arbitrary remote content or URL query secrets.
        raise UpdateError(f'{Path(str(args[0])).name}: ошибка проверки ({result.returncode})')
    return result.stdout + '\n' + result.stderr


def sdk_tools(config):
    folder = Path(config['build_tools_dir'])
    aapt = folder / 'aapt.exe'
    jar = folder / 'lib' / 'apksigner.jar'
    java = config.get('java_path') or shutil.which('java')
    if not java and os.environ.get('JAVA_HOME'):
        candidate = Path(os.environ['JAVA_HOME']) / 'bin' / 'java.exe'
        java = str(candidate) if candidate.is_file() else None
    if not aapt.is_file() or not jar.is_file() or not java or not Path(java).is_file():
        raise UpdateError('Нужны aapt.exe, lib/apksigner.jar в build_tools_dir и Java (PATH/JAVA_HOME)')
    # Direct Java invocation avoids cmd.exe/batch quoting and path injection.
    return [java, '-jar', str(jar)], aapt


def inspect_apk(path, tools):
    signer, aapt = tools
    output = run_tool([*signer, 'verify', '--verbose', '--print-certs', path])
    certs = sorted(set(x.lower() for x in re.findall(
        r'^Signer #\d+ certificate SHA-256 digest:\s*([0-9a-fA-F]{64})\s*$', output, re.M)))
    if not certs:
        raise UpdateError('apksigner не вернул сертификаты подписантов')
    output = run_tool([aapt, 'dump', 'badging', path])
    package_line = next((line for line in output.splitlines() if line.startswith('package:')), '')
    fields = dict(re.findall(r"(\w+)='([^']*)'", package_line))
    if not fields.get('name') or not fields.get('versionCode', '').isdigit():
        raise UpdateError('aapt не вернул package/versionCode')
    if fields.get('split'):
        raise UpdateError('Split APK не поддерживается: нужен самостоятельный APK')
    version = int(fields['versionCode'])
    if fields.get('versionCodeMajor'):
        version += int(fields['versionCodeMajor']) << 32
    native = next((line for line in output.splitlines() if line.startswith('native-code:')), '')
    abis = re.findall(r"'([^']+)'", native)
    return {'package': fields['name'], 'version_code': version, 'abis': abis,
            'version_name': fields.get('versionName', ''), 'certificates': certs,
            'label': next(iter(re.findall(r"^application-label:'(.*)'$", output, re.M)), fields['name'])}


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def validate_identity(info, source):
    required = source.get('required_abi')
    if required and info.get('abis') and required not in info['abis']:
        raise UpdateError('APK не поддерживает выбранную архитектуру ' + required)
    if info['package'] != source['package']:
        raise UpdateError('Имя пакета не совпадает с конфигурацией')
    if info['certificates'] != sorted(source['certificate_sha256']):
        raise UpdateError('Сертификат издателя не совпадает с доверенным')


def atomic_copy(src, dest):
    fd, name = tempfile.mkstemp(prefix='.archive-', suffix='.tmp', dir=dest.parent)
    os.close(fd)
    temp = Path(name)
    try:
        with src.open('rb') as r, temp.open('wb') as w:
            shutil.copyfileobj(r, w)
            w.flush()
            os.fsync(w.fileno())
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def promote_apk(staged, current, archive, source, tools):
    new = inspect_apk(staged, tools)
    validate_identity(new, source)
    staged_hash = sha256(staged)
    if current.exists():
        old = inspect_apk(current, tools)
        validate_identity(old, source)
        if new['version_code'] < old['version_code']:
            raise UpdateError('Отклонён откат versionCode')
        old_hash = sha256(current)
        if new['version_code'] == old['version_code']:
            if staged_hash != old_hash:
                raise UpdateError('APK изменился без увеличения versionCode')
            logging.info('%s: обновление не требуется', source['id'])
            return False
        atomic_copy(current, archive / f"{old['version_code']}-{old_hash}.apk")
    os.replace(staged, current)
    logging.info('%s: сохранён versionCode=%s SHA256=%s',
                 source['id'], new['version_code'], staged_hash)
    return True


def update_source(source, config, tools):
    root = Path(config['output_dir'])
    current = root / 'current' / (source['id'] + '.apk')
    archive = root / 'archive' / source['id']
    archive.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=source['id'] + '-', suffix='.part', dir=root / 'staging')
    os.close(fd)
    staged = Path(name)
    cache_path = root / 'current' / (source['id'] + '.http.json')
    try:
        if source['type'] == 'local_apk':
            limit = config['max_apk_mb'] * 1024 * 1024
            with Path(source['apk_path']).open('rb') as incoming, staged.open('wb') as output:
                total = 0
                for block in iter(lambda: incoming.read(1024 * 1024), b''):
                    total += len(block)
                    if total > limit:
                        raise UpdateError('Локальный APK превышает ограничение размера')
                    output.write(block)
            return promote_apk(staged, current, archive, source, tools)
        url = resolve_url(source, config['timeout_seconds'])
        headers = {}
        try:
            cache = json.loads(cache_path.read_text(encoding='utf-8'))
            if current.is_file() and cache['url'] == url and cache['sha256'] == sha256(current):
                headers = {out: cache['validators'][key] for key, out in
                           [('ETag', 'If-None-Match'), ('Last-Modified', 'If-Modified-Since')]
                           if cache['validators'].get(key)}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            validators = download(url, staged, config['timeout_seconds'], config['max_apk_mb'] * 1024 * 1024, headers)
        except NotModified:
            validate_identity(inspect_apk(current, tools), source)
            logging.info('%s: сервер подтвердил отсутствие изменений', source['id'])
            return False
        def save_cache():
            fd, name = tempfile.mkstemp(prefix='.http-', suffix='.tmp', dir=current.parent)
            temp = Path(name)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(dict(url=url, sha256=sha256(current), validators=validators or {}), f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp, cache_path)
            finally:
                temp.unlink(missing_ok=True)
        changed = promote_apk(staged, current, archive, source, tools)
        save_cache()
        return changed
    finally:
        staged.unlink(missing_ok=True)


@contextlib.contextmanager
def single_instance(root):
    lock = (root / '.updater.lock').open('a+b')
    try:
        lock.seek(0, 2)
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise UpdateError('Другой экземпляр уже использует эту папку') from e
        yield
    finally:
        lock.close()


def load_config(path):
    cfg = json.loads(path.read_text(encoding='utf-8-sig'))
    for key in ('output_dir', 'build_tools_dir'):
        if not cfg.get(key) or not Path(cfg[key]).is_absolute():
            raise UpdateError(f'Заполните {key}: нужен полный путь')
    for key, default, minimum in [('interval_seconds', 3600, 60),
                                  ('timeout_seconds', 60, 1), ('max_apk_mb', 1024, 1)]:
        value = cfg.setdefault(key, default)
        if type(value) is not int or value < minimum:
            raise UpdateError(f'Некорректное значение {key}')
    if not isinstance(cfg.get('sources'), list):
        raise UpdateError('sources должен быть списком')
    ids = set()
    packages = set()
    for src in cfg['sources']:
        ident = src.get('id', '')
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', ident):
            raise UpdateError('id: только латинские буквы, цифры, _ и - (до 64 символов)')
        if ident.upper() in {'CON', 'PRN', 'AUX', 'NUL', *[f'COM{i}' for i in range(10)], *[f'LPT{i}' for i in range(10)]}:
            raise UpdateError('id зарезервирован Windows')
        if ident.lower() in ids:
            raise UpdateError('Повторяющийся id')
        ids.add(ident.lower())
        if src.get('enabled', True) is False:
            continue
        package = src.get('package', '')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+', package):
            raise UpdateError('Укажите корректное package для каждого источника')
        if package in packages:
            raise UpdateError('Повторяющийся package: выберите один источник/вариант')
        packages.add(package)
        certs = src.get('certificate_sha256')
        if not isinstance(certs, list) or not certs or any(not isinstance(c, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', c) for c in certs):
            raise UpdateError('certificate_sha256: список доверенных SHA-256 сертификатов, 64 hex символа каждый')
        src['certificate_sha256'] = sorted(set(c.lower() for c in certs))
        if src.get('type') == 'local':
            pass
        elif src.get('type') == 'local_apk':
            path = src.get('apk_path')
            if not isinstance(path, str) or not Path(path).is_absolute() or Path(path).suffix.lower() != '.apk':
                raise UpdateError('apk_path: нужен полный путь к APK')
        elif src.get('type') == 'direct':
            https_url(src.get('url', ''))
        elif src.get('type') == 'webpage':
            https_url(src.get('page_url', ''))
            hosts = src.get('allowed_download_hosts')
            if not isinstance(hosts, list) or not hosts or not all(isinstance(h, str) and h for h in hosts):
                raise UpdateError('Укажите allowed_download_hosts')
            if not src.get('download_url_regex'):
                raise UpdateError('Укажите download_url_regex')
            re.compile(src['download_url_regex'])
        elif src.get('type') == 'tvbox':
            page = urlsplit(https_url(src.get('page_url', '')))
            if page.hostname not in ('tvbox.one', 'www.tvbox.one'):
                raise UpdateError('Источник tvbox должен использовать tvbox.one')
            if not src.get('filename_regex'):
                raise UpdateError('Укажите filename_regex для APK')
            re.compile(src['filename_regex'])
        elif src.get('type') == 'github':
            if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', src.get('repo', '')):
                raise UpdateError('repo должен иметь вид owner/repository')
            if not isinstance(src.get('asset_pattern'), str) or not src['asset_pattern']:
                raise UpdateError('Укажите asset_pattern для выбора одного APK')
        else:
            raise UpdateError('type должен быть local, local_apk, direct, github, tvbox или webpage')
    return cfg


def check_status(root, ident):
    try:
        value = json.loads((Path(root) / 'checks' / (ident + '.json')).read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def check_source(source, cfg, tools, config_path):
    """Caller holds the updater lock. Record attempts independently of config edits."""
    status = check_status(cfg['output_dir'], source['id'])
    if status.get('result')=='Обновление скачано' and status.get('checked_at'):
        status.setdefault('updated_at',status['checked_at'])
    try:
        if source['type'] == 'local':
            import source_finder
            from app_admin import Catalog
            match, note = source_finder.find(source, cfg)
            source['auto_discover'] = True
            source['discovery_note'] = note
            if match:source.update(match)
            Catalog(config_path).write(cfg)
        if source['type'] == 'local':
            status.update(ok=False, result='Источник не подтверждён', detail=source['discovery_note'])
        else:
            changed = update_source(source, cfg, tools)
            status.update(ok=True, result='Обновление скачано' if changed else 'Актуальная версия', detail='')
    except Exception as exc:
        logging.exception('%s: проверка обновлений', source['id'])
        status.update(ok=False, result='Ошибка проверки', detail=str(exc))
    status['checked_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
    if status['ok'] and status['result']=='Обновление скачано':status['updated_at']=status['checked_at']
    if status['ok']:status['success_at'] = status['checked_at']
    folder = Path(cfg['output_dir']) / 'checks';folder.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.check-', suffix='.tmp', dir=folder)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(status, handle, ensure_ascii=False);handle.flush();os.fsync(handle.fileno())
        os.replace(temp, folder / (source['id'] + '.json'))
    finally:temp.unlink(missing_ok=True)
    return status


def last_updated(root, sources):
    dates=[]
    for source in sources:
        status=check_status(root,source['id'])
        value=status.get('updated_at') or (status.get('checked_at') if status.get('result')=='Обновление скачано' else None)
        try:
            when=datetime.fromisoformat(value)
            if when.tzinfo is not None:dates.append(when)
        except (TypeError,ValueError):pass
    return max(dates) if dates else None


def check_catalog(config_path, ids=None, notify=lambda *args: None, cancelled=lambda: False):
    cfg = load_config(config_path);root = Path(cfg['output_dir']);root.mkdir(parents=True, exist_ok=True)
    results = {}
    with single_instance(root):
        cfg = load_config(config_path);tools = sdk_tools(cfg)
        for name in ('current', 'archive', 'staging', 'logs'):(root / name).mkdir(exist_ok=True)
        for source in cfg['sources']:
            if cancelled():break
            if not source.get('enabled', True) or (ids is not None and source['id'] not in ids):continue
            notify(source['id'], None)
            status = check_source(source, cfg, tools, config_path)
            results[source['id']] = status;notify(source['id'], status)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('config.json'))
    parser.add_argument('--once', action='store_true', help='Одна проверка вместо постоянной работы')
    parser.add_argument('--check-config', action='store_true')
    parser.add_argument('--inspect', type=Path, help='Проверить локальный доверенный APK и вывести метаданные')
    args = parser.parse_args()
    try:
        if args.inspect:
            cfg = json.loads(args.config.read_text(encoding='utf-8-sig'))
            print(json.dumps(inspect_apk(args.inspect.resolve(), sdk_tools(cfg)), ensure_ascii=False, indent=2))
            return 0
        cfg = load_config(args.config)
        tools = sdk_tools(cfg)
        if args.check_config:
            print('Конфигурация и наличие инструментов проверены; сеть и APK ещё не проверялись.')
            return 0
        root = Path(cfg['output_dir'])
        for folder in ('current', 'archive', 'staging', 'logs'):
            (root / folder).mkdir(parents=True, exist_ok=True)
        with single_instance(root):
            handler = RotatingFileHandler(root / 'logs' / 'updater.log', maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8')
            logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', handlers=[handler, logging.StreamHandler()])
            # Only our staging folder is cleaned; an interrupted download is never current.
            for part in (root / 'staging').glob('*.part'):
                part.unlink()
            while True:
                cfg = load_config(args.config)
                started = time.monotonic()
                failures = 0
                for src in cfg['sources']:
                    if src.get('enabled', True) is False:
                        logging.warning('%s: отключён: %s', src['id'], src.get('disabled_reason', 'в конфигурации'))
                        continue
                    try:
                        if src.get('type') == 'local' and not src.get('auto_discover'):continue
                        status = check_source(src, cfg, tools, args.config)
                        if not status['ok']:failures += 1
                    except Exception as e:
                        failures += 1
                        detail = str(e) if isinstance(e, UpdateError) else type(e).__name__
                        logging.error('%s: %s', src['id'], detail)
                if args.once:
                    return 1 if failures else 0
                time.sleep(max(1, cfg['interval_seconds'] - (time.monotonic() - started)))
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        print(f'Ошибка: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
