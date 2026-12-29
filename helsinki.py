"""Render local Helsinki movement against one fixed metro map."""

import bisect
import collections
import datetime as dt
import math

from PIL import ImageDraw

import render as r
from timeline import METROS, distance
from video import encode_mp4

AREA = 'Helsinki metro'
CENTER, RADIUS_KM = METROS[AREA]
ACCENTS = ('#8adaf1', '#a5f6cf', '#ffc786', '#e4a8e8')
CITIES = (
    ('Espoo', (24.65, 60.205)),
    ('Helsinki', (24.944, 60.169)),
    ('Vantaa', (25.037, 60.295)),
    ('Kauniainen', (24.73, 60.211)),
)

def metro_xy(p):
    return ((p[0]-CENTER[0])*111.195*math.cos(math.radians(CENTER[1])),
            (p[1]-CENTER[1])*111.195)


def clip_segment(a, b):
    start, p = a
    end, q = b
    x, y = metro_xy(p)
    u, v = metro_xy(q)
    dx, dy = u-x, v-y
    length_sq = dx*dx+dy*dy
    if length_sq == 0:
        return None
    dot = x*dx+y*dy
    discriminant = dot*dot - length_sq*(x*x+y*y-RADIUS_KM**2)
    if discriminant <= 0:
        return None
    root = math.sqrt(discriminant)
    low = max(0, (-dot-root)/length_sq)
    high = min(1, (-dot+root)/length_sq)
    if low>=high:
        return None
    def sample(fraction):
        return (r.mix(start,end,fraction), tuple(r.mix(a,b,fraction) for a,b in zip(p,q)))
    return sample(low), sample(high)


def load_routes(data):
    source_rows = {}
    for year in sorted(data):
        for row in data[year]['local']:
            if row['area'] != AREA or row['mode'] == 'FLYING':
                continue
            key = (row['t'],row['u'],tuple(row['p']),tuple(row['q']))
            source_rows[key] = (year, row)
    grouped=collections.defaultdict(list)
    for year, row in sorted(source_rows.values(),key=lambda item:item[1]['t']):
        pieces=[]
        for start,end,solid in row['points']:
            segment=clip_segment(start,end)
            if segment:
                pieces.append((*segment,solid))
        if not pieces:
            continue
        start,p=pieces[0][0]
        finish,q=pieces[-1][1]
        item={**row,'t':start,'u':finish,'p':p,'q':q,'points':pieces,
              'km':sum(distance(a[1],b[1]) for a,b,_ in pieces)}
        grouped[year].append(r.Event(item))
    return grouped


def timeline(grouped):
    events=[]
    scenes=[]
    for year, routes in sorted(grouped.items()):
        seconds = max(8,min(46,round(1.17*math.sqrt(len(routes)))))
        weights=[max(.53,min(2.6,math.sqrt((route.u-route.t)/180))) for route in routes]
        endings=[0]
        for weight in weights:
            endings.append(endings[-1]+weight)
        offset=len(events)
        year_start=routes[0].t
        for _ in range(round(1.1*r.FPS)):
            scenes.append((year,offset,0,year_start,False))
        for i in range(1,seconds*r.FPS+1):
            cursor=i/(seconds*r.FPS)*endings[-1]
            idx=min(len(routes)-1,bisect.bisect_right(endings,cursor)-1)
            progress=(cursor-endings[idx])/weights[idx]
            when=r.mix(routes[idx].t,routes[idx].u,progress)
            scenes.append((year,offset+idx,progress,when,False))
        events.extend(routes)
    for _ in range(4*r.FPS):
        scenes.append((max(grouped),len(events),0,events[-1].u,True))
    return events,scenes


class Painter:
    def __init__(self, base, city, events, years, timezone):
        self.events=events
        self.years=years
        self.timezone=timezone
        self.accents={year: ACCENTS[i%len(ACCENTS)] for i,year in enumerate(years)}
        first, last = (dt.datetime.fromtimestamp(t,timezone) for t in (events[0].t,events[-1].u))
        self.period=f'{first:%b %Y} – {last:%b %Y}'.upper()
        bounds=r.camera_bounds(events)
        x=(bounds[0]+bounds[2])/2
        y=(bounds[1]+bounds[3])/2+.000045
        width=max((bounds[2]-bounds[0])*1.24,(bounds[3]-bounds[1])*1.25,.00225)
        self.width=width
        left=x-width/2
        top=y-.77*width
        self.view=(left,top,left+width,top+r.H*width/r.W)
        self.project=lambda point: ((point[0]-left)*r.W/width,(point[1]-top)*r.W/width)
        self.image=r.texture(x,y,width,*base)
        patch=r.texture(x,y,width,*city).convert('RGBA')
        self.image.paste(patch,(0,0),patch.getchannel('A'))
        self.finished=0
        self.km=[0]
        for route in events:
            self.km.append(self.km[-1]+route.km)

    def draw(self, scene):
        year, finished, progress, when, ending=scene
        if finished>self.finished:
            painter=ImageDraw.Draw(self.image)
            for route in self.events[self.finished:finished]:
                r.route(painter,route,self.project,self.view,self.width)
            self.finished=finished
        frame=self.image.copy()
        painter=ImageDraw.Draw(frame)
        if not ending:
            for route in self.events[max(0,finished-9):finished]:
                r.route(painter,route,self.project,self.view,self.width,strong=True)
            if progress>0 and finished<len(self.events):
                active=self.events[finished]
                r.route(painter,active,self.project,self.view,self.width,stop=when,strong=True)
        for name,p in CITIES:
            x,y=self.project(r.merc(p))
            painter.ellipse((x-3,y-3,x+3,y+3),fill=r.TEXT)
            if name=='Kauniainen':
                r.stamp(frame,x+7,y-9,name,18,r.TEXT,'Sans-Bold','lb',2)
            elif name=='Espoo':
                r.stamp(frame,x-6,y+8,name,18,r.TEXT,'Sans-Bold','rt',2)
            else:
                r.stamp(frame,x+7,y,name,20,r.TEXT,'Sans-Bold','lm',2)
        frame.paste(r.SHADE,(0,0),r.SHADE)
        r.stamp(frame,38,52,'HELSINKI METRO',18,r.MINT,'SansMono')
        r.stamp(frame,35,89,'Helsinki in motion',48,r.TEXT,'Sans-Bold')
        r.stamp(frame,39,151,self.period,16,r.MUTED,'SansMono')
        accent=self.accents[year]
        if ending:
            period='RECORDED TOTAL'
            distance_km=self.km[-1]
            subtitle='Recorded Helsinki metro routes'
        else:
            period=dt.datetime.fromtimestamp(when,self.timezone).strftime('%B %Y').upper()
            distance_km=self.km[finished]+(self.events[finished].km*progress if progress else 0)
            subtitle='Approximate distance along mapped routes'
        r.stamp(frame,38,871,period,21,accent,'SansMono')
        r.stamp(frame,34,900,f'{distance_km:,.0f} km',64,r.TEXT,'Sans-Bold')
        r.stamp(frame,39,977,subtitle,20,r.MUTED)
        draw=ImageDraw.Draw(frame)
        for i,mark in enumerate(self.years):
            cell=(r.W-78)/len(self.years)
            left=39+i*cell
            width=cell-5
            active=ending or mark<=year
            draw.rounded_rectangle((left,1028,left+width,1032),radius=2,
                                   fill=self.accents[mark] if active else '#516772')
            r.stamp(frame,left,1041,str(mark),16,self.accents[mark] if active else r.MUTED,'SansMono')
        r.stamp(frame,39,1074,'Solid: close samples  /  Dashed: approximate',13,r.MUTED)
        r.stamp(frame,39,1097,'© OpenStreetMap contributors  /  osm.org/copyright  /  Natural Earth',12,r.MUTED)
        return frame


def render_helsinki(grouped, output, timezone, audio=None):
    events, scenes = timeline(grouped)
    painter = Painter(r.prepare_maps(),r.city_map(AREA),events,sorted(grouped),timezone)
    frames = (painter.draw(scene) for scene in scenes)
    print(f"Rendering {output.name} ({len(scenes)/r.FPS:.1f}s)", flush=True)
    encode_mp4(output,frames,(r.W,r.H),r.FPS,len(scenes),audio,maxrate="440k")
