"""Explicit user-maintained AOSP and ATV app sets."""
import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk,messagebox


def load(path):
    path=Path(path)
    if not path.exists():return {'AOSP':None,'ATV':None}
    data=json.loads(path.read_text(encoding='utf-8'))
    for family in ('AOSP','ATV'):
        if data.get(family) is not None and (not isinstance(data[family],list) or not all(isinstance(x,str) for x in data[family])):
            raise ValueError('Некорректный набор '+family)
    return data


def choose(profile,sets,sources,manual):
    family=profile.split('-')[0];ids=sets.get(family)
    if ids is None:raise ValueError('Набор '+family+' ещё не настроен. Откройте «Наборы AOSP / ATV».')
    if not ids:raise ValueError('Набор '+family+' пуст.')
    for ident in ids:
        if ident not in sources or not sources[ident].get('enabled',True):raise ValueError('В наборе '+family+' есть отсутствующее или отключённое приложение: '+ident)
    return list(dict.fromkeys(ids))


def edit(app,path,names):
    if app.busy:return
    window=tk.Toplevel(app);window.title('Наборы приложений AOSP / ATV');window.geometry('680x620');window.transient(app);window.grab_set()
    ttk.Label(window,text='Эти наборы автоматически используются при установке по профилю.\nROOT использует набор своей системы. Отметьте приложения и сохраните.',wraplength=650).pack(padx=10,pady=10)
    selected=load(path);variables={}
    frame=ttk.Frame(window);frame.pack(fill='both',expand=True)
    canvas=tk.Canvas(frame,highlightthickness=0);scroll=ttk.Scrollbar(frame,command=canvas.yview)
    scroll.pack(side='right',fill='y');canvas.pack(fill='both',expand=True);canvas.configure(yscrollcommand=scroll.set)
    rows=ttk.Frame(canvas);canvas.create_window((0,0),window=rows,anchor='nw')
    rows.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')))
    for column,text in enumerate(('Приложение','AOSP','ATV')):ttk.Label(rows,text=text).grid(row=0,column=column,padx=15,pady=6)
    for index,(ident,source) in enumerate(app.sources.items(),1):
        if not source.get('enabled',True):continue
        ttk.Label(rows,text=source.get('display_name',names.get(ident,ident)),width=42).grid(row=index,column=0,padx=10,sticky='w')
        for column,family in enumerate(('AOSP','ATV'),1):
            variable=tk.BooleanVar(value=ident in (selected.get(family) or []));variables[(family,ident)]=variable
            ttk.Checkbutton(rows,variable=variable).grid(row=index,column=column,padx=20,pady=3)
    def save():
        data={family:[ident for ident in app.sources if (family,ident) in variables and variables[(family,ident)].get()] for family in ('AOSP','ATV')}
        target=Path(path);fd,name=tempfile.mkstemp(dir=target.parent,suffix='.tmp')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as handle:json.dump(data,handle,ensure_ascii=False,indent=2)
            os.replace(name,target)
        finally:Path(name).unlink(missing_ok=True)
        app.state_text.set('Наборы AOSP и ATV сохранены. При установке выбираются по профилю приставки.');window.destroy()
    ttk.Button(window,text='Сохранить наборы',command=save).pack(pady=10)
    def manual():
        window.destroy();app.after(100,lambda:app.selected_task(True,False))
    ttk.Button(window,text='Ручная установка отмеченных APK',command=manual).pack(pady=(0,10))

