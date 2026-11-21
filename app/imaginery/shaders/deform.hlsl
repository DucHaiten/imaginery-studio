// All input tables are validated completely before submission. Duplicate seam
// vertices have independent adjacency. No float atomics or influence cap.
cbuffer Parameters : register(b0) {
    uint vertexCount; uint triangleCount; uint boneCount; uint tangentRequired;
};
struct Influence { uint joint; float weight; };
struct Morph { float3 value; float weight; uint absolute; uint3 padding; };
StructuredBuffer<float4> Rest : register(t0);
StructuredBuffer<uint> InfluenceOffsets : register(t1);
StructuredBuffer<Influence> Influences : register(t2);
StructuredBuffer<float4> PaletteRows : register(t3);
StructuredBuffer<uint> MorphOffsets : register(t4);
StructuredBuffer<Morph> Morphs : register(t5);
StructuredBuffer<uint4> Faces : register(t6);
StructuredBuffer<float2> UV : register(t7);
StructuredBuffer<uint> AdjacencyOffsets : register(t8);
StructuredBuffer<uint> Adjacency : register(t9);
RWStructuredBuffer<float4> Position : register(u0);
RWStructuredBuffer<float4> FaceNormal : register(u1);
RWStructuredBuffer<float4> FaceTangent : register(u2);
RWStructuredBuffer<float4> FaceBitangent : register(u3);
RWStructuredBuffer<float4> Normal : register(u4);
RWStructuredBuffer<float4> Tangent : register(u5);
RWStructuredBuffer<float4> Bounds : register(u6);

[numthreads(128,1,1)]
void Deform(uint3 thread : SV_DispatchThreadID) {
    uint v=thread.x; if(v>=vertexCount) return;
    precise float3 p=Rest[v].xyz,morphError=0;
    for(uint m=MorphOffsets[v];m<MorphOffsets[v+1];++m) {
        Morph value=Morphs[m];
        precise float3 delta=value.value-(value.absolute!=0 ? Rest[v].xyz : float3(0,0,0));
        precise float3 y=value.weight*delta-morphError,next=p+y;
        morphError=(next-p)-y;p=next;
    }
    precise float3 outPosition=float3(0,0,0),sumError=0;
    for(uint k=InfluenceOffsets[v];k<InfluenceOffsets[v+1];++k) {
        Influence inf=Influences[k]; uint row=4*inf.joint; float4 h=float4(p,1);
        precise float3 transformed=float3(dot(PaletteRows[row],h),dot(PaletteRows[row+1],h),dot(PaletteRows[row+2],h));
        precise float3 y=inf.weight*transformed-sumError,next=outPosition+y;
        sumError=(next-outPosition)-y;outPosition=next;
    }
    Position[v]=float4(outPosition,1);
}

[numthreads(128,1,1)]
void Triangles(uint3 thread : SV_DispatchThreadID) {
    uint f=thread.x; if(f>=triangleCount) return;
    uint3 ids=Faces[f].xyz;
    float3 a=Position[ids.y].xyz-Position[ids.x].xyz;
    float3 b=Position[ids.z].xyz-Position[ids.x].xyz;
    float3 normal=cross(a,b); FaceNormal[f]=float4(normal,0);
    float2 u=UV[ids.y]-UV[ids.x],v=UV[ids.z]-UV[ids.x];
    float determinant=u.x*v.y-u.y*v.x;
    if(abs(determinant)>1e-12) {
        float area=length(normal);
        FaceTangent[f]=float4((a*v.y-b*u.y)*(area/determinant),0);
        FaceBitangent[f]=float4((b*u.x-a*v.x)*(area/determinant),0);
    } else { FaceTangent[f]=0; FaceBitangent[f]=0; }
}

[numthreads(128,1,1)]
void Gather(uint3 thread : SV_DispatchThreadID) {
    uint v=thread.x; if(v>=vertexCount) return;
    precise float3 n=0,t=0,b=0,ne=0,te=0,be=0;
    for(uint k=AdjacencyOffsets[v];k<AdjacencyOffsets[v+1];++k) {
        uint face=Adjacency[k];
        precise float3 ny=FaceNormal[face].xyz-ne,nn=n+ny;ne=(nn-n)-ny;n=nn;
        precise float3 ty=FaceTangent[face].xyz-te,nt=t+ty;te=(nt-t)-ty;t=nt;
        precise float3 by=FaceBitangent[face].xyz-be,nb=b+by;be=(nb-b)-by;b=nb;
    }
    float nl=length(n); n=nl>0 ? n/nl : float3(0,0,0);
    t=t-n*dot(n,t); float tl=length(t); t=tl>0 ? t/tl : float3(0,0,0);
    Normal[v]=float4(n,0); Tangent[v]=float4(t,dot(cross(n,t),b)<0 ? -1 : 1);
}

float Down(float v) { if(v==0) return asfloat(0x80000001); return asfloat(v<0 ? asuint(v)+1 : asuint(v)-1); }
float Up(float v) { if(v==0) return asfloat(1); return asfloat(v<0 ? asuint(v)-1 : asuint(v)+1); }
[numthreads(1,1,1)]
void ReduceBounds(uint3 group : SV_GroupID) {
    uint begin=group.x*256,end=min(begin+256,vertexCount);
    float3 lo=Position[begin].xyz,hi=lo;
    for(uint i=begin+1;i<end;++i) { lo=min(lo,Position[i].xyz); hi=max(hi,Position[i].xyz); }
    Bounds[2*group.x]=float4(Down(lo.x),Down(lo.y),Down(lo.z),0);
    Bounds[2*group.x+1]=float4(Up(hi.x),Up(hi.y),Up(hi.z),0);
}
