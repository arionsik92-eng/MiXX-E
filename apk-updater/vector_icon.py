"""Render simple Android launcher vectors, using their original resource data."""
import re
import struct
from PIL import Image, ImageDraw
from reportlab.graphics.svgpath import SvgPath
import updater


def render(path,name,aapt,resources,depth=0):
    if depth>4:return None
    text=updater.run_tool([aapt,'dump','xmltree',path,name])
    def color(value):
        if value.startswith('@'):
            found=re.search(r'resource '+re.escape(value[1:])+r' .*? d=(0x[0-9a-f]+)',resources)
            if not found:raise ValueError('Unresolved color')
            value=found[1]
        number=int(re.findall(r'0x[0-9a-f]+',value)[-1],16)
        return ((number>>16)&255,(number>>8)&255,number&255,(number>>24)&255)
    def number(value):return struct.unpack('!f',bytes.fromhex(re.findall(r'0x([0-9a-f]{8})',value)[-1]))[0]
    if 'E: adaptive-icon' in text:
        layers=[]
        for reference in re.findall(r'android:drawable[^=]*=(@0x[0-9a-f]+)',text):
            match=re.search(r'resource '+reference[1:]+r' .*?\n\s+\(string\d*\) "([^"]+)"',resources)
            if match:layer=render(path,match[1],aapt,resources,depth+1)
            else:layer=Image.new('RGBA',(256,256),color(reference))
            if layer is None:return None
            layers.append(layer)
        result=Image.new('RGBA',(256,256))
        for layer in layers:result.alpha_composite(layer)
        return result
    if 'E: shape' in text:
        match=re.search(r'android:color[^=]*=(.*)',text)
        return Image.new('RGBA',(256,256),color(match[1])) if match else None
    if 'E: vector' not in text:return None
    width=height=0.;sx=sy=1.;tx=ty=0.;paths=[];current=None
    for line in text.splitlines():
        if 'E: path ' in line:
            current={};paths.append(current)
        match=re.search(r'android:(\w+)\([^)]*\)=(.*)',line)
        if not match:continue
        key,value=match.groups()
        if key=='viewportWidth':width=number(value)
        elif key=='viewportHeight':height=number(value)
        elif key=='scaleX':sx=number(value)
        elif key=='scaleY':sy=number(value)
        elif key=='translateX':tx=number(value)
        elif key=='translateY':ty=number(value)
        elif key=='fillColor' and current is not None:current['color']=color(value)
        elif key=='pathData' and current is not None:current['path']=value.split('"')[1]
    if not width or not height:return None
    result=Image.new('RGBA',(256,256));draw=ImageDraw.Draw(result)
    for entry in paths:
        shape=SvgPath(entry['path']);points=iter(shape.points);polygon=[];last=(0,0)
        def point():return (next(points),next(points))
        def flush():
            if len(polygon)>2:draw.polygon([((x*sx+tx)*256/width,(y*sy+ty)*256/height) for x,y in polygon],fill=entry.get('color',(0,0,0,255)))
        for operation in shape.operators:
            if operation==0:flush();polygon=[point()];last=polygon[-1]
            elif operation==1:last=point();polygon.append(last)
            elif operation==2:
                start=last;a=point();b=point();end=point()
                for n in range(1,25):
                    t=n/24;u=1-t
                    polygon.append(tuple(u**3*start[k]+3*u*u*t*a[k]+3*u*t*t*b[k]+t**3*end[k] for k in (0,1)))
                last=end
            elif operation==3:flush();polygon=[]
        flush()
    return result
