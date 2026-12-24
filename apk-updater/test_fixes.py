"""Regression tests: fixed-URL mirrors, temporary mirror errors, aapt2 fallback, version_from_name paths."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import updater as u
import adb_manager as a
import app_admin
import backup_manager as b

CERT = 'a' * 64


class MirrorFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for d in ('current', 'archive', 'staging'):
            (self.root / d).mkdir()
        self.cfg = dict(output_dir=str(self.root), timeout_seconds=5, max_apk_mb=10)
        self.fail = False

    def inspect(self, path, tools, by_name=False):
        if self.fail and path.read_bytes() == b'7':
            raise u.UpdateError('java: ошибка проверки (1)')
        return dict(package='a.b', certificates=[CERT], abis=[], version_code=int(path.read_bytes()),
                    version_name=path.read_text(), label='App')

    def test_fixed_direct_mirror_rechecked(self):
        src = dict(id='app', type='tvbox', page_url='https://tvbox.one/a.html', filename_regex='a.apk',
                   package='a.b', certificate_sha256=[CERT],
                   mirrors=[dict(type='direct', url='https://dl.test/app-latest.apk')])
        remote = {'body': b'2', 'etag': '"v2"'}
        def download(url, target, timeout, limit, headers=None):
            if 'dl.test' in url:
                if (headers or {}).get('If-None-Match') == remote['etag']:
                    raise u.NotModified()
                target.write_bytes(remote['body'])
                return {'ETag': remote['etag']}
            target.write_bytes(b'1')
            return {}
        def run():
            with patch.object(u, 'resolve_url', side_effect=lambda s, t: s['url'] if s['type'] == 'direct' else 'https://tvbox.one/a.apk'), \
                    patch.object(u, 'download', side_effect=download), \
                    patch.object(u, 'inspect_apk', side_effect=self.inspect):
                return u.update_source(src, self.cfg, None)
        self.assertEqual(run()['version_code'], 2)
        self.assertFalse(run())                      # server answered 304
        remote.update(body=b'3', etag='"v3"')        # new build under the same address
        self.assertEqual(run()['version_code'], 3)
        self.assertEqual((self.root / 'current' / 'app.apk').read_bytes(), b'3')

    def test_temporary_error_not_blacklisted(self):
        src = dict(id='app', type='tvbox', page_url='https://tvbox.one/a.html', filename_regex='a.apk',
                   package='a.b', certificate_sha256=[CERT],
                   mirrors=[dict(type='github', repo='dev/app', asset_pattern='app-*.apk')])
        def download(url, target, timeout, limit, headers=None):
            target.write_bytes(b'7' if 'github' in url else b'1')
            return {}
        def run():
            with patch.object(u, 'resolve_url', side_effect=lambda s, t: 'https://github.com/dev/app/app-7.apk' if s['type'] == 'github' else 'https://tvbox.one/a.apk'), \
                    patch.object(u, 'download', side_effect=download) as dl, \
                    patch.object(u, 'inspect_apk', side_effect=self.inspect):
                return u.update_source(src, self.cfg, None), dl.call_count
        self.fail = True
        run()
        self.fail = False
        result, calls = run()
        self.assertEqual(calls, 2)
        self.assertEqual(result['version_code'], 7)

    def test_mirror_probe_state_separate(self):
        src = dict(id='drm', type='direct', url_template='https://x.test/a_{version}.apk', probe_start='1.0',
                   package='a.b', certificate_sha256=[CERT], mirrors=[])
        u.probe_state(self.root, src).write_text(json.dumps({'version': '9.9'}))
        seen = []
        def exists(url, timeout):
            seen.append(url)
            return False
        def download(url, target, timeout, limit, headers=None):
            target.write_bytes(b'4')
            return {}
        with patch.object(u, 'url_exists', side_effect=exists), patch.object(u, 'download', side_effect=download), \
                patch.object(u, 'inspect_apk', side_effect=self.inspect):
            u.update_mirror(src, self.cfg, None)
        self.assertTrue(all('9.9' not in url and '10.' not in url for url in seen))
        self.assertTrue(list((self.root / 'current').glob('drm.m-*.probe.json')))

    def test_config_rejects_direct_mirror_without_url(self):
        cfg = dict(output_dir=str(self.root.resolve()), build_tools_dir=str(self.root.resolve()),
                   sources=[dict(id='app', type='github', repo='dev/app', asset_pattern='*.apk', package='a.b',
                                 certificate_sha256=[CERT], mirrors=[dict(type='direct')])])
        path = self.root / 'c.json'
        path.write_text(json.dumps(cfg))
        with self.assertRaises(u.UpdateError):
            u.load_config(path)
        cfg['sources'][0]['mirrors'] = [dict(type='direct', url_template='https://x.test/a_{version}.apk')]
        path.write_text(json.dumps(cfg))
        with self.assertRaises(u.UpdateError):
            u.load_config(path)


class MetadataTests(unittest.TestCase):
    def manager(self, folder):
        manager = a.Manager.__new__(a.Manager)
        manager.tools = (['java'], Path(folder) / ('aapt' + u.EXE))
        (Path(folder) / ('aapt2' + u.EXE)).write_bytes(b'')
        return manager

    def metadata(self, package_line, source):
        info = dict(package='a.b', certificates=[CERT], abis=[], version_code=5, version_name='2.2.15')
        def tool(args):
            if Path(str(args[0])).name.startswith('aapt2'):
                return package_line + "\nsdkVersion:'21'\n"
            raise u.UpdateError('aapt: ошибка проверки (1)')
        with tempfile.TemporaryDirectory() as folder, patch.object(u, 'inspect_apk', return_value=info), \
                patch.object(u, 'run_tool', side_effect=tool):
            return self.manager(folder).metadata(Path('x.apk'), source)

    def test_aapt2_fallback_and_by_name(self):
        source = dict(package='a.b', certificate_sha256=[CERT], version_from_name=True)
        meta = self.metadata("package: name='a.b' versionName='2.2.15'", source)
        self.assertEqual(meta['min_sdk'], 21)
        self.assertTrue(meta['by_name'])
        meta = self.metadata("package: name='a.b' versionCode='120' versionName='2.2.15'", source)
        self.assertFalse(meta['by_name'])


class InventoryTests(unittest.TestCase):
    def test_hidden_system_packages_ignored(self):
        manager = Mock()
        manager.device_info.return_value = {'user': '0'}
        dumpsys = ('Packages:\n  Package [com.a.b] (1):\n    versionName=5.0\n'
                   'Hidden system packages:\n  Package [com.a.b] (2):\n    versionName=1.0\n')
        manager.shell.side_effect = lambda serial, *args: dumpsys if args[0] == 'dumpsys' else 'package:com.a.b'
        apps = app_admin.inventory(manager, 'box')['apps']
        self.assertEqual(apps[0]['version'], '5.0')


class BackupByNameTests(unittest.TestCase):
    def test_backup_without_version_code(self):
        with tempfile.TemporaryDirectory() as root:
            manager = Mock()
            manager.config = {'output_dir': root}
            manager.tools = (['java'], 'aapt')
            manager.device_info.return_value = {'user': '0'}
            manager.version.return_value = u.name_version('2.2.15')
            manager.shell.return_value = 'package:/data/app/x/base.apk'
            manager.run.side_effect = lambda args, **kw: Path(args[-1]).write_bytes(b'APK')
            def tool(args):
                if 'verify' in args:
                    return 'Signer #1 certificate SHA-256 digest: ' + CERT
                return "package: name='net.filmix.filmix' versionName='2.2.15'"
            source = dict(id='filmix', package='net.filmix.filmix', version_from_name=True)
            with patch.object(b.updater, 'run_tool', side_effect=tool):
                result = b.Backup(manager).save('box', source, with_data=False)
            self.assertIn('Только APK', result)
            self.assertTrue(all(call.args[-1] is True for call in manager.version.call_args_list))

    def test_flag_set_but_apk_has_version_code(self):
        with tempfile.TemporaryDirectory() as root:
            manager = Mock()
            manager.config = {'output_dir': root}
            manager.tools = (['java'], 'aapt')
            manager.device_info.return_value = {'user': '0'}
            def version(serial, package, user, by_name):
                if by_name:
                    raise a.DeviceError('Не удалось прочитать установленную версию.')
                return 120
            manager.version.side_effect = version
            manager.shell.return_value = 'package:/data/app/x/base.apk'
            manager.run.side_effect = lambda args, **kw: Path(args[-1]).write_bytes(b'APK')
            def tool(args):
                if 'verify' in args:
                    return 'Signer #1 certificate SHA-256 digest: ' + CERT
                return "package: name='net.filmix.filmix' versionCode='120' versionName='beta'"
            source = dict(id='filmix', package='net.filmix.filmix', version_from_name=True)
            with patch.object(b.updater, 'run_tool', side_effect=tool):
                result = b.Backup(manager).save('box', source, with_data=False)
            self.assertIn('Только APK', result)


class CatalogByNameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps(dict(output_dir=str(self.root), build_tools_dir=str(self.root), sources=[])))
        self.apk = self.root / 'source.apk'
        self.apk.write_bytes(b'APK')
        self.catalog = app_admin.Catalog(self.config)
        self.flags = []
        def inspect(path, tools, by_name=False):
            self.flags.append(by_name)
            if not by_name:
                raise u.UpdateError('aapt не вернул package/versionCode')
            return dict(package='net.filmix.filmix', version_code=u.name_version('2.2.15'), version_name='2.2.15',
                        certificates=[CERT], abis=[], label='Filmix', by_name=True)
        for p in (patch.object(u, 'sdk_tools', return_value=(['java'], 'aapt')),
                  patch.object(u, 'inspect_apk', side_effect=inspect)):
            p.start()
            self.addCleanup(p.stop)

    def test_new_apk_without_version_code(self):
        info = self.catalog.inspect(self.apk)            # as the add window calls it
        self.assertTrue(info['by_name'])
        self.catalog.add(self.apk, 'Filmix', info['sha256'])
        source = u.load_config(self.config)['sources'][0]
        self.assertTrue(source['version_from_name'])
        self.catalog.add(self.apk, 'Filmix', info['sha256'])   # second add reads current with the flag

    def test_existing_source_without_flag_rejected(self):
        cfg = json.loads(self.config.read_text())
        cfg['sources'].append(dict(id='filmix', type='local', package='net.filmix.filmix',
                                   certificate_sha256=[CERT], required_abi='armeabi-v7a'))
        self.config.write_text(json.dumps(cfg))
        with self.assertRaises(a.DeviceError):
            self.catalog.add(self.apk, 'Filmix', u.sha256(self.apk))


class TemplateValidationTests(unittest.TestCase):
    def test_positional_and_attribute_placeholders(self):
        for tmpl in ('https://x.test/{0}/{version}.apk', 'https://x.test/{version.x}{version}.apk'):
            item = dict(type='direct', url_template=tmpl, probe_start='1.0')
            with self.assertRaises(u.UpdateError):
                u.validate_remote_source(item, is_mirror=True)


if __name__ == '__main__':
    unittest.main()
