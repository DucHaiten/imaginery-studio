"""Metric UV meshes for authored props, independent from image effects."""
import numpy as np
from pathlib import Path

def write_ply(path,vertices,faces,normals=None,uv=None):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    v=np.asarray(vertices,dtype='<f4');f=np.asarray(faces,dtype='<i4')
    if normals is None:
        import trimesh
        normals=trimesh.Trimesh(v,f,process=False).vertex_normals
    n=np.asarray(normals,dtype='<f4');uv=np.asarray(uv if uv is not None else np.zeros((len(v),2)),dtype='<f4')
    data=np.concatenate([v,n,uv],axis=1).astype('<f4')
    triangles=np.empty(len(f),dtype=[('count','u1'),('indices','<i4',(3,))]);triangles['count']=3;triangles['indices']=f
    header=f'ply\nformat binary_little_endian 1.0\ncomment Imaginery authored metric source\nelement vertex {len(v)}\nproperty float x\nproperty float y\nproperty float z\nproperty float nx\nproperty float ny\nproperty float nz\nproperty float u\nproperty float v\nelement face {len(f)}\nproperty list uchar int vertex_indices\nend_header\n'
    with path.open('wb') as stream:stream.write(header.encode());stream.write(data.tobytes());stream.write(triangles.tobytes())
    return {'path':str(path),'vertices':len(v),'triangles':len(f),'bounds':[v.min(axis=0).tolist(),v.max(axis=0).tolist()]}

def rounded_box(size,radius=.012,segments=3):
    half=np.asarray(size,dtype=float)/2;radius=min(float(radius),float(half.min())*.95);inner=half-radius
    vertices=[];normals=[];uv=[];faces=[]
    def grid(axis):
        h=half[axis];r=radius
        return np.unique(np.concatenate([np.linspace(-h,-h+r,segments+1),np.linspace(h-r,h,segments+1)]))
    for axis in range(3):
        a,b=[k for k in range(3) if k!=axis];aa,bb=grid(a),grid(b)
        for sign in [-1,1]:
            start=len(vertices)
            for av in aa:
                for bv in bb:
                    p=np.zeros(3);p[axis]=sign*half[axis];p[a]=av;p[b]=bv
                    c=np.clip(p,-inner,inner);n=p-c;n/=np.linalg.norm(n);q=c+n*radius
                    vertices.append(q);normals.append(n);uv.append([av+half[a],bv+half[b]])
            for i in range(len(aa)-1):
                for j in range(len(bb)-1):
                    u=start+i*len(bb)+j;v=u+len(bb)
                    for tri in [[u,v,v+1],[u,v+1,u+1]]:
                        p0,p1,p2=[vertices[k] for k in tri]
                        if np.dot(np.cross(p1-p0,p2-p0),normals[tri[0]])<0:tri=[tri[0],tri[2],tri[1]]
                        faces.append(tri)
    return vertices,faces,normals,uv

def cloth_grid(width,depth,nx=80,ny=80,drape=.07,seed=0):
    vertices=[];uv=[];faces=[]
    for i in range(ny+1):
        y=depth*(i/ny-.5)
        for j in range(nx+1):
            x=width*(j/nx-.5)
            z=drape*(.52*np.sin(9*x+2*y)+.24*np.sin(19*y-x)+.13*np.sin(35*x+7*y))
            vertices.append([x,y,z]);uv.append([x+width/2,y+depth/2])
    for i in range(ny):
        for j in range(nx):
            k=i*(nx+1)+j;faces.extend([[k,k+1,k+nx+2],[k,k+nx+2,k+nx+1]])
    return vertices,faces,None,uv

def puddle_mesh(width,depth,seed=0,segments=72,top=.0015,bottom=-.005):
    """Closed, flat water pool with a non-circular shoreline and hard side normals."""
    import math
    outline=[]
    for i in range(segments):
        a=math.tau*i/segments;r=1+.16*math.sin(3*a+seed)+.1*math.sin(7*a+1.3*seed)
        outline.append([width*r*math.cos(a),depth*r*math.sin(a)])
    vertices=[[0,0,top],[0,0,bottom]];normals=[[0,0,1],[0,0,-1]];uv=[[0,0],[0,0]];faces=[]
    for x,y in outline:vertices.extend([[x,y,top],[x,y,bottom]]);normals.extend([[0,0,1],[0,0,-1]]);uv.extend([[x,y],[x,y]])
    for i in range(segments):
        a=2+2*i;b=2+2*((i+1)%segments);faces.extend([[0,a,b],[1,b+1,a+1]])
        p=outline[i];q=outline[(i+1)%segments];delta=np.asarray(q)-p;n=np.array([delta[1],-delta[0],0]);n/=np.linalg.norm(n);start=len(vertices)
        vertices.extend([[p[0],p[1],top],[p[0],p[1],bottom],[q[0],q[1],bottom],[q[0],q[1],top]])
        normals.extend([n.tolist()]*4);uv.extend([p,p,q,q]);faces.extend([[start,start+1,start+2],[start,start+2,start+3]])
    return vertices,faces,normals,uv
