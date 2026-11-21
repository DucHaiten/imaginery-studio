// Owned static-triangle raster and exact bounded transparency profile.
// Host input layout and these registers are checked with D3DReflect at runtime.
cbuffer FrameConstants : register(b0) {
    row_major float4x4 ViewProjection;
    float4 LightDirection;
    float4 LightRadiance;
    float4 CameraAmbient;
    uint4 Frame; // width, height, global fragment capacity, per-pixel list bound
    float4 Background;
};
Texture2D<float4> Images[8] : register(t0);
Texture2D<float4> OpaqueColor : register(t8);
Texture2D<float4> OpaqueNormal : register(t9);
Texture2D<uint> OpaqueToken : register(t10);
Texture2D<float> OpaqueDepth : register(t11);
SamplerState ImageSampler : register(s0);

struct Fragment {
    float4 color;
    float4 normalDepth;
    uint4 link; // next node, semantic token, draw ordinal, primitive ordinal
};
RWStructuredBuffer<uint> Heads : register(u0);
RWStructuredBuffer<Fragment> Fragments : register(u1);
RWByteAddressBuffer Counters : register(u2);
RWStructuredBuffer<uint> Counts : register(u3);
RWStructuredBuffer<float4> ResolvedColor : register(u4);
RWStructuredBuffer<float4> ResolvedNormalDepth : register(u5);
RWStructuredBuffer<uint> ResolvedToken : register(u6);

float4 AssociatedOver(float4 front,float4 back) {
    return front + back * (1.0f-front.a);
}
float3 Unit(float3 value) {
    float squared=dot(value,value);
    return squared>0 ? value*rsqrt(squared) : float3(0,0,0);
}
float4 StandardClosure(float4 base,float3 normal,float3 world,float roughness,float metalness) {
    // Explicit finite directional GGX profile. Ambient is a caller-owned term;
    // it does not assert indirect, volumetric, lens or reflection transport.
    float3 n=Unit(normal),v=Unit(CameraAmbient.xyz-world),l=-LightDirection.xyz,h=Unit(v+l);
    float nv=saturate(dot(n,v)),nl=saturate(dot(n,l)),nh=saturate(dot(n,h)),vh=saturate(dot(v,h));
    float3 albedo=base.a>0 ? base.rgb/base.a : float3(0,0,0);
    float alpha=roughness*roughness,alpha2=alpha*alpha;
    float d0=nh*nh*(alpha2-1)+1;
    float distribution=alpha2/(3.141592653589793f*d0*d0);
    float k=(roughness+1)*(roughness+1)/8;
    float geometry=(nv/(nv*(1-k)+k))*(nl/(nl*(1-k)+k));
    float3 f0=lerp(float3(.04f,.04f,.04f),albedo,metalness);
    float3 fresnel=f0+(1-f0)*pow(1-vh,5);
    float3 specular=distribution*geometry*fresnel/max(4*nv*nl,1e-8f);
    float3 diffuse=(1-fresnel)*(1-metalness)*albedo/3.141592653589793f;
    float3 color=(diffuse+specular)*LightRadiance.xyz*nl+albedo*CameraAmbient.w;
    return float4(color*base.a,base.a);
}

// OWNED_MATERIAL_BODY

struct VertexInput {
    float3 position : POSITION;
    float3 normal : NORMAL;
    float2 uv : TEXCOORD0;
    float4 model0 : INSTANCE0;
    float4 model1 : INSTANCE1;
    float4 model2 : INSTANCE2;
    float4 model3 : INSTANCE3;
    float4 normal0 : INSTANCE4;
    float4 normal1 : INSTANCE5;
    float4 normal2 : INSTANCE6;
    uint4 identity : INSTANCE7;
};
struct VertexOutput {
    float4 position : SV_Position;
    float3 world : TEXCOORD0;
    float3 normal : TEXCOORD1;
    float2 uv : TEXCOORD2;
    nointerpolation uint4 identity : TEXCOORD3;
};
VertexOutput VertexMain(VertexInput input) {
    VertexOutput output;
    float4 localPosition=float4(input.position,1);
    float4 world=float4(dot(input.model0,localPosition),dot(input.model1,localPosition),dot(input.model2,localPosition),dot(input.model3,localPosition));
    output.position=mul(ViewProjection,world);
    output.world=world.xyz;
    output.normal=float3(dot(input.normal0.xyz,input.normal),dot(input.normal1.xyz,input.normal),dot(input.normal2.xyz,input.normal));
    output.uv=input.uv;output.identity=input.identity;
    return output;
}
struct OpaqueOutput {
    float4 color : SV_Target0;
    float4 normal : SV_Target1;
    uint token : SV_Target2;
};
OpaqueOutput OpaqueMain(VertexOutput input) {
    OpaqueOutput output;float3 normal=Unit(input.normal);
    output.color=EvaluateMaterial(input.identity.y,input.uv,normal,input.world);
    output.normal=float4(normal,0);output.token=input.identity.x;
    return output;
}

// Early testing is required: fragments behind the completed opaque DSV must
// never allocate nodes or appear in the exact fragment inventory.
[earlydepthstencil]
void CaptureMain(VertexOutput input,uint primitive : SV_PrimitiveID) {
    float3 normal=Unit(input.normal);
    float4 color=EvaluateMaterial(input.identity.y,input.uv,normal,input.world);
    if(color.a<=0)return;
    uint2 pixel=uint2(input.position.xy);
    uint address=pixel.y*Frame.x+pixel.x;
    uint previousCount;InterlockedAdd(Counts[address],1,previousCount);
    uint previousMaximum;Counters.InterlockedMax(8,previousCount+1,previousMaximum);
    uint node;Counters.InterlockedAdd(0,1,node);
    if(node>=Frame.z||previousCount>=Frame.w) {
        uint ignored;Counters.InterlockedAdd(4,1,ignored);
        return;
    }
    uint previous;InterlockedExchange(Heads[address],node,previous);
    Fragment fragment;fragment.color=color;fragment.normalDepth=float4(normal,input.position.z);
    fragment.link=uint4(previous,input.identity.x,input.identity.z,primitive);
    Fragments[node]=fragment;
}

bool Farther(Fragment a,Fragment b) {
    if(a.normalDepth.w!=b.normalDepth.w)return a.normalDepth.w>b.normalDepth.w;
    // Equal-depth fragments follow actual submitted draw and primitive order.
    if(a.link.z!=b.link.z)return a.link.z<b.link.z;
    return a.link.w<b.link.w;
}
[numthreads(8,8,1)]
void ResolveMain(uint3 thread : SV_DispatchThreadID) {
    if(thread.x>=Frame.x||thread.y>=Frame.y)return;
    uint address=thread.y*Frame.x+thread.x;
    int3 pixel=int3(thread.xy,0);
    float4 color=OpaqueColor.Load(pixel);
    float4 normalDepth=float4(OpaqueNormal.Load(pixel).xyz,OpaqueDepth.Load(pixel));
    uint token=OpaqueToken.Load(pixel);
    uint ordered[64];uint count=0,node=Heads[address];
    while(node!=0xffffffffu&&count<Frame.w&&count<64) {
        if(node>=Frame.z) {uint ignored;Counters.InterlockedAdd(4,1,ignored);break;}
        ordered[count++]=node;node=Fragments[node].link.x;
    }
    if(node!=0xffffffffu||count!=Counts[address]) {
        uint ignored;Counters.InterlockedAdd(4,1,ignored);
    }
    for(uint i=1;i<count;++i) {
        uint selected=ordered[i],j=i;
        while(j>0) {
            if(!Farther(Fragments[selected],Fragments[ordered[j-1]]))break;
            ordered[j]=ordered[j-1];--j;
        }
        ordered[j]=selected;
    }
    for(uint k=0;k<count;++k) {
        Fragment fragment=Fragments[ordered[k]];
        color=AssociatedOver(fragment.color,color);
        normalDepth=fragment.normalDepth;token=fragment.link.y;
    }
    ResolvedColor[address]=color;ResolvedNormalDepth[address]=normalDepth;ResolvedToken[address]=token;
}
