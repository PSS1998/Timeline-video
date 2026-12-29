"""Map drawing and camera animation for annual Timeline videos."""

import bisect
import collections
import datetime as dt
import functools
import math
from pathlib import Path
import zipfile

from PIL import Image, ImageDraw, ImageFont
import shapefile

from video import encode_mp4

ASSETS = Path(__file__).resolve().parent / "assets"
W, H, FPS = 640, 1136, 24
SEA = '#0c1b2e'
LAND = '#293e44'
TEXT = '#f6f8f5'
MUTED = '#b7c7c9'
MINT = '#a5f6cf'
COLORS = {
    'FLYING': ('#f8cc72', 'Flight'), 'IN_TRAIN': ('#60e7d8', 'Train'),
    'IN_BUS': ('#88c6ff', 'Bus'), 'IN_PASSENGER_VEHICLE': ('#f7a2b5', 'Road'),
    'MOTORCYCLING': ('#f7a2b5', 'Motorcycle'), 'IN_FERRY': ('#88c6ff', 'Ferry'),
    'IN_TRAM': ('#60e7d8', 'Tram'), 'IN_SUBWAY': ('#60e7d8', 'Metro'),
    'WALKING': ('#a5f6cf', 'Walk'), 'CYCLING': ('#a5f6cf', 'Bike'),
}
CITY_BOXES = {'Helsinki metro': (24.56, 60.07, 25.29, 60.40),
              'Antwerp': (4.13, 50.97, 4.71, 51.42)}
CITY_LABELS = [('Helsinki', (24.941, 60.169)), ('Espoo', (24.656, 60.205)),
               ('Vantaa', (25.036, 60.294)), ('Antwerp', (4.402, 51.221)),
               ('Berchem', (4.431, 51.191)), ('Mortsel', (4.467, 51.171))]


def merc(point):
    x, y = point
    return ((x + 180) / 360, (1 - math.asinh(math.tan(math.radians(y))) / math.pi) / 2)


def ease(t):
    t = min(1, max(0, t))
    return t * t * (3 - 2 * t)


def mix(a, b, f):
    return a + (b - a) * f


@functools.lru_cache(None)
def font(size, face='Sans'):
    return ImageFont.truetype(str(ASSETS / 'fonts' / ('DejaVu' + face + '.ttf')),
                              size, layout_engine=ImageFont.Layout.BASIC)


@functools.lru_cache(maxsize=2048)
def text_stamp(value, size, fill, face, anchor, stroke):
    typeface=font(size,face)
    left,top,right,bottom=typeface.getbbox(value,anchor=anchor,stroke_width=stroke)
    tile=Image.new('RGBA',(max(1,right-left),max(1,bottom-top)))
    ImageDraw.Draw(tile).text((-left,-top),value,font=typeface,fill=fill,anchor=anchor,
                              stroke_width=stroke,stroke_fill='#0b1722')
    return tile,tile.getchannel('A'),left,top


def stamp(image, x, y, value, size, fill=TEXT, face='Sans', anchor='lt', stroke=0):
    tile, mask, left, top=text_stamp(value,size,fill,face,anchor,stroke)
    image.paste(tile,(round(x)+left,round(y)+top),mask)


def geography(name):
    with zipfile.ZipFile(ASSETS / (name + '.zip')) as archive:
        with shapefile.Reader(**{suffix: archive.open(next(
                entry for entry in archive.namelist() if entry.endswith('.' + suffix)))
                for suffix in ('shp', 'shx', 'dbf')}, encodingErrors='replace') as reader:
            return reader.shapeRecords()


def base_map(left, top, right, bottom, scale):
    size = (round((right - left) * scale), round((bottom - top) * scale))
    im = Image.new('RGB', size, SEA)
    d = ImageDraw.Draw(im)
    for name, fill, border in [('countries', LAND, '#537074'), ('lakes', SEA, None),
                               ('rivers', '#436472', None)]:
        for lo, hi, path in SHAPES[name]:
            if lo[0] > right or hi[0] < left or lo[1] > bottom or hi[1] < top:
                continue
            p = [((x - left) * scale, (y - top) * scale) for x, y in path]
            if name == 'rivers':
                d.line(p, fill, width=1)
            else:
                d.polygon(p, fill=fill, outline=border)
    return im


def texture(x, y, width, bounds, atlas):
    left, top, scale = bounds
    step = width * scale / W
    return atlas.transform((W, H), Image.Transform.AFFINE,
                           (step, 0, (x - width / 2 - left) * scale,
                            0, step, (y - width * .77 - top) * scale),
                           Image.Resampling.BILINEAR, fillcolor=SEA if atlas.mode == 'RGB' else None)


def city_map(area):
    left, bottom = merc(CITY_BOXES[area][:2])
    _, top = merc(CITY_BOXES[area][2:])
    n = 2 ** 13
    bounds = math.floor(left*n)/n, math.floor(top*n)/n, n*256
    path = ASSETS / ('city-map-' + area.split()[0] + '.png')
    with Image.open(path) as image:
        return bounds, image.convert('RGBa')


@functools.lru_cache(maxsize=1)
def prepare_maps():
    for name in ('countries', 'lakes', 'rivers'):
        for record in geography(name):
            shape = record.shape
            for i, j in zip(shape.parts, list(shape.parts)[1:] + [len(shape.points)]):
                path = list(map(merc, shape.points[i:j]))
                xx, yy = zip(*path)
                SHAPES[name].append(((min(xx), min(yy)), (max(xx), max(yy)), path))
    for record in geography('places'):
        data = {key.upper():value for key,value in record.record.as_dict().items()}
        if data['POP_MAX'] > 450000 or data.get('ADM0CAP', 0):
            PLACES.append((merc(record.shape.points[0]), data['NAME'], data['POP_MAX']))
    PLACES.sort(key=lambda item: -item[2])
    return ((0, 0, 8200), base_map(0, 0, 1, 1, 8200))


def describe(value):
    return {'Antwerpen': 'Antwerp', 'Sint-Amandsberg': 'Ghent', 'Kilo': 'Espoo',
            'Otaniemi': 'Espoo', 'Brugge': 'Bruges', 'Recorded location': 'Recorded pin',
            'Mestre': 'Venice Mestre', 'Sector 1': 'Bucharest'}.get(value, value)


class Event:
    def __init__(self, data):
        self.km = data['km']
        self.mode = data['mode']
        self.area = data.get('area')
        self.t, self.u = data['t'], data['u']
        self.p, self.q = merc(data['p']), merc(data['q'])
        self.points = [(a, b, merc(p), merc(q), solid) for (a, p), (b, q), solid in data['points']]
        self.color, self.label = COLORS.get(self.mode, ('#c2d1d7', 'Recorded movement'))
        self.names = tuple(describe(data.get(key, '')) for key in ('origin', 'dest'))
        xs, ys = zip(*(p for _, _, a, b, _ in self.points for p in (a, b)))
        self.bounds = min(xs), min(ys), max(xs), max(ys)


def camera_path(start, end):
    """Interpolate pan and zoom together in Mercator coordinates."""
    x, y, w = start
    u, v, z = end
    distance = math.hypot(u-x, v-y)
    if distance < 1e-9:
        return lambda t: (mix(x,u,t), mix(y,v,t), math.exp(mix(math.log(w),math.log(z),t)))
    travel = 1.25 * distance
    a = -math.asinh((z*z-w*w+travel*travel)/(2*w*travel))
    b = -math.asinh((z*z-w*w-travel*travel)/(2*z*travel))
    def pose(t):
        curve = mix(a,b,t)
        shift = w/travel * (math.cosh(a)*math.tanh(curve)-math.sinh(a))
        return (mix(x,u,shift), mix(y,v,shift), w*math.cosh(a)/math.cosh(curve))
    return pose


def camera_bounds(events):
    return tuple(
        (min if i < 2 else max)(event.bounds[i] for event in events)
        for i in range(4)
    )


def viewport(bounds, local):
    left, top, right, bottom = bounds
    width = max((right-left)*1.48, (bottom-top)*1.14, .00105 if local else .019)
    return (left+right)/2, (top+bottom)/2, width


def camera_groups(shots):
    groups = []
    for shot in shots:
        events = [Event(row) for row in shot['events']]
        area = events[0].area
        pose = viewport(camera_bounds(events), bool(area))
        if groups and groups[-1][0] == area:
            _, prior_shots, prior_events, prior_pose, tightest = groups[-1]
            combined = prior_events+events
            mixed = viewport(camera_bounds(combined), bool(area))
            limit = (max(.00205, max(pose[2],prior_pose[2])*1.15) if area
                     else max(.036, min(tightest,pose[2])*1.85))
            if mixed[2] <= limit and len(prior_shots) < 10:
                groups[-1] = (area, prior_shots+[events], combined, mixed, min(tightest,pose[2]))
                continue
        groups.append((area,[events],events,pose,pose[2]))
    return [(events,pose) for _,shots,_,pose,_ in groups for events in shots]


def transition_poses(start, end, minimum=0):
    """Keep large moves readable by limiting travel and magnification per frame."""
    if start == end:
        return []
    path = camera_path(start,end)
    probes = [path(ease(i/64)) for i in range(65)]
    pan = max(math.hypot(x-u,y-v)/min(w,z) for (x,y,w),(u,v,z) in zip(probes,probes[1:]))
    zoom = max(abs(math.log(w/z)) for (_,_,w),(_,_,z) in zip(probes,probes[1:]))
    if pan<.00032 and zoom<.00060:
        return []
    count = max(round(minimum*FPS), math.ceil(64*max(pan/.049,zoom/.106)), 5)
    return [path(ease(j/count)) for j in range(1,count)] + [end]


def schedule(shots, end):
    ordered = camera_groups(shots)
    frames = []
    first = ordered[0][1]
    prev = first
    finished = []
    for i, (events, camera) in enumerate(ordered):
        transitions = transition_poses(prev,camera)
        if i == 0:
            transitions = [camera]*round(.55*FPS)
        for pose in transitions:
            frames.append((pose, len(finished), None, events[0].t, 0, events[0], False))
        if events[0].area:
            duration = .37 + min(.60, .085 * math.sqrt(len(events)))
            if events[0].area == 'Antwerp':
                duration *= 1.12
        else:
            duration = .67 + min(.43, .094 * math.log1p(events[0].km / 37))
        weights = [math.sqrt(max(2, min(3600, ev.u-ev.t))) for ev in events]
        limits = [0]
        for weight in weights:
            limits.append(limits[-1] + weight)
        n = max(3, round(duration * FPS))
        for j in range(1, n+1):
            f = j / n
            active = f * limits[-1]
            k = min(len(events)-1, bisect.bisect_right(limits, active)-1)
            ev = events[k]
            progress = (active - limits[k]) / weights[k]
            frames.append((camera, len(finished)+k, ev, mix(ev.t, ev.u, progress), progress, ev, False))
        finished.extend(events)
        prev = camera
    left, top, right, bottom = camera_bounds(finished)
    endpoint = ((left+right)/2, (top+bottom)/2,
                max(.018, (right-left)*1.27, (bottom-top)*1.04))
    for camera in transition_poses(prev,endpoint,2.3):
        frames.append((camera, len(finished), None, end, 0, None, False))
    for _ in range(round(2.1 * FPS)):
        frames.append((endpoint, len(finished), None, end, 0, None, True))
    return finished, frames


def dashed(draw, a, b, color, width, phase):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = math.hypot(dx, dy)
    if length < .1:
        return phase
    start = -phase
    while start < length:
        p, q = max(0, start) / length, min(length, start + 5.5) / length
        if p < q:
            draw.line((a[0]+dx*p,a[1]+dy*p,a[0]+dx*q,a[1]+dy*q), fill=color, width=width)
        start += 9
    return (phase+length) % 9


def route(draw, event, project, view, width, stop=None, strong=False):
    left, top, right, bottom = view
    a, b, c, d = event.bounds
    if a > right or b > bottom or c < left or d < top:
        return None
    if event.area and width > .013:
        return None
    if not strong and math.hypot(a-c,b-d)*W/width < 1.6:
        return None
    color = event.color if strong else HISTORY[event.color]
    phase = 0
    marker = None
    for start, end, p, q, solid in event.points:
        if stop is not None and start > stop:
            break
        if stop is not None and end > stop:
            progress = (stop-start) / max(.001,end-start)
            q = tuple(mix(a,b,progress) for a,b in zip(p,q))
        aa, bb = project(p), project(q)
        thickness = 4 if strong else (1 if event.area else 2)
        if solid:
            draw.line((aa,bb), fill=color, width=thickness)
            phase = 0
        elif max(aa[0],bb[0])>=-10 and min(aa[0],bb[0])<=W+10 and max(aa[1],bb[1])>=-10 and min(aa[1],bb[1])<=H+10:
            # Cap work when a route crosses a tightly zoomed map.
            dx,dy=bb[0]-aa[0],bb[1]-aa[1]
            s,t=0,1
            for p0,delta,edge in [(aa[0],dx,W),(aa[1],dy,H)]:
                if abs(delta)>.01:
                    low,high=sorted(((-12-p0)/delta,(edge+12-p0)/delta))
                    s,t=max(s,low),min(t,high)
            if s<t:
                span=math.hypot(dx,dy)
                dashed(draw,(aa[0]+dx*s,aa[1]+dy*s),(aa[0]+dx*t,aa[1]+dy*t),color,thickness,(phase+s*span)%9)
            phase=(phase+math.hypot(dx,dy))%9
        marker = bb
    return marker


class MapFrameCache:
    def __init__(self):
        self.camera = None
        self.finished = 0
        self.image = None


def draw_frame(info, events, totals, detail, base, cities, cache, year, date_range, timezone):
    (x,y,width), finished, active, timestamp, progress, current, end = info
    left, top = x-width/2, y-.77*width
    view = (left,top,left+width,top+H*width/W)
    def project(point):
        return ((point[0]-left)*W/width,(point[1]-top)*W/width)

    if cache.camera != (x,y,width):
        bounds, atlas = base
        cache.image = texture(x,y,width,bounds,atlas)
        if width < .006:
            for bounds,atlas in cities.values():
                a,b,scale=bounds
                if a>view[2] or b>view[3] or a+atlas.width/scale<view[0] or b+atlas.height/scale<view[1]:
                    continue
                patch=texture(x,y,width,bounds,atlas).convert('RGBA')
                mask=patch.getchannel('A')
                if width>.0035:
                    fade=ease((.006-width)/.0025)
                    mask=mask.point([round(i*fade) for i in range(256)])
                cache.image.paste(patch,(0,0),mask)
        cache.finished = 0
        cache.camera = (x,y,width)
    if finished > cache.finished:
        d = ImageDraw.Draw(cache.image)
        for j in range(cache.finished,finished):
            route(d,events[j],project,view,width)
        cache.finished = finished
    im = cache.image.copy()
    d = ImageDraw.Draw(im)
    marker=route(d,active,project,view,width,timestamp,True) if active else None
    if marker:
        mx,my=marker
        d.ellipse((mx-8,my-8,mx+8,my+8),fill='#0b1722',outline=active.color,width=2)
        d.ellipse((mx-3,my-3,mx+3,my+3),fill=TEXT)
    labels=[]
    if current and not current.area:
        labels.extend(zip((current.p,current.q),current.names))
    if end:
        summaries = collections.Counter((p,name) for e in events if not e.area
                                        for p,name in zip((e.p,e.q),e.names) if name != 'Recorded pin')
        labels.extend(p for p,_ in summaries.most_common(7))
    if width < .008:
        labels.extend((merc(p),name) for name,p in CITY_LABELS)
    if width > .003:
        labels.extend((p,name) for p,name,pop in PLACES if width < .17 or pop > 2500000)
    taken=[]
    for point,name in labels:
        xx,yy=project(point)
        if not name or not (22<xx<W-22 and 169<yy<863) or any(abs(xx-u)<112 and abs(yy-v)<30 for u,v in taken):
            continue
        taken.append((xx,yy))
        anchor='lm' if xx<W-145 else 'rm'
        delta=8 if anchor=='lm' else -8
        d.ellipse((xx-2,yy-2,xx+2,yy+2),fill=MUTED)
        stamp(im,xx+delta,yy,name,18,TEXT,'Sans-Bold',anchor,2)
        if len(taken) >= 7:
            break
    im.paste(SHADE,(0,0),SHADE)
    d=ImageDraw.Draw(im)
    stamp(im,38,49,f'{year} TRAVEL TIMELINE',18,MINT,'SansMono')
    stamp(im,37,85,'A year in motion',46,TEXT,'Sans-Bold')
    stamp(im,39,147,'BETWEEN CITIES + LOCAL ROUTES' if detail else 'BETWEEN CITIES',15,MUTED,'SansMono')
    distance=totals[finished]+(active.km*progress if active else 0)
    date=dt.datetime.fromtimestamp(timestamp,timezone)
    stamp(im,38,879,'RECORDED TOTAL' if end else date.strftime('%d %b').upper(),22,MINT,'SansMono')
    stamp(im,35,909,f'{distance:,.0f} km',61,TEXT,'Sans-Bold')
    if end:
        line='Recorded routes and local movement' if detail else 'Distance across recorded intercity trips'
    elif current and current.area:
        line=current.area+'  /  '+current.label
    elif current:
        origin,destination=current.names
        line=(origin+'  →  '+destination if origin!=destination else origin+' area')
    else:
        line='Recorded Timeline movement'
    size=23
    while font(size,'Sans-Bold').getlength(line)>W-78:
        size-=1
    stamp(im,40,982,line,size,TEXT,'Sans-Bold')
    y=1041
    start_time, end_time = date_range
    fraction=min(1,max(0,(timestamp-start_time)/max(1,end_time-start_time)))
    d.line((40,y,W-40,y),fill='#637781',width=2)
    d.line((40,y,40+fraction*(W-80),y),fill=MINT,width=3)
    stamp(im,40,1064,'Solid: close samples  /  Dashed: approximate',14,MUTED)
    stamp(im,40,1091,'© OpenStreetMap contributors  /  osm.org/copyright  /  Natural Earth',12,MUTED)
    return im


SHAPES=collections.defaultdict(list)
PLACES=[]
HISTORY={}
for color,_ in list(COLORS.values())+[('#c2d1d7','')]:
    rgb=tuple(int(color[i:i+2],16) for i in (1,3,5))
    HISTORY[color]=tuple(round(mix(base,v,.59)) for base,v in zip((24,46,57),rgb))
SHADE=Image.new('RGBA',(W,H),'#07131f')
shade=Image.new('L',(1,H))
shade.putdata([round(236*max(ease((232-y)/251),ease((y-749)/360))) for y in range(H)])
SHADE.putalpha(shade.resize((W,H)))


def render_year(year, data, shots, detail, output, timezone, audio=None):
    events, frames = schedule(shots, data["end"])
    totals = [0]
    for event in events:
        totals.append(totals[-1]+event.km)
    base = prepare_maps()
    cities = {area: city_map(area) for area in sorted({e.area for e in events if e.area})}
    cache = MapFrameCache()
    date_range = data["start"], data["end"]
    images = (draw_frame(frame,events,totals,detail,base,cities,cache,year,date_range,timezone)
              for frame in frames)
    print(f"Rendering {output.name} ({len(frames)/FPS:.1f}s)", flush=True)
    encode_mp4(output,images,(W,H),FPS,len(frames),audio,maxrate="430k" if detail else "375k")
