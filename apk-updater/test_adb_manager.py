import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adb_manager as a


class ADBTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);(self.root/'current').mkdir();(self.root/'current'/'app.apk').write_bytes(b'apk')
        self.manager=a.Manager.__new__(a.Manager);self.manager.config={'output_dir':str(self.root)}
        self.src={'id':'app','package':'org.test.app','enabled':True}
        self.info={'package':'org.test.app','version_code':20,'version_name':'2.0','min_sdk':21,'abis':['armeabi-v7a']}
        self.device={'serial':'usb-1','sdk':30,'abis':['armeabi-v7a'],'user':'0'}

    def install(self,versions,result='Success',device=None):
        with patch.object(self.manager,'metadata',return_value=self.info),patch.object(self.manager,'device_info',return_value=device or self.device),patch.object(self.manager,'version',side_effect=versions),patch.object(self.manager,'run',return_value=result) as run:
            outcome=self.manager.install('usb-1',self.src)
            return outcome,run.call_args_list

    def test_install_targets_serial_and_verifies_result(self):
        outcome,calls=self.install([None,20])
        self.assertIn('проверено',outcome)
        self.assertEqual(calls[0].args[0][:6],['-s','usb-1','install','-r','--user','0'])
        self.assertNotIn('-d',calls[0].args[0])

    def test_false_success_rejected(self):
        with self.assertRaises(a.DeviceError):self.install([None,None])

    def test_package_manager_failure_rejected(self):
        with self.assertRaises(a.DeviceError):self.install([None],result='Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]')

    def test_downgrade_prevented(self):
        with self.assertRaises(a.DeviceError):self.install([21])

    def test_equal_version_skips_install(self):
        outcome,calls=self.install([20]);self.assertEqual(calls,[])

    def test_unsupported_abi_prevented(self):
        with self.assertRaises(a.DeviceError):self.install([],device=dict(self.device,abis=['arm64-v8a']))

    def test_unsupported_android_prevented(self):
        with self.assertRaises(a.DeviceError):self.install([],device=dict(self.device,sdk=19))

    def test_disabled_source_prevented(self):
        self.src['enabled']=False
        with self.assertRaises(a.DeviceError):self.install([])

    def test_snapshot_cleaned_after_failure(self):
        with self.assertRaises(a.DeviceError):self.install([22])
        self.assertEqual(list((self.root/'install-staging').iterdir()),[])

    def test_endpoint_rejects_shell_input(self):
        with self.assertRaises(a.DeviceError):a.endpoint('192.168.1.2;reboot')
        self.assertEqual(a.endpoint('192.168.1.2'),'192.168.1.2:5555')

    def test_devices_keep_unauthorized(self):
        devices=a.parse_devices('List of devices attached\nusb1 device model:Mi_Box\n192.168.1.2:5555 unauthorized\n')
        self.assertEqual(devices[0]['model'],'Mi Box');self.assertEqual(devices[1]['state'],'unauthorized')

    def test_version_missing_fails_closed(self):
        with self.assertRaises(a.DeviceError):a.installed_version('Unable to find package')

    def test_missing_package_is_not_connection_error(self):
        with patch.object(self.manager,'shell',return_value='') as shell:
            self.assertIsNone(self.manager.version('usb-1','org.test.app','0'))
            self.assertEqual(shell.call_args.args,('usb-1','pm','list','packages','--user','0','org.test.app'))

    def test_similar_package_not_treated_as_installed(self):
        with patch.object(self.manager,'shell',return_value='package:org.test.app.pro'):
            self.assertIsNone(self.manager.version('usb-1','org.test.app','0'))

    def test_package_list_error_fails_closed(self):
        with patch.object(self.manager,'shell',return_value='Error: user not found'):
            with self.assertRaises(a.DeviceError):self.manager.version('usb-1','org.test.app','0')


if __name__=='__main__':unittest.main()
