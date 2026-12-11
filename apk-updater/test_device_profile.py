import unittest
from unittest.mock import Mock
import device_profile as p
import profile_sets
from adb_manager import DeviceError


class ProfileTests(unittest.TestCase):
    def test_root_uses_same_family_set(self):
        sets={'AOSP':['a'],'ATV':['b']};sources={'a':{'enabled':True},'b':{'enabled':True}}
        self.assertEqual(profile_sets.choose('ATV-ROOT',sets,sources,[]),['b'])
        self.assertEqual(profile_sets.choose('AOSP',sets,sources,[]),['a'])

    def test_unconfigured_or_removed_app_blocks(self):
        for sets in ({'AOSP':None},{'AOSP':[]},{'AOSP':['missing']}):
            with self.assertRaises(ValueError):profile_sets.choose('AOSP',sets,{},[])

    def manager(self,tv=False,root='none'):
        m=Mock();m.device_info.return_value=dict(serial='box',user='0',sdk=28,abis=['armeabi-v7a'],model='AndroidTV')
        m.shell.side_effect=['feature:android.hardware.wifi'+('\nfeature:android.software.leanback' if tv else ''),'tv','fingerprint','uid=0(root)' if root=='adbd' else 'uid=2000(shell)']
        m.run.return_value='uid=0(root)' if root=='su' else 'permission denied'
        return m

    def test_four_profiles(self):
        for tv,root,expected in [(False,'none','AOSP'),(False,'su','AOSP-ROOT'),(True,'none','ATV'),(True,'adbd','ATV-ROOT')]:
            with self.subTest(expected=expected):
                result=p.inspect(self.manager(tv,root),'box')
                self.assertEqual(result['profile'],expected)
                self.assertEqual(result['data_mode'],'apk-only' if root=='none' else 'apk-and-data')

    def test_missing_features_blocks(self):
        m=self.manager();m.shell.side_effect=['Error: package service unavailable']
        with self.assertRaises(DeviceError):p.inspect(m,'box')

    def test_denied_root_is_not_root_profile(self):
        m=self.manager(True);m.run.side_effect=DeviceError('Permission denied')
        self.assertEqual(p.inspect(m,'box')['profile'],'ATV')

    def test_user_changed_blocks(self):
        m=self.manager();first=m.device_info.return_value
        m.device_info.side_effect=[first,dict(first,user='10')]
        with self.assertRaises(DeviceError):p.inspect(m,'box')

    def test_model_name_does_not_decide_firmware(self):
        self.assertEqual(p.inspect(self.manager(False),'box')['profile'],'AOSP')
