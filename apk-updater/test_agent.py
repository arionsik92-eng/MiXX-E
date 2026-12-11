"""Tests for the server agent additions: probing, discovery throttle, journal, manifest, Telegram text, sync."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import updater as u
import sync_from_server as sync

CERT = 'a' * 64


class ProbeTests(unittest.TestCase):
    def test_next_versions(self):
        self.assertEqual(u.next_versions('1.55'), ['1.56', '1.57', '2.00', '2.0'])
        self.assertEqual(u.next_versions('1.09'), ['1.10', '1.11', '2.00', '2.0'])
        self.assertEqual(u.next_versions('7'), ['8', '9'])

    def test_probe_follows_chain_and_state(self):
        src = dict(id='drm', url_template='https://x.test/app_v.{version}.apk', probe_start='1.55')
        existing = {'https://x.test/app_v.1.56.apk', 'https://x.test/app_v.1.57.apk'}
        with tempfile.TemporaryDirectory() as root, \
                patch.object(u, 'url_exists', side_effect=lambda url, t: url in existing):
            (Path(root) / 'current').mkdir()
            self.assertEqual(u.probe_url(src, root, 5), ('https://x.test/app_v.1.57.apk', '1.57'))
            u.probe_state(root, src).write_text(json.dumps({'version': '1.57'}))
            self.assertEqual(u.probe_url(src, root, 5)[1], '1.57')

    def test_url_exists_404(self):
        err = urllib.error.HTTPError('https://x.test', 404, 'nf', {}, None)
        with patch.object(u, 'request', side_effect=err):
            self.assertFalse(u.url_exists('https://x.test/a.apk', 5))

    def test_config_validates_template(self):
        cfg = dict(output_dir=str(Path(tempfile.gettempdir()).resolve()), build_tools_dir=str(Path(tempfile.gettempdir()).resolve()),
                   sources=[dict(id='drm', type='direct', url='https://x.test/a.apk', url_template='https://x.test/a.apk',
                                 probe_start='1.5', package='a.b', certificate_sha256=[CERT])])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'c.json'
            path.write_text(json.dumps(cfg))
            with self.assertRaises(u.UpdateError):
                u.load_config(path)
            cfg['sources'][0]['url_template'] = 'https://x.test/a_{version}.apk'
            path.write_text(json.dumps(cfg))
            u.load_config(path)


class VersionFromNameTests(unittest.TestCase):
    def test_name_version(self):
        self.assertEqual(u.name_version('2.2.15'), 2002015000)
        self.assertGreater(u.name_version('2.2.15'), u.name_version('2.2.13'))
        self.assertGreater(u.name_version('2.10'), u.name_version('2.9.9'))
        self.assertIsNone(u.name_version('beta'))

    def test_inspect_without_code(self):
        outputs = [f'Signer #1 certificate SHA-256 digest: {CERT}',
                   "package: name='net.filmix.filmix' versionCode='' versionName='2.2.15'"]
        with patch.object(u, 'run_tool', side_effect=list(outputs)):
            with self.assertRaises(u.UpdateError):
                u.inspect_apk(Path('a.apk'), (['java'], 'aapt'))
        with patch.object(u, 'run_tool', side_effect=list(outputs)):
            self.assertEqual(u.inspect_apk(Path('a.apk'), (['java'], 'aapt'), True)['version_code'], 2002015000)


class WebpageNewestTests(unittest.TestCase):
    def test_pick_newest(self):
        html = ('<a href="/public/soft/OttPlayer_9.2.1.apk">a</a><a href="/public/soft/OttPlayer_6.0.9.apk">b</a>'
                '<a href="/public/soft/ottplayer_android-x86-release.apk">c</a>')
        src = dict(page_url='https://ottplayer.tv/soft/android', allowed_download_hosts=['ottplayer.tv'],
                   download_url_regex=r'https://ottplayer\.tv/public/soft/OttPlayer_[0-9]+(?:\.[0-9]+)+\.apk')
        with self.assertRaises(u.UpdateError):
            u.webpage_url(src, html)
        src['pick'] = 'newest'
        self.assertEqual(u.webpage_url(src, html), 'https://ottplayer.tv/public/soft/OttPlayer_9.2.1.apk')

    def test_pick_newest_fdroid(self):
        html = ('<a href="https://f-droid.org/repo/com.tailscale.ipn_299086440.apk">a</a>'
                '<a href="https://f-droid.org/repo/com.tailscale.ipn_299393140.apk">b</a>'
                '<a href="https://f-droid.org/repo/com.tailscale.ipn_299393140.apk.asc">c</a>')
        src = dict(page_url='https://f-droid.org/en/packages/com.tailscale.ipn/', allowed_download_hosts=['f-droid.org'],
                   download_url_regex=r'https://f-droid\.org/repo/com\.tailscale\.ipn_[0-9]+\.apk', pick='newest')
        self.assertEqual(u.webpage_url(src, html), 'https://f-droid.org/repo/com.tailscale.ipn_299393140.apk')


class MirrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for d in ('current', 'archive', 'staging'):
            (self.root / d).mkdir()
        self.cfg = dict(output_dir=str(self.root), timeout_seconds=5, max_apk_mb=10)
        self.src = dict(id='app', type='tvbox', page_url='https://tvbox.one/a.html', filename_regex='a.apk',
                        package='a.b', certificate_sha256=[CERT],
                        mirrors=[dict(type='github', repo='dev/app', asset_pattern='app-*.apk')])
        self.versions = {}

    def tearDown(self):
        self.tmp.cleanup()

    def fake_inspect(self, path, tools, by_name=False):
        return dict(package='a.b', certificates=[CERT], abis=[], version_code=int(path.read_bytes()),
                    version_name=path.read_text(), label='App')

    def run_once(self, primary=b'1', mirror_url='https://github.com/dev/app/app-2.apk', mirror=b'2'):
        def download(url, target, timeout, limit, headers=None):
            target.write_bytes(mirror if 'github' in url else primary)
            return {}
        def resolve(source, timeout):
            return mirror_url if source['type'] == 'github' else 'https://tvbox.one/a.apk'
        with patch.object(u, 'resolve_url', side_effect=resolve), \
                patch.object(u, 'download', side_effect=download) as dl, \
                patch.object(u, 'inspect_apk', side_effect=self.fake_inspect):
            result = u.update_source(self.src, self.cfg, None)
        return result, dl.call_count

    def test_newest_wins_and_no_repeat_download(self):
        result, calls = self.run_once()
        self.assertEqual(result['version_code'], 2)
        self.assertEqual((self.root / 'current' / 'app.apk').read_bytes(), b'2')
        result, calls = self.run_once()
        self.assertFalse(result)
        self.assertEqual(calls, 1)   # primary only; mirror URL already checked
        self.assertEqual((self.root / 'current' / 'app.apk').read_bytes(), b'2')

    def test_bad_mirror_not_retried(self):
        self.run_once(mirror=b'5')
        good = self.fake_inspect
        def bad_inspect(path, tools, by_name=False):
            info = good(path, tools)
            if info['version_code'] == 9:
                info['certificates'] = ['b' * 64]
            return info
        self.fake_inspect = bad_inspect
        result, calls = self.run_once(mirror_url='https://github.com/dev/app/app-9.apk', mirror=b'9')
        self.assertFalse(result)
        result, calls = self.run_once(mirror_url='https://github.com/dev/app/app-9.apk', mirror=b'9')
        self.assertEqual(calls, 1)
        self.assertEqual((self.root / 'current' / 'app.apk').read_bytes(), b'5')

    def test_all_sources_down(self):
        with patch.object(u, 'resolve_url', side_effect=OSError('offline')):
            with self.assertRaises(u.UpdateError):
                u.update_source(self.src, self.cfg, None)


class DiscoveryTests(unittest.TestCase):
    def test_due(self):
        now = datetime.now().astimezone()
        self.assertTrue(u.discovery_due({}, {}))
        self.assertFalse(u.discovery_due({'discovery_at': now.isoformat()}, {}))
        old = (now - timedelta(hours=25)).isoformat()
        self.assertTrue(u.discovery_due({'discovery_at': old}, {}))
        self.assertFalse(u.discovery_due({'discovery_at': old}, {'discovery_interval_hours': 48}))

    def test_local_source_skips_search_when_not_due(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'checks').mkdir()
            (Path(root) / 'checks' / 'x.json').write_text(json.dumps(
                {'discovery_at': datetime.now().astimezone().isoformat()}))
            src = dict(id='x', type='local', package='a.b', discovery_note='нет')
            with patch.dict('sys.modules', source_finder=None):
                status = u.check_source(src, dict(output_dir=root), None, None)
            self.assertEqual(status['result'], 'Источник не подтверждён')


class ReportTests(unittest.TestCase):
    def test_record_and_summary(self):
        with tempfile.TemporaryDirectory() as root:
            entry = u.record_update(root, dict(id='zona', display_name='Zona'),
                                    dict(old_version_name='3.0.79', version_name='3.0.80', version_code=1080))
            line = json.loads((Path(root) / 'reports' / 'updates.jsonl').read_text(encoding='utf-8'))
            self.assertEqual(line['name'], 'Zona')
        text = u.cycle_summary([entry], [('pult', 'HTTP 500')], ['lift'], 20)
        self.assertIn('Zona: 3.0.79 → 3.0.80', text)
        self.assertIn('pult: HTTP 500', text)
        self.assertIn('lift', text)
        self.assertIsNone(u.cycle_summary([], [], [], 20))
        offline = u.cycle_summary([], [(str(i), 'URLError') for i in range(20)], [], 20)
        self.assertIn('нет интернета', offline)

    def test_telegram_needs_env(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(u.telegram('x'))

    def test_manifest_caches_by_hash(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'current').mkdir()
            (Path(root) / 'current' / 'zona.apk').write_bytes(b'apk')
            meta = dict(package='mobi.zona', version_code=1, version_name='1', label='Zona')
            sources = [dict(id='zona'), dict(id='gone')]
            with patch.object(u, 'inspect_apk', return_value=meta) as inspect:
                data = u.write_manifest(root, sources, None)
                u.write_manifest(root, sources, None)
            self.assertEqual(inspect.call_count, 1)
            self.assertEqual(list(data['apps']), ['zona'])
            self.assertEqual(data['apps']['zona']['sha256'], u.sha256(Path(root) / 'current' / 'zona.apk'))


class SyncTests(unittest.TestCase):
    def test_sync_promotes_and_skips_same(self):
        payload = b'new-apk'
        manifest = dict(apps=dict(zona=dict(file='zona.apk', sha256=u.hashlib.sha256(payload).hexdigest(),
                                            status=dict(ok=True, result='Актуальная версия'))))
        cfg = dict(sources=[dict(id='zona', type='tvbox', package='mobi.zona')])
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            def fake_download(url, target, timeout, limit, headers=None):
                target.write_bytes(payload)
            def fake_promote(staged, current, archive, source, tools):
                os.replace(staged, current)
                return dict(version_code=2)
            with patch.object(sync, 'fetch_json', return_value=manifest), \
                    patch.object(sync, 'fetch_file', side_effect=fake_download) as dl, \
                    patch.object(u, 'promote_apk', side_effect=fake_promote):
                result = sync.sync('http://100.64.0.1:8088', root, cfg, None)
                self.assertEqual(result['updated'], ['zona'])
                self.assertEqual((root / 'current' / 'zona.apk').read_bytes(), payload)
                self.assertTrue((root / 'checks' / 'zona.json').is_file())
                again = sync.sync('http://100.64.0.1:8088', root, cfg, None)
                self.assertEqual(again['updated'], [])
                self.assertEqual(dl.call_count, 1)

    def test_rejects_bad_hash(self):
        manifest = dict(apps=dict(zona=dict(file='zona.apk', sha256='0' * 64)))
        cfg = dict(sources=[dict(id='zona', type='tvbox', package='mobi.zona')])
        with tempfile.TemporaryDirectory() as root, \
                patch.object(sync, 'fetch_json', return_value=manifest), \
                patch.object(sync, 'fetch_file', side_effect=lambda url, t, *a, **k: t.write_bytes(b'x')):
            result = sync.sync('http://100.64.0.1:8088', Path(root), cfg, None)
            self.assertEqual(result['failed'][0][0], 'zona')
            self.assertFalse((Path(root) / 'current' / 'zona.apk').exists())

    def test_unsafe_file_name(self):
        manifest = dict(apps={'zona': dict(file='../evil.apk', sha256='0' * 64)})
        cfg = dict(sources=[dict(id='zona', type='tvbox', package='mobi.zona')])
        with tempfile.TemporaryDirectory() as root, patch.object(sync, 'fetch_json', return_value=manifest):
            result = sync.sync('http://100.64.0.1:8088', Path(root), cfg, None)
            self.assertEqual(result['failed'][0][0], 'zona')


if __name__ == '__main__':
    unittest.main()


class InstalledVersionByNameTests(unittest.TestCase):
    def test_by_name(self):
        import adb_manager
        out = 'Packages:\n  Package [net.filmix.filmix]\n    versionCode=0 minSdk=21\n    versionName=2.2.13\n'
        self.assertEqual(adb_manager.installed_version(out), 0)
        self.assertEqual(adb_manager.installed_version(out, True), u.name_version('2.2.13'))
        self.assertLess(adb_manager.installed_version(out, True), u.name_version('2.2.15'))
