"""Installed-app inventory and transactional local catalog management."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
import updater
from adb_manager import DeviceError
from backup_manager import valid_package


def packages(output):
    result=set()
    for line in output.splitlines():
        if not line.strip():continue
        if not line.startswith('package:'):raise DeviceError('Не удалось прочитать список приложений: '+line[:200])
        package=line[8:].strip()
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*',package):raise DeviceError('Некорректное имя пакета в ответе Android.')
        result.add(package)
    return result


def inventory(manager,serial):
    device=manager.device_info(serial);user=device['user']
    all_apps=packages(manager.shell(serial,'pm','list','packages','--user',user))
    system=packages(manager.shell(serial,'pm','list','packages','-s','--user',user))
    versions={}
    output=manager.shell(serial,'dumpsys','package')
    current=None
    for line in output.splitlines():
        # After "Hidden system packages:" Android lists old factory versions of updated system apps.
        if line.strip().startswith('Hidden system packages'):break
        match=re.match(r'^\s*Package \[([^\]]+)\]',line)
        if match:current=match.group(1)
        elif current:
            version=re.search(r'\bversionName=(\S+)',line)
            if version:versions.setdefault(current,version.group(1));current=None
    if manager.device_info(serial)['user']!=user:raise DeviceError('Профиль приставки изменился. Повторите сканирование.')
    return dict(device=device,apps=[dict(package=p,system=p in system,version=versions.get(p,'—')) for p in sorted(all_apps)])


def uninstall(manager,serial,package,user,allow_system=False):
    if package=='android':raise DeviceError('Удаление Android framework заблокировано.')
    valid_package(package)
    if manager.device_info(serial)['user']!=str(user):raise DeviceError('Профиль изменился. Повторите сканирование.')
    system=packages(manager.shell(serial,'pm','list','packages','-s','--user',str(user)))
    if package in system and not allow_system:raise DeviceError('Системное приложение: требуется отдельное разрешение в окне удаления.')
    if package in {'android','com.android.systemui','com.android.settings','com.android.shell','com.android.permissioncontroller','com.google.android.permissioncontroller','com.android.packageinstaller','com.google.android.packageinstaller'}:
        raise DeviceError('Удаление этого базового компонента заблокировано.')
    existing=packages(manager.shell(serial,'pm','list','packages','--user',str(user)))
    if package not in existing:return 'Уже отсутствует в этом профиле'
    result=manager.run(['-s',serial,'shell','pm','uninstall','--user',str(user),package],timeout=120)
    if not re.search(r'^Success\s*$',result,re.M):raise DeviceError(result or 'Удаление не подтверждено Android.')
    remaining=packages(manager.shell(serial,'pm','list','packages','--user',str(user)))
    if package in remaining:raise DeviceError('Android сообщил об успехе, но пакет остался установленным.')
    return 'Удалено из профиля '+str(user)


class Catalog:
    def __init__(self,config_path):self.path=Path(config_path)

    def inspect(self,apk,version_from_name=False):
        # The package is unknown before parsing, so an APK without versionCode is always accepted here;
        # info['by_name'] tells add() that the version was taken from versionName.
        cfg=updater.load_config(self.path)
        info=updater.inspect_apk(Path(apk),updater.sdk_tools(cfg),True)
        info['by_name']=bool(info.get('by_name'))
        if info['abis'] and 'armeabi-v7a' not in info['abis']:raise DeviceError('Этот каталог настроен для ARM32. APK не поддерживает armeabi-v7a.')
        info['sha256']=updater.sha256(Path(apk))
        return info

    def write(self,cfg):
        fd,name=tempfile.mkstemp(prefix='.config-',suffix='.json',dir=self.path.parent);temp=Path(name)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                json.dump(cfg,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            updater.load_config(temp)
            history=self.path.parent/'config-history';history.mkdir(exist_ok=True)
            updater.atomic_copy(self.path,history/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]+'.json'))
            os.replace(temp,self.path)
        finally:temp.unlink(missing_ok=True)

    def add(self,apk,title,expected_hash,version_from_name=False):
        initial=updater.load_config(self.path);root=Path(initial['output_dir']);root.mkdir(parents=True,exist_ok=True)
        with updater.single_instance(root):
            cfg=updater.load_config(self.path)
            with tempfile.TemporaryDirectory(prefix='.catalog-',dir=root) as folder:
                snapshot=Path(folder)/'new.apk';shutil.copyfile(apk,snapshot)
                if updater.sha256(snapshot)!=expected_hash:raise DeviceError('APK изменился после просмотра. Выберите файл заново.')
                info=self.inspect(snapshot,version_from_name)
                found=next((s for s in cfg['sources'] if s.get('package')==info['package']),None)
                if found:
                    if sorted(found.get('certificate_sha256',[]))!=info['certificates']:raise DeviceError('Подпись отличается от сертификата приложения в каталоге.')
                    if info['by_name'] and not found.get('version_from_name'):
                        raise DeviceError('В APK нет versionCode, а у приложения в каталоге не включено чтение версии из имени (version_from_name).')
                    source=found
                else:
                    ident='local-'+hashlib.sha256(info['package'].encode()).hexdigest()[:16]
                    if any(s['id']==ident for s in cfg['sources']):raise DeviceError('Конфликт идентификатора каталога.')
                    source=dict(id=ident,type='local',package=info['package'],certificate_sha256=info['certificates'],required_abi='armeabi-v7a',enabled=True)
                    if info['by_name'] or version_from_name:source['version_from_name']=True
                    cfg['sources'].append(source)
                source['display_name']=title.strip() or info['package']
                if source['type']=='local':source['auto_discover']=True
                source['enabled']=True;source.pop('disabled_reason',None)
                current=root/'current'/(source['id']+'.apk');current.parent.mkdir(exist_ok=True)
                old_backup=None
                if current.exists():
                    by_name=bool(source.get('version_from_name'))
                    old=updater.inspect_apk(current,updater.sdk_tools(cfg),by_name);updater.validate_identity(old,source)
                    if old['version_code']>info['version_code']:raise DeviceError('В каталоге уже более новая версия.')
                    if old['version_code']==info['version_code'] and updater.sha256(current)!=info['sha256']:raise DeviceError('APK изменён без увеличения versionCode.')
                    archive=root/'archive'/source['id'];archive.mkdir(parents=True,exist_ok=True)
                    old_backup=archive/(str(old['version_code'])+'-'+updater.sha256(current)+'.apk');updater.atomic_copy(current,old_backup)
                updater.atomic_copy(snapshot,current)
                try:self.write(cfg)
                except Exception:
                    if old_backup:updater.atomic_copy(old_backup,current)
                    else:current.unlink(missing_ok=True)
                    raise
                return source['id']

    def discover(self,ident):
        import source_finder
        cfg=updater.load_config(self.path)
        source=next(s for s in cfg['sources'] if s['id']==ident)
        if source['type']!='local':return 'Существующий источник обновлений сохранён.'
        try:match,note=source_finder.find(source,cfg)
        except Exception as exc:
            match=None;note='Поиск пока не завершён; повторится каждый час. '+str(exc)
        with updater.single_instance(Path(cfg['output_dir'])):
            latest=updater.load_config(self.path)
            current=next((s for s in latest['sources'] if s['id']==ident),None)
            if current is None or current['type']!='local' or not current.get('enabled',True):return 'Каталог изменился; результат поиска не применён.'
            if current['package']!=source['package'] or current['certificate_sha256']!=source['certificate_sha256']:return 'Подпись в каталоге изменилась; повторите добавление.'
            if match:current.update(match)
            current['discovery_note']=note;self.write(latest)
        return note

    def remove(self,ids):
        initial=updater.load_config(self.path);root=Path(initial['output_dir'])
        with updater.single_instance(root):
            cfg=updater.load_config(self.path);selected=[s for s in cfg['sources'] if s['id'] in set(ids)]
            if not selected:raise DeviceError('Выбранные приложения уже отсутствуют в каталоге.')
            for source in selected:
                current=root/'current'/(source['id']+'.apk')
                if current.exists():
                    archive=root/'archive'/'catalog-removed'/source['id'];archive.mkdir(parents=True,exist_ok=True)
                    updater.atomic_copy(current,archive/(updater.sha256(current)+'.apk'))
            cfg['sources']=[s for s in cfg['sources'] if s['id'] not in set(ids)]
            self.write(cfg)
            # Preserve APKs in current too: catalog removal is reversible and does not delete data.
            return len(selected)
