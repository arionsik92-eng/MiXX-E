import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import updater as u

CERT = 'a' * 64


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for d in ('current', 'staging'):
            (self.root / d).mkdir()
        self.src = dict(id='test', package='org.test.app', certificate_sha256=[CERT],
                        type='direct', url='https://example.invalid/app.apk')
        self.cfg = dict(output_dir=str(self.root), timeout_seconds=5, max_apk_mb=1)
        self.current = self.root / 'current' / 'test.apk'
        self.current.write_bytes(b'old')

    def info(self, version, cert=CERT):
        return dict(package='org.test.app', version_code=version, certificates=[cert])

    def perform(self, new, old=None, payload=b'new'):
        def download(url, path, *args):
            path.write_bytes(payload)
        with patch.object(u, 'download', side_effect=download), patch.object(
                u, 'inspect_apk', side_effect=[new, old or self.info(1)]):
            return u.update_source(self.src, self.cfg, None)

    def test_upgrade_archives_before_replace(self):
        self.assertTrue(self.perform(self.info(2)))
        self.assertEqual(self.current.read_bytes(), b'new')
        self.assertEqual(next((self.root / 'archive' / 'test').glob('*.apk')).read_bytes(), b'old')
        self.assertEqual(list((self.root / 'staging').iterdir()), [])

    def test_wrong_signer_keeps_current(self):
        with self.assertRaises(u.UpdateError):
            self.perform(self.info(2, 'b' * 64))
        self.assertEqual(self.current.read_bytes(), b'old')

    def test_downgrade_keeps_current(self):
        with self.assertRaises(u.UpdateError):
            self.perform(self.info(0))
        self.assertEqual(self.current.read_bytes(), b'old')

    def test_equal_version_different_bytes_rejected(self):
        with self.assertRaises(u.UpdateError):
            self.perform(self.info(1))

    def test_identical_apk_no_update(self):
        self.assertFalse(self.perform(self.info(1), payload=b'old'))

    def test_archive_failure_preserves_current(self):
        with patch.object(u, 'atomic_copy', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.perform(self.info(2))
        self.assertEqual(self.current.read_bytes(), b'old')

    def test_interrupted_download_cleans_staging(self):
        def interrupted(url, path, *args):
            path.write_bytes(b'partial')
            raise OSError('interrupted')
        with patch.object(u, 'download', side_effect=interrupted):
            with self.assertRaises(OSError):
                u.update_source(self.src, self.cfg, None)
        self.assertEqual(self.current.read_bytes(), b'old')
        self.assertEqual(list((self.root / 'staging').iterdir()), [])

    def test_first_install(self):
        self.current.unlink()
        self.assertTrue(self.perform(self.info(2)))

    def test_wrong_package(self):
        new = self.info(2)
        new['package'] = 'other.app'
        with self.assertRaises(u.UpdateError):
            self.perform(new)

    def test_sdk_output_parsing(self):
        with patch.object(u, 'run_tool', side_effect=[
                f'Verifies\nSigner #1 certificate SHA-256 digest: {CERT}\n',
                "package: name='org.test.app' versionCode='123' versionName='1.2.3'\n"]):
            self.assertEqual(u.inspect_apk(Path('test.apk'), (['java'], 'aapt'))['version_code'], 123)

    def test_http_rejected(self):
        with self.assertRaises(u.UpdateError):
            u.https_url('http://example.invalid/app.apk')

    def test_webpage_deduplicates_and_limits_host(self):
        src = dict(page_url='https://publisher.invalid/download', allowed_download_hosts=['files.invalid'], download_url_regex=r'https://files\.invalid/app-[0-9.]+\.apk')
        html = '<a href="https://files.invalid/app-2.apk">one</a><a href="https://files.invalid/app-2.apk">two</a><a href="https://other.invalid/app-3.apk">other</a>'
        self.assertEqual(u.webpage_url(src, html), 'https://files.invalid/app-2.apk')

    def test_webpage_ambiguity_rejected(self):
        src = dict(page_url='https://files.invalid/download', allowed_download_hosts=['files.invalid'], download_url_regex=r'https://files\.invalid/app-[0-9.]+\.apk')
        with self.assertRaises(u.UpdateError):
            u.webpage_url(src, '<a href="/app-1.apk">1</a><a href="/app-2.apk">2</a>')

    def test_missing_version_code_rejected(self):
        with patch.object(u, 'run_tool', side_effect=[f'Signer #1 certificate SHA-256 digest: {CERT}', "package: name='net.filmix.filmix' versionCode='' versionName='2.2.13'"]):
            with self.assertRaises(u.UpdateError):
                u.inspect_apk(Path('test.apk'), (['java'], 'aapt'))

    def test_tvbox_ignores_archive_and_wrong_architecture(self):
        src = dict(page_url='https://tvbox.one/apps/demo.html', filename_regex=r'App-[0-9.]+-armv7\.apk')
        html = '''<div><a class="su-button" href="/App-2.0-armv7.apk">new</a>
        <a class="su-button" href="/App-2.0-arm64.apk">64</a>
        <div class="su-spoiler"><div><a class="su-button" href="/App-1.0-armv7.apk">old</a></div></div></div>'''
        self.assertEqual(u.tvbox_url(src, html), 'https://tvbox.one/App-2.0-armv7.apk')

    def test_tvbox_ambiguity_fails_closed(self):
        src = dict(page_url='https://tvbox.one/apps/demo.html', filename_regex=r'App-.*\.apk')
        with self.assertRaises(u.UpdateError):
            u.tvbox_url(src, '<a class="su-button" href="/App-1.apk">1</a><a class="su-button" href="/App-2.apk">2</a>')

    def test_tvbox_no_archive_fallback(self):
        src = dict(page_url='https://tvbox.one/apps/demo.html', filename_regex=r'App-.*\.apk')
        with self.assertRaises(u.UpdateError):
            u.tvbox_url(src, '<div class="su-spoiler"><a class="su-button" href="/App-1.apk">1</a></div>')

    def test_tvbox_spaces_encoded(self):
        src = dict(page_url='https://tvbox.one/apps/demo.html', filename_regex=r'App Name-.*\.apk')
        self.assertEqual(u.tvbox_url(src, '<a class="su-button" href="/App Name-1.apk">1</a>'), 'https://tvbox.one/App%20Name-1.apk')

    def test_arm64_only_rejected(self):
        src = dict(self.src, required_abi='armeabi-v7a')
        with self.assertRaises(u.UpdateError):
            u.validate_identity(dict(self.info(1), abis=['arm64-v8a']), src)

    def test_conditional_request_keeps_verified_current(self):
        cache = self.root / 'current' / 'test.http.json'
        cache.write_text(json.dumps(dict(url=self.src['url'], sha256=u.sha256(self.current), validators={'ETag': 'abc'})))
        with patch.object(u, 'download', side_effect=u.NotModified) as download, patch.object(u, 'inspect_apk', return_value=self.info(1)):
            self.assertFalse(u.update_source(self.src, self.cfg, None))
            self.assertEqual(download.call_args.args[4], {'If-None-Match': 'abc'})
        self.assertEqual(self.current.read_bytes(), b'old')

    def test_changed_local_file_disables_conditional_request(self):
        cache = self.root / 'current' / 'test.http.json'
        cache.write_text(json.dumps(dict(url=self.src['url'], sha256='wrong', validators={'ETag': 'abc'})))
        def download(url, path, timeout, limit, headers):
            self.assertEqual(headers, {})
            path.write_bytes(b'new')
        with patch.object(u, 'download', side_effect=download), patch.object(u, 'inspect_apk', side_effect=[self.info(2), self.info(1)]):
            self.assertTrue(u.update_source(self.src, self.cfg, None))

    def test_lock_prevents_overlap(self):
        with u.single_instance(self.root):
            with self.assertRaises(u.UpdateError):
                with u.single_instance(self.root):
                    pass

    def test_local_apk_publishes_higher_version_without_network(self):
        published = self.root / 'latest.apk'
        published.write_bytes(b'next')
        src = dict(self.src, type='local_apk', apk_path=str(published))
        with patch.object(u, 'download') as download, patch.object(
                u, 'inspect_apk', side_effect=[self.info(2), self.info(1)]):
            self.assertTrue(u.update_source(src, self.cfg, None))
        download.assert_not_called()
        self.assertEqual(self.current.read_bytes(), b'next')

    def test_local_apk_rejects_wrong_signer_and_preserves_current(self):
        published = self.root / 'latest.apk'
        published.write_bytes(b'next')
        src = dict(self.src, type='local_apk', apk_path=str(published))
        with patch.object(u, 'inspect_apk', return_value=self.info(2, 'b' * 64)):
            with self.assertRaises(u.UpdateError):
                u.update_source(src, self.cfg, None)
        self.assertEqual(self.current.read_bytes(), b'old')
        self.assertEqual(list((self.root / 'staging').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
