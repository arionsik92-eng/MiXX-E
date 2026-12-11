import tkinter as tk
from tkinter import ttk
import device_tab
from app_cards import BG,MUTED


class DeviceColumns(ttk.Frame):
    def __init__(self,parent,app,base,names):
        super().__init__(parent);self.app=app;self.base=base;self.names=names;self.cards={}
        self.canvas=tk.Canvas(self,bg=BG,highlightthickness=0)
        vertical=ttk.Scrollbar(self,orient='vertical',command=self.canvas.yview);vertical.pack(side='right',fill='y')
        horizontal=ttk.Scrollbar(self,orient='horizontal',command=self.canvas.xview);horizontal.pack(side='bottom',fill='x')
        self.canvas.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        self.canvas.pack(fill='both',expand=True)
        self.content=ttk.Frame(self.canvas);self.canvas.create_window((0,0),window=self.content,anchor='nw')
        self.content.bind('<Configure>',lambda e:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<MouseWheel>',lambda e:self.canvas.yview_scroll(-int(e.delta/120),'units'))
        self.hint=ttk.Label(self.content,text='Отметьте приставки сверху и нажмите «Открыть выбранные».',foreground=MUTED)
        self.hint.grid(row=0,column=0,padx=20,pady=30)

    def show(self,devices):
        self.hint.grid_remove()
        for card in self.cards.values():card.master.grid_remove()
        for index,device in enumerate(devices):
            serial=device['serial']
            if serial not in self.cards:
                host=ttk.Frame(self.content,width=430)
                card=device_tab.DeviceTab(self.app,host,device,self.base,self.names)
                card.pack(fill='both',expand=True);host.pack_propagate(False)
                host.configure(height=810)
                self.cards[serial]=card;self.app.device_tabs[serial]=card
            host=self.cards[serial].master;host.grid(row=0,column=index,sticky='n',padx=6,pady=6)
        if not devices:self.hint.grid()
        self.canvas.xview_moveto(0);self.canvas.yview_moveto(0)
