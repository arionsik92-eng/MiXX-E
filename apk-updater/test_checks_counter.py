import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch, Mock
import updater
import setup_counter


class ChecksTests(unittest.TestCase):
    def test_update_date_survives_subsequent_check(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg={'output_dir':folder};source={'id':'app','type':'github'}
            with patch.object(updater,'update_source',return_value=True):
                first=updater.check_source(source,cfg,None,None)
            with patch.object(updater,'update_source',return_value=False):
                second=updater.check_source(source,cfg,None,None)
            self.assertEqual(first['updated_at'],second['updated_at'])
            self.assertEqual(updater.last_updated(folder,[source]).isoformat(),first['updated_at'])

    def test_metadata_and_comment_persist(self):
        manager=Mock()
        manager.shell.side_effect=['S1 Max','2: eth0: <UP>\n    link/ether a4:11:22:33:44:55 brd ff:ff:ff:ff:ff:ff\n3: wlan0: <UP>\n    link/ether 02:00:00:00:00:00']
        info=setup_counter.device_details(manager,'box')
        self.assertEqual(info['mac_addresses'],{'eth0':'a4:11:22:33:44:55'})
        with tempfile.TemporaryDirectory() as folder:
            setup_counter.record(folder,[dict(device='box',app='app',status='ok')],['app'],{'box':info},{'box':'Клиент\nпроверено'})
            row=setup_counter.history(folder)[0]
            self.assertEqual(row['model'],'S1 Max');self.assertEqual(row['comment'],'Клиент\nпроверено')
            self.assertEqual(setup_counter.total(folder),1)

    def test_metadata_unavailable_does_not_fail_setup(self):
        manager=Mock();manager.shell.side_effect=OSError('unavailable')
        info=setup_counter.device_details(manager,'box')
        self.assertEqual(info['mac_addresses'],{});self.assertEqual(info['model'],'Недоступна')

    def test_check_success_then_failure_preserves_last_success(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg={'output_dir':folder};source={'id':'app','type':'github'}
            with patch.object(updater,'update_source',return_value=False):
                first=updater.check_source(source,cfg,None,None)
            with patch.object(updater,'update_source',side_effect=OSError('offline')):
                second=updater.check_source(source,cfg,None,None)
            self.assertTrue(first['ok']);self.assertFalse(second['ok'])
            self.assertEqual(first['success_at'],second['success_at'])
            self.assertEqual(updater.check_status(folder,'app')['result'],'Ошибка проверки')

    def test_counter_excludes_partial_and_failed_devices(self):
        with tempfile.TemporaryDirectory() as folder:
            rows=[dict(device='A',app='one',status='ok'),dict(device='A',app='two',status='ok'),dict(device='B',app='one',status='ok'),dict(device='C',app='one',status='ok'),dict(device='C',app='two',status='error')]
            self.assertEqual(setup_counter.record(folder,rows,['one','two']),1)
            self.assertEqual(setup_counter.total(folder),1)
            self.assertEqual(setup_counter.record(folder,[],['one','two']),1)
