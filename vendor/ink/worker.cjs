#!/usr/bin/env node
'use strict';

// Imaginery's source-mesh adapter for the pinned Ink project. No pixel bake.
// stdin: one JSON request. stdout: one JSON manifest. Geometry is local, metres, Z-up.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const ink = require('./index.js');
const {KIT: K} = ink.load();
const G = K.procedural.geometry;
const PIN = '14f79c2d062b101fe5f8f69db46ae7f71b801d4a';
const VERSION = 1;
const hash = data => crypto.createHash('sha256').update(data).digest('hex');
const safe = s => String(s).replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 80) || 'part';
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const smooth = (a, b, x) => { const t = clamp((x-a)/(b-a), 0, 1); return t*t*(3-2*t); };
function number(value, fallback, name, min=-Infinity, max=Infinity) {
  const n = value === undefined ? fallback : Number(value);
  if (!Number.isFinite(n) || n < min || n > max) throw new Error(`${name}: expected finite value in [${min}, ${max}]`);
  return n;
}
function vector(value, fallback, name, n=3) {
  const a = value === undefined ? fallback : value;
  if (!Array.isArray(a) || a.length !== n || a.some(v => !Number.isFinite(v))) throw new Error(`${name}: expected ${n} finite coordinates`);
  return a;
}
function lattice(ix, iy, seed) {
  let h = (Math.imul(ix|0, 374761393) + Math.imul(iy|0, 668265263) + Math.imul(seed|0, 1442695041)) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177); h ^= h >>> 16;
  return (h >>> 0) / 4294967295;
}
function noise(x, y, seed) {
  const ix=Math.floor(x), iy=Math.floor(y), fx=x-ix, fy=y-iy;
  const q=t=>t*t*t*(t*(t*6-15)+10), u=q(fx), v=q(fy);
  const a=lattice(ix,iy,seed), b=lattice(ix+1,iy,seed), c=lattice(ix,iy+1,seed), d=lattice(ix+1,iy+1,seed);
  return (a+(b-a)*u)*(1-v)+(c+(d-c)*u)*v;
}
function fbm(x,y,seed,octaves=3) {
  let total=0, weight=1, norm=0;
  for(let i=0;i<octaves;i++) { total+=weight*noise(x,y,(seed+i*1013)|0); norm+=weight; weight*=0.5; x*=2; y*=2; }
  return total/norm;
}
function meta(entity, surface, part='body', material) {
  return {owner:entity.id,part,surface,material:material||entity.material||'default'};
}
function normal(a,b,c) { return K.V.norm(K.V.cross(K.V.sub(b,a),K.V.sub(c,a))); }
function projectedUV(p,n) {
  const a=n.map(Math.abs), axis=a.indexOf(Math.max(...a));
  return axis===0?[p[1],p[2]]:axis===1?[p[0],p[2]]:[p[0],p[1]];
}
function quad(builder, points, info, ns) {
  const n=normal(points[0],points[1],points[2]);
  builder.quad(...points,info,points.map(p=>projectedUV(p,n)),ns);
}

function wall(entity,seed) {
  const p=entity.params||{}, w=number(p.width,4,'wall.width',0.001), h=number(p.height,3,'wall.height',0.001), t=number(p.thickness,0.2,'wall.thickness',0.0001);
  const openings=(p.openings||[]).map((o,i)=>{
    const ow=number(o.width,0.9,'opening.width',0.001), oh=number(o.height,2.1,'opening.height',0.001);
    const x=number(o.x??o.position?.[0],0,'opening.x'), z=number(o.z??o.sill??o.position?.[1],o.kind==='window'?0.9:0,'opening.z',0);
    if(x-ow/2 < -w/2-1e-8 || x+ow/2>w/2+1e-8 || z+oh>h+1e-8) throw new Error(`Opening ${o.id||i} is outside its wall`);
    return {id:String(o.id||`opening-${i}`),kind:o.kind||'door',x0:x-ow/2,x1:x+ow/2,z0:z,z1:z+oh};
  });
  for(let i=0;i<openings.length;i++)for(let j=i+1;j<openings.length;j++) {
    const a=openings[i],b=openings[j];
    if(a.x0<b.x1-1e-8&&a.x1>b.x0+1e-8&&a.z0<b.z1-1e-8&&a.z1>b.z0+1e-8) throw new Error('Wall openings overlap');
  }
  const peel=p.peel_displacement, xs=[-w/2,w/2], zs=[0,h], notes=[];
  for(const o of openings){xs.push(o.x0,o.x1);zs.push(o.z0,o.z1);}
  let displacement=()=>0, normalFront=()=>[0,-1,0];
  if(peel) {
    const amount=number(peel.amount,0.35,'peel.amount',0,1), scale=number(peel.scale_m,0.25,'peel.scale_m',0.005), thickness=number(peel.thickness_m,0.002,'peel.thickness_m',0,t/4);
    const curl=number(peel.curl_height_m,thickness*0.6,'peel.curl_height_m',0,t/4), spacing=number(peel.spacing_m,scale/8,'peel.spacing_m',0.001), fieldSeed=(seed+(peel.seed||0)+211)|0;
    const nx=Math.ceil(w/spacing), nz=Math.ceil(h/spacing);
    if(nx*nz>250000) throw new Error('Wall displacement exceeds 250000 cells; choose an explicit coarser spacing');
    for(let i=1;i<nx;i++)xs.push(-w/2+w*i/nx);for(let i=1;i<nz;i++)zs.push(h*i/nz);
    const origin=vector(peel.origin,[0,0],'peel.origin',2), threshold=1-amount;
    displacement=(x,z)=>{
      if(amount===0)return 0;
      const n=fbm((x+origin[0])/scale,(z+origin[1])/scale,fieldSeed), m=amount===1?1:smooth(threshold-0.08,threshold+0.08,n), edge=Math.exp(-Math.pow((n-threshold)/0.045,2));
      return -thickness*m+curl*edge*(1-m);
    };
    const e=Math.min(spacing/8,0.001);
    normalFront=(x,z)=>K.V.norm([-(displacement(x+e,z)-displacement(x-e,z))/(2*e),-1,-(displacement(x,z+e)-displacement(x,z-e))/(2*e)]);
    notes.push({type:'geometric_normal_displacement',field:'peel',spacing_m:spacing,thickness_m:thickness,curl_height_m:curl,seed:fieldSeed,overhangs:false});
  }
  const unique=a=>[...new Set(a.map(v=>Number(v.toFixed(10))))].sort((a,b)=>a-b), X=unique(xs), Z=unique(zs);
  const nx=X.length-1,nz=Z.length-1, solid=Array.from({length:nx},()=>new Array(nz));
  const openingAt=(x,z)=>openings.find(o=>x>o.x0-1e-9&&x<o.x1+1e-9&&z>o.z0-1e-9&&z<o.z1+1e-9);
  for(let i=0;i<nx;i++)for(let j=0;j<nz;j++)solid[i][j]=!openingAt((X[i]+X[i+1])/2,(Z[j]+Z[j+1])/2);
  const out=G.builder(), front=(x,z)=>[x,-t/2-displacement(x,z),z],back=(x,z)=>[x,t/2,z];
  const materialFor=s=>p.materials?.[s]||entity.material, partFor=s=>p.materials?.[s]?s:'body';
  for(let i=0;i<nx;i++)for(let j=0;j<nz;j++)if(solid[i][j]) {
    const x0=X[i],x1=X[i+1],z0=Z[j],z1=Z[j+1];
    const corners=[[x0,z0],[x1,z0],[x1,z1],[x0,z1]], uv=corners.map(([x,z])=>[x,z]);
    out.quad(...corners.map(([x,z])=>front(x,z)),meta(entity,'front',partFor('front'),materialFor('front')),uv,corners.map(([x,z])=>normalFront(x,z)));
    out.quad(back(x1,z0),back(x0,z0),back(x0,z1),back(x1,z1),meta(entity,'back',partFor('back'),materialFor('back')),[[x1,z0],[x0,z0],[x0,z1],[x1,z1]]);
    const edge=(points,axis,oi,oj)=>{
      const o=oi>=0&&oi<nx&&oj>=0&&oj<nz?openingAt((X[oi]+X[oi+1])/2,(Z[oj]+Z[oj+1])/2):null;
      quad(out,points,meta(entity,o?`opening/${o.id}/${axis}`:`edge/${axis}`,partFor('edge'),materialFor('edge')));
    };
    if(i===0||!solid[i-1][j])edge([front(x0,z0),front(x0,z1),back(x0,z1),back(x0,z0)],'left',i-1,j);
    if(i===nx-1||!solid[i+1][j])edge([front(x1,z1),front(x1,z0),back(x1,z0),back(x1,z1)],'right',i+1,j);
    if(j===0||!solid[i][j-1])edge([front(x1,z0),front(x0,z0),back(x0,z0),back(x1,z0)],'bottom',i,j-1);
    if(j===nz-1||!solid[i][j+1])edge([front(x0,z1),front(x1,z1),back(x1,z1),back(x0,z1)],'top',i,j+1);
  }
  return {mesh:out.finish(),features:{openings,displacements:notes}};
}

function terrain(entity,seed) {
  const p=entity.params||{}, size=vector(p.size,[8,8],'terrain.size',2);
  if(size.some(n=>n<=0))throw new Error('Terrain dimensions must be positive');
  const resolution=Array.isArray(p.resolution)?p.resolution:[p.resolution??64,p.resolution??64];
  const [nx,ny]=resolution.map(n=>number(n,64,'terrain.resolution',2,512));
  if(!Number.isInteger(nx)||!Number.isInteger(ny))throw new Error('Terrain resolution must contain integers');
  const input=p.heights||p.heightdata?.values;
  if(input && (!Array.isArray(input)||input.length<2||!Array.isArray(input[0])||input[0].length<2||input.some(row=>row.length!==input[0].length||row.some(v=>!Number.isFinite(v)))))throw new Error('Terrain heights must be a finite rectangular 2D grid');
  const amplitude=number(p.amplitude,input?0:0.16,'terrain.amplitude',0), wavelength=number(p.wavelength,3,'terrain.wavelength',0.01), baseScale=number(p.height_scale,1,'terrain.height_scale');
  const micro=typeof p.microdetail==='number'?{amplitude:p.microdetail}:(p.microdetail||{}), ma=number(micro.amplitude,0,'microdetail.amplitude',0), mw=number(micro.wavelength??micro.scale_m,0.3,'microdetail.wavelength',0.001), octaves=number(micro.octaves,3,'microdetail.octaves',1,6);
  function height(x,y) {
    let z=0;
    if(input){const fx=clamp((x/size[0]+0.5)*(input[0].length-1),0,input[0].length-1),fy=clamp((y/size[1]+0.5)*(input.length-1),0,input.length-1),i=Math.min(input[0].length-2,Math.floor(fx)),j=Math.min(input.length-2,Math.floor(fy)),a=fx-i,b=fy-j;
      z=((input[j][i]*(1-a)+input[j][i+1]*a)*(1-b)+(input[j+1][i]*(1-a)+input[j+1][i+1]*a)*b)*baseScale;}
    z+=amplitude*(fbm(x/wavelength,y/wavelength,seed,4)*2-1);
    z+=ma*(fbm(x/mw,y/mw,(seed+173)|0,octaves)*2-1);
    return z;
  }
  const e=Math.min(size[0]/nx,size[1]/ny)/8, n=(x,y)=>K.V.norm([-(height(x+e,y)-height(x-e,y))/(2*e),-(height(x,y+e)-height(x,y-e))/(2*e),1]);
  const point=(x,y)=>[x,y,height(x,y)], out=G.builder();
  for(let i=0;i<nx;i++)for(let j=0;j<ny;j++) {
    const x0=-size[0]/2+size[0]*i/nx,x1=-size[0]/2+size[0]*(i+1)/nx,y0=-size[1]/2+size[1]*j/ny,y1=-size[1]/2+size[1]*(j+1)/ny,uv=[[x0,y0],[x1,y0],[x1,y1],[x0,y1]];
    out.quad(...uv.map(([x,y])=>point(x,y)),meta(entity,'ground'),uv,uv.map(([x,y])=>n(x,y)));
  }
  return {mesh:out.finish(),features:{grid:[nx,ny],heightdata:!!input,microdetail_geometry:ma>0,microdetail_amplitude_m:ma,sampling_spacing_m:[size[0]/nx,size[1]/ny],undersampled_microdetail:ma>0&&mw<2*Math.max(size[0]/nx,size[1]/ny)}};
}

function polygonArea(ring) { return ring.reduce((a,p,i)=>{const q=ring[(i+1)%ring.length];return a+p[0]*q[1]-q[0]*p[1]},0)/2; }
function extrude(entity,rawRings,depth,axis='Y',part='body') {
  const rings=rawRings.map((r,i)=>(polygonArea(r)>0)!==(i===0)?r.slice().reverse():r),tri=G.triangulatePolygon(rings),out=G.builder();
  const point=(p,d)=>axis==='Y'?[p[0],d,p[1]]:[d,p[0],p[1]];
  const first=axis==='Y'?-depth/2:depth/2,second=-first;
  for(const ids of tri.triangles) {
    const a=ids.map(i=>tri.points[i]);out.triangle(...a.map(v=>point(v,first)),meta(entity,'front',part),a);
    out.triangle(...a.slice().reverse().map(v=>point(v,second)),meta(entity,'back',part),a.slice().reverse());
  }
  for(const [ri,r] of rings.entries())for(let i=0;i<r.length;i++) {
    const a=r[i],b=r[(i+1)%r.length],len=Math.hypot(b[0]-a[0],b[1]-a[1]);
    out.quad(point(a,first),point(a,second),point(b,second),point(b,first),meta(entity,`edge/${ri}/${i}`,part),[[0,0],[0,depth],[len,depth],[len,0]]);
  }
  return out.finish();
}
function stairs(entity) {
  const p=entity.params||{},width=number(p.width,1.2,'stairs.width',0.01),depth=number(p.depth,3,'stairs.depth',0.01),height=number(p.height,1.5,'stairs.height',0.01),steps=number(p.steps,8,'stairs.steps',1,256);
  if(!Number.isInteger(steps))throw new Error('stairs.steps must be an integer');
  const ring=[[-depth/2,0],[depth/2,0],[depth/2,height]];
  for(let i=steps;i>0;i--){ring.push([-depth/2+(i-1)*depth/steps,i*height/steps]);if(i>1)ring.push([-depth/2+(i-1)*depth/steps,(i-1)*height/steps]);}
  return {mesh:extrude(entity,[ring],width,'X'),features:{steps,riser_height_m:height/steps,tread_depth_m:depth/steps}};
}
function frame(entity,arched=false) {
  const p=entity.params||{},width=number(p.width,1.6,'frame.width',0.02),height=number(p.height,2.4,'frame.height',0.02),border=number(p.border??p.ring_width,0.12,'frame.border',0.001),depth=number(p.depth??p.thickness,0.16,'frame.depth',0.001);
  if(border*2>=Math.min(width,height))throw new Error('Frame border consumes its inner opening');
  let rings;
  if(arched||p.arch) {
    if(height<width/2)throw new Error('Arch height must be at least half its width');
    const r=width/2,ri=r-border,spring=height-r,segments=number(p.segments,48,'arch.segments',8,256),ring=[[-r,0],[-ri,0],[-ri,spring]];
    for(let i=1;i<=segments;i++){const a=Math.PI-i*Math.PI/segments;ring.push([Math.cos(a)*ri,spring+Math.sin(a)*ri]);}
    ring.push([ri,0],[r,0],[r,spring]);
    for(let i=1;i<=segments;i++){const a=i*Math.PI/segments;ring.push([Math.cos(a)*r,spring+Math.sin(a)*r]);}
    rings=[ring];
  } else if(p.open_bottom) {
    rings=[[[-width/2,0],[-width/2+border,0],[-width/2+border,height-border],[width/2-border,height-border],[width/2-border,0],[width/2,0],[width/2,height],[-width/2,height]]];
  } else rings=[[[-width/2,0],[width/2,0],[width/2,height],[-width/2,height]],[[-width/2+border,border],[-width/2+border,height-border],[width/2-border,height-border],[width/2-border,border]]];
  return {mesh:extrude(entity,rings,depth),features:{profile:arched||p.arch?'arch':'rectangular',border_m:border,open_bottom:!!(arched||p.arch||p.open_bottom)}};
}

function rot(v,angles,inverse=false) {
  let a=v.slice();
  const steps=inverse?[2,1,0]:[0,1,2];
  for(const axis of steps){const theta=(inverse?-1:1)*angles[axis]*Math.PI/180,c=Math.cos(theta),s=Math.sin(theta),i=(axis+1)%3,j=(axis+2)%3,x=a[i],y=a[j];a[i]=c*x-s*y;a[j]=s*x+c*y;}
  return a;
}
function sdfPrimitive(o,seed) {
  const p=o.params||o,kind=o.kind||o.type||'sphere',position=vector(o.position,[0,0,0],'operand.position'),rotation=vector(o.rotation,[0,0,0],'operand.rotation'),scale=vector(o.scale,[1,1,1],'operand.scale');
  if(scale.some(x=>x<=0))throw new Error('SDF operand scales must be positive');
  let half,fn;
  if(kind==='box') {
    half=vector(p.size,[1,1,1],'box.size').map(v=>v/2);if(half.some(v=>v<=0))throw new Error('Box sizes must be positive');
    const rounding=number(p.rounding,0,'box.rounding',0,Math.min(...half));
    fn=(x,y,z)=>{const q=[x,y,z].map((v,i)=>Math.abs(v)-half[i]+rounding);return Math.hypot(...q.map(v=>Math.max(v,0)))+Math.min(Math.max(...q),0)-rounding;};
  } else if(kind==='sphere') {
    const r=number(p.radius,0.5,'sphere.radius',0.001);half=[r,r,r];fn=(x,y,z)=>Math.hypot(x,y,z)-r;
  } else if(kind==='cylinder') {
    const r=number(p.radius,0.5,'cylinder.radius',0.001),len=number(p.length??p.height,1,'cylinder.length',0.001);half=[r,r,len/2];fn=(x,y,z)=>{const a=Math.hypot(x,y)-r,b=Math.abs(z)-len/2;return Math.hypot(Math.max(a,0),Math.max(b,0))+Math.min(Math.max(a,b),0);};
  } else if(kind==='rock') {
    const radii=p.radii||p.size?.map(v=>v/2)||[0.6,0.5,0.4];half=vector(radii,radii,'rock.radii');if(half.some(v=>v<=0))throw new Error('Rock radii must be positive');
    const rough=number(p.irregularity,0.12,'rock.irregularity',0,0.45),freq=number(p.frequency,3.5,'rock.frequency',0.1),minimum=Math.min(...half);
    fn=(x,y,z)=>{const a=[x,y,z],k0=Math.hypot(...a.map((v,i)=>v/half[i])),k1=Math.hypot(...a.map((v,i)=>v/(half[i]*half[i]))),base=k1===0?-minimum:k0*(k0-1)/k1;
      const detail=(fbm((x+z*0.61)*freq,(y-z*0.37)*freq,seed,4)*2-1)*rough*minimum;return base+detail;};
    half=half.map(v=>v+rough*minimum*2);
  } else throw new Error(`Unsupported Boolean operand ${kind}`);
  const corners=[];for(const x of [-half[0],half[0]])for(const y of [-half[1],half[1]])for(const z of [-half[2],half[2]])corners.push(rot([x*scale[0],y*scale[1],z*scale[2]],rotation).map((v,i)=>v+position[i]));
  const bounds={min:[0,1,2].map(i=>Math.min(...corners.map(v=>v[i]))),max:[0,1,2].map(i=>Math.max(...corners.map(v=>v[i])))};
  return {bounds,sd:(x,y,z)=>{const local=rot([x-position[0],y-position[1],z-position[2]],rotation,true).map((v,i)=>v/scale[i]);return fn(...local)*Math.min(...scale);}};
}
function sdfMesh(entity,seed) {
  const p=entity.params||{},ops=entity.kind==='rock'?[sdfPrimitive({kind:'rock',params:p},seed)]:(p.operands||[p.a,p.b].filter(Boolean)).map((o,i)=>sdfPrimitive(o,(seed+i*1013)|0));
  if(!ops.length||entity.kind==='boolean'&&ops.length<2)throw new Error('Boolean geometry requires at least two operands');
  const op=p.operation||p.op||'union';if(!['union','difference','intersection'].includes(op))throw new Error(`Unsupported Boolean operation ${op}`);
  const blend=number(p.blend,0,'boolean.blend',0),smin=(a,b)=>{if(!blend)return Math.min(a,b);const h=clamp(0.5+0.5*(b-a)/blend,0,1);return b*(1-h)+a*h-blend*h*(1-h);};
  const field=(x,y,z)=>{let v=ops[0].sd(x,y,z);for(const o of ops.slice(1)){const d=o.sd(x,y,z);v=op==='union'?smin(v,d):op==='difference'?Math.max(v,-d):Math.max(v,d);}return v;};
  const selected=op==='difference'?[ops[0]]:ops,bounds={min:[0,1,2].map(i=>Math.min(...selected.map(o=>o.bounds.min[i]))),max:[0,1,2].map(i=>Math.max(...selected.map(o=>o.bounds.max[i])))};
  const resolution=number(p.resolution,Math.min(...bounds.max.map((v,i)=>v-bounds.min[i]))/28,'SDF.resolution',0.0001),margin=resolution*3+blend;
  bounds.min=bounds.min.map(v=>v-margin);bounds.max=bounds.max.map(v=>v+margin);
  const maxCells=number(p.max_cells,1000000,'SDF.max_cells',1000,1000000);
  const model=K.model.fromSdf(field,{bounds,resolution,maxCells,method:'surfaceNets'}),out=G.builder(),eps=resolution/4;
  const ns=model.points.map(v=>K.V.norm([field(v[0]+eps,v[1],v[2])-field(v[0]-eps,v[1],v[2]),field(v[0],v[1]+eps,v[2])-field(v[0],v[1]-eps,v[2]),field(v[0],v[1],v[2]+eps)-field(v[0],v[1],v[2]-eps)]));
  for(const face of model.faces)for(let i=1;i<face.length-1;i++) {
    const ids=[face[0],face[i],face[i+1]],vertices=ids.map(i=>model.points[i]),n=normal(...vertices),uv=vertices.map(v=>projectedUV(v,n));
    out.triangle(...vertices,meta(entity,entity.kind==='rock'?'rock':'boolean'),uv,ids.map(i=>ns[i]));
  }
  return {mesh:out.finish(),features:{sdf:true,operation:entity.kind==='rock'?'rock':op,resolution_m:resolution,max_cells:maxCells,source_vertex_count:model.points.length}};
}

function toModel(mesh,name) {
  const points=[],faces=[],uvs=[],cornerNormals=[],faceMaterials=[],materials=[],mi=new Map();
  for(let i=0;i<mesh.positions.length;i+=3)points.push(Array.from(mesh.positions.subarray(i,i+3)));
  for(const g of mesh.groups) {
    if(!mi.has(g.material)){mi.set(g.material,materials.length);materials.push({name:g.material,color:[0.5,0.5,0.5],roughness:0.7,metallic:0});}
    for(let i=g.start;i<g.start+g.count;i+=3) {
      const face=[i,i+1,i+2];faces.push(face);faceMaterials.push(mi.get(g.material));uvs.push(face.map(j=>Array.from(mesh.uv.subarray(j*2,j*2+2))));cornerNormals.push(face.map(j=>Array.from(mesh.normals.subarray(j*3,j*3+3))));
    }
  }
  return {name,points,faces,uvs,cornerNormals,faceMaterials,materials};
}
function writePLY(file,mesh,groups=mesh.groups) {
  const count=groups.reduce((a,g)=>a+g.count,0),header=Buffer.from(`ply\nformat binary_little_endian 1.0\ncomment Imaginery source mesh, metres Z-up\nelement vertex ${count}\nproperty float x\nproperty float y\nproperty float z\nproperty float nx\nproperty float ny\nproperty float nz\nproperty float u\nproperty float v\nelement face ${count/3}\nproperty list uchar int vertex_indices\nend_header\n`),buffer=Buffer.alloc(count*32+(count/3)*13);
  let at=0,index=0;
  for(const g of groups)for(let i=g.start;i<g.start+g.count;i++) {
    for(let j=0;j<3;j++){buffer.writeFloatLE(mesh.positions[i*3+j],at);at+=4;}
    for(let j=0;j<3;j++){buffer.writeFloatLE(mesh.normals[i*3+j],at);at+=4;}
    for(let j=0;j<2;j++){buffer.writeFloatLE(mesh.uv[i*2+j],at);at+=4;}
  }
  for(let i=0;i<count;i+=3){buffer.writeUInt8(3,at++);for(let j=0;j<3;j++){buffer.writeInt32LE(index++,at);at+=4;}}
  fs.writeFileSync(file,Buffer.concat([header,buffer]));return {vertex_count:count,triangle_count:count/3};
}
function execute(request) {
  const entity=request.entity;
  if(!entity||typeof entity.id!=='string'||!entity.id||!entity.kind)throw new Error('Request requires entity id and kind');
  const seed=number(request.seed,0,'seed',-2147483648,4294967295)|0,out=path.resolve(request.output_dir||'.');
  const recipes={wall,terrain,stairs,frame:e=>frame(e,false),arch:e=>frame(e,true),rock:sdfMesh,boolean:sdfMesh};
  const recipe=recipes[entity.kind];if(!recipe)throw new Error(`Ink worker does not compile kind ${entity.kind}`);
  fs.mkdirSync(out,{recursive:true});const started=performance.now(),{mesh,features}=recipe(entity,seed),vertices=mesh.positions.length/3;
  if(!vertices)throw new Error('Source recipe produced no triangles');
  if(vertices>9000000)throw new Error('Source geometry exceeds 3 million triangles');
  const arrays={positions:mesh.positions,normals:mesh.normals,uv:mesh.uv,indices:Uint32Array.from({length:vertices},(_,i)=>i)},layout={},buffers=[];let offset=0;
  for(const [name,a] of Object.entries(arrays)){const b=Buffer.from(a.buffer,a.byteOffset,a.byteLength);buffers.push(b);layout[name]={offset,byte_length:b.length,dtype:a instanceof Uint32Array?'<u4':'<f4',components:name==='uv'?2:3};offset+=b.length;}
  const binary=Buffer.concat(buffers);fs.writeFileSync(path.join(out,'mesh.bin'),binary);writePLY(path.join(out,'mesh.ply'),mesh);
  const byPart=new Map();for(const g of mesh.groups){const key=JSON.stringify([g.part||'body',g.material]);if(!byPart.has(key))byPart.set(key,[]);byPart.get(key).push(g);}
  const parts=[];for(const [key,groups] of byPart){const [part,material]=JSON.parse(key),filename=`part-${safe(part)}-${hash(material).slice(0,8)}.ply`,counts=writePLY(path.join(out,filename),mesh,groups);parts.push({id:`${entity.id}/${part}`,source_entity_id:entity.id,name:part,material,path:filename,...counts,surfaces:[...new Set(groups.map(g=>g.surface))]});}
  // GLB convention is Y-up. Rotate a copy; native buffers/PLY stay Z-up.
  const model=toModel(mesh,entity.id);model.points=model.points.map(([x,y,z])=>[x,z,-y]);model.cornerNormals=model.cornerNormals.map(face=>face.map(([x,y,z])=>[x,z,-y]));
  ink.exportGlb(model,{out:path.join(out,'mesh.glb'),textureSize:0});
  const manifest={schema_version:1,adapter_version:VERSION,engine:'ink-source-mesh',upstream_commit:PIN,source_entity_id:entity.id,source_kind:entity.kind,source:{id:entity.id,kind:entity.kind,params:entity.params||{},material:entity.material||'default',seed},units:'m',up_axis:'Z',uv_units:'m',format:'ply',path:'mesh.ply',binary_path:'mesh.bin',glb_path:'mesh.glb',glb_up_axis:'Y',glb_materials:'material names retained; project material maps are supplied separately',manifest_path:'manifest.json',render_parts:true,parts,vertex_count:vertices,triangle_count:vertices/3,bounds:mesh.bounds,layout,byte_length:binary.length,sha256:hash(binary),groups:mesh.groups,features,pixel_bake:false,generation_seconds:(performance.now()-started)/1000};
  fs.writeFileSync(path.join(out,'manifest.json'),JSON.stringify(manifest,null,2));return manifest;
}

if(require.main===module) {
  try { const request=JSON.parse(fs.readFileSync(0,'utf8'));process.stdout.write(JSON.stringify(execute(request))+'\n'); }
  catch(error){process.stderr.write(JSON.stringify({error:error.message,stack:error.stack})+'\n');process.exitCode=1;}
}
module.exports={execute,noise,fbm};
