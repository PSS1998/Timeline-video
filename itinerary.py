"""Build a chronological country itinerary directly from a Timeline export."""

from bisect import bisect_left, bisect_right

import numpy as np
import shapefile
from shapely import STRtree, points
from shapely.geometry import Point, Polygon
import zipfile

from render import ASSETS
from timeline import coordinate, date_time, distance, read_segments

ALIASES={'United States of America':'United States','Republic of Serbia':'Serbia',
         'Republic of Korea':'South Korea'}
MODES={'FLYING':'air','IN_TRAIN':'train','IN_FERRY':'boat','IN_BUS':'road','IN_PASSENGER_VEHICLE':'road',
       'MOTORCYCLING':'road','WALKING':'ground','CYCLING':'ground','IN_TRAM':'train','IN_SUBWAY':'train'}


def countries():
    polygons=[]
    metadata=[]
    outlines={}
    with zipfile.ZipFile(ASSETS / 'countries.zip') as z:
        reader=shapefile.Reader(**{e:z.open(next(n for n in z.namelist() if n.endswith('.'+e))) for e in ('shp','shx','dbf')})
        for entry in reader.shapeRecords():
            props=entry.record.as_dict()
            name=ALIASES.get(props['ADMIN'],props['ADMIN'])
            code=props['ISO_A2_EH'] if props['ISO_A2']=='-99' else props['ISO_A2']
            if name=='France':code='FR'
            if name=='Norway':code='NO'
            outer=[]
            for start,end in zip(entry.shape.parts,list(entry.shape.parts)[1:]+[len(entry.shape.points)]):
                path=entry.shape.points[start:end]
                if len(path)<4:continue
                geom=Polygon(path)
                if geom.area>0 and geom.is_valid:
                    polygons.append(geom)
                    metadata.append((name,code))
                    if geom.area>.017:
                        outer.append(list(geom.exterior.simplify(.10,preserve_topology=False).coords))
            outlines[name]=outer
    return polygons,metadata,outlines


def build_itinerary(path, years=()):
    """Return country-crossing legs and the outlines needed to show them."""
    polygons,meta,outlines=countries()
    tree=STRtree(polygons)
    rows=read_segments(path)
    selected=set(years)
    visits=[]
    motions=[]
    rejected_arrivals=[]
    samples=[]
    for row in rows:
        if not isinstance(row,dict):
            continue
        t,u=(date_time(row.get(k)) for k in ('startTime','endTime'))
        if t is None or u is None or (selected and t.year not in selected):
            continue
        start,end=t.timestamp(),u.timestamp()
        if row.get('visit'):
            v=row['visit']
            top=v.get('topCandidate') or {}
            p=coordinate((top.get('placeLocation') or {}).get('latLng'))
            if p and end-start>=240 and (v.get('hierarchyLevel') or 0)<=1:
                visits.append((start,end,p,'stay',3))
        if row.get('activity'):
            a=row['activity']
            p=coordinate((a.get('start') or {}).get('latLng'))
            q=coordinate((a.get('end') or {}).get('latLng'))
            mode=MODES.get((a.get('topCandidate') or {}).get('type'),'ground')
            if p and q and end>start:
                dist=distance(p,q)
                speed=dist*3600/(end-start)
                speed_limit={'train':410,'road':235,'boat':115,'ground':85,'air':1600}.get(mode,235)
                if dist>=6:
                    if speed<=speed_limit:
                        motions.append((start,end,p,q,mode,dist))
                    elif mode!='air' and dist>80:
                        rejected_arrivals.append((end,q))
        for sample in row.get('timelinePath') or ():
            if not isinstance(sample,dict):
                continue
            time=date_time(sample.get('time'))
            p=coordinate(sample.get('point'))
            if time and p:samples.append((time.timestamp(),p))
    samples=sorted(set(samples))
    motions.sort()
    flight_windows=[(t,u) for t,u,_,_,mode,d in motions if mode=='air' and d>80]
    flight_starts=[x[0] for x in flight_windows]
    def in_flight(t):
        i=bisect_right(flight_starts,t)-1
        return i>=0 and flight_windows[i][0]+120<t<flight_windows[i][1]-120
    def nearest(p):
        g=Point(*p)
        idx=int(tree.nearest(g))
        gap=g.distance(polygons[idx])
        return meta[idx] if gap<.15 else None

    # Only accept consecutive position samples in a country. A stray fix or a
    # position between the endpoints of a logged flight cannot create a stop.
    xy=np.asarray([p for _,p in samples],dtype=float).reshape((-1,2))
    joined=tree.query(points(xy),predicate='intersects')
    matching={int(i):meta[int(j)] for i,j in joined.T}
    sample_groups=[]
    group=[]
    country=None
    for i,(t,p) in enumerate(samples):
        found=matching.get(i)
        if not found or in_flight(t):
            continue
        if found!=country or (group and t-group[-1][0]>5400):
            if len(group)>=2 and group[-1][0]-group[0][0]>=240:
                sample_groups.append((group[0][0],group[-1][0],group[len(group)//2][1],'gps',1,country))
            group=[]
            country=found
        group.append((t,p))
    if len(group)>=2 and group[-1][0]-group[0][0]>=240:
        sample_groups.append((group[0][0],group[-1][0],group[len(group)//2][1],'gps',1,country))

    observations=[]
    for t,u,p,kind,strength in visits:
        if any(abs(t-end)<120 and distance(p,q)<.6 for end,q in rejected_arrivals):
            continue
        if not in_flight(t) and not in_flight((t+u)/2):
            info=nearest(p)
            if info:observations.append((t,u,p,kind,strength,info))
    crossings=[]
    for t,u,p,q,mode,dist in motions:
        origin,dest=nearest(p),nearest(q)
        if origin and dest and origin!=dest:
            crossings.append((t,u,p,q,mode,dist,origin,dest))
            observations.append((t,t,p,'departure',4,origin))
            observations.append((u,u,q,'arrival',5,dest))
    # Trust recorded endpoints and longer ground evidence over GPS clusters.
    # Without this, an interpolated position near a border can imply a visit.
    anchors=sorted(observations)
    by_times=[r[0] for r in anchors]
    for row in sample_groups:
        t,u,p,kind,strength,info=row
        before=anchors[max(0,bisect_left(by_times,t-3600)):bisect_right(by_times,u+3600)]
        if any(other[-1]==info for other in before) or (u-t>=1800 and not before):
            observations.append(row)
    observations.sort(key=lambda x: (x[0],-x[4]))
    groups=[]
    for row in observations:
        if not groups or groups[-1][0][-1]!=row[-1]:
            groups.append([])
        groups[-1].append(row)

    # A visit that spans a border transition can be stale. Isolated, short
    # mismatches between confirmed stays in the same country are dropped.
    filtered=[]
    for i,group in enumerate(groups):
        if 0<i<len(groups)-1 and groups[i-1][0][-1]==groups[i+1][0][-1]:
            if len(group)==1 and group[0][4]<4 and group[0][1]-group[0][0]<1800:
                continue
        if filtered and filtered[-1][0][-1]==group[0][-1]:
            filtered[-1].extend(group)
        else:
            filtered.append(group)
    runs=[]
    for left,right in zip(filtered,filtered[1:]):
        prev,first=left[-1],right[0]
        matches=[m for m in crossings if m[6]==prev[-1] and m[7]==first[-1] and
                 prev[0]-5400<=m[0]<=first[0]+5400 and abs(m[1]-first[0])<10800]
        if matches:
            m=min(matches,key=lambda r:abs(r[1]-first[0]))
            start,end,p,q,mode,d,origin,dest=m
        else:
            start,end,p,q=prev[0],first[0],prev[2],first[2]
            d=distance(p,q)
            mode='unknown'
            origin,dest=prev[-1],first[-1]
        runs.append(dict(start=start,end=end,p=p,q=q,mode=mode,km=d,origin=origin,dest=dest,
                         approximate=not bool(matches)))
    if not runs:
        raise ValueError("No country crossings found in the selected records.")
    used={tuple(run[endpoint]) for run in runs for endpoint in ("origin","dest")}
    return {"runs":runs,"outlines":{name:outlines[name] for name,code in used}}
