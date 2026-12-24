"""MiXX-E Installer: Windows GUI for verified APK installation."""
import ctypes
from datetime import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import threading
import tempfile
import shutil
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import adb_manager
import updater
import fleet
import backup_manager
import admin_ui
import setup_counter
import app_cards
import device_gallery
import install_results
import device_profile
import profile_sets
import device_tab
import device_columns
import simple_ui

BASE = Path(__file__).resolve().parent
NAMES = {'tiviate':'Tiviate','tunnel':'Tunnel','panda-vision':'Panda Free TV','kinotrek-tv':'Кинотрек ТВ','pult':'Pult',
 'adguard-dlya-android-tv':'AdGuard TV','seasonvar-tv':'Seasonvar TV','film-mov':'Film.mov','iptv-pro':'IPTV Pro',
 'smarttube-next':'SmartTube','seena':'Seena','lift':'Lift','lazymedia-deluxe':'LazyMedia Deluxe','am-vision-iptv':'AM Vision IPTV',
 'at4k-launcher':'AT4K Launcher','zerkalo':'Зеркало','flux':'Flux','prisma-tv':'Prisma TV','uakino':'UAKino',
 'hd-videobox-plus':'HD VideoBox Plus','tivimate':'TiviMate','leankey-keyboard':'LeanKey Keyboard','filmix-uhd':'Filmix UHD',
 'zona':'ZONA','ottplayer':'OttPlayer','drm-play':'DRM-Play'}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('MiXX-E • Установка приложений')
        width=min(1100,self.winfo_screenwidth()-60)
        height=min(780,self.winfo_screenheight()-90)
        self.geometry(f'{width}x{height}+20+20')
        self.minsize(1060, 720)
        self.configure(bg=app_cards.BG)
        self.cfg = updater.load_config(BASE / 'config.json')
        self.manager = adb_manager.Manager(self.cfg)
        self.events = queue.Queue()
        self.busy = False
        self.cancel = threading.Event()
        self.sources = {s['id']:s for s in self.cfg['sources']}
        self.checked = set()
        self.checked_devices = set()
        self.device_tabs = {}
        self.network_text = tk.StringVar()
        self.automatic_network=True
        self.devices_by_label = {}
        self.buttons = []
        self.state_text = tk.StringVar(value='Подключите приставку по USB или укажите её IP-адрес.')
        self.device_text = tk.StringVar()
        self.address = tk.StringVar()
        self.log_path = Path(self.cfg['output_dir']) / 'logs' / 'installer.log'
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', handlers=[RotatingFileHandler(self.log_path,maxBytes=2*1024*1024,backupCount=3,encoding='utf-8')])
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('.', font=('Arial', 10),background=app_cards.BG,foreground=app_cards.TEXT)
        style.configure('TFrame',background=app_cards.BG)
        style.configure('TLabelframe',background=app_cards.BG,bordercolor=app_cards.LINE,lightcolor=app_cards.LINE,darkcolor=app_cards.LINE)
        style.configure('TButton',bordercolor=app_cards.LINE,lightcolor=app_cards.LINE,darkcolor=app_cards.LINE)
        style.configure('TNotebook.Tab',bordercolor=app_cards.LINE,lightcolor=app_cards.LINE,darkcolor=app_cards.LINE)
        style.configure('Treeview',bordercolor=app_cards.LINE,lightcolor=app_cards.LINE,darkcolor=app_cards.LINE)
        style.configure('Horizontal.TProgressbar',background=app_cards.GREEN,troughcolor=app_cards.PANEL)
        style.configure('TLabel',background=app_cards.BG,foreground=app_cards.MUTED)
        style.configure('TButton',background='#111711',foreground=app_cards.TEXT,bordercolor=app_cards.LINE)
        style.map('TButton',background=[('active','#263026'),('disabled','#111711')],foreground=[('disabled','#58645a')])
        style.configure('TEntry',fieldbackground=app_cards.PANEL,foreground=app_cards.TEXT,insertcolor=app_cards.GREEN)
        style.configure('TCombobox',fieldbackground=app_cards.PANEL,foreground=app_cards.TEXT)
        style.map('TCombobox',fieldbackground=[('readonly',app_cards.PANEL)],foreground=[('readonly',app_cards.TEXT)])
        style.configure('TNotebook',background=app_cards.BG,borderwidth=0)
        style.configure('TNotebook.Tab',padding=(14,9),background=app_cards.PANEL,foreground=app_cards.MUTED)
        style.map('TNotebook.Tab',background=[('selected','#172514')],foreground=[('selected',app_cards.GREEN)])
        style.configure('Treeview',background=app_cards.PANEL,fieldbackground=app_cards.PANEL,foreground=app_cards.TEXT)
        style.configure('Treeview.Heading',background='#172017',foreground=app_cards.GREEN)
        style.map('Treeview',background=[('selected','#294023')],foreground=[('selected',app_cards.TEXT)])
        style.configure('TButton', padding=(9,5))
        style.configure('Accent.TButton', background=app_cards.GREEN, foreground=app_cards.BG, font=('Segoe UI',11,'bold'))
        style.map('Accent.TButton', background=[('active','#b7ff72'),('disabled','#33452c')])
        style.configure('Treeview', rowheight=29, font=('Segoe UI',10))
        style.configure('Treeview.Heading',font=('Segoe UI',10,'bold'),padding=6)
        self.build()
        self.simple_screen=simple_ui.SimpleScreen(self,BASE,NAMES)
        self.state('zoomed')
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.after(100,self.drain)
        self.after(250,self.simple_screen.search)

    def button(self, parent, text, command, **kwargs):
        b=ttk.Button(parent,text=text,command=command,**kwargs)
        self.buttons.append(b)
        return b

    def build(self):
        head=tk.Frame(self,bg=app_cards.BG,padx=18,pady=10)
        head.pack(fill='x')
        tk.Label(head,text='MiXX-E  /  Установка и резервные копии',font=('Segoe UI',18,'bold'),fg=app_cards.GREEN,bg=app_cards.BG).pack(anchor='w')
        tk.Label(head,text='1. Найдите приставки     2. Отметьте устройства и приложения     3. Установите или сохраните копию',font=('Segoe UI',10),fg=app_cards.MUTED,bg=app_cards.BG).pack(anchor='w',pady=(5,0))
        body=ttk.Frame(self,padding=10);body.pack(fill='both',expand=True)
        connection=ttk.LabelFrame(body,text='Приставка · USB и сеть',padding=8);connection.pack(fill='x')
        connect_controls=ttk.Frame(connection);connect_controls.grid(row=0,column=0,sticky='nw')
        row=ttk.Frame(connect_controls);row.pack(fill='x')
        ttk.Label(row,text='IP : порт').pack(side='left')
        self.address_entry=ttk.Entry(row,textvariable=self.address,width=24);self.address_entry.pack(side='left',padx=8)
        self.button(row,'Подключить',self.connect).pack(side='left',padx=3)
        self.button(row,'Сопряжение по коду',self.pair).pack(side='left',padx=3)

        netrow=ttk.Frame(connect_controls);netrow.pack(fill='x',pady=(7,0))
        ttk.Label(netrow,text='Подсеть').pack(side='left')
        self.network_box=ttk.Combobox(netrow,textvariable=self.network_text,width=22);self.network_box.pack(side='left',padx=8)
        self.network_box.bind('<<ComboboxSelected>>',lambda e:setattr(self,'automatic_network',False))
        self.network_box.bind('<KeyRelease>',lambda e:setattr(self,'automatic_network',False))
        self.button(netrow,'Найти в сети',self.scan).pack(side='left')
        self.button(netrow,'Определить мою сеть',self.initialize_devices).pack(side='left',padx=5)
        connect_actions=ttk.Frame(connect_controls);connect_actions.pack(fill='x',pady=(7,0))
        self.button(connect_actions,'Найти USB / обновить',self.refresh_devices).pack(side='left')
        self.button(connect_actions,'Профиль приставки',self.check_connection).pack(side='left',padx=5)
        row2=ttk.Frame(connection);row2.grid(row=0,column=1,sticky='nsew',padx=(14,0))
        connection.columnconfigure(1,weight=1)
        self.device_photo=device_gallery.DevicePhoto(row2,BASE/'device-gallery');self.device_photo.pack(side='right',padx=(8,0))
        self.device_box=ttk.Treeview(row2,columns=('model','address','state','profile'),show='tree headings',height=2)
        self.device_box.heading('#0',text='✓');self.device_box.column('#0',width=40,stretch=False)
        for key,label,width in [('model','Приставка',180),('address','Адрес / USB',210),('state','Подключение',200),('profile','Профиль',120)]:
            self.device_box.heading(key,text=label);self.device_box.column(key,width=width,minwidth=70)
        self.device_box.pack(side='left',fill='x',expand=True,padx=(0,8))
        device_scroll=ttk.Scrollbar(row2,orient='vertical',command=self.device_box.yview);device_scroll.pack(side='left',fill='y')
        self.device_box.configure(yscrollcommand=device_scroll.set)
        self.device_box.bind('<Button-1>',self.toggle_device)
        self.device_box.bind('<<TreeviewSelect>>',self.preview_device)
        self.device_box.bind('<Double-1>',self.open_device_tab)
        self.device_box.bind('<space>',lambda e:self.toggle_device_id(self.device_box.focus()))
        self.connection_panel=connection;self.connection_list=row2
        navigation=ttk.Frame(body);navigation.pack(fill='x',pady=6)
        ttk.Button(navigation,text='Приставки',command=lambda:self.show_page('devices')).pack(side='left',padx=4)
        ttk.Button(navigation,text='Приложения',command=lambda:self.show_page('apps')).pack(side='left',padx=4)
        self.button(navigation,'Открыть выбранные',self.open_selected_devices).pack(side='left',padx=12)
        self.workspace=ttk.Frame(body);self.workspace.pack(fill='both',expand=True)
        self.apps_page=ttk.Frame(self.workspace)
        self.devices_page=device_columns.DeviceColumns(self.workspace,self,BASE,NAMES)
        self.devices_page.pack(fill='both',expand=True)
        tools=ttk.Frame(self.apps_page);tools.pack(fill='x',pady=7)
        self.button(tools,'Выбрать все',self.select_all).pack(side='left')
        self.button(tools,'Снять выбор',self.clear_selection).pack(side='left',padx=5)
        self.button(tools,'Добавить APK',lambda:admin_ui.add_apk(self,BASE/'config.json')).pack(side='left')
        self.button(tools,'Убрать из каталога',lambda:admin_ui.remove_catalog(self,BASE/'config.json',NAMES)).pack(side='left',padx=5)
        self.button(tools,'Проверить обновления',self.check_updates).pack(side='left')
        self.last_update_text=tk.StringVar(value='—')
        ttk.Label(tools,textvariable=self.last_update_text,wraplength=150).pack(side='left',padx=10)
        self.button(tools,'Наборы AOSP / ATV',lambda:profile_sets.edit(self,BASE/'profile-sets.json',NAMES)).pack(side='right')
        self.book=ttk.Notebook(self.apps_page,height=100);self.book.pack(fill='both',expand=True)
        table=ttk.Frame(self.book);self.profile_tab=table;self.book.add(table,text='Настройка по профилю')
        ttk.Label(table,text='При установке набор AOSP или ATV выбирается автоматически. Состав задаётся кнопкой «Наборы AOSP / ATV».',wraplength=1000).pack(anchor='w',padx=8,pady=5)
        self.manual_tab=ttk.Frame(self.book);self.book.add(self.manual_tab,text='Ручная установка')
        ttk.Label(self.manual_tab,text='Отметьте приложения и приставки, затем нажмите «Установить выбранные». Наборы AOSP / ATV не используются.',wraplength=1000).pack(anchor='w',padx=8,pady=5)
        result_frame=ttk.Frame(self.book);self.book.add(result_frame,text='Результаты по приставкам')
        self.result_tab=result_frame
        self.installed_panel=admin_ui.InstalledPanel(self,self.book,NAMES)
        self.book.add(self.installed_panel,text='Программы на приставке')
        self.results=install_results.Results(result_frame,self);self.results.pack(fill='both',expand=True)
        self.tree=app_cards.AppCards(table,self);self.tree.pack(fill='both',expand=True)
        self.manual_cards=app_cards.AppCards(self.manual_tab,self,source=self.tree);self.manual_cards.pack(fill='both',expand=True)
        self.install_by_profile=True
        actions=ttk.Frame(self.apps_page);actions.pack(fill='x',pady=(6,4))
        install_row=ttk.Frame(actions);install_row.grid(row=0,column=0,sticky='w')
        self.install_button=self.button(install_row,'Установить по профилям',self.install_selected,style='Accent.TButton');self.install_button.pack(side='left')
        self.button(install_row,'Проверить на приставке',self.check_selected).pack(side='left',padx=8)
        self.stop=ttk.Button(actions,text='Остановить очередь',command=self.stop_queue,state='disabled');self.stop.grid(row=0,column=2,sticky='e')
        backup_row=ttk.Frame(actions);backup_row.grid(row=0,column=1,sticky='w',padx=12)
        actions.columnconfigure(1,weight=1)
        self.button(backup_row,'Проверить доступ к данным',self.check_backup).pack(side='left')
        self.button(backup_row,'Сохранить APK + данные',self.backup_selected).pack(side='left',padx=6)
        backup_menu=ttk.Menubutton(backup_row,text='Резервные копии ▾');backup_menu.pack(side='left',padx=6)
        menu=tk.Menu(backup_menu,tearoff=False);backup_menu.configure(menu=menu)
        menu.add_command(label='Открыть папку копий',command=self.open_backups)
        self.buttons.append(backup_menu)
        self.progress=ttk.Progressbar(self.apps_page,mode='indeterminate');self.progress.pack(fill='x')
        ttk.Label(body,textvariable=self.state_text,wraplength=1000).pack(anchor='w',pady=4)
        foot=ttk.Frame(self.apps_page);foot.pack(fill='x')
        self.button(foot,'Папка APK',lambda:os.startfile(str(Path(self.cfg['output_dir'])/'current'))).pack(side='left')
        self.button(foot,'Открыть журнал',lambda:os.startfile(str(self.log_path))).pack(side='left',padx=5)
        self.button(foot,'Путь к ADB',self.choose_adb).pack(side='right')
        self.counter_text=tk.StringVar(value=f'Настроено приставок: {setup_counter.total(self.cfg["output_dir"])} (заданий)')
        self.button(foot,'Отчёт',self.show_setup_report).pack(side='right',padx=4)
        ttk.Label(foot,textvariable=self.counter_text).pack(side='right',padx=4)
        self.catalog_toolbar=tools;self.install_actions=actions;self.backup_actions=backup_row
        self.book.bind('<<NotebookTabChanged>>',self.tab_changed)
        self.compact_layout=None
        body.bind('<Configure>',self.reflow_controls)
        self.populate()

    def reflow_controls(self,event):
        wide=event.width>=1450
        if wide==self.compact_layout:return
        self.compact_layout=wide
        if wide:
            self.connection_list.grid(row=0,column=1,columnspan=1,sticky='nsew',padx=(14,0),pady=0)
            self.connection_panel.columnconfigure(0,weight=0);self.connection_panel.columnconfigure(1,weight=1)
            self.backup_actions.grid(row=0,column=1,columnspan=1,sticky='w',padx=12,pady=0)
        else:
            self.connection_list.grid(row=1,column=0,columnspan=2,sticky='ew',padx=0,pady=(6,0))
            self.connection_panel.columnconfigure(0,weight=1);self.connection_panel.columnconfigure(1,weight=0)
            self.backup_actions.grid(row=1,column=0,columnspan=3,sticky='w',padx=0,pady=(4,0))

    def tab_changed(self,event=None):
        if self.book.select()==str(self.manual_tab):self.install_by_profile=False
        elif self.book.select()==str(self.profile_tab):self.install_by_profile=True
        self.install_button.configure(text='Установить по профилям' if self.install_by_profile else 'Установить выбранные')
        if self.book.select()==str(self.installed_panel) or self.book.select() in {str(t) for t in self.device_tabs.values()}:
            for frame in (self.catalog_toolbar,self.install_actions):frame.pack_forget()
        else:
            self.catalog_toolbar.pack(fill='x',pady=7,before=self.book)
            self.install_actions.pack(fill='x',pady=(6,4),before=self.progress)

    def populate(self):
        last=updater.last_updated(self.cfg['output_dir'],self.sources.values())
        self.last_update_text.set(last.astimezone().strftime('%d.%m.%Y %H:%M') if last else '—')
        self.tree.delete(*self.tree.get_children());self.checked.clear()
        for ident,source in self.sources.items():
            if source.get('display_name'):NAMES[ident]=source['display_name']
            enabled=source.get('enabled',True)
            exists=(Path(self.cfg['output_dir'])/'current'/(ident+'.apk')).is_file()
            text='Готов к проверке' if exists and enabled else ('Нет APK' if enabled else 'Только ручная установка')
            if source.get('auto_discover'):
                text += ' · '+('поиск обновлений' if source['type']=='local' else 'автообновление')
            status=updater.check_status(self.cfg['output_dir'],ident)
            self.tree.insert('', 'end',iid=ident,text='☐' if enabled and exists else '—',values=(NAMES.get(ident,ident),text,self.check_date(status),status.get('result','Ещё не проверялось'),source.get('disabled_reason','Не проверено')),tags=() if enabled else ('disabled',))

    @staticmethod
    def check_date(status):
        try:return datetime.fromisoformat(status['checked_at']).astimezone().strftime('%d.%m.%Y %H:%M')
        except (KeyError,ValueError,TypeError):return '—'

    def check_updates(self):
        if self.busy:return
        ids=set(self.checked) or None
        self.state_text.set('Проверка обновлений: '+('отмеченные приложения.' if ids else 'весь включённый каталог.'))
        def notify(ident,status):
            label=NAMES.get(ident,ident)
            self.events.put(('card_busy',ident,status is None))
            self.events.put(('status',label+': '+(status['result'] if status else 'проверка источника…')))
            if status:
                self.events.put(('row',ident,'checked',self.check_date(status)))
                self.events.put(('row',ident,'updates',status['result']))
        def done(results):
            self.reload()
            errors=[NAMES.get(i,i)+': '+s['result']+'\n'+s.get('detail','') for i,s in results.items() if not s['ok']]
            updated=sum(s['result']=='Обновление скачано' for s in results.values())
            self.state_text.set(f'Проверено: {len(results)}. Скачано обновлений: {updated}. Не подтверждено / ошибок: {len(errors)}.'+(' Проверка остановлена.' if self.cancel.is_set() else ''))
            if errors:messagebox.showinfo('Проверка обновлений','\n\n'.join(errors),parent=self)
        self.work(lambda:updater.check_catalog(BASE/'config.json',ids,notify,self.cancel.is_set),done)

    def eligible(self, ident):
        return self.sources[ident].get('enabled',True) and (Path(self.cfg['output_dir'])/'current'/(ident+'.apk')).is_file()

    def set_checked(self,ident):
        if self.busy or not ident or not self.eligible(ident):return
        if ident in self.checked:self.checked.remove(ident)
        else:self.checked.add(ident)
        self.tree.item(ident,text='☑' if ident in self.checked else '☐')

    def toggle(self,event):
        if self.tree.identify_column(event.x)=='#0':self.set_checked(self.tree.identify_row(event.y))

    def toggle_space(self,event):
        self.set_checked(self.tree.focus());return 'break'

    def select_all(self):
        for ident in self.sources:
            if self.eligible(ident):self.checked.add(ident);self.tree.item(ident,text='☑')

    def clear_selection(self):
        for ident in list(self.checked):self.tree.item(ident,text='☐')
        self.checked.clear()

    def device_changed(self,event=None):
        for ident,source in self.sources.items():
            self.tree.set(ident,'device',source.get('disabled_reason','Не проверено'))
        self.state_text.set('Приставка выбрана. Отметьте приложения для проверки или установки.')

    def serial(self):
        selected=self.serials()
        if len(selected)!=1:raise adb_manager.DeviceError('Для этой операции отметьте ровно одну приставку.')
        return selected[0]

    def serials(self):
        selected=[serial for serial in self.devices_by_label if serial in self.checked_devices]
        if not selected:raise adb_manager.DeviceError('Отметьте приставки галочками в верхнем списке.')
        for serial in selected:
            if self.devices_by_label[serial]['state']!='device':raise adb_manager.DeviceError(adb_manager.friendly_error(self.devices_by_label[serial]['state']))
        return selected

    def toggle_device(self,event):
        if self.device_box.identify_column(event.x)=='#0':self.toggle_device_id(self.device_box.identify_row(event.y))

    def toggle_device_id(self,serial):
        if self.busy or not serial:return
        if self.devices_by_label[serial]['state']!='device':
            self.state_text.set(adb_manager.friendly_error(self.devices_by_label[serial]['state']));return
        if serial in self.checked_devices:self.checked_devices.remove(serial)
        else:self.checked_devices.add(serial)
        self.device_box.item(serial,text='☑' if serial in self.checked_devices else '☐')
        self.state_text.set(f'Выбрано приставок: {len(self.checked_devices)}')

    def work(self,fn,done=None):
        if self.busy:return
        self.busy=True;self.cancel.clear()
        for button in self.buttons:button.configure(state='disabled')
        self.device_box.state(['disabled']);self.address_entry.configure(state='disabled');self.network_box.configure(state='disabled');self.stop.configure(state='normal');self.progress.start(12)
        def worker():
            try:self.events.put(('done',done,fn()))
            except Exception as e:logging.exception('Операция не выполнена');self.events.put(('error',str(e)))
            finally:self.events.put(('idle',))
        threading.Thread(target=worker,daemon=True).start()

    def drain(self):
        try:
            while True:
                event=self.events.get_nowait();kind=event[0]
                if kind=='row':self.tree.set(event[1],event[2],event[3])
                elif kind=='profile':
                    report=event[1];serial=report['serial']
                    if self.device_box.exists(serial):self.device_box.set(serial,'profile',report['profile'])
                elif kind=='card_busy':self.tree.busy_app(event[1],event[2])
                elif kind=='result':
                    serial,ident,message=event[1:]
                    self.results.progress(serial,ident,message)
                    self.state_text.set(f'{serial} · {NAMES.get(ident,ident)}: {message}')
                elif kind=='result_done':self.results.complete(event[1])
                elif kind=='device_progress':event[1].completed(event[2])
                elif kind=='device_total':event[1].set_total(event[2])
                elif kind=='device_error':event[1].error(event[2])
                elif kind=='status':self.state_text.set(event[1])
                elif kind=='done' and event[1]:event[1](event[2])
                elif kind=='error':self.state_text.set(event[1]);messagebox.showerror('MiXX-E',event[1],parent=self)
                elif kind=='idle':
                    self.results.finish()
                    self.tree.active.clear();self.tree.redraw()
                    self.busy=False;self.progress.stop();self.stop.configure(state='disabled')
                    for button in self.buttons:button.configure(state='normal')
                    self.device_box.state(['!disabled']);self.address_entry.configure(state='normal');self.network_box.configure(state='normal')
        except queue.Empty:pass
        self.after(100,self.drain)

    def show_devices(self,devices):
        states={'device':'готово','unauthorized':'нужно разрешение на экране','offline':'нет связи'}
        self.devices_by_label={d['serial']:d for d in devices}
        self.checked_devices.intersection_update(d['serial'] for d in devices if d['state']=='device')
        self.device_box.delete(*self.device_box.get_children())
        for d in devices:
            serial=d['serial'];self.device_box.insert('','end',iid=serial,text='☑' if serial in self.checked_devices else '☐',values=(d['model'],serial,states.get(d['state'],d['state']), 'Не проверен'))
        self.state_text.set(f'Найдено устройств: {len(devices)}. Отметьте нужные приставки.' if devices else 'Приставки не найдены. Нажмите «Найти в сети» или подключите USB.')
        ready=next((d for d in devices if d['state']=='device'),devices[0] if devices else None)
        self.device_photo.show(ready)

    def show_page(self,page):
        self.apps_page.pack_forget();self.devices_page.pack_forget()
        (self.apps_page if page=='apps' else self.devices_page).pack(fill='both',expand=True)

    def open_selected_devices(self):
        serials=[s for s in self.devices_by_label if s in self.checked_devices]
        if not serials:
            serial=self.device_box.focus()
            if serial in self.devices_by_label:serials=[serial]
        self.devices_page.show([self.devices_by_label[s] for s in serials]);self.show_page('devices')

    def open_device_tab(self,event):
        serial=self.device_box.identify_row(event.y)
        if not serial:return
        serials=[s for s in self.devices_by_label if s in self.checked_devices]
        if serial not in serials:serials.append(serial)
        self.devices_page.show([self.devices_by_label[s] for s in serials]);self.show_page('devices')
        return 'break'

    def preview_device(self,event=None):
        selected=self.device_box.selection()
        if selected:self.device_photo.show(self.devices_by_label.get(selected[0]))

    def initialize_devices(self):
        def run():
            networks=fleet.local_networks()
            return networks,self.manager.devices()
        def done(result):
            networks,devices=result;self.network_box['values']=networks
            if networks:self.network_text.set(networks[0]);self.automatic_network=True
            self.show_devices(devices)
        self.work(run,done)

    def scan(self):
        network=self.network_text.get()
        automatic=self.automatic_network
        def done(result):
            self.network_text.set(result['network'])
            self.show_devices(result['devices'])
            if result['pairing']:messagebox.showinfo('Найдено сопряжение','Эти устройства требуют кода с экрана ТВ:\n'+'\n'.join(result['pairing']))
            ready=sum(d['state']=='device' for d in result['devices'])
            pending=sum(d['state']=='unauthorized' for d in result['devices'])
            offline=sum(d['state']=='offline' for d in result['devices'])
            summary=f"Сеть {result['network']}: готовы {ready}; ждут разрешения на ТВ {pending}; нет связи {offline}."
            if pending:summary+=' Подтвердите отладку USB на экране приставки.'
            if result['warnings']:summary+=' mDNS недоступен; проверены порты 5555 и 3222.'
            if not ready and not pending and not result['pairing']:
                summary+=' Сетевой ADB не обнаружен. Проверьте отладку по сети на приставке; для беспроводной отладки укажите порт с экрана ТВ.'
            self.state_text.set(summary)
        self.work(lambda:fleet.discover_current(self.manager,network,automatic,self.cancel,lambda text:self.events.put(('status',text))),done)

    def refresh_devices(self):self.work(self.manager.devices,self.show_devices)

    def connect(self):
        address=self.address.get()
        def run():self.manager.connect(address);return self.manager.devices()
        self.work(run,self.show_devices)

    def pair(self):
        address=simpledialog.askstring('Сопряжение','IP и порт СОПРЯЖЕНИЯ с экрана приставки:',parent=self)
        if not address:return
        code=simpledialog.askstring('Сопряжение','Шестизначный код с экрана приставки:',show='•',parent=self)
        if code:self.work(lambda:self.manager.pair(address,code),lambda result:self.state_text.set(result))

    def check_connection(self):
        try:serials=self.serials()
        except Exception as e:messagebox.showinfo('Подключение',str(e));return
        def run():
            lines=[]
            for serial in serials:
                try:
                    d=device_profile.inspect(self.manager,serial);device_profile.save(self.cfg['output_dir'],d);self.events.put(('profile',d))
                    lines.append(f"{serial}: {d['model']}\nПрофиль: {d['profile']} · Android API {d['sdk']} · {', '.join(d['abis'])}\nРежим: {'APK + данные (при совместимости копии)' if d['data_mode']=='apk-and-data' else 'Только APK'}\n{d['root_note']}")
                except Exception as e:lines.append(f'{serial}: {e}')
            return '\n'.join(lines)
        self.work(run,lambda text:messagebox.showinfo('Проверка связи',text))

    def selected_task(self,install,by_profile=True,target_serials=None,family_override=None,detail_panel=None):
        if self.busy:return
        try:
            serials=list(target_serials) if target_serials is not None else self.serials()
            sets=profile_sets.load(BASE/'profile-sets.json') if install and by_profile else {}
            ids=list(dict.fromkeys(i for family in ([family_override] if family_override else ('AOSP','ATV')) for i in (sets.get(family) or []))) if install and by_profile else [ident for ident in self.sources if ident in self.checked]
            if install and by_profile and not ids:raise adb_manager.DeviceError('Сначала задайте состав наборов кнопкой «Наборы AOSP / ATV».')
            if not ids:raise adb_manager.DeviceError('Отметьте приложения галочками в первом столбце.')
        except Exception as e:messagebox.showinfo('MiXX-E',str(e));return
        if install and not getattr(detail_panel,"simple_flow",False):
            listing='\n\n'.join(family+': '+(', '.join(NAMES.get(i,i) for i in (sets.get(family) or [])) or 'не настроен / пуст') for family in ([family_override] if family_override else ('AOSP','ATV')))
            if family_override:listing+='\nВыбранный вручную набор: '+family_override
            if not by_profile:listing='Ручной выбор: '+', '.join(NAMES.get(i,i) for i in ids)
            explanation='Каждая приставка получит набор своей системы после проверки. Галочки ручного выбора не используются в этом режиме.' if by_profile else 'На выбранные приставки будут установлены отмеченные APK после проверки устройства.'
            if family_override:explanation='Будет установлен выбранный вами набор '+family_override+'. Совместимость APK и права устройства проверяются перед установкой.'
            if not messagebox.askyesno('Установка по профилям','Приставки: '+', '.join(serials)+'\n\n'+listing+'\n\n'+explanation+' Продолжить?',parent=self):return
        comments={serial:"" for serial in serials};details={}
        if install and not getattr(detail_panel,"simple_flow",False):
            for serial in serials:
                comment=simpledialog.askstring('Комментарий к настройке',f'Приставка: {serial}\nКомментарий для отчёта (можно оставить пустым):',parent=self)
                if comment is None:return
                comments[serial]=comment
        self.results.reset('Установка' if install else 'Проверка')
        if detail_panel:detail_panel.begin(len(ids))
        else:self.show_page('apps');self.book.select(self.result_tab)
        def terminal(result):
            self.events.put(('result_done',result))
            if detail_panel:self.events.put(('device_progress',detail_panel,result))
        batch_files={};batch_errors={};profile_errors={};device_ids={};device_sources={};active_counts={};active_lock=threading.Lock()
        def operation(serial,source,notify):
            if install:
                if serial in profile_errors:raise adb_manager.DeviceError(profile_errors[serial])
                if source['id'] in batch_errors:raise adb_manager.DeviceError(batch_errors[source['id']])
                return self.manager.install(serial,source,notify,apk_path=batch_files[source['id']])
            path=Path(self.cfg['output_dir'])/'current'/(source['id']+'.apk')
            meta=self.manager.metadata(path,source)
            self.events.put(('row',source['id'],'apk',f"{meta['version_name']} · подпись верна"))
            d=self.manager.device_info(serial);version=self.manager.version(serial,meta['package'],d['user'],bool(meta.get('by_name',source.get('version_from_name'))))
            if version is None:return 'Не установлено'
            if version==meta['version_code']:return 'Установлена актуальная версия'
            if version>meta['version_code']:return 'На приставке более новая версия'
            return 'Доступно обновление'
        original_operation=operation
        def operation(serial,source,notify):
            try:return original_operation(serial,source,notify)
            finally:
                with active_lock:
                    ident=source['id'];active_counts[ident]=max(0,active_counts.get(ident,1)-1)
                    self.events.put(('card_busy',ident,active_counts[ident]>0))
        def emit(serial,ident,text):
            logging.info('%s | %s | %s',serial,ident,text);self.events.put(('result',serial,ident,text))
            # Track per-device terminal results separately from progress messages.
            if text=='Выполняется…':
                with active_lock:active_counts[ident]=active_counts.get(ident,0)+1
                self.events.put(('card_busy',ident,True))
        def run():
            if not install:return fleet.run_fleet(serials,[self.sources[i] for i in ids],operation,self.cancel,emit,completed=terminal)
            for serial in serials:
                if self.cancel.is_set():break
                try:
                    self.events.put(('status',serial+': определение AOSP / ATV и доступного root…'))
                    report=device_profile.inspect(self.manager,serial)
                    chosen=profile_sets.choose(family_override or report['profile'],sets,self.sources,ids) if by_profile else ids
                    device_ids[serial]=chosen;device_sources[serial]=[self.sources[i] for i in chosen]
                    if detail_panel and hasattr(detail_panel,'set_total'):self.events.put(('device_total',detail_panel,len(chosen)))
                    device_profile.save(self.cfg['output_dir'],report);self.events.put(('profile',report))
                    details[serial]=setup_counter.device_details(self.manager,serial)
                    details[serial]['device_profile']=report
                except Exception as exc:
                    profile_errors[serial]='Предварительная проверка не пройдена: '+str(exc)
                    device_sources[serial]=[]
            if profile_errors and not device_ids:
                raise adb_manager.DeviceError('\n'.join(serial+': '+error for serial,error in profile_errors.items()))
            root=Path(self.cfg['output_dir'])/'install-staging';root.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='batch-',dir=root) as folder:
                for ident in ids:
                    if self.cancel.is_set():break
                    try:
                        path=Path(folder)/(ident+'.apk');shutil.copyfile(Path(self.cfg['output_dir'])/'current'/(ident+'.apk'),path)
                        self.manager.metadata(path,self.sources[ident]);batch_files[ident]=path
                    except Exception as e:batch_errors[ident]=str(e)
                results=fleet.run_fleet(serials,[self.sources[i] for i in ids if i in self.sources],operation,self.cancel,emit,completed=terminal,device_sources=device_sources)
                for serial,error in profile_errors.items():
                    entry=dict(device=serial,app='Проверка приставки',status='error',message=error)
                    emit(serial,entry['app'],error);terminal(entry);results.append(entry)
                return results
        def completed(results):
            if install:
                try:
                    count=setup_counter.record(self.cfg['output_dir'],results,device_ids,details,comments)
                    self.counter_text.set(f'Настроено приставок: {count} (заданий)')
                except OSError as exc:messagebox.showerror('Счётчик','Не удалось сохранить счётчик: '+str(exc),parent=self)
            self.fleet_done(results)
            if detail_panel:detail_panel.finish(results)
        def guarded():
            try:return run()
            except Exception as exc:
                if detail_panel:self.events.put(('device_error',detail_panel,str(exc)))
                raise
        self.work(guarded,completed)

    def fleet_done(self,results):
        errors=sum(r['status']=='error' for r in results)
        self.state_text.set(f"{'Остановлено' if self.cancel.is_set() else 'Готово'} · операций {len(results)} · ошибок {errors}. Подробности во вкладке результатов.")

    def show_setup_report(self):
        window=tk.Toplevel(self);window.title('Отчёт о настройке приставок');window.geometry('1050x500')
        ttk.Label(window,text='MAC показан по сетевым интерфейсам на момент настройки. Старые записи могут не содержать этих данных.').pack(anchor='w',padx=10,pady=8)
        text=tk.Text(window,wrap='word',font=('Segoe UI',11));text.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(window,command=text.yview);scroll.pack(side='right',fill='y');text.configure(yscrollcommand=scroll.set)
        rows=setup_counter.history(self.cfg['output_dir'])
        for row in reversed(rows):
            mac='; '.join(k+': '+v for k,v in row.get('mac_addresses',{}).items()) or 'Недоступен / не записан'
            text.insert('end',f"Дата: {row.get('completed_at','—')}\nПриставка: {row['device']}\nМодель: {row.get('model','Не записана')}\nПрофиль: {row.get('device_profile',{}).get('profile','Не записан')}\nMAC: {mac}\nКомментарий: {row.get('comment') or '—'}\nПриложений: {len(row.get('apps',[]))}\n\n")
        if not rows:text.insert('end','Завершённых настроек пока нет.')
        text.configure(state='disabled')

    def check_backup(self):
        try:serial=self.serial()
        except Exception as e:messagebox.showinfo('Резервная копия',str(e));return
        def done(mode):messagebox.showinfo('Доступ к данным','Доступен root: можно сохранить APK и каталоги данных приложений.' if mode!='apk-only' else 'Root недоступен: можно сохранить только APK. Настройки экспортируйте из самого приложения, если оно поддерживает экспорт.')
        self.work(lambda:backup_manager.Backup(self.manager).capability(serial),done)

    def backup_selected(self):
        try:
            serial=self.serial();sources=[self.sources[i] for i in self.sources if i in self.checked]
            if not sources:raise adb_manager.DeviceError('Отметьте приложения для копирования.')
        except Exception as e:messagebox.showinfo('Резервная копия',str(e));return
        if not messagebox.askyesno('Сохранить копию',f'Источник: {serial}\nПриложений: {len(sources)}\n\nПри доступном root приложения будут остановлены на время копирования данных. Без root сохраняются только APK.\n\nКопии сохраняются локально и могут содержать сеансы входа. Восстановление не выполняется.',parent=self):return
        self.results.reset('Копирование');self.book.select(self.result_tab)
        backup=backup_manager.Backup(self.manager)
        self.work(lambda:fleet.run_fleet([serial],sources,lambda s,app,n:backup.save(s,app,True,n),self.cancel,lambda s,i,t:self.events.put(('result',s,i,t)),workers=1,completed=lambda r:self.events.put(('result_done',r))),self.fleet_done)

    def open_backups(self):
        path=Path(self.cfg['output_dir'])/'backups';path.mkdir(parents=True,exist_ok=True);os.startfile(str(path))

    def install_selected(self):self.selected_task(True,self.install_by_profile)
    def check_selected(self):self.selected_task(False)
    def stop_queue(self):self.cancel.set();self.state_text.set('Остановка после текущего приложения…')

    def reload(self):
        try:
            self.cfg=updater.load_config(BASE/'config.json');self.manager=adb_manager.Manager(self.cfg);self.sources={s['id']:s for s in self.cfg['sources']};self.populate()
        except Exception as e:messagebox.showerror('Конфигурация',str(e))

    def choose_adb(self):
        path=filedialog.askopenfilename(title='Выберите adb.exe',filetypes=[('ADB','adb.exe')])
        if path:self.manager.adb=Path(path);self.refresh_devices()

    def help(self):
        messagebox.showinfo('Подключение приставки',
            'USB\nВключите режим разработчика и отладку по USB на приставке. Подключите кабель для передачи данных. Нажмите «Найти USB» и подтвердите разрешение отладки на экране ТВ.\n\n'
            'СЕТЬ\nКомпьютер и приставка должны быть в одной сети. Включите сетевую отладку на приставке и введите IP : порт. Для старых приставок часто используется порт 5555.\n\n'
            'СОПРЯЖЕНИЕ\nЕсли Android показывает код сопряжения, нажмите «Сопряжение по коду». После него введите адрес с портом подключения, который отличается от порта сопряжения.\n\n'
            'ПОИСК И ГРУППОВАЯ УСТАНОВКА\nНажмите «Определить мою сеть», затем «Найти в сети». Отметьте галочками нужные приставки и приложения. Результат для каждой пары виден в отдельной вкладке. До трёх устройств обрабатываются параллельно.\n\n'
            'КОПИИ\nОтметьте одну исходную приставку и приложения, затем «Сохранить APK + данные». Для данных нужен уже доступный root. Без него сохраняются только APK. Восстановление в этой версии отсутствует.',parent=self)

    def close(self):
        if self.busy:self.stop_queue();messagebox.showinfo('MiXX-E','Дождитесь завершения текущей операции, затем закройте окно.');return
        self.destroy()


if __name__=='__main__':
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:pass
    try:App().mainloop()
    except Exception as e:
        logging.exception('Ошибка запуска')
        ctypes.windll.user32.MessageBoxW(0,str(e),'MiXX-E: ошибка запуска',16)
