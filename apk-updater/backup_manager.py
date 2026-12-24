"""Local APK + application data snapshots. Never restores data."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tarfile
import tempfile
import uuid
import updater
from adb_manager import DeviceError


def valid_package(package):
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+',package):
        raise DeviceError('Некорректное имя пакета.')
    return package


class Backup:
    def __init__(self,manager):self.manager=manager

    def capability(self,serial):
        self.manager.device_info(serial)
        if re.search(r'\buid=0\b',self.manager.shell(serial,'id')):return 'adbd-root'
        try:
            output=self.manager.run(['-s',serial,'shell','su','-c','id'],timeout=12)
            if re.search(r'\buid=0\b',output):return 'su-root'
        except DeviceError:pass
        return 'apk-only'

    def command(self,serial,mode,command,binary=False):
        args=['-s',serial,'exec-out' if binary else 'shell']
        # exec-out passes argv directly; shell joins arguments into a shell command.
        payload=command if binary else shlex.quote(command)
        if mode=='su-root':return args+['su','-c',payload]
        if mode=='adbd-root':return args+['sh','-c',payload]
        raise DeviceError('Данные требуют доступного root. Доступен только APK.')

    def directory_state(self,serial,mode,path):
        q=shlex.quote(path)
        command=f'if [ ! -d {q} ]; then echo MISSING; elif [ -r {q} ] && [ -x {q} ]; then echo READABLE; else echo DENIED; fi'
        result=self.manager.run(self.command(serial,mode,command)).strip()
        if result not in ('MISSING','READABLE'):raise DeviceError('Нет доступа к каталогу данных: '+path)
        return result

    def archive(self,serial,mode,path,target):
        remote='/data/local/tmp/mixxe-backup-'+uuid.uuid4().hex+'.tar'
        try:
            command='umask 077; tar -cf '+remote+' -C '+shlex.quote(path)+' . && chmod 644 '+remote
            self.manager.run(self.command(serial,mode,command),timeout=600)
            self.manager.run(['-s',serial,'pull',remote,str(target)],timeout=600)
            with target.open('ab') as f:f.flush();os.fsync(f.fileno())
        finally:
            self.manager.run(self.command(serial,mode,'rm -f '+remote),timeout=30)
        # Validate without extraction. Do not follow symlinks from device archives.
        with tarfile.open(target,'r:') as archive:
            for member in archive:
                if member.name.startswith('/') or '..' in Path(member.name).parts:
                    raise DeviceError('Неожиданный путь в архиве; копия отклонена.')
                if member.isfile():
                    stream=archive.extractfile(member)
                    total=0
                    for block in iter(lambda:stream.read(1024*1024),b''):total+=len(block)
                    if total!=member.size:raise DeviceError('Неполный архив данных.')

    def save(self,serial,source,with_data=True,notify=lambda text:None):
        manager=self.manager;package=valid_package(source['package'])
        device=manager.device_info(serial);user=device['user']
        by_name=bool(source.get('version_from_name'))
        try:version=manager.version(serial,package,user,by_name)
        except DeviceError:
            # The flag is set, but this build may have a real versionCode and a non-numeric versionName.
            if not by_name:raise
            by_name=False;version=manager.version(serial,package,user,False)
        if version is None:raise DeviceError('Приложение не установлено на выбранной приставке.')
        mode=self.capability(serial) if with_data else 'apk-only'
        paths=manager.shell(serial,'pm','path','--user',user,package)
        apks=[line[len('package:'):].strip() for line in paths.splitlines() if line.startswith('package:')]
        if not apks or any(not p.startswith('/') or not p.endswith('.apk') or '\n' in p for p in apks):
            raise DeviceError('Не удалось получить пути APK приложения.')
        root=Path(manager.config['output_dir'])/'backups';root.mkdir(exist_ok=True,parents=True)
        stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
        name=f"{stamp}-{source['id']}-{uuid.uuid4().hex[:8]}"
        manifest=dict(format_version=1,created_utc=datetime.now(timezone.utc).isoformat(),device=device,package=package,
            version_code=version,mode=mode,files=[],data_status='not_requested' if not with_data else 'unavailable_without_root',
            limitations=['Android Keystore, системные разрешения, учётные записи ОС и общие медиафайлы не входят в копию.',
                         'Работа сеансов входа, DRM и аппаратно привязанных настроек на другом устройстве не гарантируется.'])
        with tempfile.TemporaryDirectory(prefix='.incomplete-',dir=root) as folder:
            staging=Path(folder)
            if with_data and mode!='apk-only':
                notify('Остановка приложения для согласованной копии…')
                manager.shell(serial,'am','force-stop','--user',user,package)
            certificates=None
            for index,remote in enumerate(apks):
                notify(f'Сохранение APK {index+1}/{len(apks)}…')
                target=staging/f'apk-{index:02}.apk'
                manager.run(['-s',serial,'pull',remote,str(target)],timeout=300)
                verify=updater.run_tool([*manager.tools[0],'verify','--print-certs',target])
                certs=sorted(set(re.findall(r'^Signer #\d+ certificate SHA-256 digest:\s*([0-9a-fA-F]{64})\s*$',verify,re.M)))
                if not certs:raise DeviceError('Не удалось проверить подпись сохранённого APK.')
                if certificates is not None and certs!=certificates:raise DeviceError('Подписи частей APK различаются.')
                certificates=certs
                badging=updater.badging(manager.tools[1],target)
                fields=dict(re.findall(r"(\w+)='([^']*)'",next((line for line in badging.splitlines() if line.startswith('package:')),'')))
                if fields.get('name')!=package:raise DeviceError('APK относится к другому приложению.')
                if by_name and fields.get('versionCode','').isdigit() and int(fields['versionCode']):
                    # Real versionCode in the installed APK: compare by versionCode, as adb_manager.metadata does.
                    by_name=False;version=manager.version(serial,package,user,False);manifest['version_code']=version
                if by_name:
                    # Version on the device was read from versionName: compare the same way.
                    if updater.name_version(fields.get('versionName'))!=version:
                        raise DeviceError('Версия скачанного APK не совпадает с установленной.')
                elif not fields.get('versionCode','').isdigit() or int(fields['versionCode'])+(int(fields.get('versionCodeMajor','0'))<<32)!=version:
                    raise DeviceError('Версия скачанного APK не совпадает с установленной.')
                manifest['files'].append(dict(name=target.name,kind='apk',remote=remote,sha256=updater.sha256(target)))
            manifest['certificates']=certificates
            if with_data and mode!='apk-only':
                directories=[('private-ce',f'/data/user/{user}/{package}'),('private-de',f'/data/user_de/{user}/{package}'),
                             ('external-data',f'/storage/emulated/{user}/Android/data/{package}'),('obb',f'/storage/emulated/{user}/Android/obb/{package}')]
                manifest['directories']=[]
                for label,remote in directories:
                    state=self.directory_state(serial,mode,remote)
                    manifest['directories'].append(dict(kind=label,path=remote,state=state))
                    if state=='MISSING':
                        if label=='private-ce' and self.directory_state(serial,mode,f'/data/user_de/{user}/{package}')!='READABLE':
                            raise DeviceError('Каталоги данных недоступны. Разблокируйте профиль приставки.')
                        continue
                    notify('Копирование данных: '+label)
                    target=staging/(label+'.tar');self.archive(serial,mode,remote,target)
                    manifest['files'].append(dict(name=target.name,kind=label,sha256=updater.sha256(target)))
                manifest['data_status']='saved'
            if manager.device_info(serial)['user']!=user or manager.version(serial,package,user,by_name)!=version:
                raise DeviceError('Профиль или версия приложения изменились во время копирования. Копия не сохранена.')
            manifest_path=staging/'manifest.json'
            with manifest_path.open('w',encoding='utf-8') as f:
                json.dump(manifest,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            destination=root/name
            # Rename the whole completed bundle; no successful manifest for partial snapshots.
            os.replace(staging,destination)
        if manifest['data_status']=='saved':return 'APK + данные сохранены: '+str(destination)
        return 'Только APK (данные не скопированы): '+str(destination)
