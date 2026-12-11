"""Sequential installation cards, grouped by target device."""
import tkinter as tk
from tkinter import ttk, messagebox
from app_cards import BG,PANEL,GREEN,TEXT,MUTED,LINE


class Results(ttk.Frame):
    def __init__(self,parent,app):
        super().__init__(parent);self.app=app;self.entries={};self.mode='Установка';self.angle=0;self.pending=None;self.image_ids=set()
        self.canvas=tk.Canvas(self,bg=BG,highlightthickness=0)
        bar=ttk.Scrollbar(self,command=self.canvas.yview);bar.pack(side='right',fill='y')
        self.canvas.configure(yscrollcommand=bar.set);self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.redraw())
        self.canvas.bind('<MouseWheel>',lambda e:self.canvas.yview_scroll(-int(e.delta/120),'units'))
        self.canvas.bind('<Button-1>',self.details)
        self.timer=self.after(80,self.tick)

    def reset(self,mode):
        self.mode=mode;self.entries.clear();self.canvas.yview_moveto(0);self.redraw()

    def progress(self,serial,ident,message):
        self.entries.setdefault((serial,ident),dict(status='running',detail=''))['detail']=message
        self.redraw()

    def complete(self,result):
        self.entries[(result['device'],result['app'])]=dict(status=result['status'],detail=result['message'])
        self.redraw()

    def finish(self):
        for row in self.entries.values():
            if row['status']=='running':row.update(status='interrupted',detail='Операция не завершена. Проверьте журнал.')
        self.redraw()

    def details(self,event):
        for item in self.canvas.find_overlapping(self.canvas.canvasx(event.x),self.canvas.canvasy(event.y),self.canvas.canvasx(event.x),self.canvas.canvasy(event.y)):
            for tag in self.canvas.gettags(item):
                if tag.startswith('entry:'):
                    key=list(self.entries)[int(tag[6:])];row=self.entries[key]
                    messagebox.showinfo('Результат · '+key[0],self.name(key[1])+'\n\n'+row['detail'],parent=self);return

    def name(self,ident):
        return self.app.tree.rows.get(ident,{}).get('name',ident)

    def redraw(self):
        if self.pending is None:self.pending=self.after_idle(self.draw)

    def draw(self):
        self.pending=None;c=self.canvas;c.delete('all');width=max(200,c.winfo_width());cols=max(1,width//160);cw=(width-12)/cols;top=8
        groups={}
        for key,row in self.entries.items():groups.setdefault(key[0],[]).append((key,row))
        indices={key:i for i,key in enumerate(self.entries)}
        for serial,entries in groups.items():
            model=self.app.devices_by_label.get(serial,{}).get('model',serial)
            c.create_text(14,top+12,anchor='w',text=model+' · '+serial,fill=GREEN,font=('Arial',12,'bold'));top+=36
            for index,(key,row) in enumerate(entries):
                x=8+(index%cols)*cw;y=top+(index//cols)*160;cx=x+(cw-8)/2;tag='entry:'+str(indices[key]);status=row['status']
                c.create_rectangle(x,y,x+cw-8,y+150,fill=PANEL,outline=LINE,tags=tag)
                c.create_oval(cx-30,y+10,cx+30,y+70,outline=LINE,width=3,tags=tag)
                if status=='running':c.create_arc(cx-30,y+10,cx+30,y+70,start=self.angle,extent=110,style='arc',outline=GREEN,width=3,tags=(tag,'spinner'))
                image=self.app.tree.images.get(key[1])
                if image:c.create_image(cx,y+40,image=image,tags=tag)
                else:c.create_text(cx,y+40,text=self.name(key[1])[:2].upper(),fill=GREEN,font=('Arial',17,'bold'),tags=tag)
                c.create_text(cx,y+89,text=self.name(key[1]),fill=TEXT,font=('Arial',10,'bold'),width=cw-18,tags=tag)
                label=self.mode if status=='running' else ('Готово' if status=='ok' and self.mode!='Проверка' else ('Проверено' if status=='ok' else 'Ошибка' if status=='error' else 'Не завершено'))
                c.create_text(cx,y+121,text=label,fill='#ff8a00' if status in ('error','interrupted') else GREEN,font=('Arial',11,'bold'),tags=tag)
            top+=((len(entries)+cols-1)//cols)*160+12
        if not groups:c.create_text(20,30,anchor='w',text='Здесь по очереди появятся приложения во время установки.',fill=MUTED,font=('Arial',11))
        c.configure(scrollregion=(0,0,width,top))

    def tick(self):
        self.angle=(self.angle-18)%360
        for item in self.canvas.find_withtag('spinner'):self.canvas.itemconfigure(item,start=self.angle)
        ids=set(self.app.tree.images)
        if ids!=self.image_ids:self.image_ids=ids;self.redraw()
        self.timer=self.after(80,self.tick)

    def destroy(self):
        self.after_cancel(self.timer)
        if self.pending:self.after_cancel(self.pending)
        super().destroy()
