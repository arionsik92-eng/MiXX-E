"""Device-scoped inventory and installation progress."""
import re
import tkinter as tk
from tkinter import ttk
import admin_ui
import app_admin
import device_gallery
import device_profile


def information(manager,serial,include_profile=False):
    inventory=app_admin.inventory(manager,serial);extra={}
    for key,args in [('android',('getprop','ro.build.version.release')),('ram',('cat','/proc/meminfo')),('storage',('df','-k','/data'))]:
        try:extra[key]=manager.shell(serial,*args)
        except Exception:extra[key]=''
    match=re.search(r'^MemTotal:\s+(\d+)\s+kB',extra['ram'],re.M)
    ram=f'{int(match[1])/1024/1024:.1f} ГБ' if match else 'недоступна'
    storage='недоступно'
    for line in extra['storage'].splitlines()[1:]:
        fields=line.split()
        if len(fields)>=6 and all(v.isdigit() for v in fields[1:4]):
            storage=f'{int(fields[1])/1024/1024:.1f} ГБ, свободно {int(fields[3])/1024/1024:.1f} ГБ';break
    details=dict(android=extra['android'].strip() or '—',ram=ram,storage=storage)
    if include_profile:
        try:
            profile=device_profile.inspect(manager,serial)
            details['profile']=profile['profile'];details['root']='Root' if profile['root_mode']!='apk-only' else 'NO-Root (доступ не предоставлен)'
        except Exception as exc:details.update(profile='Не определён',root='Не проверен',profile_error=str(exc))
    return inventory,details


class DeviceTab(ttk.Frame):
    def __init__(self,app,parent,device,base,names):
        super().__init__(parent);self.app=app;self.serial=device['serial'];self.finished_count=0;self.failures=0;self.total=0
        header=ttk.Frame(self);header.pack(fill='x',padx=10,pady=6)
        self.photo=device_gallery.DevicePhoto(header,base/'device-gallery',size=(240,145));self.photo.pack(pady=(0,8));self.photo.show(device)
        self.info=tk.StringVar(value=device['model']+' · '+self.serial+'\nЧтение сведений…')
        ttk.Label(header,textvariable=self.info,wraplength=370,justify='left').pack(anchor='w',padx=10)
        actions=ttk.Frame(self);actions.pack(fill='x',padx=10,pady=4)
        for family in ('AOSP','ATV'):
            app.button(actions,family,lambda f=family:app.selected_task(True,True,[self.serial],f,self)).pack(side='left',padx=4)
        self.stop=ttk.Button(actions,text='Остановить',command=app.stop_queue,state='disabled');self.stop.pack(side='right')
        self.progress=ttk.Progressbar(self,maximum=100,mode='determinate');self.progress.pack(fill='x',padx=14,pady=4)
        self.progress_text=tk.StringVar(value='0% · Выберите набор для установки')
        ttk.Label(self,textvariable=self.progress_text,wraplength=370).pack(anchor='w',padx=14)
        self.inventory=admin_ui.InstalledPanel(app,self,names,target_serial=self.serial,compact=True);self.inventory.pack(fill='both',expand=True)
        self.inventory.filter.set('Пользовательские')
        self.inventory.refresh_button.configure(text='Обновить',command=self.scan)
        self.after(200,self.initial_scan)

    def initial_scan(self):
        if self.app.busy:self.after(500,self.initial_scan)
        else:self.scan()

    def scan(self):
        if self.app.busy:return
        panel=self.inventory;panel.serial=self.serial;panel.user=None;panel.rows=[];panel.checked.clear();panel.render()
        panel.target.set('Приложения на '+self.serial)
        panel.names={s['package']:s.get('display_name',panel.names.get(s['id'],s['id'])) for s in self.app.sources.values() if s.get('package')}
        panel.status.set('Автоматическое сканирование…')
        def loaded(result):
            inventory,extra=result;device=inventory['device'];panel.loaded(inventory)
            self.info.set(f"{device['model']}\n{self.serial}\nAndroid {extra['android']} · API {device['sdk']}\nОЗУ: {extra['ram']}\nХранилище: {extra['storage']}\nПрофиль: {extra.get('profile','Не определён')}\nПрава: {extra.get('root','Не проверены')}")
            if extra.get('profile_error'):panel.status.set('Профиль не определён: '+extra['profile_error'])
            self.photo.show(device)
        panel.job(lambda:information(self.app.manager,self.serial,True),loaded)

    def begin(self,total):
        self.stop.configure(state='normal')
        self.total=total;self.finished_count=0;self.failures=0;self.progress['value']=0
        self.progress_text.set(f'0% · Подготовка набора из {total} приложений')

    def completed(self,result):
        self.finished_count+=1;self.failures+=result['status']!='ok'
        percent=round(100*self.finished_count/max(1,self.total));self.progress['value']=percent
        self.progress_text.set(f'{percent}% · Обработано {self.finished_count}/{self.total} · ошибок {self.failures} · {result["message"]}')

    def finish(self,results):
        self.stop.configure(state='disabled')
        if self.app.cancel.is_set():self.progress_text.set(self.progress_text.get()+' · Остановлено')
        elif self.failures:self.progress_text.set(self.progress_text.get()+' · Завершено с ошибками')
        else:self.progress_text.set(self.progress_text.get()+' · Готово')
        self.after(200,self.scan)

    def error(self,message):
        self.stop.configure(state='disabled');self.progress_text.set('Настройка не завершена: '+message)
