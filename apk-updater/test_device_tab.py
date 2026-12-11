import unittest
from unittest.mock import Mock,patch
try:
    import PIL
except ModuleNotFoundError:
    PIL=None
else:
    import device_tab


@unittest.skipIf(PIL is None,'Pillow is not installed (device_tab requires it)')
class DeviceTabTests(unittest.TestCase):
    def test_memory_and_storage_are_separate(self):
        m=Mock();m.shell.side_effect=['12','MemTotal: 2097152 kB','Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/block/data 16777216 8388608 8388608 50% /data']
        with patch.object(device_tab.app_admin,'inventory',return_value={'device':{},'apps':[]}) as scan:
            inventory,info=device_tab.information(m,'box-a')
        scan.assert_called_once_with(m,'box-a');self.assertEqual(info['ram'],'2.0 ГБ')
        self.assertIn('16.0 ГБ',info['storage']);self.assertIn('8.0 ГБ',info['storage'])
        self.assertTrue(all(call.args[0]=='box-a' for call in m.shell.call_args_list))

    def test_unavailable_memory_does_not_hide_inventory(self):
        m=Mock();m.shell.side_effect=OSError('unavailable')
        with patch.object(device_tab.app_admin,'inventory',return_value={'apps':[{'package':'app'}]}):
            inventory,info=device_tab.information(m,'box')
        self.assertEqual(len(inventory['apps']),1);self.assertEqual(info['ram'],'недоступна')

    def test_profile_and_root_display(self):
        for mode,expected in [('apk-only','NO-Root'),('adbd-root','Root'),('su-root','Root')]:
            m=Mock();m.shell.return_value=''
            with patch.object(device_tab.app_admin,'inventory',return_value={'apps':[]}), patch.object(device_tab.device_profile,'inspect',return_value={'profile':'ATV','root_mode':mode}):
                _,info=device_tab.information(m,'box',True)
            self.assertTrue(info['root'].startswith(expected));self.assertEqual(info['profile'],'ATV')

    def test_profile_failure_keeps_inventory(self):
        m=Mock();m.shell.return_value=''
        with patch.object(device_tab.app_admin,'inventory',return_value={'apps':[{'package':'example'}]}), patch.object(device_tab.device_profile,'inspect',side_effect=RuntimeError('offline')):
            inventory,info=device_tab.information(m,'box',True)
        self.assertEqual(len(inventory['apps']),1);self.assertEqual(info['root'],'Не проверен')
        self.assertEqual(info['profile_error'],'offline')
