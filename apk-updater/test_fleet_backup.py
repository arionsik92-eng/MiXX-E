import io
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch
import fleet
import backup_manager as b
from adb_manager import DeviceError


class FleetTests(unittest.TestCase):
    def test_device_specific_sets_do_not_mix(self):
        calls=[]
        result=fleet.run_fleet(['aosp','atv'],[],lambda s,a,n:calls.append((s,a['id'])) or 'ok',threading.Event(),lambda *args:None,
                              device_sources={'aosp':[{'id':'a'}],'atv':[{'id':'b'}]})
        self.assertEqual(set(calls),{('aosp','a'),('atv','b')});self.assertEqual(len(result),2)

    def test_discovery_checks_alternative_adb_port(self):
        manager=Mock();manager.run.return_value='';manager.devices.return_value=[]
        auth=int.from_bytes(b'AUTH','little')
        connection=Mock();connection.recv.return_value=fleet.struct.pack('<6I',auth,1,0,20,0,auth^0xffffffff)
        context=Mock();context.__enter__=Mock(return_value=connection);context.__exit__=Mock(return_value=False)
        def connect(target,timeout):
            if target==('192.168.3.1',3222):return context
            raise OSError('closed')
        with patch.object(fleet.socket,'create_connection',side_effect=connect):
            fleet.discover(manager,'192.168.3.0/30')
        manager.connect.assert_called_once_with('192.168.3.1:3222')

    def test_terminal_event_precedes_next_application(self):
        events=[]
        def operation(serial,source,notify):
            if source['id']=='bad':raise DeviceError('Failed')
            return 'Verified'
        fleet.run_fleet(['box'],[{'id':'good'},{'id':'bad'},{'id':'next'}],operation,threading.Event(),
                        lambda s,i,t:events.append(('progress',i,t)),completed=lambda r:events.append(('done',r['app'],r['status'])))
        self.assertLess(events.index(('done','good','ok')),events.index(('progress','bad','Выполняется…')))
        self.assertLess(events.index(('done','bad','error')),events.index(('progress','next','Выполняется…')))

    def test_tcp_proxy_is_not_an_adb_device(self):
        manager=Mock();manager.run.return_value='';manager.devices.return_value=[]
        connection=Mock();connection.recv.return_value=b'X'*24
        context=Mock();context.__enter__=Mock(return_value=connection);context.__exit__=Mock(return_value=False)
        with patch.object(fleet.socket,'create_connection',return_value=context):
            fleet.discover(manager,'192.168.1.0/30')
        manager.connect.assert_not_called()

    def test_automatic_search_refreshes_stale_subnet(self):
        with patch.object(fleet,'local_networks',return_value=['192.168.1.0/24']),patch.object(fleet,'discover') as scan:
            fleet.discover_current(Mock(),'192.168.68.0/24',True)
            self.assertEqual(scan.call_args.args[1],'192.168.1.0/24')

    def test_manual_scope_is_preserved(self):
        with patch.object(fleet,'local_networks') as networks,patch.object(fleet,'discover') as scan:
            fleet.discover_current(Mock(),'192.168.68.0/24',False)
            networks.assert_not_called();self.assertEqual(scan.call_args.args[1],'192.168.68.0/24')

    def test_scope_rejects_public_and_large_network(self):
        for network in ('8.8.8.0/24','192.168.0.0/16','127.0.0.0/24'):
            with self.assertRaises(DeviceError):fleet.scan_network(network)
        self.assertEqual(str(fleet.scan_network('192.168.68.38/24')),'192.168.68.0/24')

    def test_mdns_distinguishes_pairing_and_scope(self):
        text='one _adb-tls-connect._tcp. 192.168.68.50:37777\ntwo _adb-tls-pairing._tcp. 192.168.68.51:38888\nthree _adb-tls-connect._tcp. 192.168.1.30:5555'
        connect,pair=fleet.mdns_endpoints(text,fleet.scan_network('192.168.68.0/24'))
        self.assertEqual(connect,{'192.168.68.50:37777'});self.assertEqual(pair,{'192.168.68.51:38888'})

    def test_parallel_device_queues_and_errors_isolated(self):
        barrier=threading.Barrier(2);calls={'box1':[],'box2':[]};lock=threading.Lock()
        def operation(serial,source,notify):
            with lock:calls[serial].append(source['id'])
            if source['id']=='one':barrier.wait(timeout=2)
            if serial=='box1' and source['id']=='one':raise DeviceError('Disconnected')
            return 'ok'
        results=fleet.run_fleet(['box1','box2','box1'],[{'id':'one'},{'id':'two'}],operation,threading.Event(),lambda *x:None)
        self.assertEqual(len(results),4);self.assertEqual(sum(r['status']=='error' for r in results),1)
        self.assertEqual(calls,{'box1':['one','two'],'box2':['one','two']})

    def test_cancel_skips_queued_apps(self):
        cancel=threading.Event()
        def operation(*args):cancel.set();return 'ok'
        result=fleet.run_fleet(['one'],[{'id':'a'},{'id':'b'}],operation,cancel,lambda *a:None)
        self.assertEqual(len(result),1)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.manager=Mock()
        self.manager.config={'output_dir':str(self.root)};self.manager.tools=(['java'],'aapt')
        self.manager.device_info.return_value={'user':'0','serial':'box','sdk':31,'abis':['armeabi-v7a']}
        self.manager.version.return_value=10
        self.manager.shell.side_effect=lambda serial,*args:'package:/data/app/test/base.apk' if args[0]=='pm' else 'uid=2000(shell)'
        self.backup=b.Backup(self.manager)
        self.source={'id':'app','package':'org.test.app'}

    def tool_output(self,args):
        if 'verify' in args:return 'Signer #1 certificate SHA-256 digest: '+'a'*64
        return "package: name='org.test.app' versionCode='10' versionName='1.0'"

    def test_no_root_explicitly_saves_only_apk(self):
        def run(args,**kwargs):
            if 'pull' in args:Path(args[-1]).write_bytes(b'APK');return 'pulled'
            raise DeviceError('no root')
        self.manager.run.side_effect=run
        with patch.object(b.updater,'run_tool',side_effect=self.tool_output):result=self.backup.save('box',self.source)
        folder=next((self.root/'backups').iterdir());manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['data_status'],'unavailable_without_root');self.assertIn('Только APK',result)
        self.assertFalse(any('force-stop' in call.args for call in self.manager.shell.call_args_list))

    def test_root_data_archive_failure_never_publishes_success(self):
        self.manager.run.side_effect=lambda args,**kwargs:Path(args[-1]).write_bytes(b'APK') if 'pull' in args else 'READABLE'
        with patch.object(self.backup,'capability',return_value='adbd-root'),patch.object(self.backup,'archive',side_effect=DeviceError('tar failed')),patch.object(b.updater,'run_tool',side_effect=self.tool_output):
            with self.assertRaises(DeviceError):self.backup.save('box',self.source)
        self.assertEqual(list((self.root/'backups').iterdir()),[])

    def test_root_backup_records_data_hashes(self):
        self.manager.run.side_effect=lambda args,**kwargs:Path(args[-1]).write_bytes(b'APK') if 'pull' in args else 'READABLE'
        with patch.object(self.backup,'capability',return_value='su-root'),patch.object(self.backup,'archive',side_effect=lambda s,m,p,t:t.write_bytes(b'tar')),patch.object(b.updater,'run_tool',side_effect=self.tool_output):
            self.backup.save('box',self.source)
        folder=next((self.root/'backups').iterdir());manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['data_status'],'saved');self.assertEqual(len(manifest['files']),5)

    def test_invalid_package_rejected(self):
        with self.assertRaises(DeviceError):b.valid_package('org.app;reboot')


if __name__=='__main__':unittest.main()
