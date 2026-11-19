"""Apply concrete art-direction fixes observed in the first retained night render."""
import sys,math,random
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root/'app'));sys.path.insert(0,str(root/'runtime/python'))
from imaginery.store import ProjectStore
from imaginery.service import StudioService
s=ProjectStore.open(root/'projects/03_nightstreet');service=StudioService(s)
for e in s.snapshot()['entities']:
 if e['id'].startswith('shallow_puddle'):s.execute('entity.remove',{'id':e['id']})
rng=random.Random(38)
for k,(x,y,w,h) in enumerate([(-2.3,-2.6,1.35,.65),(1.1,-2.8,.7,1.15),(-1.7,-5.3,.9,.4),(2.8,.3,.65,.5),(-4.2,.8,.5,.7)]):
 n=72;vertices=[[0,0,.0015],[0,0,-.005]];uv=[[0,0],[0,0]];faces=[]
 for i in range(n):
  a=math.tau*i/n;r=1+.16*math.sin(3*a+k)+.1*math.sin(7*a+1.3*k)
  px=w*r*math.cos(a);py=h*r*math.sin(a)
  vertices.extend([[px,py,.0015],[px,py,-.005]]);uv.extend([[px,py],[px,py]])
 for i in range(n):
  a=2+2*i;b=2+2*((i+1)%n);faces.extend([[0,a,b],[1,b+1,a+1],[a,a+1,b+1],[a,b+1,b]])
 service.call('mesh.create',{'id':'rain_pool_'+str(k),'name':'Irregular rain pool','vertices':vertices,'faces':faces,'uv':uv,'material':'clear_rain_water','position':[x,y,0]})
 s.execute('entity.update',{'id':'rain_pool_'+str(k),'patch':{'tags':['no_collision','surface-water']}})
s.execute('light.update',{'id':'warm_car_edge','patch':{'enabled':False}})
# Put the key emitter inside its visible street-lamp fixture.
p=[3.38,2.4,6.28];target=[0,-2,.3];d=[target[i]-p[i] for i in range(3)];length=math.sqrt(sum(v*v for v in d));d=[v/length for v in d]
r=[math.degrees(math.acos(d[2])),0,math.degrees(math.atan2(d[0],-d[1]))]
s.execute('light.update',{'id':'street_softbox','patch':{'position':p,'rotation':r,'size':[.6,.3],'intensity':220}})
s.execute('camera.set',{'position':[6.3,-9.5,2.05],'target':[0,2,1.8],'fov':47,'exposure':.5})
s.save();print('Refined night source revision',s.source['revision'])
