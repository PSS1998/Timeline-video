"""Render a satellite globe and a chronological set of country trips."""
from functools import lru_cache
from io import BytesIO
import math
import zipfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from render import ASSETS
from video import encode_mp4

W,H,FPS=720,1280,24
CX,CY=W/2,H*.64
D=4.5
LIMB=math.sqrt(D*D-1)
BACK=np.array((29,29,31),dtype=np.float32)
FONT=ASSETS/'fonts'/'DejaVuSans-Bold.ttf'


def esc(t):
    x=max(0,min(1,t))
    return x*x*(3-2*x)


def xyz(coords):
    radians=np.radians(np.asarray(coords,dtype=np.float32))
    x,y=radians[...,0],radians[...,1]
    return np.stack((np.cos(y)*np.cos(x),np.cos(y)*np.sin(x),np.sin(y)),axis=-1)


def curve(a,b,progress):
    t=np.asarray(progress,dtype=np.float32)
    angle=math.acos(float(np.clip(np.dot(a,b),-1,1)))
    if angle<1e-5:
        return (1-t[...,None])*a+t[...,None]*b
    if abs(math.sin(angle))<1e-5:
        axis=np.eye(3,dtype=np.float32)[np.argmin(np.abs(a))]
        tangent=np.cross(axis,a)
        tangent/=np.linalg.norm(tangent)
        return np.cos(t*math.pi)[...,None]*a+np.sin(t*math.pi)[...,None]*tangent
    return (np.sin((1-t)*angle)[...,None]*a+np.sin(t*angle)[...,None]*b)/math.sin(angle)


def basis(front):
    front=front/np.linalg.norm(front)
    east=np.array((-front[1],front[0],0),dtype=np.float32)
    east=east/max(.0001,np.linalg.norm(east))
    return np.stack((east,np.cross(front,east),front),axis=0)


def orbit(rotation,points,radius):
    x,y,z=np.asarray(points,dtype=np.float32).transpose(1,0)
    def dot(vector):
        return x*vector[0]+y*vector[1]+z*vector[2]
    u,v,depth=(dot(k) for k in rotation)
    factor=radius*LIMB/(D-depth)
    px,py=CX+u*factor,CY-v*factor
    q=(u*u+v*v)/(D-depth)**2
    disc=1-(D*D-1)*q
    surface=D-(D-np.sqrt(np.maximum(0,disc)))/(1+q)
    return np.stack((px,py),axis=1), (disc<0)|(depth>=surface-.003)


class Globe:
    def __init__(self):
        self.textures=[]
        with Image.open(ASSETS/'blue-marble.jpg') as earth:
            for width in [10800,5400,2700]:
                self.textures.append(np.array(earth.resize((width,width//2),Image.Resampling.LANCZOS)))
        self.px=np.arange(W,dtype=np.float32)-CX
        self.py=CY-np.arange(H,dtype=np.float32)

    def frame(self,rotation,radius):
        xx=self.px[None,:]/(radius*LIMB)
        yy=self.py[:,None]/(radius*LIMB)
        rr=xx*xx+yy*yy
        disc=1-(D*D-1)*rr
        root=np.sqrt(np.maximum(disc,0))
        t=(D-root)/(1+rr)
        px,py,pz=xx*t,yy*t,D-t
        east,north,front=rotation
        a=east[0]*px+north[0]*py+front[0]*pz
        b=east[1]*px+north[1]*py+front[1]*pz
        c=east[2]*px+north[2]*py+front[2]*pz
        u=np.arctan2(b,a)/(2*math.pi)+.5
        v=.5-np.arcsin(np.clip(c,-1,1))/math.pi
        atlas=self.textures[0 if radius>=1000 else 1 if radius>=520 else 2]
        tw,th=atlas.shape[1],atlas.shape[0]
        ix=(u*tw).astype(np.int32)%tw
        iy=np.clip((v*th).astype(np.int32),0,th-1)
        pixels=atlas[iy,ix].astype(np.float32)
        light=.86+.14*root+.055*py-.04*px
        pixels*=light[...,None]
        limb=np.clip(1-root*5,0,1)**2
        pixels+=limb[...,None]*np.array([4,10,21],dtype=np.float32)
        edge=disc>-.006
        alpha=np.clip(disc*radius*.39+.5,0,1)
        image=np.clip(BACK+(pixels-BACK)*alpha[...,None],0,255).astype(np.uint8)
        image[~edge]=BACK.astype(np.uint8)
        return Image.fromarray(image,'RGB')


def make_path(row):
    u,v=xyz([row['p'],row['q']])
    progress=np.linspace(0,1,81,dtype=np.float32)
    bulge=(.035+min(.23,row['km']/58000)) if row['mode']=='air' or (row['mode']=='unknown' and row['km']>400) else min(.025,.006+row['km']/50000)
    lifted=curve(u,v,progress)*(1.002+bulge*np.sin(np.pi*progress))[...,None]
    return lifted,u,v


def strokes(draw, xy, visible, color, width):
    mask=np.concatenate(([False],visible,[False]))
    cuts=np.flatnonzero(mask[1:]!=mask[:-1])
    for i,j in zip(cuts[::2],cuts[1::2]):
        if j-i>1:
            draw.line([tuple(p) for p in xy[i:j]],fill=color,width=width,joint='curve')


@lru_cache(maxsize=40)
def flag_image(code):
    if not code or len(code)!=2:
        return None
    with zipfile.ZipFile(ASSETS/'country-flags.zip') as zip_file:
        try:
            data=zip_file.read(code.lower()+'.png')
        except KeyError:
            return None
    with Image.open(BytesIO(data)) as image:
        flag=image.convert('RGBA')
        flag.thumbnail((36,24),Image.Resampling.LANCZOS)
        return flag


@lru_cache(maxsize=60)
def label_image(name,code,small=False):
    size=25 if small else 34
    text=ImageFont.truetype(str(FONT),size)
    flag=flag_image(code)
    offset=(flag.width+10) if flag else 0
    width=math.ceil(text.getlength(name))+offset+28
    height=size+16
    image=Image.new('RGBA',(width,height))
    d=ImageDraw.Draw(image)
    d.rounded_rectangle((0,0,width-1,height-1),radius=13,fill=(15,27,40,198))
    if flag:image.alpha_composite(flag,(13,(height-flag.height)//2))
    d.text((13+offset,height/2),name,fill=(255,255,255),font=text,anchor='lm',stroke_width=0)
    return image


def show_label(image,label,screen,visible,active=False,fallback=None):
    x,y=screen
    if not visible or not(25<x<W-25 and 94<y<H-125):
        if fallback is None:return
        x,y=fallback
    else:
        d=ImageDraw.Draw(image)
        radius=8 if active else 5
        d.ellipse((x-radius,y-radius,x+radius,y+radius),fill='#258bea',outline='#e7f5ff',width=2)
    badge=label_image(*label,not active)
    px=round(np.clip(x-badge.width/2,16,W-16-badge.width))
    py=round(np.clip(y-badge.height-15,65,H-145))
    image.paste(badge,(px,py),badge)


def marker(image,xy,angle,mode):
    is_air=mode=='air'
    if is_air:
        outline=[(0,-25),(3,-23),(5,-7),(22,4),(22,9),(5,4),(4,17),(11,22),(11,26),
                 (0,23),(-11,26),(-11,22),(-4,17),(-5,4),(-22,9),(-22,4),(-5,-7),(-3,-23)]
        shadow=[(x+1.6,y+2.7) for x,y in outline]
        detail=[(0,-22),(1,-7),(4,-1),(2,14),(0,18)]
    elif mode in ('train','boat','road'):
        outline=[(-7,-14),(7,-14),(10,-9),(10,10),(6,14),(-6,14),(-10,9),(-10,-9)]
        shadow=[(x+1.6,y+2.7) for x,y in outline]
        detail=[(-5,-8),(5,-8),(5,-3),(-5,-3),(-5,-8)]
    else:
        d=ImageDraw.Draw(image)
        x,y=xy
        d.ellipse((x-7,y-7,x+7,y+7),fill='#f7fbff',outline='#073365',width=2)
        return
    c,s=math.cos(angle),math.sin(angle)
    def p(items):return [(xy[0]+x*c-y*s,xy[1]+x*s+y*c) for x,y in items]
    d=ImageDraw.Draw(image)
    d.polygon(p(shadow),fill='#17304b')
    d.polygon(p(outline),fill='#f4fbff')
    d.line(p(detail),fill='#85a7c8',width=2)


class Sequence:
    def __init__(self, itinerary, duration):
        self.duration=duration
        self.runs=itinerary['runs']
        self.earth=Globe()
        self.paths=[]
        self.outlines={name:[xyz(seg)*1.0013 for seg in rings] for name,rings in itinerary['outlines'].items()}
        self.directions=[]
        self.zoom=[]
        weights=[]
        for row in self.runs:
            path,a,b=make_path(row)
            self.paths.append(path)
            self.directions.append((a,b))
            k=row['km']
            radius=max(550,min(1550,1470-245*math.log1p(k/450)))
            self.zoom.append(radius)
            weights.append(.61+.34*min(1,math.log1p(k/180)/4))
        self.all_paths=np.vstack(self.paths)
        self.step=len(self.paths[0])
        self.bounds=np.insert(np.cumsum(weights)/sum(weights)*(self.duration-4.1),0,0)+1.35

    def draw(self,t):
        idx=int(np.clip(np.searchsorted(self.bounds,t,side='right')-1,0,len(self.runs)-1))
        start,end=self.bounds[idx:idx+2]
        f=np.clip((t-start)/(end-start),0,1)
        track=float(.10*f+.90*esc(f))
        row=self.runs[idx]
        p,q=self.directions[idx]
        look=curve(p,q,min(1,track*1.06+.035*math.sin(math.pi*f)))
        zoom=self.zoom[idx]
        prior=self.zoom[idx-1] if idx else 620
        following=self.zoom[idx+1] if idx+1<len(self.runs) else 730
        before=(prior+zoom)/2 if idx else 620
        after=(following+zoom)/2
        radius=float((1-esc(f*2))*before+esc(f*2)*zoom) if f<.5 else float((1-esc(2*f-1))*zoom+esc(2*f-1)*after)
        if t<start and idx==0:
            look=p
            radius=590+30*esc(t/start)
        if t>self.bounds[-1]:
            e=esc((t-self.bounds[-1])/(self.duration-self.bounds[-1]))
            last=np.array(self.runs[-1]['q'],dtype=np.float32)
            look=curve(q,xyz((last[0]-24,min(75,last[1]+4))),e*.74)
            radius=(1-e)*after+e*540
        rotation=basis(look)
        image=self.earth.frame(rotation,radius)
        draw=ImageDraw.Draw(image)
        route_end=(idx+1)*self.step
        xy,vis=orbit(rotation,self.all_paths[:route_end],radius)
        visible_history=idx if t>=self.bounds[0] else 0
        for i in range(visible_history):
            a,b=i*self.step,(i+1)*self.step
            strokes(draw,xy[a:b],vis[a:b],'#082955',5)
            strokes(draw,xy[a:b],vis[a:b],'#1a73d0',3)
        active_name=row['dest'][0] if f>.59 else row['origin'][0]
        for ring in self.outlines.get(active_name,()):
            outline,visible=orbit(rotation,ring,radius)
            if np.all(visible):
                inside=np.all((outline>=(-100,-100))&(outline<=(W+100,H+100)))
                if inside:
                    ImageDraw.Draw(image,'RGBA').polygon([tuple(x) for x in outline],fill=(15,127,230,30))
            strokes(draw,outline,visible,'#358bd6',2)
        if f>0:
            last=max(2,round(track*(self.step-1))+1)
            a=idx*self.step
            chunk=xy[a:a+last]
            visible=vis[a:a+last]
            strokes(draw,chunk,visible,'#082e5f',8)
            strokes(draw,chunk,visible,'#2d9cff',5)
            if f<.94 and visible[-1]:
                vx,vy=chunk[-1]-chunk[-2]
                if np.hypot(vx,vy)>.1:
                    marker(image,chunk[-1],math.atan2(float(vx),-float(vy)),row['mode'])
        surface,front=orbit(rotation,np.stack((p,q))*1.002,radius)
        if f<.45:
            show_label(image,row['origin'],surface[0],front[0],active=True)
        if f>=.24:
            show_label(image,row['dest'],surface[1],front[1],active=True,
                       fallback=(W*.5,H*.90) if f>=.45 and f<.83 else None)
        if t>=self.bounds[-1]+.8:
            flag=label_image(*row['dest'])
            if not(24<surface[1,0]<W-24 and 94<surface[1,1]<H-125):
                image.paste(flag,((W-flag.width)//2,round(H*.84)),flag)
        return image


def render_globe(itinerary, output, audio=None, duration=None):
    runs=itinerary['runs']
    if duration is None:
        duration=max(8,round((4.1+.72*len(runs))*2)/2)
    frame_count=round(duration*FPS)
    duration=frame_count/FPS
    sequence=Sequence(itinerary,duration)
    images=(sequence.draw(frame/FPS) for frame in range(frame_count))
    print(f"Rendering {output.name} ({len(runs)} crossings, {duration:.1f}s)",flush=True)
    encode_mp4(output,images,(W,H),FPS,frame_count,audio,maxrate="1400k",crf=21)
