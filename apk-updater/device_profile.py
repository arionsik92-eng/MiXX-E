"""Read-only preflight. Profiles express observed TV features and available root."""
from datetime import datetime
import json
from pathlib import Path
import re
from adb_manager import DeviceError

PROFILES={
    'AOSP':dict(family='AOSP',data_mode='apk-only'),
    'AOSP-ROOT':dict(family='AOSP',data_mode='apk-and-data'),
    'ATV':dict(family='ATV',data_mode='apk-only'),
    'ATV-ROOT':dict(family='ATV',data_mode='apk-and-data'),
}


def inspect(manager,serial):
    device=manager.device_info(serial)
    raw=manager.shell(serial,'pm','list','features')
    features={line.strip()[8:].split('=')[0] for line in raw.splitlines() if line.strip().startswith('feature:')}
    if not features:raise DeviceError('Не удалось прочитать возможности Android. Профиль не выбран; настройка остановлена.')
    characteristics=manager.shell(serial,'getprop','ro.build.characteristics').strip()
    fingerprint=manager.shell(serial,'getprop','ro.build.fingerprint').strip()
    # TV feature means TV software capabilities, not Google certification.
    family='ATV' if 'android.software.leanback' in features else 'AOSP'
    shell_id=manager.shell(serial,'id')
    if not re.search(r'\buid=\d+',shell_id):raise DeviceError('Не удалось определить права ADB. Повторите проверку.')
    mode='apk-only';root_note='Root для ADB не предоставлен'
    if re.search(r'\buid=0\b',shell_id):mode='adbd-root';root_note='Подтверждён uid=0 через ADB'
    else:
        try:
            response=manager.run(['-s',serial,'shell','su','-c','id'],timeout=12)
            if re.search(r'\buid=0\b',response):mode='su-root';root_note='Подтверждён uid=0 через su'
            else:root_note='su не предоставил uid=0; выбран режим только APK'
        except DeviceError as exc:root_note='Root недоступен или не разрешён: '+str(exc)
    after=manager.device_info(serial)
    if any(after[key]!=device[key] for key in ('user','sdk','abis','model')):
        raise DeviceError('Устройство или профиль Android изменился во время проверки. Повторите настройку.')
    profile=family+('-ROOT' if mode!='apk-only' else '')
    return dict(**device,profile=profile,root_mode=mode,data_mode=PROFILES[profile]['data_mode'],
                root_note=root_note,characteristics=characteristics,fingerprint=fingerprint,
                features=sorted(features),checked_at=datetime.now().astimezone().isoformat(timespec='seconds'),
                classification_note='По объявленным возможностям Android; сертификация Google не проверяется.',
                restore_note='Root разрешает работу с данными приложений; совместимость копии, ключи и авторизация требуют отдельной проверки.')


def save(root,report):
    folder=Path(root)/'logs';folder.mkdir(parents=True,exist_ok=True)
    with (folder/'device-profiles.jsonl').open('a',encoding='utf-8') as handle:
        handle.write(json.dumps(report,ensure_ascii=False)+'\n')
