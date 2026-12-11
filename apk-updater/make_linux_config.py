"""Сделать config.json для сервера Ubuntu из config.json установщика на Windows.

    python3 make_linux_config.py windows-config.json ~/mixx-e/config.json --output-dir ~/mixx-e

Что меняется:
- output_dir -> папка на ноутбуке; пути Windows (build_tools_dir, java_path, python_path) убираются,
  на Ubuntu aapt/apksigner/java берутся из пакетов apt (или задайте build_tools_dir от Android SDK);
- local_apk с путём Windows (например MixFilm, собирается на ПК) отключается на сервере,
  его продолжает подхватывать sync_from_server.py --local на ПК;
- DRM-Play: добавляется url_template, чтобы находить новые номера версий (1.56, 1.57, 2.0 ...);
- поиск источников для приложений без источника — не чаще раза в сутки.
"""
import argparse
import json
from pathlib import Path
import re

DRM_TEMPLATE = 'https://drm-play.com/android/drm-play.com_v.{version}.apk'


def convert(cfg, output_dir):
    cfg = json.loads(json.dumps(cfg))
    cfg['output_dir'] = str(output_dir)
    for key in ('build_tools_dir', 'java_path', 'python_path', 'adb_path'):
        cfg.pop(key, None)
    cfg.setdefault('discovery_interval_hours', 24)
    for src in cfg.get('sources', []):
        path = src.get('apk_path', '')
        if src.get('type') == 'local_apk' and re.match(r'^[A-Za-z]:\\', path):
            src['enabled'] = False
            src['disabled_reason'] = 'APK собирается на ПК; на сервере не проверяется'
        url = src.get('url', '')
        match = re.fullmatch(r'https://drm-play\.com/android/drm-play\.com_v\.(\d+(?:\.\d+)*)\.apk', url)
        if src.get('type') == 'direct' and match and not src.get('url_template'):
            src['url_template'] = DRM_TEMPLATE
            src['probe_start'] = match.group(1)
    return cfg


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    cfg = convert(json.loads(args.source.read_text(encoding='utf-8-sig')), args.output_dir.expanduser().resolve())
    args.target.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
    on = sum(1 for s in cfg['sources'] if s.get('enabled', True))
    print(f'Готово: {args.target} ({on} активных источников из {len(cfg["sources"])})')


if __name__ == '__main__':
    main()
