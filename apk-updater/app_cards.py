"""MiXX-E application cards and APK icon loading."""
import io
import queue
import re
import threading
import zipfile
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk
import updater

BG='#070a08'; PANEL='#0d120f'; GREEN='#7cff00'; TEXT='#f4f7f2'; MUTED='#9ba79d'; LINE='#263026'


def apk_icon(path,aapt,output=None):
    if output is None:output=updater.run_tool([aapt,'dump','badging',path])
    names=re.findall(r"application-icon-\d+:'([^']+)'",output)
    names+=re.findall(r"icon='([^']+)'",output)
    if any(name.endswith('.xml') for name in names):
        resources=updater.run_tool([aapt,'dump','--values','resources',path])
        variants={};current=None
        for line in resources.splitlines():
            match=re.search(r'^\s+resource (0x[0-9a-f]+) ',line)
            if match:current=match[1]
            value=re.search(r'\(string\d*\) "([^"]+)"',line)
            if value and current:variants.setdefault(current,[]).append(value[1])
        original=set(names)
        for paths in variants.values():
            if original.intersection(paths):names.extend(p for p in paths if p.endswith(('.png','.webp','.jpg')))
    # TV banners belong to the same APK and are preferable to invented artwork.
    names=re.findall(r"banner='([^']+)'",output)+names
    with zipfile.ZipFile(path) as apk:
        for name in reversed(list(dict.fromkeys(names))):
            if not name.lower().endswith(('.png','.webp','.jpg')):continue
            try:
                if apk.getinfo(name).file_size>4*1024*1024:continue
                with Image.open(io.BytesIO(apk.read(name))) as im:
                    if im.width*im.height>16000000:continue
                    im=im.convert('RGBA');im.thumbnail((64,64),Image.Resampling.LANCZOS)
                    return im.copy()
            except (KeyError,OSError,ValueError):continue
    for name in names:
        if not name.endswith('.xml'):continue
        try:
            import vector_icon
            im=vector_icon.render(path,name,aapt,resources)
            if im is not None:return im.resize((64,64),Image.Resampling.LANCZOS)
        except Exception:continue
    return None


class AppCards(ttk.Frame):
    columns=('name','apk','checked','updates','device')
    def __init__(self,parent,app,source=None):
        super().__init__(parent);self.app=app;self.rows={};self.images={};self.active=set();self.focused='';self.angle=0;self.pending=None
        self.loaded=queue.Queue();self.jobs=queue.Queue();self.fingerprints={};self.versions={};self.closed=False
        self.source=source;self.revision=0;self.seen_revision=-1
        if source is not None:
            self.rows=source.rows;self.images=source.images;self.active=source.active;self.versions=source.versions
        self.canvas=tk.Canvas(self,bg=BG,highlightthickness=0,takefocus=True)
        self.scroll=ttk.Scrollbar(self,command=self.canvas.yview);self.scroll.pack(side='right',fill='y')
        self.canvas.configure(yscrollcommand=self.scroll.set);self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.redraw());self.canvas.bind('<Button-1>',self.click)
        self.canvas.bind('<MouseWheel>',lambda e:self.canvas.yview_scroll(-int(e.delta/120),'units'))
        self.canvas.bind('<space>',lambda e:self.app.set_checked(self.focused))
        if source is None:threading.Thread(target=self.load_icons,daemon=True).start()
        self.timer=self.after(70,self.tick)

    def load_icons(self):
        while True:
            job=self.jobs.get()
            if job is None:return
            ident,path,stamp,aapt=job
            version='—';im=None
            try:
                output=updater.run_tool([aapt,'dump','badging',path])
                package=next((line for line in output.splitlines() if line.startswith('package:')),'')
                fields=dict(re.findall(r"(\w+)='([^']*)'",package))
                version=fields.get('versionName') or fields.get('versionCode') or '—'
                im=apk_icon(path,aapt,output)
            except Exception:pass
            self.loaded.put((ident,stamp,im,version))

    def request_icon(self,ident):
        path=Path(self.app.cfg['output_dir'])/'current'/(ident+'.apk')
        try:
            stat=path.stat();stamp=(stat.st_size,stat.st_mtime_ns)
            if self.fingerprints.get(ident)==stamp:return
            self.versions.pop(ident,None)
            self.fingerprints[ident]=stamp
            self.jobs.put((ident,path,stamp,Path(self.app.cfg['build_tools_dir'])/'aapt.exe'))
        except OSError:
            self.versions.pop(ident,None);self.images.pop(ident,None);self.fingerprints.pop(ident,None)

    def get_children(self):return tuple(self.rows)
    def delete(self,*ids):
        for ident in ids:self.rows.pop(ident,None)
        self.redraw()
    def insert(self,parent,index,iid,text,values,tags=()):
        self.rows[iid]=dict(zip(self.columns,values),text=text,tags=tags)
        self.request_icon(iid);self.redraw()
    def item(self,ident,**kwargs):
        if ident in self.rows:self.rows[ident].update(kwargs);self.redraw()
        return self.rows.get(ident,{})
    def set(self,ident,column,value):
        if ident in self.rows:self.rows[ident][column]=value;self.redraw()
    def focus(self):return self.focused
    def busy_app(self,ident,busy=True):
        if busy:self.active.add(ident)
        else:self.active.discard(ident)
        self.redraw()
    def click(self,event):
        self.canvas.focus_set()
        items=self.canvas.find_overlapping(self.canvas.canvasx(event.x),self.canvas.canvasy(event.y),self.canvas.canvasx(event.x),self.canvas.canvasy(event.y))
        for item in reversed(items):
            for tag in self.canvas.gettags(item):
                if tag.startswith('app:'):
                    self.focused=tag[4:]
                    if self.source is not None:self.source.focused=self.focused
                    self.app.set_checked(self.focused);return
    def redraw(self):
        self.revision+=1
        if not self.closed and self.pending is None:self.pending=self.after_idle(self.draw)
    def draw(self):
        self.pending=None;c=self.canvas;top=max(0,c.canvasy(0));c.delete('all');width=max(c.winfo_width(),220)
        cols=max(1,width//150);gap=8;cw=(width-gap*(cols+1))/cols;ch=124
        for index,(ident,row) in enumerate(self.rows.items()):
            x=gap+(index%cols)*(cw+gap);y=gap+(index//cols)*(ch+gap);cx=x+cw/2;tag='app:'+ident
            selected=row['text']=='☑';disabled='disabled' in row.get('tags',())
            c.create_rectangle(x,y,x+cw,y+ch,fill='#132013' if selected else PANEL,outline=GREEN if selected else LINE,width=2 if selected else 1,tags=tag)
            c.create_text(x+cw-16,y+18,text='✓' if selected else '+',fill=GREEN if selected else MUTED,font=('Arial',13,'bold'),tags=tag)
            c.create_oval(cx-29,y+9,cx+29,y+67,outline=LINE,width=3,tags=tag)
            if ident in self.active:c.create_arc(cx-29,y+9,cx+29,y+67,start=self.angle,extent=105,style='arc',outline=GREEN,width=4,tags=(tag,'spinner'))
            if ident in self.images:c.create_image(cx,y+38,image=self.images[ident],tags=tag)
            else:c.create_text(cx,y+38,text=row['name'][:2].upper(),fill=GREEN,font=('Arial',16,'bold'),tags=tag)
            c.create_text(cx,y+83,text=row['name'],fill=MUTED if disabled else TEXT,font=('Arial',10,'bold'),width=cw-16,tags=tag)
            c.create_text(cx,y+110,text=self.versions.get(ident,'—'),fill=MUTED,font=('Arial',9),width=cw-16,tags=tag)
        height=((len(self.rows)+cols-1)//cols)*(ch+gap)+gap
        c.configure(scrollregion=(0,0,width,height))
        c.yview_moveto(top/max(1,height))
        if not self.rows:c.create_text(width/2,70,text='Добавьте APK в каталог',fill=MUTED,font=('Arial',14))
    def tick(self):
        if self.closed:return
        if self.source is not None and self.seen_revision!=self.source.revision:
            self.seen_revision=self.source.revision;self.redraw()
        self.angle=(self.angle-18)%360
        for item in self.canvas.find_withtag('spinner'):self.canvas.itemconfigure(item,start=self.angle)
        try:
            while True:
                ident,stamp,im,version=self.loaded.get_nowait()
                if self.fingerprints.get(ident)!=stamp:continue
                self.versions[ident]=version
                if im is not None:
                    im.thumbnail((42,42),Image.Resampling.LANCZOS)
                    self.images[ident]=ImageTk.PhotoImage(im)
                else:self.images.pop(ident,None)
                self.redraw()
        except queue.Empty:pass
        self.timer=self.after(70,self.tick)
    def destroy(self):
        self.closed=True;self.jobs.put(None);self.after_cancel(self.timer)
        if self.pending:self.after_cancel(self.pending)
        super().destroy()
