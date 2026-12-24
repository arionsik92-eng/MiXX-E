"""Simple device-first screen; existing services perform all operations."""
import tkinter as tk
from tkinter import ttk
from PIL import Image,ImageTk
import app_cards,device_gallery,device_tab,admin_ui,fleet

class DeviceRing(tk.Canvas):
    def __init__(self,parent,base):
        super().__init__(parent,width=240,height=240,bg=app_cards.BG,highlightthickness=0)
        self.base=base;self.model='';self.value=0;self.large=False;self.photo=None
    def show(self,model,large=False,value=0):
        self.model=model;self.large=large;self.value=max(0,min(100,value));self.draw()
    def draw(self):
        size=300 if self.large else 210;self.configure(width=size,height=size);self.delete('all')
        self.create_oval(12,12,size-12,size-12,outline=app_cards.LINE,width=7)
        if self.value:self.create_arc(12,12,size-12,size-12,start=90,extent=-359.9*self.value/100,style='arc',outline=app_cards.GREEN,width=7)
        path=device_gallery.find(self.model,self.base/'device-gallery')
        if path:
            with Image.open(path) as im:
                im=im.convert('RGBA');im.thumbnail((size-70,size-95),Image.Resampling.LANCZOS);self.photo=ImageTk.PhotoImage(im)
            self.create_image(size/2,size/2-8,image=self.photo)
        else:
            self.create_rectangle(size*.26,size*.34,size*.74,size*.58,fill='#172514',outline=app_cards.GREEN,width=2)
            self.create_text(size/2,size*.46,text='MiXX-E',fill=app_cards.GREEN,font=('Segoe UI',14,'bold'))
        if self.large:self.create_text(size/2,size-42,text=f'{self.value}%',fill=app_cards.GREEN,font=('Segoe UI',15,'bold'))

class SimpleDevice(ttk.Frame):
    simple_flow=True
    def __init__(self,parent,app,device,base,names):
        super().__init__(parent);self.app=app;self.serial=device['serial'];self.device=device;self.total=0;self.finished_count=0;self.failures=0
        self.summary=tk.StringVar(value=device['model']+' · '+self.serial)
        ttk.Label(self,textvariable=self.summary,font=('Segoe UI',15,'bold')).pack(pady=(5,0))
        self.ring=DeviceRing(self,base);self.ring.pack();self.ring.show(device['model'])
        self.progress_text=tk.StringVar(value='Читаем установленные приложения…')
        ttk.Label(self,textvariable=self.progress_text,wraplength=800).pack(pady=4)
        self.inventory=admin_ui.InstalledPanel(app,self,names,target_serial=self.serial,compact=True)
        self.inventory.pack(fill='both',expand=True)
        self.inventory.remove_button.pack_forget();self.inventory.refresh_button.pack_forget()
        self.actions=ttk.Frame(self);self.actions.pack(pady=10)
        app.button(self.actions,'Удалить выбранные',self.inventory.remove).pack(side='left',padx=6)
        app.button(self.actions,'Настроить',self.configure_device,style='Accent.TButton').pack(side='left',padx=6)
        self.stop=ttk.Button(self.actions,text='Остановить',command=app.stop_queue)
        self.after(100,self.initial_scan)
    def initial_scan(self):
        if self.app.busy:self.after(200,self.initial_scan)
        else:self.scan()
    def scan(self):
        if self.app.busy:return
        panel=self.inventory;panel.serial=self.serial
        panel.names={s['package']:s.get('display_name',s['id']) for s in self.app.sources.values() if s.get('package')}
        def loaded(result):
            inventory,details=result;panel.loaded(inventory)
            if not self.finished_count:self.progress_text.set('Выберите приложения для удаления или нажмите «Настроить».')
            panel.target.set('Установленные приложения')
        panel.job(lambda:device_tab.information(self.app.manager,self.serial,False),loaded)
    def configure_device(self):self.app.selected_task(True,True,[self.serial],None,self)
    def begin(self,total):
        self.total=total;self.finished_count=0;self.failures=0
        self.inventory.pack_forget();self.ring.show(self.device['model'],True,0)
        self.progress_text.set('Проверяем приставку и подбираем приложения…');self.stop.pack(side='left',padx=6)
    def set_total(self,total):self.total=total
    def completed(self,result):
        self.finished_count+=1;self.failures+=result['status']!='ok'
        percent=round(100*self.finished_count/max(1,self.total))
        self.ring.show(self.device['model'],True,percent)
        self.progress_text.set(f'Обработано {self.finished_count} из {self.total} · '+result['message'])
    def finish(self,results):
        self.stop.pack_forget()
        if self.app.cancel.is_set():text='Остановлено'
        elif self.failures:text=f'Завершено с замечаниями: {self.failures}. Подробности — в результатах.'
        else:text='Настройка завершена'
        self.progress_text.set(text)
        self.inventory.pack(fill='both',expand=True,before=self.actions)
        self.after(200,self.initial_scan)
    def error(self,message):
        self.stop.pack_forget();self.progress_text.set('Не удалось настроить: '+message)
        self.inventory.pack(fill='both',expand=True,before=self.actions)

class SimpleScreen(ttk.Frame):
    def __init__(self,app,base,names):
        self.advanced_widgets=list(app.winfo_children())
        super().__init__(app,padding=20);self.app=app;self.base=base;self.names=names;self.panels={};self.selected=None
        for widget in self.advanced_widgets:widget.pack_forget()
        self.pack(fill='both',expand=True)
        head=ttk.Frame(self);head.pack(fill='x')
        ttk.Label(head,text='MiXX-E',foreground=app_cards.GREEN,font=('Segoe UI',24,'bold')).pack(side='left')
        self.advanced_button=app.button(head,'Приложения и инструменты',self.advanced);self.advanced_button.pack(side='right')
        self.search_button=app.button(self,'Найти приставку',self.search,style='Accent.TButton');self.search_button.pack(pady=12)
        self.message=tk.StringVar(value='Найдём приставку по сети или USB.')
        ttk.Label(self,textvariable=self.message,wraplength=900).pack(pady=4)
        self.manual=ttk.Frame(self)
        ttk.Label(self.manual,text='IP приставки').pack(side='left',padx=5)
        self.address=tk.StringVar();self.entry=ttk.Entry(self.manual,textvariable=self.address,width=25);self.entry.pack(side='left',padx=5)
        app.button(self.manual,'Подключить',self.connect).pack(side='left',padx=5)
        self.devices=ttk.Treeview(self,columns=('model','ip'),show='headings',height=3,selectmode='browse')
        self.devices.heading('model',text='Приставка');self.devices.heading('ip',text='IP / USB')
        self.devices.bind('<<TreeviewSelect>>',self.select)
        self.content=ttk.Frame(self);self.content.pack(fill='both',expand=True)
        self.back=ttk.Button(app,text='← Простой экран',command=self.simple)
    def advanced(self):
        self.pack_forget();self.back.pack(side='bottom',pady=4)
        for index,widget in enumerate(self.advanced_widgets):widget.pack(fill='x' if index==0 else 'both',expand=index!=0)
        self.app.show_page('apps')
    def simple(self):
        for widget in self.advanced_widgets:widget.pack_forget()
        self.back.pack_forget();self.pack(fill='both',expand=True)
    def search(self):
        if self.app.busy:return
        for panel in self.panels.values():panel.pack_forget()
        self.selected=None
        self.message.set('Ищем приставки…');self.manual.pack_forget()
        def run():
            try:
                for network in fleet.local_networks():
                    if self.app.cancel.is_set():break
                    fleet.discover(self.app.manager,network,self.app.cancel)
                return self.app.manager.devices(),''
            except Exception as exc:
                return self.app.manager.devices(),str(exc)
        self.app.work(run,lambda result:self.found(*result))
    def found(self,devices,error=''):
        self.app.show_devices(devices);self.devices.delete(*self.devices.get_children())
        reachable=[d for d in devices if d['state'] in ('device','unauthorized')]
        for d in reachable:self.devices.insert('','end',iid=d['serial'],values=(d['model'] if d['state']=='device' else 'Разрешите отладку на экране ТВ',d['serial']))
        if reachable:
            self.devices.pack(fill='x',pady=8,before=self.content)
            # After a failed connection keep the IP field so a typo can be fixed right away.
            if error:self.manual.pack(pady=8,before=self.content)
            else:self.manual.pack_forget()
            self.message.set('Выберите приставку в списке.'+(' '+error if error else ''))
        else:
            self.devices.pack_forget();self.manual.pack(pady=8,before=self.content)
            self.message.set('Приставка не найдена. Введите IP вручную.'+(' '+error if error else ''))
        if self.selected not in {d['serial'] for d in devices if d['state']=='device'}:
            for panel in self.panels.values():panel.pack_forget()
            self.selected=None
    def connect(self):
        if self.app.busy:return
        address=self.address.get().strip()
        def run():
            try:self.app.manager.connect(address);return self.app.manager.devices(),''
            except Exception as exc:return self.app.manager.devices(),str(exc)
        self.app.work(run,lambda result:self.found(*result))
    def select(self,event=None):
        if self.app.busy:return
        values=self.devices.selection()
        if not values:return
        serial=values[0];device=self.app.devices_by_label.get(serial)
        if not device or device['state']!='device':
            self.message.set('Подтвердите разрешение отладки на экране приставки и повторите поиск.');return
        self.selected=serial;self.app.checked_devices={serial}
        self.devices.pack_forget()
        for panel in self.panels.values():panel.pack_forget()
        if serial not in self.panels:self.panels[serial]=SimpleDevice(self.content,self.app,device,self.base,self.names)
        else:self.panels[serial].after(100,self.panels[serial].initial_scan)
        self.panels[serial].pack(fill='both',expand=True)
        self.message.set('Приставка подключена')
