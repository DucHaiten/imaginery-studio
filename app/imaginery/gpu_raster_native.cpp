// Owned D3D12 graphics worker; no CPU raster result is substituted for readback.
// API references: D3DReflect, D3D12 graphics PSO, resource barriers, readback heaps,
// earlydepthstencil and DXGI Basic Render identity in Microsoft Learn.
#define NOMINMAX
#include <windows.h>
#include <d3d12.h>
#include <d3d12shader.h>
#include <dxgi1_4.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
using Microsoft::WRL::ComPtr;
using Clock=std::chrono::steady_clock;

static void require(bool condition,const char* message) {if(!condition)throw std::runtime_error(message);}
static void check(HRESULT result,const char* operation) {
    if(FAILED(result)) {std::ostringstream out;out<<operation<<" failed (HRESULT 0x"<<std::hex<<uint32_t(result)<<")";throw std::runtime_error(out.str());}
}
static std::string utf8(const wchar_t* text) {
    int size=WideCharToMultiByte(CP_UTF8,0,text,-1,nullptr,0,nullptr,nullptr);if(size<=0)return "";
    std::string out(size,'\0');WideCharToMultiByte(CP_UTF8,0,text,-1,out.data(),size,nullptr,nullptr);out.pop_back();return out;
}
static std::string quote(const std::string& value) {
    std::ostringstream out;out<<'"';for(unsigned char c:value) {
        if(c=='"'||c=='\\')out<<'\\'<<char(c);
        else if(c<32)out<<"\\u"<<std::hex<<std::setw(4)<<std::setfill('0')<<int(c)<<std::dec;
        else out<<char(c);
    }out<<'"';return out.str();
}
static bool software_adapter(const DXGI_ADAPTER_DESC1& description) {
    return (description.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)!=0||(description.VendorId==0x1414&&description.DeviceId==0x8c);
}
static std::string adapter_json(IDXGIAdapter1* adapter) {
    DXGI_ADAPTER_DESC1 desc{};check(adapter->GetDesc1(&desc),"Adapter description");
    LARGE_INTEGER driver{};HRESULT driver_result=adapter->CheckInterfaceSupport(__uuidof(IDXGIDevice),&driver);
    std::ostringstream out;out<<"{\"description\":"<<quote(utf8(desc.Description))<<",\"vendor_id\":"<<desc.VendorId<<",\"device_id\":"<<desc.DeviceId
        <<",\"hardware_gpu\":"<<(software_adapter(desc)?"false":"true")<<",\"software_flag\":"<<((desc.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)?"true":"false")
        <<",\"basic_render_identity\":"<<((desc.VendorId==0x1414&&desc.DeviceId==0x8c)?"true":"false")
        <<",\"dedicated_video_bytes\":"<<desc.DedicatedVideoMemory<<",\"luid_low\":"<<desc.AdapterLuid.LowPart<<",\"luid_high\":"<<desc.AdapterLuid.HighPart
        <<",\"driver_version_available\":"<<(SUCCEEDED(driver_result)?"true":"false")<<",\"driver_version\":"<<driver.QuadPart<<"}";return out.str();
}
static ComPtr<IDXGIAdapter1> select_adapter(IDXGIFactory4* factory,bool warp) {
    ComPtr<IDXGIAdapter1> adapter;if(warp){check(factory->EnumWarpAdapter(IID_PPV_ARGS(&adapter)),"EnumWarpAdapter");return adapter;}
    for(UINT i=0;factory->EnumAdapters1(i,adapter.ReleaseAndGetAddressOf())!=DXGI_ERROR_NOT_FOUND;++i) {
        DXGI_ADAPTER_DESC1 desc{};check(adapter->GetDesc1(&desc),"Adapter description");
        if(!software_adapter(desc)&&SUCCEEDED(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,__uuidof(ID3D12Device),nullptr)))return adapter;
    }
    throw std::runtime_error("No physical D3D12 adapter is available; software substitution is not permitted");
}
struct TextureInput {uint32_t width,height,mips;std::vector<size_t> offsets,sizes;};
struct Draw {uint32_t start,count,transparent,cull;};
struct Input {
    std::vector<uint8_t> bytes;uint32_t width,height,vertices,indices,draw_count,texture_count,capacity,max_layers,material_count;
    size_t frame_offset=64,vertex_offset=208,index_offset,instance_offset,draw_offset;
    std::vector<TextureInput> textures;std::vector<Draw> draws;
    explicit Input(const std::filesystem::path& path) {
        std::ifstream stream(path,std::ios::binary|std::ios::ate);require(bool(stream),"Input file missing");
        auto size=stream.tellg();require(size>=208&&size<=600000000,"Input bytes exceed the finite allocation domain");
        bytes.resize(size_t(size));stream.seekg(0);stream.read(reinterpret_cast<char*>(bytes.data()),size);require(bool(stream),"Input file truncated");
        require(!std::memcmp(bytes.data(),"IMRAST01",8),"Input magic mismatch");
        const uint32_t* h=reinterpret_cast<const uint32_t*>(bytes.data()+8);
        require(h[0]==1&&h[9]==144&&h[10]==32&&h[11]==128&&h[12]>0&&h[12]<=256&&h[13]==0,"Unsupported raster ABI or layout");material_count=h[12];
        width=h[1];height=h[2];vertices=h[3];indices=h[4];draw_count=h[5];texture_count=h[6];capacity=h[7];max_layers=h[8];
        require(width>0&&height>0&&width<=4096&&height<=4096&&uint64_t(width)*height<=1048576,"Raster dimensions exceed bounds");
        require(vertices>0&&vertices<=2000000&&indices>0&&indices<=6000000&&indices%3==0&&draw_count>0&&draw_count<=65536,"Complete mesh counts exceed bounds");
        require(texture_count<=8&&capacity>0&&capacity<=8000000&&max_layers>0&&max_layers<=64,"Texture or exact fragment capacity is invalid");
        index_offset=vertex_offset+uint64_t(vertices)*32;instance_offset=index_offset+uint64_t(indices)*4;draw_offset=instance_offset+uint64_t(draw_count)*128;
        size_t offset=draw_offset+uint64_t(draw_count)*16;require(offset<=bytes.size(),"Complete geometry tables are truncated");
        const float* frame=reinterpret_cast<const float*>(bytes.data()+frame_offset);
        for(size_t i=0;i<28;++i)require(std::isfinite(frame[i])&&std::abs(frame[i])<=1000000,"Nonfinite or unbounded frame input");
        const uint32_t* actual_frame=reinterpret_cast<const uint32_t*>(frame+28);
        require(actual_frame[0]==width&&actual_frame[1]==height&&actual_frame[2]==capacity&&actual_frame[3]==max_layers,"Frame constants disagree with allocation header");
        for(size_t i=32;i<36;++i)require(std::isfinite(frame[i])&&frame[i]>=0&&frame[i]<=1000000,"Invalid background input");
        require(frame[35]<=1,"Invalid background alpha");
        const float* vertex=reinterpret_cast<const float*>(bytes.data()+vertex_offset);
        for(size_t i=0;i<uint64_t(vertices)*8;++i)require(std::isfinite(vertex[i])&&std::abs(vertex[i])<=1000000,"Late vertex is nonfinite or unbounded");
        for(uint32_t i=0;i<vertices;++i){const float* n=vertex+8ull*i+3;double length=double(n[0])*n[0]+double(n[1])*n[1]+double(n[2])*n[2];require(std::abs(length-1)<=2e-6,"Packed vertex normal is not unit length");}
        const uint32_t* index=reinterpret_cast<const uint32_t*>(bytes.data()+index_offset);
        for(uint32_t i=0;i<indices;++i)require(index[i]<vertices,"Late index is outside the actual vertex buffer");
        for(uint32_t i=0;i<indices;i+=3) {
            uint32_t a=index[i],b=index[i+1],c=index[i+2];require(a!=b&&a!=c&&b!=c,"Triangle repeats an actual vertex");
            const float* p=vertex+8*a;const float* q=vertex+8*b;const float* r=vertex+8*c;
            double ux=double(q[0])-p[0],uy=double(q[1])-p[1],uz=double(q[2])-p[2],vx=double(r[0])-p[0],vy=double(r[1])-p[1],vz=double(r[2])-p[2];
            double cx=uy*vz-uz*vy,cy=uz*vx-ux*vz,cz=ux*vy-uy*vx;require(cx*cx+cy*cy+cz*cz>1e-24,"Packed triangle is degenerate");
            double norm=std::sqrt(cx*cx+cy*cy+cz*cz),pa=(p[3]*cx+p[4]*cy+p[5]*cz)/norm,pb=(q[3]*cx+q[4]*cy+q[5]*cz)/norm,pc=(r[3]*cx+r[4]*cy+r[5]*cz)/norm;
            require((pa>1e-8&&pb>1e-8&&pc>1e-8)||(pa< -1e-8&&pb< -1e-8&&pc< -1e-8),"Packed normal interpolation has no nonzero hemisphere witness");
        }
        for(uint32_t i=0;i<draw_count;++i) {
            const float* instance=reinterpret_cast<const float*>(bytes.data()+instance_offset+128ull*i);
            for(int k=0;k<28;++k)require(std::isfinite(instance[k])&&std::abs(instance[k])<=100000000,"Instance transform is nonfinite or unbounded");
            require(instance[12]==0&&instance[13]==0&&instance[14]==0&&instance[15]==1,"Instance matrix is not affine");
            double det=double(instance[0])*(double(instance[5])*instance[10]-double(instance[6])*instance[9])-double(instance[1])*(double(instance[4])*instance[10]-double(instance[6])*instance[8])+double(instance[2])*(double(instance[4])*instance[9]-double(instance[5])*instance[8]);
            require(std::isfinite(det)&&det!=0,"Packed instance transform is singular");
            const uint32_t* identity=reinterpret_cast<const uint32_t*>(instance+28);
            require(identity[0]>0&&identity[0]<=65536&&identity[1]<material_count&&identity[2]==i&&identity[3]==uint32_t(det<0),"Instance semantic/material/order/mirror layout mismatch");
            // Verify the actual packed inverse-transpose, not only its label.
            for(int a=0;a<3;++a)for(int b=0;b<3;++b) {
                double product=0;for(int k=0;k<3;++k)product+=double(instance[4*k+a])*instance[16+4*k+b];
                require(std::abs(product-(a==b?1.:0.))<=1e-4,"Instance normal matrix is not the actual inverse transpose");
            }
            Draw draw{};std::memcpy(&draw,bytes.data()+draw_offset+16ull*i,16);
            require(draw.start<=indices&&draw.count<=indices-draw.start&&draw.start%3==0&&draw.count>0&&draw.count%3==0&&draw.transparent<=1&&draw.cull<=2,"Draw range, material mode or cull policy is invalid");draws.push_back(draw);
        }
        uint64_t texture_bytes=0;
        for(uint32_t t=0;t<texture_count;++t) {
            require(offset+16<=bytes.size(),"Texture header truncated");const uint32_t* table=reinterpret_cast<const uint32_t*>(bytes.data()+offset);offset+=16;
            TextureInput texture{table[0],table[1],table[2],{}, {}};uint64_t declared=table[3];
            require(texture.width>0&&texture.height>0&&texture.width<=4096&&texture.height<=4096&&uint64_t(texture.width)*texture.height<=1048576&&texture.mips>0&&texture.mips<=13,"Texture dimensions or mip count invalid");
            uint32_t w=texture.width,h0=texture.height;uint64_t floats=0;
            for(uint32_t m=0;m<texture.mips;++m) {
                size_t count=size_t(w)*h0*16;require(offset+count<=bytes.size(),"Texture mip rows truncated");
                const float* values=reinterpret_cast<const float*>(bytes.data()+offset);for(size_t f=0;f<count/4;++f)require(std::isfinite(values[f])&&std::abs(values[f])<=1000000,"Nonfinite texture texel");
                texture.offsets.push_back(offset);texture.sizes.push_back(count);offset+=count;texture_bytes+=count;floats+=count/4;
                if(m+1<texture.mips)require(w>1||h0>1,"Unexpected repeated terminal mip");
                else require(w==1&&h0==1,"Complete mip chain omits its final 1x1 subresource");
                w=std::max(1u,w/2);h0=std::max(1u,h0/2);
            }
            require(floats==declared&&w==1&&h0==1,"Complete texture mip inventory disagrees with its header");textures.push_back(texture);
        }
        require(offset==bytes.size(),"Trailing or unaccounted native input bytes");
        uint64_t known=3ull*bytes.size()+48ull*capacity+176ull*width*height+32ull*65536+2*texture_bytes;
        require(known+192000000<=1073741824,"Native raster allocations exceed the worker RAM contract");
    }
};

static ComPtr<ID3D12Resource> buffer(ID3D12Device* device,uint64_t size,D3D12_HEAP_TYPE type,D3D12_RESOURCE_STATES state,D3D12_RESOURCE_FLAGS flags=D3D12_RESOURCE_FLAG_NONE) {
    D3D12_HEAP_PROPERTIES heap{};heap.Type=type;heap.CreationNodeMask=heap.VisibleNodeMask=1;
    D3D12_RESOURCE_DESC desc{};desc.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;desc.Width=std::max<uint64_t>(32,size);desc.Height=1;desc.DepthOrArraySize=1;desc.MipLevels=1;desc.SampleDesc.Count=1;desc.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;desc.Flags=flags;
    ComPtr<ID3D12Resource> resource;check(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&desc,state,nullptr,IID_PPV_ARGS(&resource)),"Create buffer");return resource;
}
static ComPtr<ID3D12Resource> texture2d(ID3D12Device* device,uint32_t width,uint32_t height,DXGI_FORMAT format,uint16_t mips,D3D12_RESOURCE_STATES state,D3D12_RESOURCE_FLAGS flags,const D3D12_CLEAR_VALUE* clear=nullptr) {
    D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_DEFAULT;heap.CreationNodeMask=heap.VisibleNodeMask=1;
    D3D12_RESOURCE_DESC desc{};desc.Dimension=D3D12_RESOURCE_DIMENSION_TEXTURE2D;desc.Width=width;desc.Height=height;desc.DepthOrArraySize=1;desc.MipLevels=mips;desc.Format=format;desc.SampleDesc.Count=1;desc.Layout=D3D12_TEXTURE_LAYOUT_UNKNOWN;desc.Flags=flags;
    ComPtr<ID3D12Resource> resource;check(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&desc,state,clear,IID_PPV_ARGS(&resource)),"Create texture");return resource;
}
static void barrier(ID3D12GraphicsCommandList* list,ID3D12Resource* resource,D3D12_RESOURCE_STATES before,D3D12_RESOURCE_STATES after) {
    D3D12_RESOURCE_BARRIER item{};item.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;item.Transition.pResource=resource;item.Transition.StateBefore=before;item.Transition.StateAfter=after;item.Transition.Subresource=D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;list->ResourceBarrier(1,&item);
}
static void uav_barrier(ID3D12GraphicsCommandList* list) {D3D12_RESOURCE_BARRIER item{};item.Type=D3D12_RESOURCE_BARRIER_TYPE_UAV;list->ResourceBarrier(1,&item);}
static void upload(ID3D12Resource* resource,const void* bytes,size_t count) {
    void* target=nullptr;D3D12_RANGE empty{0,0};check(resource->Map(0,&empty,&target),"Map upload");std::memcpy(target,bytes,count);resource->Unmap(0,nullptr);
}
struct Compiled {ComPtr<ID3DBlob> code;std::string reflection;};
static Compiled compile(const std::filesystem::path& path,const char* entry,const char* target) {
    Compiled compiled;ComPtr<ID3DBlob> errors;
    HRESULT result=D3DCompileFromFile(path.c_str(),nullptr,nullptr,entry,target,D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_IEEE_STRICTNESS|D3DCOMPILE_PACK_MATRIX_ROW_MAJOR|D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&compiled.code,&errors);
    if(FAILED(result))throw std::runtime_error(errors?std::string(static_cast<char*>(errors->GetBufferPointer()),errors->GetBufferSize()):"Owned shader compilation failed");
    ComPtr<ID3D12ShaderReflection> reflect;check(D3DReflect(compiled.code->GetBufferPointer(),compiled.code->GetBufferSize(),IID_PPV_ARGS(&reflect)),"D3DReflect");
    D3D12_SHADER_DESC desc{};check(reflect->GetDesc(&desc),"Shader reflection descriptor");
    std::ostringstream report;report<<"{\"entry\":"<<quote(entry)<<",\"target\":"<<quote(target)<<",\"constant_buffers\":[";
    for(UINT i=0;i<desc.ConstantBuffers;++i) {
        auto constant=reflect->GetConstantBufferByIndex(i);D3D12_SHADER_BUFFER_DESC cb{};check(constant->GetDesc(&cb),"Constant buffer reflection");
        // Reflection also returns D3D_CT_RESOURCE_BIND_INFO for structured
        // elements. They describe UAV element layouts, not a second b0 CBV.
        // Verify them against both the actual binding and the packed host ABI.
        if(cb.Type==D3D_CT_RESOURCE_BIND_INFO) {
            D3D12_SHADER_INPUT_BIND_DESC binding{};
            check(reflect->GetResourceBindingDescByName(cb.Name,&binding),"Structured element binding reflection");
            const std::string name=cb.Name;
            UINT stride=name=="Fragments"?48:(name=="ResolvedColor"||name=="ResolvedNormalDepth")?16:
                (name=="Heads"||name=="Counts"||name=="ResolvedToken")?4:0;
            require(stride>0&&binding.Type==D3D_SIT_UAV_RWSTRUCTURED&&binding.NumSamples==stride,
                    "Reflected structured element stride differs from actual host allocation");
            require(cb.Size==stride&&cb.Variables==1,"Reflected structured resource has an unexpected element layout");
            auto element=constant->GetVariableByIndex(0);D3D12_SHADER_VARIABLE_DESC variable{};
            check(element->GetDesc(&variable),"Structured element descriptor reflection");
            require(variable.StartOffset==0&&variable.Size==stride,"Reflected structured element byte range mismatch");
            D3D12_SHADER_TYPE_DESC type{};check(element->GetType()->GetDesc(&type),"Structured element type reflection");
            if(name=="Fragments") {
                require(type.Class==D3D_SVC_STRUCT&&type.Members==3,"Fragment structure differs from the packed 48-byte node");
                const std::array<const char*,3> members={"color","normalDepth","link"};
                for(UINT member=0;member<3;++member) {
                    D3D12_SHADER_TYPE_DESC field{};check(element->GetType()->GetMemberTypeByIndex(member)->GetDesc(&field),"Fragment member reflection");
                    require(std::string(element->GetType()->GetMemberTypeName(member))==members[member]&&field.Offset==member*16&&
                            field.Class==D3D_SVC_VECTOR&&field.Rows==1&&field.Columns==4&&field.Elements==0&&
                            field.Type==(member==2?D3D_SVT_UINT:D3D_SVT_FLOAT),"Reflected fragment member layout mismatch");
                }
            } else {
                require(type.Elements==0&&type.Rows==1&&type.Columns==(stride==16?4:1)&&
                        type.Type==(stride==16?D3D_SVT_FLOAT:D3D_SVT_UINT)&&
                        type.Class==(stride==16?D3D_SVC_VECTOR:D3D_SVC_SCALAR),"Reflected structured scalar/vector type mismatch");
            }
            if(i)report<<',';
            report<<"{\"name\":"<<quote(name)<<",\"kind\":\"structured_element\",\"bytes\":"<<stride<<",\"variables\":[]}";
            continue;
        }
        if(cb.Type!=D3D_CT_CBUFFER||std::string(cb.Name)!="FrameConstants"||cb.Size!=144) {
            std::ostringstream error;error<<"Reflected CBV layout differs from packed frame bytes: entry="<<entry
                <<", name="<<cb.Name<<", type="<<int(cb.Type)<<", bytes="<<cb.Size<<", variables="<<cb.Variables;
            throw std::runtime_error(error.str());
        }
        if(i)report<<',';report<<"{\"name\":"<<quote(cb.Name)<<",\"bytes\":"<<cb.Size<<",\"variables\":[";
        const std::array<const char*,6> names={"ViewProjection","LightDirection","LightRadiance","CameraAmbient","Frame","Background"};
        const std::array<UINT,6> offsets={0,64,80,96,112,128};const std::array<UINT,6> sizes={64,16,16,16,16,16};
        for(size_t j=0;j<names.size();++j) {
            D3D12_SHADER_VARIABLE_DESC variable{};check(constant->GetVariableByName(names[j])->GetDesc(&variable),"Frame variable reflection");
            require(variable.StartOffset==offsets[j]&&variable.Size==sizes[j],"Reflected host field offset or width mismatch");
            if(j)report<<',';report<<"{\"name\":"<<quote(names[j])<<",\"offset\":"<<variable.StartOffset<<",\"bytes\":"<<variable.Size<<"}";
        }report<<"]}";
    }report<<"],\"resources\":[";
    for(UINT i=0;i<desc.BoundResources;++i) {
        D3D12_SHADER_INPUT_BIND_DESC resource{};check(reflect->GetResourceBindingDesc(i,&resource),"Resource binding reflection");
        require(resource.Space==0&&resource.BindCount>0,"Unsupported reflected register space or unbounded descriptor array");
        if(resource.Type==D3D_SIT_CBUFFER)require(resource.BindPoint==0&&resource.BindCount==1,"CBV register exceeds the root signature");
        else if(resource.Type==D3D_SIT_SAMPLER)require(resource.BindPoint==0&&resource.BindCount==1,"Sampler register exceeds the root signature");
        else if(resource.Type==D3D_SIT_TEXTURE)require(resource.BindPoint+resource.BindCount<=12,"SRV register exceeds the root signature");
        else if(resource.Type==D3D_SIT_UAV_RWSTRUCTURED||resource.Type==D3D_SIT_UAV_RWBYTEADDRESS)require(resource.BindPoint+resource.BindCount<=7,"UAV register exceeds the root signature");
        else require(false,"Unexpected resource kind in owned raster shader");
        if(i)report<<',';report<<"{\"name\":"<<quote(resource.Name)<<",\"type\":"<<int(resource.Type)<<",\"slot\":"<<resource.BindPoint<<",\"count\":"<<resource.BindCount<<"}";
    }report<<"],\"input_parameters\":"<<desc.InputParameters<<",\"output_parameters\":"<<desc.OutputParameters<<"}";
    compiled.reflection=report.str();return compiled;
}

static void run(const Input& input,const std::filesystem::path& output,const std::filesystem::path& shader,bool warp) {
    auto started=Clock::now();ComPtr<IDXGIFactory4> factory;check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"Create factory");
    auto adapter=select_adapter(factory.Get(),warp);DXGI_ADAPTER_DESC1 adapter_desc{};check(adapter->GetDesc1(&adapter_desc),"Adapter description");
    ComPtr<ID3D12Device> device;check(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,IID_PPV_ARGS(&device)),"Create D3D12 device");
    D3D12_FEATURE_DATA_ARCHITECTURE architecture{};architecture.NodeIndex=0;check(device->CheckFeatureSupport(D3D12_FEATURE_ARCHITECTURE,&architecture,sizeof(architecture)),"Query device architecture");
    D3D12_COMMAND_QUEUE_DESC qdesc{};qdesc.Type=D3D12_COMMAND_LIST_TYPE_DIRECT;ComPtr<ID3D12CommandQueue> queue;check(device->CreateCommandQueue(&qdesc,IID_PPV_ARGS(&queue)),"Create graphics queue");
    ComPtr<ID3D12CommandAllocator> allocator;check(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT,IID_PPV_ARGS(&allocator)),"Create command allocator");
    ComPtr<ID3D12GraphicsCommandList> list;check(device->CreateCommandList(0,D3D12_COMMAND_LIST_TYPE_DIRECT,allocator.Get(),nullptr,IID_PPV_ARGS(&list)),"Create graphics command list");
    std::array<D3D12_DESCRIPTOR_RANGE,2> ranges{};ranges[0]={D3D12_DESCRIPTOR_RANGE_TYPE_SRV,12,0,0,0};ranges[1]={D3D12_DESCRIPTOR_RANGE_TYPE_UAV,7,0,0,0};
    std::array<D3D12_ROOT_PARAMETER,3> parameters{};parameters[0].ParameterType=D3D12_ROOT_PARAMETER_TYPE_CBV;parameters[0].Descriptor={0,0};
    for(int i=0;i<2;++i){parameters[i+1].ParameterType=D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;parameters[i+1].DescriptorTable={1,&ranges[i]};}
    D3D12_STATIC_SAMPLER_DESC sampler{};sampler.Filter=D3D12_FILTER_MIN_MAG_MIP_LINEAR;sampler.AddressU=sampler.AddressV=sampler.AddressW=D3D12_TEXTURE_ADDRESS_MODE_CLAMP;sampler.MaxLOD=D3D12_FLOAT32_MAX;sampler.ComparisonFunc=D3D12_COMPARISON_FUNC_ALWAYS;sampler.ShaderRegister=0;sampler.ShaderVisibility=D3D12_SHADER_VISIBILITY_ALL;
    D3D12_ROOT_SIGNATURE_DESC rdesc{};rdesc.NumParameters=UINT(parameters.size());rdesc.pParameters=parameters.data();rdesc.NumStaticSamplers=1;rdesc.pStaticSamplers=&sampler;rdesc.Flags=D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT;
    ComPtr<ID3DBlob> signature,errors;check(D3D12SerializeRootSignature(&rdesc,D3D_ROOT_SIGNATURE_VERSION_1,&signature,&errors),"Serialize root signature");
    ComPtr<ID3D12RootSignature> root;check(device->CreateRootSignature(0,signature->GetBufferPointer(),signature->GetBufferSize(),IID_PPV_ARGS(&root)),"Create reflected root signature");
    auto vertex_shader=compile(shader,"VertexMain","vs_5_1");auto opaque_shader=compile(shader,"OpaqueMain","ps_5_1");auto capture_shader=compile(shader,"CaptureMain","ps_5_1");auto resolve_shader=compile(shader,"ResolveMain","cs_5_1");
    std::vector<D3D12_INPUT_ELEMENT_DESC> layout={{"POSITION",0,DXGI_FORMAT_R32G32B32_FLOAT,0,0,D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA,0},
        {"NORMAL",0,DXGI_FORMAT_R32G32B32_FLOAT,0,12,D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA,0},
        {"TEXCOORD",0,DXGI_FORMAT_R32G32_FLOAT,0,24,D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA,0}};
    for(UINT i=0;i<8;++i)layout.push_back({"INSTANCE",i,i==7?DXGI_FORMAT_R32G32B32A32_UINT:DXGI_FORMAT_R32G32B32A32_FLOAT,1,16*i,D3D12_INPUT_CLASSIFICATION_PER_INSTANCE_DATA,1});
    std::array<ComPtr<ID3D12PipelineState>,12> raster_pso;
    for(UINT transparent=0;transparent<2;++transparent)for(UINT cull=0;cull<3;++cull)for(UINT mirror=0;mirror<2;++mirror) {
        D3D12_GRAPHICS_PIPELINE_STATE_DESC desc{};desc.pRootSignature=root.Get();desc.VS={vertex_shader.code->GetBufferPointer(),vertex_shader.code->GetBufferSize()};
        auto ps=transparent?capture_shader.code:opaque_shader.code;desc.PS={ps->GetBufferPointer(),ps->GetBufferSize()};
        desc.BlendState.AlphaToCoverageEnable=FALSE;desc.BlendState.IndependentBlendEnable=FALSE;
        for(auto& rt:desc.BlendState.RenderTarget){rt.BlendEnable=FALSE;rt.LogicOpEnable=FALSE;rt.SrcBlend=D3D12_BLEND_ONE;rt.DestBlend=D3D12_BLEND_ZERO;rt.BlendOp=D3D12_BLEND_OP_ADD;rt.SrcBlendAlpha=D3D12_BLEND_ONE;rt.DestBlendAlpha=D3D12_BLEND_ZERO;rt.BlendOpAlpha=D3D12_BLEND_OP_ADD;rt.LogicOp=D3D12_LOGIC_OP_NOOP;rt.RenderTargetWriteMask=D3D12_COLOR_WRITE_ENABLE_ALL;}
        // The source triangle contract is counterclockwise front faces. A
        // negative-determinant instance reverses that orientation exactly once.
        desc.SampleMask=UINT_MAX;desc.RasterizerState.FillMode=D3D12_FILL_MODE_SOLID;desc.RasterizerState.CullMode=cull==0?D3D12_CULL_MODE_NONE:cull==1?D3D12_CULL_MODE_BACK:D3D12_CULL_MODE_FRONT;desc.RasterizerState.FrontCounterClockwise=!mirror;desc.RasterizerState.DepthClipEnable=TRUE;
        desc.DepthStencilState.DepthEnable=TRUE;desc.DepthStencilState.DepthWriteMask=transparent?D3D12_DEPTH_WRITE_MASK_ZERO:D3D12_DEPTH_WRITE_MASK_ALL;desc.DepthStencilState.DepthFunc=transparent?D3D12_COMPARISON_FUNC_LESS_EQUAL:D3D12_COMPARISON_FUNC_LESS;desc.DepthStencilState.StencilEnable=FALSE;
        desc.DepthStencilState.StencilReadMask=D3D12_DEFAULT_STENCIL_READ_MASK;desc.DepthStencilState.StencilWriteMask=D3D12_DEFAULT_STENCIL_WRITE_MASK;
        desc.DepthStencilState.FrontFace={D3D12_STENCIL_OP_KEEP,D3D12_STENCIL_OP_KEEP,D3D12_STENCIL_OP_KEEP,D3D12_COMPARISON_FUNC_ALWAYS};desc.DepthStencilState.BackFace=desc.DepthStencilState.FrontFace;
        desc.InputLayout={layout.data(),UINT(layout.size())};desc.PrimitiveTopologyType=D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;desc.NumRenderTargets=transparent?0:3;
        if(!transparent){desc.RTVFormats[0]=DXGI_FORMAT_R32G32B32A32_FLOAT;desc.RTVFormats[1]=DXGI_FORMAT_R32G32B32A32_FLOAT;desc.RTVFormats[2]=DXGI_FORMAT_R32_UINT;}
        desc.DSVFormat=DXGI_FORMAT_D32_FLOAT;desc.SampleDesc.Count=1;
        check(device->CreateGraphicsPipelineState(&desc,IID_PPV_ARGS(&raster_pso[transparent*6+cull*2+mirror])),"Create actual graphics PSO");
    }
    D3D12_COMPUTE_PIPELINE_STATE_DESC compute_desc{};compute_desc.pRootSignature=root.Get();compute_desc.CS={resolve_shader.code->GetBufferPointer(),resolve_shader.code->GetBufferSize()};
    ComPtr<ID3D12PipelineState> resolve_pso;check(device->CreateComputePipelineState(&compute_desc,IID_PPV_ARGS(&resolve_pso)),"Create exact resolve PSO");
    D3D12_DESCRIPTOR_HEAP_DESC heap_desc{};heap_desc.Type=D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV;heap_desc.NumDescriptors=19;heap_desc.Flags=D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE;
    ComPtr<ID3D12DescriptorHeap> heap;check(device->CreateDescriptorHeap(&heap_desc,IID_PPV_ARGS(&heap)),"Create shader descriptor heap");
    D3D12_DESCRIPTOR_HEAP_DESC clear_heap_desc{};clear_heap_desc.Type=D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV;clear_heap_desc.NumDescriptors=7;
    ComPtr<ID3D12DescriptorHeap> clear_heap;check(device->CreateDescriptorHeap(&clear_heap_desc,IID_PPV_ARGS(&clear_heap)),"Create non-shader-visible clear descriptors");
    const UINT step=device->GetDescriptorHandleIncrementSize(heap_desc.Type);
    auto cpu_at=[&](UINT index){auto h=heap->GetCPUDescriptorHandleForHeapStart();h.ptr+=uint64_t(index)*step;return h;};
    auto gpu_at=[&](UINT index){auto h=heap->GetGPUDescriptorHandleForHeapStart();h.ptr+=uint64_t(index)*step;return h;};
    auto clear_at=[&](UINT index){auto h=clear_heap->GetCPUDescriptorHandleForHeapStart();h.ptr+=uint64_t(index)*step;return h;};
    std::vector<ComPtr<ID3D12Resource>> uploads;
    auto make_input=[&](size_t offset,size_t count,D3D12_RESOURCE_STATES state) {
        auto up=buffer(device.Get(),count,D3D12_HEAP_TYPE_UPLOAD,D3D12_RESOURCE_STATE_GENERIC_READ);upload(up.Get(),input.bytes.data()+offset,count);
        auto dest=buffer(device.Get(),count,D3D12_HEAP_TYPE_DEFAULT,D3D12_RESOURCE_STATE_COPY_DEST);list->CopyBufferRegion(dest.Get(),0,up.Get(),0,count);barrier(list.Get(),dest.Get(),D3D12_RESOURCE_STATE_COPY_DEST,state);uploads.push_back(up);return dest;
    };
    auto vertices=make_input(input.vertex_offset,32ull*input.vertices,D3D12_RESOURCE_STATE_VERTEX_AND_CONSTANT_BUFFER);
    auto indices=make_input(input.index_offset,4ull*input.indices,D3D12_RESOURCE_STATE_INDEX_BUFFER);
    auto instances=make_input(input.instance_offset,128ull*input.draw_count,D3D12_RESOURCE_STATE_VERTEX_AND_CONSTANT_BUFFER);
    auto frame=buffer(device.Get(),256,D3D12_HEAP_TYPE_UPLOAD,D3D12_RESOURCE_STATE_GENERIC_READ);upload(frame.Get(),input.bytes.data()+64,144);
    std::vector<ComPtr<ID3D12Resource>> images;
    for(UINT image=0;image<8;++image) {
        if(image>=input.textures.size()) {
            D3D12_SHADER_RESOURCE_VIEW_DESC srv{};srv.Shader4ComponentMapping=D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;srv.Format=DXGI_FORMAT_R32G32B32A32_FLOAT;srv.ViewDimension=D3D12_SRV_DIMENSION_TEXTURE2D;srv.Texture2D.MipLevels=1;device->CreateShaderResourceView(nullptr,&srv,cpu_at(image));continue;
        }
        const auto& source=input.textures[image];auto texture=texture2d(device.Get(),source.width,source.height,DXGI_FORMAT_R32G32B32A32_FLOAT,UINT16(source.mips),D3D12_RESOURCE_STATE_COPY_DEST,D3D12_RESOURCE_FLAG_NONE);
        auto desc=texture->GetDesc();std::vector<D3D12_PLACED_SUBRESOURCE_FOOTPRINT> footprints(source.mips);std::vector<UINT> rows(source.mips);std::vector<UINT64> row_bytes(source.mips);UINT64 size=0;
        device->GetCopyableFootprints(&desc,0,source.mips,0,footprints.data(),rows.data(),row_bytes.data(),&size);
        auto up=buffer(device.Get(),size,D3D12_HEAP_TYPE_UPLOAD,D3D12_RESOURCE_STATE_GENERIC_READ);void* mapped=nullptr;D3D12_RANGE no_read{0,0};check(up->Map(0,&no_read,&mapped),"Map texture upload");std::memset(mapped,0,size);
        for(UINT mip=0;mip<source.mips;++mip) {
            require(row_bytes[mip]*rows[mip]==source.sizes[mip],"Native texture row/subresource footprint does not match owned pixels");
            for(UINT row=0;row<rows[mip];++row)std::memcpy(static_cast<uint8_t*>(mapped)+footprints[mip].Offset+uint64_t(row)*footprints[mip].Footprint.RowPitch,input.bytes.data()+source.offsets[mip]+row*row_bytes[mip],size_t(row_bytes[mip]));
        }up->Unmap(0,nullptr);
        for(UINT mip=0;mip<source.mips;++mip) {
            D3D12_TEXTURE_COPY_LOCATION src{};src.pResource=up.Get();src.Type=D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;src.PlacedFootprint=footprints[mip];
            D3D12_TEXTURE_COPY_LOCATION dst{};dst.pResource=texture.Get();dst.Type=D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;dst.SubresourceIndex=mip;list->CopyTextureRegion(&dst,0,0,0,&src,nullptr);
        }barrier(list.Get(),texture.Get(),D3D12_RESOURCE_STATE_COPY_DEST,D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        D3D12_SHADER_RESOURCE_VIEW_DESC srv{};srv.Shader4ComponentMapping=D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;srv.Format=DXGI_FORMAT_R32G32B32A32_FLOAT;srv.ViewDimension=D3D12_SRV_DIMENSION_TEXTURE2D;srv.Texture2D.MipLevels=source.mips;device->CreateShaderResourceView(texture.Get(),&srv,cpu_at(image));images.push_back(texture);uploads.push_back(up);
    }
    std::array<ComPtr<ID3D12Resource>,4> targets;
    const float* background=reinterpret_cast<const float*>(input.bytes.data()+64+128);
    D3D12_CLEAR_VALUE color_clear{};color_clear.Format=DXGI_FORMAT_R32G32B32A32_FLOAT;std::copy(background,background+4,color_clear.Color);
    targets[0]=texture2d(device.Get(),input.width,input.height,DXGI_FORMAT_R32G32B32A32_FLOAT,1,D3D12_RESOURCE_STATE_RENDER_TARGET,D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET,&color_clear);
    D3D12_CLEAR_VALUE normal_clear{};normal_clear.Format=DXGI_FORMAT_R32G32B32A32_FLOAT;
    targets[1]=texture2d(device.Get(),input.width,input.height,DXGI_FORMAT_R32G32B32A32_FLOAT,1,D3D12_RESOURCE_STATE_RENDER_TARGET,D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET,&normal_clear);
    D3D12_CLEAR_VALUE id_clear{};id_clear.Format=DXGI_FORMAT_R32_UINT;
    targets[2]=texture2d(device.Get(),input.width,input.height,DXGI_FORMAT_R32_UINT,1,D3D12_RESOURCE_STATE_RENDER_TARGET,D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET,&id_clear);
    D3D12_CLEAR_VALUE depth_clear{};depth_clear.Format=DXGI_FORMAT_D32_FLOAT;depth_clear.DepthStencil.Depth=1;
    targets[3]=texture2d(device.Get(),input.width,input.height,DXGI_FORMAT_R32_TYPELESS,1,D3D12_RESOURCE_STATE_DEPTH_WRITE,D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL,&depth_clear);
    const std::array<DXGI_FORMAT,4> target_formats={DXGI_FORMAT_R32G32B32A32_FLOAT,DXGI_FORMAT_R32G32B32A32_FLOAT,DXGI_FORMAT_R32_UINT,DXGI_FORMAT_R32_FLOAT};
    for(UINT i=0;i<4;++i){D3D12_SHADER_RESOURCE_VIEW_DESC srv{};srv.Shader4ComponentMapping=D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;srv.Format=target_formats[i];srv.ViewDimension=D3D12_SRV_DIMENSION_TEXTURE2D;srv.Texture2D.MipLevels=1;device->CreateShaderResourceView(targets[i].Get(),&srv,cpu_at(8+i));}
    D3D12_DESCRIPTOR_HEAP_DESC rt_heap_desc{};rt_heap_desc.Type=D3D12_DESCRIPTOR_HEAP_TYPE_RTV;rt_heap_desc.NumDescriptors=3;ComPtr<ID3D12DescriptorHeap> rt_heap;check(device->CreateDescriptorHeap(&rt_heap_desc,IID_PPV_ARGS(&rt_heap)),"Create RTV heap");
    std::array<D3D12_CPU_DESCRIPTOR_HANDLE,3> rt{};UINT rt_step=device->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_RTV);
    for(UINT i=0;i<3;++i){rt[i]=rt_heap->GetCPUDescriptorHandleForHeapStart();rt[i].ptr+=uint64_t(i)*rt_step;device->CreateRenderTargetView(targets[i].Get(),nullptr,rt[i]);}
    D3D12_DESCRIPTOR_HEAP_DESC ds_heap_desc{};ds_heap_desc.Type=D3D12_DESCRIPTOR_HEAP_TYPE_DSV;ds_heap_desc.NumDescriptors=2;ComPtr<ID3D12DescriptorHeap> ds_heap;check(device->CreateDescriptorHeap(&ds_heap_desc,IID_PPV_ARGS(&ds_heap)),"Create DSV heap");
    auto ds=ds_heap->GetCPUDescriptorHandleForHeapStart(),ds_read=ds;ds_read.ptr+=device->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_DSV);
    D3D12_DEPTH_STENCIL_VIEW_DESC dsv{};dsv.Format=DXGI_FORMAT_D32_FLOAT;dsv.ViewDimension=D3D12_DSV_DIMENSION_TEXTURE2D;device->CreateDepthStencilView(targets[3].Get(),&dsv,ds);dsv.Flags=D3D12_DSV_FLAG_READ_ONLY_DEPTH;device->CreateDepthStencilView(targets[3].Get(),&dsv,ds_read);
    uint32_t pixels=input.width*input.height;const std::array<uint64_t,7> sizes={4ull*pixels,48ull*input.capacity,16,4ull*pixels,16ull*pixels,16ull*pixels,4ull*pixels};
    const std::array<UINT,7> strides={4,48,0,4,16,16,4};std::array<ComPtr<ID3D12Resource>,7> uavs;
    for(UINT i=0;i<7;++i) {
        uavs[i]=buffer(device.Get(),sizes[i],D3D12_HEAP_TYPE_DEFAULT,D3D12_RESOURCE_STATE_UNORDERED_ACCESS,D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS);
        D3D12_UNORDERED_ACCESS_VIEW_DESC view{};view.ViewDimension=D3D12_UAV_DIMENSION_BUFFER;view.Buffer.NumElements=UINT(sizes[i]/(strides[i]?strides[i]:4));view.Buffer.StructureByteStride=strides[i];
        if(i==2){view.Format=DXGI_FORMAT_R32_TYPELESS;view.Buffer.Flags=D3D12_BUFFER_UAV_FLAG_RAW;}device->CreateUnorderedAccessView(uavs[i].Get(),nullptr,&view,cpu_at(12+i));device->CreateUnorderedAccessView(uavs[i].Get(),nullptr,&view,clear_at(i));
    }
    ID3D12DescriptorHeap* heaps[]={heap.Get()};list->SetDescriptorHeaps(1,heaps);list->SetGraphicsRootSignature(root.Get());list->SetGraphicsRootConstantBufferView(0,frame->GetGPUVirtualAddress());list->SetGraphicsRootDescriptorTable(1,gpu_at(0));list->SetGraphicsRootDescriptorTable(2,gpu_at(12));
    const UINT empty_heads[]={0xffffffffu,0xffffffffu,0xffffffffu,0xffffffffu},zeros[]={0,0,0,0};
    list->ClearUnorderedAccessViewUint(gpu_at(12),clear_at(0),uavs[0].Get(),empty_heads,0,nullptr);
    list->ClearUnorderedAccessViewUint(gpu_at(14),clear_at(2),uavs[2].Get(),zeros,0,nullptr);
    list->ClearUnorderedAccessViewUint(gpu_at(15),clear_at(3),uavs[3].Get(),zeros,0,nullptr);uav_barrier(list.Get());
    list->ClearRenderTargetView(rt[0],background,0,nullptr);const float zero_color[]={0,0,0,0};list->ClearRenderTargetView(rt[1],zero_color,0,nullptr);list->ClearRenderTargetView(rt[2],zero_color,0,nullptr);list->ClearDepthStencilView(ds,D3D12_CLEAR_FLAG_DEPTH,1,0,0,nullptr);
    D3D12_VIEWPORT viewport{0,0,float(input.width),float(input.height),0,1};D3D12_RECT scissor{0,0,LONG(input.width),LONG(input.height)};list->RSSetViewports(1,&viewport);list->RSSetScissorRects(1,&scissor);
    std::array<D3D12_VERTEX_BUFFER_VIEW,2> vb={D3D12_VERTEX_BUFFER_VIEW{vertices->GetGPUVirtualAddress(),32*input.vertices,32},D3D12_VERTEX_BUFFER_VIEW{instances->GetGPUVirtualAddress(),128*input.draw_count,128}};
    D3D12_INDEX_BUFFER_VIEW ib{indices->GetGPUVirtualAddress(),4*input.indices,DXGI_FORMAT_R32_UINT};list->IASetVertexBuffers(0,2,vb.data());list->IASetIndexBuffer(&ib);list->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    uint32_t opaque_count=0,transparent_count=0;
    for(UINT transparent=0;transparent<2;++transparent) {
        if(transparent){barrier(list.Get(),targets[3].Get(),D3D12_RESOURCE_STATE_DEPTH_WRITE,D3D12_RESOURCE_STATE_DEPTH_READ);list->OMSetRenderTargets(0,nullptr,FALSE,&ds_read);}
        else list->OMSetRenderTargets(3,rt.data(),FALSE,&ds);
        for(UINT i=0;i<input.draw_count;++i)if(input.draws[i].transparent==transparent) {
            const auto& draw=input.draws[i];uint32_t mirror=0;std::memcpy(&mirror,input.bytes.data()+input.instance_offset+128ull*i+124,4);
            list->SetPipelineState(raster_pso[transparent*6+draw.cull*2+mirror].Get());list->DrawIndexedInstanced(draw.count,1,draw.start,0,i);if(transparent)++transparent_count;else ++opaque_count;
        }
    }
    uav_barrier(list.Get());list->OMSetRenderTargets(0,nullptr,FALSE,nullptr);
    for(UINT i=0;i<3;++i)barrier(list.Get(),targets[i].Get(),D3D12_RESOURCE_STATE_RENDER_TARGET,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
    barrier(list.Get(),targets[3].Get(),D3D12_RESOURCE_STATE_DEPTH_READ,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
    list->SetComputeRootSignature(root.Get());list->SetComputeRootConstantBufferView(0,frame->GetGPUVirtualAddress());list->SetComputeRootDescriptorTable(1,gpu_at(0));list->SetComputeRootDescriptorTable(2,gpu_at(12));list->SetPipelineState(resolve_pso.Get());list->Dispatch((input.width+7)/8,(input.height+7)/8,1);uav_barrier(list.Get());
    uint64_t readback_size=16+40ull*pixels;auto readback=buffer(device.Get(),readback_size,D3D12_HEAP_TYPE_READBACK,D3D12_RESOURCE_STATE_COPY_DEST);
    const std::array<UINT,5> read_indices={2,4,5,6,3};uint64_t destination=0;
    for(UINT index:read_indices){barrier(list.Get(),uavs[index].Get(),D3D12_RESOURCE_STATE_UNORDERED_ACCESS,D3D12_RESOURCE_STATE_COPY_SOURCE);list->CopyBufferRegion(readback.Get(),destination,uavs[index].Get(),0,sizes[index]);destination+=sizes[index];}
    require(destination==readback_size,"Readback packing differs from ABI");check(list->Close(),"Close graphics list");
    ComPtr<ID3D12Fence> fence;check(device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(&fence)),"Create completion fence");HANDLE event=CreateEventW(nullptr,FALSE,FALSE,nullptr);require(event!=nullptr,"Fence event creation failed");
    auto before_submit=Clock::now();ID3D12CommandList* commands[]={list.Get()};queue->ExecuteCommandLists(1,commands);check(queue->Signal(fence.Get(),1),"Signal fence");check(fence->SetEventOnCompletion(1,event),"Fence event registration");DWORD waited=WaitForSingleObject(event,120000);CloseHandle(event);
    require(waited==WAIT_OBJECT_0&&fence->GetCompletedValue()>=1,"Raster fence did not complete");check(device->GetDeviceRemovedReason(),"Device after raster completion");auto after_fence=Clock::now();
    void* mapped=nullptr;D3D12_RANGE read_range{0,SIZE_T(readback_size)};check(readback->Map(0,&read_range,&mapped),"Map completed raster readback");
    const auto* counters=static_cast<const uint32_t*>(mapped);uint32_t incomplete=counters[1]>0||counters[0]>input.capacity||counters[2]>input.max_layers;
    std::ofstream file(output,std::ios::binary|std::ios::trunc);require(bool(file),"Could not retain raster readback");file.write("IMRAOUT1",8);uint32_t header[]={1,input.width,input.height,incomplete,counters[0],counters[1],counters[2],0};file.write(reinterpret_cast<char*>(header),sizeof(header));file.write(static_cast<char*>(mapped)+16,std::streamsize(readback_size-16));file.close();require(bool(file),"Raster readback write failed");D3D12_RANGE no_write{0,0};readback->Unmap(0,&no_write);
    std::cout<<"{\"adapter\":"<<adapter_json(adapter.Get())<<",\"hardware_gpu\":"<<(software_adapter(adapter_desc)?"false":"true")<<",\"backend\":"<<quote(warp?"d3d12_warp":"d3d12")
        <<",\"architecture\":{\"uma\":"<<(architecture.UMA?"true":"false")<<",\"cache_coherent_uma\":"<<(architecture.CacheCoherentUMA?"true":"false")<<",\"tile_based\":"<<(architecture.TileBasedRenderer?"true":"false")<<"}"
        <<",\"fence_submitted\":1,\"fence_completed\":"<<fence->GetCompletedValue()<<",\"readback_after_fence\":true,\"graphics_pso_count\":12,\"opaque_draws\":"<<opaque_count<<",\"transparent_draws\":"<<transparent_count
        <<",\"compute_dispatches\":1,\"uav_barriers\":3,\"mrt_count\":3,\"depth_format\":\"D32_FLOAT\",\"compiled_includes\":[],\"shader_cache\":\"none; actual compile for every owned input\",\"reflection\":["
        <<vertex_shader.reflection<<','<<opaque_shader.reflection<<','<<capture_shader.reflection<<','<<resolve_shader.reflection<<"],\"upload_and_compile_seconds\":"<<std::chrono::duration<double>(before_submit-started).count()
        <<",\"submit_and_wait_seconds\":"<<std::chrono::duration<double>(after_fence-before_submit).count()<<"}\n";
}
int wmain(int argc,wchar_t** argv) {
    try {
        if(argc==2&&std::wstring(argv[1])==L"--probe") {
            ComPtr<IDXGIFactory4> factory;check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"Create factory");std::cout<<"{\"adapters\":[";bool first=true;ComPtr<IDXGIAdapter1> adapter;
            for(UINT i=0;factory->EnumAdapters1(i,adapter.ReleaseAndGetAddressOf())!=DXGI_ERROR_NOT_FOUND;++i){if(FAILED(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,__uuidof(ID3D12Device),nullptr)))continue;if(!first)std::cout<<',';std::cout<<adapter_json(adapter.Get());first=false;}std::cout<<"],\"probe_only\":true}\n";return 0;
        }
        require(argc==5,"Expected input, output, generated owned shader and explicit backend");std::wstring backend=argv[4];require(backend==L"d3d12"||backend==L"d3d12_warp","Unknown native substrate");
        Input input(argv[1]);run(input,argv[2],argv[3],backend==L"d3d12_warp");return 0;
    }catch(const std::exception& error){std::cerr<<error.what()<<'\n';return 1;}
}
