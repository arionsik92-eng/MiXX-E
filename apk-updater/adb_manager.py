"""ADB operations for MiXX-E. No device is chosen implicitly."""
import ipaddress
import re
import subprocess
import tempfile
import shutil
from pathlib import Path
import updater


class DeviceError(Exception):
    pass


def endpoint(value):
    value = value.strip()
    if ':' not in value:
        value += ':5555'
    host, port = value.rsplit(':', 1)
    try:
        ipaddress.IPv4Address(host)
        number = int(port)
        if not 1 <= number <= 65535:
            raise ValueError()
    except ValueError:
        raise DeviceError('Введите IPv4-адрес и порт, например 192.168.1.50:5555') from None
    return f'{host}:{number}'


def parse_devices(output):
    devices = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ('device', 'offline', 'unauthorized', 'recovery', 'sideload', 'bootloader'):
            model = next((p[6:] for p in parts[2:] if p.startswith('model:')), parts[0])
            devices.append(dict(serial=parts[0], state=parts[1], model=model.replace('_', ' ')))
    return devices


def installed_version(output, by_name=False):
    if by_name:
        # APK without versionCode (Filmix UHD): Android reports versionCode=0, compare versionName instead.
        match = re.search(r'\bversionName=(\S+)', output)
        value = updater.name_version(match.group(1)) if match else None
        if value is None:
            raise DeviceError('Не удалось прочитать установленную версию. Установка остановлена.')
        return value
    match = re.search(r'\bversionCode=(\d+)\b', output)
    if not match:
        raise DeviceError('Не удалось прочитать установленную версию. Установка остановлена.')
    version = int(match.group(1))
    major = re.search(r'\bversionCodeMajor=(\d+)\b', output)
    if major:
        version += int(major.group(1)) << 32
    return version


def friendly_error(text):
    if any(marker in text.lower() for marker in ('10061','connection refused','actively refused','отверг запрос')):
        return ('Подключение ADB отклонено на указанном адресе и порту. '
                'Включите на приставке отладку по сети / ADB. Если используется беспроводная отладка, '
                'выполните сопряжение по коду и подключитесь к порту подключения, указанному на экране ТВ. '
                'Порт сопряжения и порт подключения могут отличаться.\n\nОтвет ADB: '+text)
    messages = {
        'INSTALL_FAILED_UPDATE_INCOMPATIBLE': 'Подпись установленного приложения отличается. Автоматическое удаление запрещено.',
        'INSTALL_FAILED_VERSION_DOWNGRADE': 'На приставке установлена более новая версия.',
        'INSTALL_FAILED_INSUFFICIENT_STORAGE': 'На приставке недостаточно свободного места.',
        'INSTALL_FAILED_NO_MATCHING_ABIS': 'APK не подходит для процессора приставки.',
        'INSTALL_FAILED_OLDER_SDK': 'Для APK нужна более новая версия Android.',
        'INSTALL_FAILED_USER_RESTRICTED': 'Приставка запретила установку. Проверьте разрешение установки через USB/ADB.',
        'unauthorized': 'На экране приставки подтвердите разрешение отладки для этого компьютера.',
        'offline': 'Приставка недоступна. Проверьте кабель или сеть и подключитесь заново.',
        'device not found': 'Подключение к выбранной приставке потеряно.',
    }
    for key, message in messages.items():
        if key in text:
            return message
    return text.strip()[-1200:] or 'ADB не вернул результат.'


class Manager:
    def __init__(self, config, adb=None):
        self.config = config
        self.adb = Path(adb or config.get('adb_path') or Path(config['build_tools_dir']).parent.parent / 'platform-tools' / 'adb.exe')
        self.tools = updater.sdk_tools(config)

    def run(self, args, timeout=40, input_text=None):
        if not self.adb.is_file():
            raise DeviceError('Не найден adb.exe. Укажите его кнопкой «Путь к ADB».')
        try:
            result = subprocess.run([str(self.adb), *args], capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=timeout, input=input_text,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise DeviceError('ADB не ответил вовремя. Если шла установка, проверьте её результат кнопкой «Проверить на приставке».') from None
        text = result.stdout + '\n' + result.stderr
        if result.returncode:
            raise DeviceError(friendly_error(text))
        return text.strip()

    def devices(self):
        return parse_devices(self.run(['devices', '-l']))

    def connect(self, address):
        output = self.run(['connect', endpoint(address)])
        if 'connected to' not in output:
            raise DeviceError(friendly_error(output))
        return output

    def pair(self, address, code):
        if not re.fullmatch(r'\d{6}', code.strip()):
            raise DeviceError('Код сопряжения должен содержать 6 цифр.')
        output = self.run(['pair', endpoint(address)], input_text=code.strip() + '\n')
        if 'Successfully paired' not in output:
            raise DeviceError(friendly_error(output))
        return 'Сопряжение выполнено. Теперь укажите порт подключения и нажмите «Подключить». '

    def shell(self, serial, *args):
        if not serial:
            raise DeviceError('Сначала выберите приставку.')
        return self.run(['-s', serial, 'shell', *args])

    def device_info(self, serial):
        devices = {d['serial']: d for d in self.devices()}
        if serial not in devices:
            raise DeviceError('Выбранная приставка не найдена.')
        if devices[serial]['state'] != 'device':
            raise DeviceError(friendly_error(devices[serial]['state']))
        sdk = self.shell(serial, 'getprop', 'ro.build.version.sdk').strip()
        abis = self.shell(serial, 'getprop', 'ro.product.cpu.abilist').strip()
        if not abis:
            abis = self.shell(serial, 'getprop', 'ro.product.cpu.abi').strip()
        user = self.shell(serial, 'am', 'get-current-user').strip()
        if not sdk.isdigit() or not user.isdigit() or not abis:
            raise DeviceError('Не удалось определить Android, архитектуру или текущий профиль приставки.')
        return dict(serial=serial, sdk=int(sdk), abis=abis.split(','), user=user, model=devices[serial]['model'])

    def version(self, serial, package, user, by_name=False):
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+', package):
            raise DeviceError('Некорректное имя пакета.')
        packages = self.shell(serial, 'pm', 'list', 'packages', '--user', user, package)
        lines = [line.strip() for line in packages.splitlines() if line.strip()]
        if any(not line.startswith('package:') for line in lines):
            raise DeviceError('Не удалось определить наличие приложения: ' + packages[:300])
        if 'package:' + package not in lines:
            return None
        return installed_version(self.shell(serial, 'dumpsys', 'package', package), by_name)

    def metadata(self, path, source):
        by_name = bool(source.get('version_from_name'))
        info = updater.inspect_apk(path, self.tools, by_name) if by_name else updater.inspect_apk(path, self.tools)
        updater.validate_identity(info, source)
        badging = updater.badging(self.tools[1], path)
        match = re.search(r"^sdkVersion:'(\d+)'", badging, re.M)
        info['min_sdk'] = int(match.group(1)) if match else 1
        # Compare by versionName on the device only when this APK really has no versionCode.
        code = re.search(r"^package:.*\bversionCode='(\d+)'", badging, re.M)
        info['by_name'] = by_name and not code
        return info

    def install(self, serial, source, notify=lambda message: None, apk_path=None):
        root = Path(self.config['output_dir'])
        path = Path(apk_path) if apk_path else root / 'current' / (source['id'] + '.apk')
        if not source.get('enabled', True):
            raise DeviceError(source.get('disabled_reason', 'Приложение отключено.'))
        if not path.is_file():
            raise DeviceError('APK ещё не скачан в папку current.')
        staging = root / 'install-staging'
        staging.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='apk-', dir=staging) as folder:
            snapshot = Path(folder) / 'install.apk'
            shutil.copyfile(path, snapshot)
            notify('Проверка подписи APK…')
            info = self.metadata(snapshot, source)
            device = self.device_info(serial)
            if info['min_sdk'] > device['sdk']:
                raise DeviceError(f"Нужен Android API {info['min_sdk']}; у приставки API {device['sdk']}.")
            if info['abis'] and not set(info['abis']).intersection(device['abis']):
                raise DeviceError('Архитектура APK не поддерживается приставкой.')
            by_name = bool(info.get('by_name', source.get('version_from_name')))
            previous = self.version(serial, info['package'], device['user'], by_name)
            if previous is not None and previous > info['version_code']:
                raise DeviceError('На приставке установлена более новая версия. Откат заблокирован.')
            if previous == info['version_code']:
                return 'Уже установлена эта версия'
            notify('Установка…')
            result = self.run(['-s', serial, 'install', '-r', '--user', device['user'], str(snapshot)], timeout=300)
            if not re.search(r'^Success\s*$', result, re.M):
                raise DeviceError(friendly_error(result))
            notify('Проверка результата…')
            after = self.device_info(serial)
            if after['user'] != device['user']:
                raise DeviceError('Профиль на приставке изменился. Проверьте результат вручную.')
            actual = self.version(serial, info['package'], device['user'], by_name)
            if actual != info['version_code']:
                raise DeviceError('ADB сообщил об успехе, но установленная версия не подтверждена.')
            return f"Установлено и проверено: {info['version_name']}"
