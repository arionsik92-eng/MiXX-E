"""Bounded source discovery. Names locate candidates; APK identity authorizes them."""
import fnmatch
import json
import logging
from pathlib import Path
import re
import tempfile
from urllib.parse import quote, urlsplit, unquote
import updater


def read(url):
    with updater.request(url, 15) as response:
        raw = response.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise updater.UpdateError('Слишком большой ответ поиска')
    return raw.decode('utf-8')


def eligible(name):
    return name.lower().endswith('.apk') and not re.search(r'arm64|aarch64|x86|split', name, re.I)


def version_pattern(name, regex=False):
    # Keep ABI numbers intact; generalize dotted version numbers only.
    parts = re.split(r'(\d+(?:\.\d+)+(?:[-_](?:beta|rc)\d*)?)', name)
    return ''.join((r'\d+(?:\.\d+)+(?:[-_](?:beta|rc)\d*)?' if regex else '*')
                   if i % 2 else (re.escape(part) if regex else part.replace('[', '[[]'))
                   for i, part in enumerate(parts))


def candidates(title, package):
    seen = set()
    # Search both services, even when one is unavailable or rate limited.
    for query in dict.fromkeys([title, package]):
        try:
            repos = json.loads(read('https://api.github.com/search/repositories?q=' + quote(query) + '&per_page=3')).get('items', [])
            for repo in repos:
                name = repo['full_name']
                if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', name) or name in seen:
                    continue
                seen.add(name)
                try:
                    release = json.loads(read(f'https://api.github.com/repos/{name}/releases/latest'))
                    assets = release.get('assets', [])
                    for asset in assets:
                        if not eligible(asset['name']):continue
                        pattern = version_pattern(asset['name'])
                        if sum(fnmatch.fnmatchcase(a['name'], pattern) for a in assets) != 1:continue
                        yield dict(type='github', repo=name, asset_pattern=pattern), asset['browser_download_url']
                except Exception as exc:logging.info('GitHub %s: %s', name, exc)
        except Exception as exc:logging.info('Поиск GitHub: %s', exc)
        try:
            pages = json.loads(read('https://www.tvbox.one/wp-json/wp/v2/search?search=' + quote(query) + '&per_page=3'))
            for page in pages:
                url = page['url']
                if urlsplit(url).hostname not in ('tvbox.one', 'www.tvbox.one') or url in seen:continue
                seen.add(url)
                try:
                    html = read(url); parser = updater.TvboxLinks(); parser.feed(html)
                    for link in dict.fromkeys(parser.links):
                        filename = unquote(urlsplit(link).path.rsplit('/', 1)[-1])
                        if not eligible(filename):continue
                        source = dict(type='tvbox', page_url=url, filename_regex=version_pattern(filename, True))
                        try:resolved = updater.tvbox_url(source, html)
                        except updater.UpdateError:continue
                        yield source, resolved
                except Exception as exc:logging.info('tvbox %s: %s', url, exc)
        except Exception as exc:logging.info('Поиск tvbox.one: %s', exc)


def find(source, cfg):
    tools = updater.sdk_tools(cfg)
    local = Path(cfg['output_dir']) / 'current' / (source['id'] + '.apk')
    by_name = bool(source.get('version_from_name'))
    original = updater.inspect_apk(local, tools, by_name)
    updater.validate_identity(original, source)
    digest = updater.sha256(local)
    found = []; checked = set()
    # Enumerate both services before downloading; bound traffic to eight candidates.
    options = list(candidates(source.get('display_name', source['package']), source['package']))
    # Interleave services so one service cannot consume the whole download allowance.
    groups = [[p for p in options if p[0]['type'] == kind] for kind in ('github', 'tvbox')]
    ordered = [group[i] for i in range(max(map(len, groups), default=0)) for group in groups if i < len(group)]
    with tempfile.TemporaryDirectory(prefix='mixxe-search-') as folder:
        for candidate, url in ordered:
            if url in checked:continue
            if len(checked) >= 8:break
            checked.add(url)
            try:
                target = Path(folder) / 'candidate.apk'
                updater.download(url, target, 20, min(cfg.get('max_apk_mb', 256), 256) * 1024 * 1024)
                info = updater.inspect_apk(target, tools, by_name)
                updater.validate_identity(info, source)
                if info['abis'] and 'armeabi-v7a' not in info['abis']:continue
                if info['version_code'] < original['version_code']:continue
                if info['version_code'] == original['version_code'] and updater.sha256(target) != digest:continue
                found.append(candidate)
            except Exception as exc:logging.info('Кандидат %s отклонён: %s', url, exc)
    # Prefer one verified GitHub repository. Do not silently choose between variants.
    for kind in ('github', 'tvbox'):
        matches = [s for s in found if s['type'] == kind]
        if len(matches) == 1:return matches[0], 'Источник подтверждён; проверка обновлений каждый час.'
        if len(matches) > 1:return None, 'Найдено несколько подтверждённых вариантов. Укажите источник вручную в конфигурации.'
    return None, 'Источник пока не подтверждён. APK сохранён; поиск повторится при почасовой проверке.'
