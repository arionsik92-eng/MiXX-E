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


class IdentityError(UpdateError):
    """The APK itself is wrong (package, signature, ABI): retrying the same file will not help."""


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
    if source.get('pick') == 'newest' and matches:
        # Pages that also list an old build for old Android: take the highest version in the file name.
        def key(url):
            # Dotted version (OttPlayer_9.2.1.apk) or a plain versionCode (F-Droid: com.app_299393140.apk).
            name = unquote(urlsplit(url).path.rsplit('/', 1)[-1])
            found = re.search(r'\d+(?:\.\d+)+', name)
            if found:
                return name_version(found.group(0))
            numbers = re.findall(r'\d+', name)
            return int(numbers[-1]) if numbers else -1
        ranked = sorted(matches, key=key, reverse=True)
        if len(ranked) > 1 and key(ranked[0]) == key(ranked[1]):
            raise UpdateError('Страница загрузки: несколько APK с одинаковой версией')
        return ranked[0]
    if len(matches) != 1:
        raise UpdateError(f'Страница загрузки: ожидается один APK, найдено {len(matches)}')
    return matches.pop()


def next_versions(version):
    """Candidates after 1.55: 1.56, 1.57, 2.00, 2.0 (same width for the last number)."""
    parts = version.split('.')
    last, width = int(parts[-1]), len(parts[-1])
    out = ['.'.join(parts[:-1] + [str(last + step).zfill(width)]) for step in (1, 2)]
    if len(parts) > 1:
        head = parts[:-2] + [str(int(parts[-2]) + 1)]
        out += ['.'.join(head + ['0' * width]), '.'.join(head + ['0'])]
    return list(dict.fromkeys(out))


def url_exists(url, timeout):
    try:
        with request(url, timeout, {'Range': 'bytes=0-0'}) as r:
            return r.status in (200, 206)
    except urllib.error.HTTPError as e:
        e.close()
        if e.code in (403, 404, 410):
            return False
        raise


def probe_state(root, source):
    return Path(root) / 'current' / (source['id'] + '.probe.json')


def probe_url(source, root, timeout, state_path=None):
    """For publishers that only change the version number inside a fixed URL (DRM-Play)."""
    try:
        version = json.loads((state_path or probe_state(root, source)).read_text(encoding='utf-8'))['version']
    except (OSError, ValueError, KeyError, TypeError):
        version = source['probe_start']
    for _ in range(20):
        found = next((v for v in next_versions(version)
                      if url_exists(source['url_template'].format(version=v), timeout)), None)
        if not found:
            break
        version = found
    return https_url(source['url_template'].format(version=version)), version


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


EXE = '.exe' if os.name == 'nt' else ''


def sdk_tools(config):
    """Windows: Android SDK Build-Tools. Linux: the same Build-Tools or apt packages aapt/apksigner."""
    folder = Path(config['build_tools_dir']) if config.get('build_tools_dir') else None
    aapt = Path(config['aapt_path']) if config.get('aapt_path') else (folder / ('aapt' + EXE) if folder else None)
    if (aapt is None or not aapt.is_file()) and os.name != 'nt' and shutil.which('aapt'):
        aapt = Path(shutil.which('aapt'))
    jars = [Path(config['apksigner_jar'])] if config.get('apksigner_jar') else []
    if folder:
        jars.append(folder / 'lib' / 'apksigner.jar')
    if os.name != 'nt':
        jars += [Path('/usr/share/java/apksigner.jar'), Path('/usr/lib/android-sdk/build-tools/debian/apksigner.jar')]
    jar = next((j for j in jars if j.is_file()), None)
    java = config.get('java_path') or shutil.which('java')
    if not java and os.environ.get('JAVA_HOME'):
        candidate = Path(os.environ['JAVA_HOME']) / 'bin' / ('java' + EXE)
        java = str(candidate) if candidate.is_file() else None
    if aapt is None or not aapt.is_file() or not jar or not java or not Path(java).is_file():
        raise UpdateError(f'Нужны aapt{EXE}, lib/apksigner.jar в build_tools_dir и Java (PATH/JAVA_HOME)')
    # Direct Java invocation avoids cmd.exe/batch quoting and path injection.
    return [java, '-jar', str(jar)], aapt


def badging(aapt, path):
    """aapt dump badging; aapt2 from the same folder is a fallback for APKs old aapt cannot parse."""
    try:
        return run_tool([aapt, 'dump', 'badging', path])
    except UpdateError:
        aapt2 = Path(str(aapt)).with_name('aapt2' + EXE)
        if not aapt2.is_file():
            raise
        return run_tool([aapt2, 'dump', 'badging', path])


def name_version(name):
    """2.2.15 -> 2002015: for publishers whose APK has no versionCode (Filmix UHD)."""
    parts = re.findall(r'\d+', name or '')[:4]
    if not parts or not re.match(r'^\s*\d', name or ''):
        return None
    parts += ['0'] * (4 - len(parts))
    return sum(min(int(x), 999) * 1000 ** (3 - i) for i, x in enumerate(parts))


def inspect_apk(path, tools, version_from_name=False):
    """version_from_name=True: if versionCode is absent, derive it from versionName."""
    signer, aapt = tools
    output = run_tool([*signer, 'verify', '--verbose', '--print-certs', path])
    certs = sorted(set(x.lower() for x in re.findall(
        r'^Signer #\d+ certificate SHA-256 digest:\s*([0-9a-fA-F]{64})\s*$', output, re.M)))
    if not certs:
        raise UpdateError('apksigner не вернул сертификаты подписантов')
    output = badging(aapt, path)
    package_line = next((line for line in output.splitlines() if line.startswith('package:')), '')
    fields = dict(re.findall(r"(\w+)='([^']*)'", package_line))
    synthetic = None
    if fields.get('name') and not fields.get('versionCode', '').isdigit() and version_from_name:
        synthetic = name_version(fields.get('versionName'))
    if not fields.get('name') or (not fields.get('versionCode', '').isdigit() and synthetic is None):
        raise UpdateError('aapt не вернул package/versionCode')
    if fields.get('split'):
        raise UpdateError('Split APK не поддерживается: нужен самостоятельный APK')
    version = synthetic if synthetic is not None else int(fields['versionCode'])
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
        raise IdentityError('APK не поддерживает выбранную архитектуру ' + required)
    if info['package'] != source['package']:
        raise IdentityError('Имя пакета не совпадает с конфигурацией')
    if info['certificates'] != sorted(source['certificate_sha256']):
        raise IdentityError('Сертификат издателя не совпадает с доверенным')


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
    """False when nothing changed, otherwise a dict describing the update (truthy)."""
    previous = dict(old_version_code=None, old_version_name=None)
    by_name = bool(source.get('version_from_name'))
    new = inspect_apk(staged, tools, by_name) if by_name else inspect_apk(staged, tools)
    validate_identity(new, source)
    staged_hash = sha256(staged)
    if current.exists():
        old = inspect_apk(current, tools, by_name) if by_name else inspect_apk(current, tools)
        try:
            validate_identity(old, source)
        except IdentityError as exc:
            # The stored file is wrong, not the new download: not a reason to reject the new URL.
            raise UpdateError(str(exc)) from None
        multi = bool(source.get('mirrors'))
        if new['version_code'] < old['version_code']:
            if multi:
                # Another source of this app already gave a newer version: not an error.
                logging.info('%s: в этом источнике версия старее (%s < %s)', source['id'],
                             new['version_code'], old['version_code'])
                return False
            raise UpdateError('Отклонён откат versionCode')
        old_hash = sha256(current)
        previous = dict(old_version_code=old['version_code'], old_version_name=old.get('version_name'))
        if new['version_code'] == old['version_code']:
            if staged_hash != old_hash:
                if multi:
                    logging.info('%s: та же версия из другого источника, оставлен текущий файл', source['id'])
                    return False
                raise UpdateError('APK изменился без увеличения versionCode')
            logging.info('%s: обновление не требуется', source['id'])
            return False
        atomic_copy(current, archive / f"{old['version_code']}-{old_hash}.apk")
    os.replace(staged, current)
    logging.info('%s: сохранён versionCode=%s SHA256=%s',
                 source['id'], new['version_code'], staged_hash)
    return dict(previous, version_code=new['version_code'], version_name=new.get('version_name', ''),
                package=new['package'], label=new.get('label', new['package']), sha256=staged_hash)


IDENTITY_KEYS = ('id', 'package', 'certificate_sha256', 'required_abi', 'version_from_name', 'display_name', 'enabled')


def mirror_source(source, mirror):
    """A mirror inherits the app identity (package, certificate) and brings its own location fields."""
    base = {k: source[k] for k in IDENTITY_KEYS if k in source}
    return dict(base, **{k: v for k, v in mirror.items() if k not in IDENTITY_KEYS}, mirrors=source['mirrors'])


def mirror_label(mirror):
    return mirror.get('repo') or urlsplit(mirror.get('page_url') or mirror.get('url_template') or mirror.get('url', '')).hostname or mirror.get('type', '?')


def update_mirror(source, config, tools):
    """Download from an extra source only when its APK address changed since the last check."""
    root = Path(config['output_dir'])
    current = root / 'current' / (source['id'] + '.apk')
    probed = probe_path = None
    if source['type'] == 'direct' and source.get('url_template'):
        # Own probe state per mirror: the primary source's version belongs to another template.
        tag = hashlib.sha256(source['url_template'].encode('utf-8')).hexdigest()[:12]
        probe_path = root / 'current' / f"{source['id']}.m-{tag}.probe.json"
        url, probed = probe_url(source, root, config['timeout_seconds'], probe_path)
    else:
        url = resolve_url(source, config['timeout_seconds'])
    # direct without url_template: a fixed address (app-latest.apk), new versions come under the same URL.
    fixed = source['type'] == 'direct' and not source.get('url_template')
    state_path = root / 'current' / (source['id'] + '.mirrors.json')
    try:
        state = json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    http_path = root / 'current' / (source['id'] + '.mirrors-http.json')
    try:
        http = json.loads(http_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        http = {}
    if not isinstance(http, dict):
        http = {}
    if not fixed and url in state and current.is_file():
        return False
    headers = {}
    if fixed and current.is_file() and isinstance(http.get(url), dict):
        headers = {out: http[url][key] for key, out in
                   [('ETag', 'If-None-Match'), ('Last-Modified', 'If-Modified-Since')]
                   if isinstance(http[url].get(key), str)}
    fd, name = tempfile.mkstemp(prefix=source['id'] + '-m-', suffix='.part', dir=root / 'staging')
    os.close(fd)
    staged = Path(name)
    try:
        try:
            validators = download(url, staged, config['timeout_seconds'], config['max_apk_mb'] * 1024 * 1024, headers)
        except NotModified:
            return False
        try:
            changed = promote_apk(staged, current, root / 'archive' / source['id'], source, tools)
        except IdentityError as exc:
            state[url] = 'отклонён: ' + str(exc)   # wrong package/signature: do not download it again
            raise
        else:
            state[url] = 'проверен'
            if fixed:
                http[url] = validators or {}
                http_path.write_text(json.dumps(dict(list(http.items())[-50:])), encoding='utf-8')
            if probed:
                probe_path.write_text(json.dumps({'version': probed}), encoding='utf-8')
        finally:
            # Temporary failures (apksigner crashed, broken current file) are not remembered.
            if url in state:
                state_path.write_text(json.dumps(dict(list(state.items())[-50:]), ensure_ascii=False), encoding='utf-8')
        if isinstance(changed, dict):
            changed['url'] = url
        return changed
    finally:
        staged.unlink(missing_ok=True)


def update_source(source, config, tools):
    """Main source plus optional "mirrors": the newest correctly signed APK from any of them wins."""
    mirrors = source.get('mirrors') or []
    if not mirrors:
        return update_primary(source, config, tools)
    result, errors = False, []
    try:
        result = update_primary(source, config, tools)
    except Exception as exc:
        errors.append(f"основной: {exc if isinstance(exc, UpdateError) else type(exc).__name__}")
    for mirror in mirrors:
        try:
            changed = update_mirror(mirror_source(source, mirror), config, tools)
            if changed:
                result = changed
        except Exception as exc:
            errors.append(f"{mirror_label(mirror)}: {exc if isinstance(exc, UpdateError) else type(exc).__name__}")
    if errors:
        logging.warning('%s: %s', source['id'], '; '.join(errors))
        if len(errors) == 1 + len(mirrors):
            raise UpdateError('Все источники недоступны: ' + '; '.join(errors))
    return result


def update_primary(source, config, tools):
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
        probed = None
        if source['type'] == 'direct' and source.get('url_template'):
            url, probed = probe_url(source, root, config['timeout_seconds'])
        else:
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
            by_name = bool(source.get('version_from_name'))
            validate_identity(inspect_apk(current, tools, by_name) if by_name else inspect_apk(current, tools), source)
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
        if probed:
            probe_state(root, source).write_text(json.dumps({'version': probed}), encoding='utf-8')
        if isinstance(changed, dict):
            changed['url'] = url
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
    required = ['output_dir'] + (['build_tools_dir'] if os.name == 'nt' else [])
    for key in required:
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
        for mirror in src.get('mirrors') or []:
            if not isinstance(mirror, dict) or mirror.get('type') not in ('direct', 'github', 'tvbox', 'webpage'):
                raise UpdateError(f"{ident}: mirrors — список источников типа direct/github/tvbox/webpage")
            for key in ('url', 'page_url', 'url_template', 'repo', 'asset_pattern', 'filename_regex', 'download_url_regex', 'probe_start'):
                if key in mirror and not isinstance(mirror[key], str):
                    raise UpdateError(f'{ident}: в mirrors поле {key} должно быть строкой')
            for key in ('url', 'page_url', 'url_template'):
                if key in mirror:
                    https_url(mirror[key].replace('{version}', '1'))
            if mirror['type'] == 'direct':
                if not mirror.get('url') and not mirror.get('url_template'):
                    raise UpdateError(f'{ident}: для direct в mirrors нужен url или url_template')
                if mirror.get('url_template') and ('{version}' not in mirror['url_template']
                        or not re.fullmatch(r'\d+(?:\.\d+)*', mirror.get('probe_start', ''))):
                    raise UpdateError(f'{ident}: url_template в mirrors должен содержать {{version}}, probe_start вида 1.55')
            if mirror['type'] in ('webpage', 'tvbox') and not mirror.get('page_url'):
                raise UpdateError(f'{ident}: для {mirror["type"]} в mirrors нужен page_url')
            try:
                for key in ('download_url_regex', 'filename_regex'):
                    if mirror.get(key):
                        re.compile(mirror[key])
            except re.error:
                raise UpdateError(f'{ident}: ошибка в регулярном выражении mirrors') from None
            if mirror['type'] == 'webpage' and (not mirror.get('allowed_download_hosts') or not mirror.get('download_url_regex')):
                raise UpdateError(f'{ident}: для webpage нужны allowed_download_hosts и download_url_regex')
            if mirror['type'] == 'github' and (not mirror.get('repo') or not mirror.get('asset_pattern')):
                raise UpdateError(f'{ident}: для github нужны repo и asset_pattern')
            if mirror['type'] == 'tvbox' and not mirror.get('filename_regex'):
                raise UpdateError(f'{ident}: для tvbox нужен filename_regex')
        if src.get('type') == 'local':
            pass
        elif src.get('type') == 'local_apk':
            path = src.get('apk_path')
            if not isinstance(path, str) or not Path(path).is_absolute() or Path(path).suffix.lower() != '.apk':
                raise UpdateError('apk_path: нужен полный путь к APK')
        elif src.get('type') == 'direct':
            https_url(src.get('url', ''))
            if src.get('url_template'):
                if '{version}' not in src['url_template'] or not re.fullmatch(r'\d+(?:\.\d+)*', str(src.get('probe_start', ''))):
                    raise UpdateError('url_template должен содержать {version}, probe_start вида 1.55')
                https_url(src['url_template'].format(version=src['probe_start']))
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
        if source['type'] == 'local' and discovery_due(status, cfg):
            import source_finder
            from app_admin import Catalog
            status['discovery_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
            match, note = source_finder.find(source, cfg)
            source['auto_discover'] = True
            source['discovery_note'] = note
            if match:source.update(match)
            Catalog(config_path).write(cfg)
        if source['type'] == 'local':
            status.update(ok=False, result='Источник не подтверждён', detail=source.get('discovery_note', ''))
        else:
            changed = update_source(source, cfg, tools)
            status.update(ok=True, result='Обновление скачано' if changed else 'Актуальная версия', detail='')
            if changed:
                status['last_update'] = record_update(cfg['output_dir'], source, changed)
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


def discovery_due(status, cfg):
    """Searching GitHub/tvbox for an unknown source is slow and rate limited: once per N hours."""
    hours = cfg.get('discovery_interval_hours', 24)
    try:
        last = datetime.fromisoformat(status['discovery_at'])
        return (datetime.now().astimezone() - last).total_seconds() >= hours * 3600
    except (KeyError, TypeError, ValueError):
        return True


def record_update(root, source, change):
    """Append to reports/updates.jsonl: what was updated, from which version to which, and when."""
    change = change if isinstance(change, dict) else {}
    entry = dict(time=datetime.now().astimezone().isoformat(timespec='seconds'), id=source['id'],
                 name=source.get('display_name') or change.get('label') or source['id'], **change)
    folder = Path(root) / 'reports'
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / 'updates.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    return entry


def write_manifest(root, sources, tools):
    """current/manifest.json: what the server holds, for PC sync and for reports."""
    root = Path(root)
    path = root / 'current' / 'manifest.json'
    try:
        old = json.loads(path.read_text(encoding='utf-8')).get('apps', {})
    except (OSError, ValueError, AttributeError):
        old = {}
    apps = {}
    for source in sources:
        apk = root / 'current' / (source['id'] + '.apk')
        if not source.get('enabled', True) or not apk.is_file():
            continue
        digest = sha256(apk)
        info = old.get(source['id']) if old.get(source['id'], {}).get('sha256') == digest else None
        if info is None:
            try:
                meta = inspect_apk(apk, tools, bool(source.get('version_from_name')))
            except Exception as exc:
                logging.warning('%s: манифест: %s', source['id'], exc)
                continue
            info = dict(sha256=digest, package=meta['package'], version_code=meta['version_code'],
                        version_name=meta['version_name'], label=meta.get('label', meta['package']))
        info = dict(info, file=apk.name, size=apk.stat().st_size,
                    name=source.get('display_name') or info.get('label') or source['id'],
                    status=check_status(root, source['id']))
        apps[source['id']] = info
    data = dict(generated_at=datetime.now().astimezone().isoformat(timespec='seconds'), apps=apps)
    fd, name = tempfile.mkstemp(prefix='.manifest-', suffix='.tmp', dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return data


def telegram(text, timeout=20):
    """Send a message if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set. Never raises."""
    token, chat = os.environ.get('TELEGRAM_BOT_TOKEN'), os.environ.get('TELEGRAM_CHAT_ID')
    if not token or not chat:
        return False
    body = json.dumps(dict(chat_id=chat, text=text[:4000], disable_web_page_preview=True)).encode()
    req = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage', data=body,
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception as exc:
        # The URL contains the bot token: log only the error type.
        logging.warning('Telegram: %s', type(exc).__name__)
        return False


def cycle_summary(updates, broken, fixed, total):
    """Text for Telegram, or None when nothing worth reporting happened."""
    lines = []
    if updates:
        lines.append('MiXX-E: скачаны обновления')
        for u in updates:
            old = u.get('old_version_name') or u.get('old_version_code') or 'нет'
            lines.append(f"• {u['name']}: {old} → {u.get('version_name') or u.get('version_code', '?')}")
    if broken and len(broken) == total and total > 3:
        lines.append(f'MiXX-E: ни один из {total} источников не ответил. Похоже, нет интернета.')
    elif broken:
        lines.append('MiXX-E: перестали проверяться')
        lines += [f'• {ident}: {detail[:200]}' for ident, detail in broken]
    if fixed:
        lines.append('Снова работают: ' + ', '.join(fixed))
    return '\n'.join(lines) or None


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
    parser.add_argument('--test-telegram', action='store_true', help='Отправить пробное сообщение в Telegram')
    args = parser.parse_args()
    try:
        if args.test_telegram:
            ok = telegram('MiXX-E: проверка связи с ботом обновлений')
            print('Отправлено' if ok else 'Не отправлено: проверьте TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID')
            return 0 if ok else 2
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
                updates, broken, fixed, checked = [], [], [], 0
                for src in cfg['sources']:
                    if src.get('enabled', True) is False:
                        logging.warning('%s: отключён: %s', src['id'], src.get('disabled_reason', 'в конфигурации'))
                        continue
                    try:
                        if src.get('type') == 'local' and not src.get('auto_discover'):continue
                        was_ok = check_status(root, src['id']).get('ok')
                        status = check_source(src, cfg, tools, args.config)
                        checked += 1
                        if not status['ok']:failures += 1
                        if status.get('result') == 'Обновление скачано':
                            updates.append(status['last_update'])
                        if src.get('type') != 'local':
                            if was_ok is not False and not status['ok']:
                                broken.append((src['id'], status.get('detail', '')))
                            elif was_ok is False and status['ok']:
                                fixed.append(src['id'])
                    except Exception as e:
                        failures += 1
                        detail = str(e) if isinstance(e, UpdateError) else type(e).__name__
                        logging.error('%s: %s', src['id'], detail)
                try:
                    write_manifest(root, cfg['sources'], tools)
                except Exception as exc:
                    logging.error('Манифест: %s', exc)
                text = cycle_summary(updates, broken, fixed, checked)
                if text:
                    telegram(text)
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
