import fnmatch
import re
import unittest
from unittest.mock import patch
import source_finder as f
import updater


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.source=dict(id='test',package='org.test.app',certificate_sha256=['a'*64],required_abi='armeabi-v7a')
        self.info=dict(package='org.test.app',certificates=['a'*64],abis=['armeabi-v7a'],version_code=2)
        self.match=dict(type='github',repo='owner/app',asset_pattern='app-*.apk')

    def find(self,remote,options=None):
        with patch.object(f,'candidates',return_value=options or [(self.match,'https://example.com/app.apk')]), \
             patch.object(updater,'sdk_tools'), patch.object(updater,'inspect_apk',side_effect=[self.info,remote]), \
             patch.object(updater,'download'), patch.object(updater,'sha256',return_value='digest'):
            return f.find(self.source,{'output_dir':'.'})[0]

    def test_validated_source_accepted(self):
        self.assertEqual(self.find(self.info),self.match)

    def test_wrong_package_rejected(self):
        self.assertIsNone(self.find(dict(self.info,package='org.other.app')))

    def test_wrong_signer_rejected(self):
        self.assertIsNone(self.find(dict(self.info,certificates=['b'*64])))

    def test_arm64_only_rejected(self):
        self.assertIsNone(self.find(dict(self.info,abis=['arm64-v8a'])))

    def test_older_version_rejected(self):
        self.assertIsNone(self.find(dict(self.info,version_code=1)))

    def test_same_code_changed_bytes_rejected(self):
        with patch.object(f,'candidates',return_value=[(self.match,'https://example.com/app.apk')]), \
             patch.object(updater,'sdk_tools'), patch.object(updater,'inspect_apk',return_value=self.info), \
             patch.object(updater,'download'), patch.object(updater,'sha256',side_effect=['old','changed']):
            self.assertIsNone(f.find(self.source,{'output_dir':'.'})[0])

    def test_masks_update_versions_preserve_abi(self):
        for regex in (False,True):
            pattern=f.version_pattern('app-1.2.3-armeabi-v7a.apk',regex)
            match=lambda name: bool(re.fullmatch(pattern,name)) if regex else fnmatch.fnmatchcase(name,pattern)
            self.assertTrue(match('app-2.0-armeabi-v7a.apk'))
            self.assertFalse(match('app-2.0-arm64-v8a.apk'))

    def test_failed_github_does_not_prevent_tvbox(self):
        def read(url):
            if 'api.github.com' in url:raise OSError('offline')
            if 'wp-json' in url:return '[{"url":"https://tvbox.one/apps/test.html"}]'
            return '<a class="su-button" href="https://tvbox.one/apk/app-1.0.apk">Download</a>'
        with patch.object(f,'read',side_effect=read):
            result=list(f.candidates('Test','org.test.app'))
        self.assertEqual(len(result),1)
        self.assertEqual(result[0][0]['type'],'tvbox')


if __name__=='__main__':unittest.main()
