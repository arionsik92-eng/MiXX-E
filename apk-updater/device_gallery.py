"""Model images copied from the user's MiXX-E inventory gallery."""
import json
from pathlib import Path
import re
from PIL import Image, ImageTk
from tkinter import ttk


def key(value):return re.sub(r'[^\w]','',value.casefold().replace('_',''))


def find(model,root):
    root=Path(root).resolve()
    try:entries=json.loads((root/'catalog.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):return None
    matches=[]
    for entry in entries:
        if key(model) not in [key(s) for s in [entry['name']]+entry.get('aliases',[])]:continue
        path=(root/entry['file']).resolve()
        if path.is_relative_to(root) and path.is_file():matches.append(path)
    return matches[0] if len(set(matches))==1 else None


class DevicePhoto(ttk.Frame):
    def __init__(self,parent,root,size=(140,76)):
        super().__init__(parent,width=size[0]);self.root=root;self.photo=None;self.size=size
        self.picture=ttk.Label(self,anchor='center');self.picture.pack(fill='x')
        self.caption=ttk.Label(self,text='Фото приставки',anchor='center',wraplength=145);self.caption.pack(fill='x')

    def show(self,device):
        self.photo=None;self.picture.configure(image='',text='')
        if not device:
            self.caption.configure(text='Фото приставки');return
        model=device['model'];path=find(model,self.root)
        if path:
            try:
                with Image.open(path) as image:
                    image=image.convert('RGBA');image.thumbnail(self.size,Image.Resampling.LANCZOS)
                    self.photo=ImageTk.PhotoImage(image)
                self.picture.configure(image=self.photo)
            except (OSError,ValueError):pass
        if self.photo is None:self.picture.configure(text='Нет фото в галерее')
        self.caption.configure(text=model)
