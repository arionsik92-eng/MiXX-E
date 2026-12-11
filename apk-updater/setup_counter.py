"""Append-only history of successful device setup jobs."""
import json
import os
import re
from pathlib import Path
from datetime import datetime


def total(root):
    path=Path(root)/'setup-history.jsonl'
    if not path.exists():return 0
    count=0
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            if json.loads(line).get('device'):count+=1
        except ValueError:pass
    return count


def device_details(manager,serial):
    result={'model':'Недоступна','mac_addresses':{},'metadata_errors':[]}
    try:result['model']=manager.shell(serial,'getprop','ro.product.model').strip() or 'Недоступна'
    except Exception as exc:result['metadata_errors'].append(str(exc))
    try:
        output=manager.shell(serial,'ip','link','show')
        interface=None
        for line in output.splitlines():
            match=re.match(r'^\d+:\s+([^:@\s]+)(?:@[^:]+)?:',line)
            if match:interface=match[1]
            address=re.search(r'link/ether\s+([0-9a-fA-F:]{17})\b',line)
            if address and interface and re.fullmatch(r'(?:eth|wlan|en|wl)[\w.-]*',interface):
                mac=address[1].lower()
                if mac not in ('00:00:00:00:00:00','02:00:00:00:00:00','ff:ff:ff:ff:ff:ff'):
                    result['mac_addresses'][interface]=mac
    except Exception as exc:result['metadata_errors'].append(str(exc))
    return result


def history(root):
    path=Path(root)/'setup-history.jsonl'
    if not path.exists():return []
    rows=[]
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            row=json.loads(line)
            if isinstance(row,dict) and row.get('device'):rows.append(row)
        except ValueError:pass
    return rows


def record(root,results,ids,details=None,comments=None):
    devices={r['device'] for r in results};added=0
    if not ids:return total(root)
    with (Path(root)/'setup-history.jsonl').open('a',encoding='utf-8') as handle:
        for serial in sorted(devices):
            expected=set(ids.get(serial,[]) if isinstance(ids,dict) else ids)
            if not expected:continue
            rows=[r for r in results if r['device']==serial]
            if {r['app'] for r in rows}!=expected or any(r['status']!='ok' for r in rows):continue
            entry=dict(device=serial,apps=sorted(expected),completed_at=datetime.now().astimezone().isoformat(),
                       **(details or {}).get(serial,{}),comment=(comments or {}).get(serial,''))
            handle.write(json.dumps(entry,ensure_ascii=False)+'\n');added+=1
        handle.flush();os.fsync(handle.fileno())
    return total(root)
