import logging
import tkinter as tk
from tkinter import ttk,messagebox,filedialog,simpledialog
import app_admin


class InstalledPanel(ttk.Frame):
    def __init__(self,app,parent,names,target_serial=None,compact=False):
        super().__init__(parent);self.app=app;self.serial=None;self.names=names
        self.target_serial=target_serial
        self.rows=[];self.checked=set();self.user=None
        self.query=tk.StringVar();self.filter=tk.StringVar(value='Все');self.system_allowed=tk.BooleanVar(value=False)
        self.status=tk.StringVar(value='Отметьте одну приставку сверху и нажмите «Сканировать».')
        body=ttk.Frame(self,padding=5);body.pack(fill='both',expand=True)
        self.target=tk.StringVar(value='Приставка ещё не просканирована')
        ttk.Label(body,textvariable=self.target).pack(anchor='w')
        toolbar=ttk.Frame(body);toolbar.pack(fill='x',pady=3)
        ttk.Label(toolbar,text='Поиск').pack(side='left');ttk.Entry(toolbar,textvariable=self.query,width=35).pack(side='left',padx=7)
        ttk.Combobox(toolbar,textvariable=self.filter,values=['Все','Пользовательские','Системные'],state='readonly',width=20).pack(side='left')
        self.refresh_button=ttk.Button(toolbar,text='Сканировать выбранную приставку',command=self.scan);self.refresh_button.pack(side='right')
        self.query.trace_add('write',lambda *x:self.render());self.filter.trace_add('write',lambda *x:self.render())
        table=ttk.Frame(body);table.pack(fill='both',expand=True)
        self.tree=ttk.Treeview(table,columns=('name','package','type','version'),show='tree headings',height=3)
        self.tree.heading('#0',text='✓');self.tree.column('#0',width=40,stretch=False)
        for key,title,width in [('name','Название / пакет',220),('package','Имя пакета',350),('type','Тип',130),('version','Версия',100)]:
            self.tree.heading(key,text=title);self.tree.column(key,width=width,minwidth=60)
        self.tree.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(table,orient='vertical',command=self.tree.yview);scroll.pack(side='right',fill='y');self.tree.configure(yscrollcommand=scroll.set)
        self.tree.tag_configure('system',foreground='#8b5d20')
        self.tree.bind('<Button-1>',self.toggle)
        system_control=ttk.Checkbutton(body,text='Разрешить удаление системных приложений только из выбранного профиля',variable=self.system_allowed)
        if not compact:system_control.pack(anchor='w',pady=2)
        self.remove_button=ttk.Button(body,text='Удалить отмеченные с приставки',command=self.remove);self.remove_button.pack(anchor='w')
        ttk.Label(body,textvariable=self.status,wraplength=360 if compact else 950).pack(anchor='w',pady=2)
        if not compact:ttk.Label(body,text='Неизвестные названия отображаются как имена пакетов. Каталог APK при удалении с приставки не меняется.').pack(anchor='w')
        if compact:
            self.filter.set('Пользовательские')
            for widget in toolbar.winfo_children():
                if widget!=self.refresh_button:widget.pack_forget()
            self.tree.configure(displaycolumns=('name','version'),height=7)
            self.tree.column('name',width=270,minwidth=100);self.tree.column('version',width=80,minwidth=60)
            self.tree.column('#0',width=30)
        app.buttons.extend([self.refresh_button,self.remove_button])

    @property
    def busy(self):return self.app.busy

    def job(self,fn,done):
        if self.busy:return
        def wrapped():
            try:return True,fn()
            except Exception as exc:
                logging.exception('Управление приложениями')
                return False,str(exc)
        def finished(result):
            ok,value=result
            if ok:done(value)
            else:
                self.status.set(value);messagebox.showerror('MiXX-E',value,parent=self)
        self.app.work(wrapped,finished)

    def scan(self):
        if self.busy:return
        try:serial=self.target_serial or self.app.serial()
        except Exception as exc:
            self.status.set(str(exc));return
        self.serial=serial;self.rows=[];self.checked.clear();self.user=None;self.render()
        self.names={s['package']:s.get('display_name',self.names.get(s['id'],s['id'])) for s in self.app.sources.values() if s.get('package')}
        self.target.set('Приставка: '+serial)
        self.status.set('Сканирование всех установленных приложений…')
        self.job(lambda:app_admin.inventory(self.app.manager,serial),self.loaded)

    def loaded(self,result):
        self.rows=result['apps'];self.user=result['device']['user'];self.checked.clear();self.render()
        self.status.set(f'Найдено {len(self.rows)} приложений · профиль {self.user}')

    def render(self):
        if not hasattr(self,'tree'):return
        self.tree.delete(*self.tree.get_children());query=self.query.get().casefold()
        for row in self.rows:
            package=row['package'];name=self.names.get(package,package)
            if query not in (name+' '+package).casefold():continue
            if self.filter.get()=='Системные' and not row['system']:continue
            if self.filter.get()=='Пользовательские' and row['system']:continue
            self.tree.insert('','end',iid=package,text='☑' if package in self.checked else '☐',values=(name,package,'Системное' if row['system'] else 'Пользовательское',row['version']),tags=('system',) if row['system'] else ())

    def toggle(self,event):
        if self.busy or self.tree.identify_column(event.x)!='#0':return
        package=self.tree.identify_row(event.y)
        if not package:return
        if package in self.checked:self.checked.remove(package)
        else:self.checked.add(package)
        self.tree.item(package,text='☑' if package in self.checked else '☐')

    def remove(self):
        if self.busy:return
        try:serial=self.target_serial or self.app.serial()
        except Exception as exc:
            self.status.set(str(exc));return
        if serial!=self.serial or self.user is None:
            self.status.set('Приставка изменилась. Сначала выполните сканирование.');return
        selected=[r for r in self.rows if r['package'] in self.checked]
        if not selected:messagebox.showinfo('Удаление','Отметьте приложения галочками.',parent=self);return
        allow=self.system_allowed.get()
        if any(r['system'] for r in selected) and not allow:
            messagebox.showinfo('Системные приложения','В выборе есть системные приложения. Для их удаления из профиля требуется отдельная галочка.',parent=self);return
        listing='\n'.join(r['package'] for r in selected)
        if not messagebox.askyesno('Подтвердите удаление',f'Приставка: {self.serial}\nПрофиль: {self.user}\n\n{listing}\n\nПриложения и их данные будут удалены из этого профиля. При необходимости сначала создайте копию.\n'+('Удаление системных приложений может нарушить работу интерфейса и сервисов.\n' if any(r['system'] for r in selected) else '')+'Продолжить?',parent=self):return
        user=self.user
        def run():
            results=[]
            for row in selected:
                package=row['package']
                try:message=app_admin.uninstall(self.app.manager,self.serial,package,user,allow)
                except Exception as e:message='Ошибка: '+str(e)
                logging.info('Удаление | %s | %s | %s',self.serial,package,message);results.append(package+': '+message)
            return results,app_admin.inventory(self.app.manager,self.serial)
        def done(result):
            lines,inventory=result;self.loaded(inventory);messagebox.showinfo('Результаты удаления','\n'.join(lines),parent=self)
        self.status.set('Удаление и проверка результата…');self.job(run,done)

def add_apk(app,config_path):
    apk=filedialog.askopenfilename(parent=app,title='Добавить APK в установочный каталог',filetypes=[('Android APK','*.apk')])
    if not apk:return
    catalog=app_admin.Catalog(config_path)
    def preview(info):
        title=simpledialog.askstring('Название приложения','Название в установочном списке:',initialvalue=info.get('label',info['package']),parent=app)
        if title is None:return
        existing=next((s for s in app.sources.values() if s.get('package')==info['package']),None)
        message=f"Пакет: {info['package']}\nВерсия: {info['version_name']} ({info['version_code']})\nПодпись APK проверена.\n\n"+('Существующий источник обновлений будет сохранён.' if existing and existing['type']!='local' else 'Будет выполнен поиск на GitHub и tvbox.one. При совпадении пакета и подписи включится почасовая проверка обновлений.')+'\n\nПринять этот файл и его сертификат в каталог?'
        if not messagebox.askyesno('Добавление APK',message,parent=app):return
        # Current worker has queued its idle event; schedule mutation after draining it.
        def add_and_find():
            ident=catalog.add(apk,title,info['sha256'])
            app.events.put(('status','APK сохранён. Поиск на GitHub и tvbox.one и проверка подписей…'))
            try:return catalog.discover(ident)
            except Exception as exc:
                logging.exception('APK сохранён, поиск отложен')
                return 'Поиск обновлений отложен до почасовой проверки: '+str(exc)
        app.after(150,lambda:app.work(add_and_find,lambda note:(app.reload(),app.state_text.set('APK добавлен. '+note))))
    app.work(lambda:catalog.inspect(apk),preview)


def remove_catalog(app,config_path,names):
    ids=list(app.checked)
    if not ids:
        focused=app.tree.focus()
        if focused in app.sources:ids=[focused]
    if not ids:messagebox.showinfo('Каталог','Отметьте приложения или выделите строку каталога.',parent=app);return
    listing='\n'.join(app.sources[i].get('display_name',names.get(i,i)) for i in ids)
    if not messagebox.askyesno('Убрать из каталога',listing+'\n\nПриложения исчезнут из установочного списка, их автообновление прекратится. APK сохранятся на компьютере. Установленные приложения на приставках не изменятся.\n\nПродолжить?',parent=app):return
    app.work(lambda:app_admin.Catalog(config_path).remove(ids),lambda count:(app.reload(),app.state_text.set(f'Убрано из каталога: {count}. APK сохранены.')))
