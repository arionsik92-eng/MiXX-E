"""Bounded LAN discovery and independent per-device queues."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import ipaddress
import json
import logging
import re
import socket
import struct
import subprocess
import threading
from adb_manager import DeviceError, endpoint


def local_networks():
    command = 'Get-NetIPAddress -AddressFamily IPv4 | Select-Object IPAddress,PrefixLength | ConvertTo-Json -Compress'
    result = subprocess.run(['powershell.exe','-NoProfile','-Command',command],capture_output=True,text=True,timeout=15,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode:
        raise DeviceError('Не удалось определить сеть. Введите подсеть вручную, например 192.168.1.0/24.')
    rows = json.loads(result.stdout or '[]')
    if isinstance(rows,dict):rows=[rows]
    networks=[]
    for row in rows:
        address=ipaddress.ip_address(row['IPAddress'])
        if not private_ip(address):continue
        prefix=max(int(row['PrefixLength']),24)
        network=str(ipaddress.ip_network(f'{address}/{prefix}',strict=False))
        if network not in networks:networks.append(network)
    return networks


def private_ip(address):
    return any(address in ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))


def scan_network(value):
    try:network=ipaddress.IPv4Network(value,strict=False)
    except ValueError:raise DeviceError('Введите подсеть, например 192.168.1.0/24.') from None
    if network.num_addresses>1024 or not private_ip(network.network_address) or not private_ip(network.broadcast_address):
        raise DeviceError('Поиск ограничен локальной подсетью до 1024 адресов (от /22).')
    return network


def mdns_endpoints(output, network):
    connect=set();pair=set()
    for line in output.splitlines():
        fields=line.split()
        if len(fields)<3:continue
        service=fields[-2];address=fields[-1]
        try:
            address=endpoint(address)
            if ipaddress.ip_address(address.rsplit(':',1)[0]) not in network:continue
        except (DeviceError,ValueError):continue
        if '_adb-tls-pairing._tcp' in service:pair.add(address)
        elif '_adb-tls-connect._tcp' in service or service.startswith('_adb._tcp'):connect.add(address)
    return connect,pair


def discover(manager, network_text, cancel=None, notify=lambda text:None):
    cancel=cancel or threading.Event();network=scan_network(network_text)
    warnings=[]
    try:advertised,pairing=mdns_endpoints(manager.run(['mdns','services'],timeout=12),network)
    except Exception as e:advertised,pairing=set(),set();warnings.append(str(e))
    def probe(target):
        address,port=target
        if cancel.is_set():return None
        try:
            with socket.create_connection((str(address),port),timeout=0.7) as connection:
                # TCP acceptance alone can be a VPN/proxy, not an Android device.
                payload=b'host::\x00';command=int.from_bytes(b'CNXN','little')
                connection.sendall(struct.pack('<6I',command,0x01000000,4096,len(payload),sum(payload),command^0xffffffff)+payload)
                header=b''
                while len(header)<24:
                    block=connection.recv(24-len(header))
                    if not block:return None
                    header+=block
                response,_,_,length,_,magic=struct.unpack('<6I',header)
                if response in (int.from_bytes(b'AUTH','little'),int.from_bytes(b'STLS','little'),command) and magic==response^0xffffffff and length<=1048576:
                    return f'{address}:{port}'
        except OSError:return None
    notify(f'Поиск ADB в {network}: порты 5555, 3222 и mDNS…')
    with ThreadPoolExecutor(max_workers=32) as pool:
        targets=((address,port) for address in network.hosts() for port in (5555,3222))
        candidates={value for value in pool.map(probe,targets) if value}
    candidates |= advertised
    def connect(address):
        if cancel.is_set():return
        try:manager.connect(address)
        except Exception as e:notify(f'{address}: {e}')
    ordered=sorted(advertised)+sorted(candidates-advertised)
    with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(connect,ordered))
    result=dict(devices=manager.devices(),pairing=sorted(pairing),warnings=warnings,network=str(network))
    logging.info('Поиск сети %s: кандидаты=%s, устройства=%s',network,sorted(candidates),result['devices'])
    return result


def discover_current(manager, selected, automatic, cancel=None, notify=lambda text:None):
    """Refresh a previously automatic scope; preserve an explicitly typed subnet."""
    if automatic:
        networks=local_networks()
        if not networks:raise DeviceError('Активная локальная сеть не найдена. Подключитесь к Wi-Fi или укажите подсеть вручную.')
        if selected not in networks:
            selected=networks[0]
            notify('Сеть изменилась. Поиск в '+selected)
    return discover(manager,selected,cancel,notify)


def run_fleet(serials, sources, operation, cancel, emit, workers=3, completed=None, device_sources=None):
    """Parallel devices, strictly sequential apps on each device; no implicit targets."""
    targets=list(dict.fromkeys(serials));results=[]
    if not targets:raise DeviceError('Отметьте хотя бы одну приставку.')
    def device_queue(serial):
        entries=[]
        for source in (device_sources.get(serial, sources) if device_sources is not None else sources):
            if cancel.is_set():break
            ident=source['id'];emit(serial,ident,'Выполняется…')
            try:
                message=operation(serial,source,lambda text:emit(serial,ident,text))
                entry=dict(device=serial,app=ident,status='ok',message=message)
            except Exception as e:
                entry=dict(device=serial,app=ident,status='error',message=str(e))
            emit(serial,ident,entry['message']);entries.append(entry)
            if completed:completed(entry)
        return entries
    with ThreadPoolExecutor(max_workers=max(1,min(workers,3))) as pool:
        futures=[pool.submit(device_queue,target) for target in targets]
        for future in as_completed(futures):results.extend(future.result())
    return results
