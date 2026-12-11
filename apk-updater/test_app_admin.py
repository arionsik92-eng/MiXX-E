import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
import app_admin as a
import updater
from adb_manager import DeviceError

CERT='a'*64


class InstalledTests(unittest.TestCase):
    def test_inventory_accepts_android_framework_package(self):
        self.assertEqual(a.packages('package:android\npackage:com.android.settings'),{'android','com.android.settings'})

    def setUp(self):
        self.manager=Mock();self.manager.device_info.return_value={'user':'0','serial':'box'}

    def test_inventory_includes_apps_outside_catalog(self):
        self.manager.shell.side_effect=['package:org.unknown.app\npackage:com.android.settings','package:com.android.settings','  Package [org.unknown.app] (hash):\n    versionName=2.3\n  Package [com.android.settings] (hash):\n    versionName=12']
        result=a.inventory(self.manager,'box')['apps']
        self.assertEqual(len(result),2);self.assertTrue(result[0]['system']);self.assertEqual(result[1]['version'],'2.3')

    def test_uninstall_targets_exact_device_and_user(self):
        self.manager.shell.side_effect=['','package:org.test.app',''];self.manager.run.return_value='Success'
        self.assertIn('Удалено',a.uninstall(self.manager,'box','org.test.app','0'))
        self.assertEqual(self.manager.run.call_args.args[0],['-s','box','shell','pm','uninstall','--user','0','org.test.app'])

    def test_system_requires_explicit_flag(self):
        self.manager.shell.return_value='package:org.system.app'
        with self.assertRaises(DeviceError):a.uninstall(self.manager,'box','org.system.app','0')
        self.manager.run.assert_not_called()

    def test_core_component_blocked_even_with_flag(self):
        self.manager.shell.return_value='package:com.android.systemui'
        with self.assertRaises(DeviceError):a.uninstall(self.manager,'box','com.android.systemui','0',True)
        self.manager.run.assert_not_called()

    def test_changed_profile_stops_deletion(self):
        self.manager.device_info.return_value={'user':'10'}
        with self.assertRaises(DeviceError):a.uninstall(self.manager,'box','org.test.app','0')

    def test_success_without_removal_rejected(self):
        self.manager.shell.side_effect=['','package:org.test.app','package:org.test.app'];self.manager.run.return_value='Success'
        with self.assertRaises(DeviceError):a.uninstall(self.manager,'box','org.test.app','0')


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.config=self.root/'config.json';self.config.write_text(json.dumps(dict(output_dir=str(self.root),build_tools_dir=str(self.root),sources=[])))
        self.apk=self.root/'source.apk';self.apk.write_bytes(b'new APK')
        self.info=dict(package='org.test.app',version_code=2,version_name='2',certificates=[CERT],abis=[])
        self.catalog=a.Catalog(self.config)
        self.p1=patch.object(updater,'sdk_tools',return_value=(['java'],'aapt'));self.p1.start();self.addCleanup(self.p1.stop)
        self.p2=patch.object(updater,'inspect_apk',return_value=self.info);self.p2.start();self.addCleanup(self.p2.stop)

    def add(self):return self.catalog.add(self.apk,'Test app',updater.sha256(self.apk))

    def test_import_local_apk_and_remove_last_entry(self):
        ident=self.add();cfg=updater.load_config(self.config)
        self.assertEqual(cfg['sources'][0]['type'],'local');self.assertEqual(cfg['sources'][0]['display_name'],'Test app')
        self.catalog.remove([ident]);self.assertEqual(updater.load_config(self.config)['sources'],[])
        self.assertTrue((self.root/'current'/(ident+'.apk')).exists())
        self.assertEqual(len(list((self.root/'archive'/'catalog-removed'/ident).glob('*.apk'))),1)

    def test_changed_apk_after_confirmation_rejected(self):
        digest=updater.sha256(self.apk);self.apk.write_bytes(b'changed')
        with self.assertRaises(DeviceError):self.catalog.add(self.apk,'Test',digest)
        self.assertEqual(updater.load_config(self.config)['sources'],[])

    def test_discovery_registers_updates_preserving_identity(self):
        ident=self.add()
        with patch('source_finder.find',return_value=({'type':'github','repo':'owner/app','asset_pattern':'*.apk'},'Found')):
            self.catalog.discover(ident)
        source=updater.load_config(self.config)['sources'][0]
        self.assertEqual(source['type'],'github');self.assertEqual(source['certificate_sha256'],[CERT])
        self.assertTrue(source['auto_discover']);self.assertEqual(source['id'],ident)

    def test_failed_search_keeps_local_and_hourly_retry(self):
        ident=self.add()
        with patch('source_finder.find',side_effect=OSError('offline')):
            self.catalog.discover(ident)
        source=updater.load_config(self.config)['sources'][0]
        self.assertEqual(source['type'],'local');self.assertTrue(source['auto_discover'])
        self.assertTrue((self.root/'current'/(ident+'.apk')).exists())

    def test_removed_during_search_not_recreated(self):
        ident=self.add()
        def search(*args):
            self.catalog.remove([ident]);return {'type':'github','repo':'owner/app','asset_pattern':'*.apk'},'Found'
        with patch('source_finder.find',side_effect=search):self.catalog.discover(ident)
        self.assertEqual(updater.load_config(self.config)['sources'],[])

    def test_mismatched_signer_rejected(self):
        self.add();self.info=dict(self.info,certificates=['b'*64])
        with patch.object(updater,'inspect_apk',return_value=self.info):
            with self.assertRaises(DeviceError):self.add()

    def test_failed_config_write_rolls_back_new_file(self):
        with patch.object(self.catalog,'write',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.add()
        self.assertEqual(list((self.root/'current').glob('*.apk')),[])

    def test_arm64_only_cannot_enter_arm32_catalog(self):
        with patch.object(updater,'inspect_apk',return_value=dict(self.info,abis=['arm64-v8a'])):
            with self.assertRaises(DeviceError):self.add()


if __name__=='__main__':unittest.main()
