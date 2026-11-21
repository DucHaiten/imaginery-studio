// Owned D3D12 compute worker. Runtime references:
// https://learn.microsoft.com/windows/win32/direct3d12/readback-data-using-heaps
// https://learn.microsoft.com/windows/win32/api/dxgi1_4/nf-dxgi1_4-idxgifactory4-enumwarpadapter
// The WARP route is explicitly software and never reports a physical GPU.
#define NOMINMAX
#include <windows.h>
#include <d3d12.h>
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

// DXGI documents a second Basic Render display adapter whose SOFTWARE flag
// can be clear. Its defined PCI identity still denotes WARP, not hardware.
// https://learn.microsoft.com/windows/win32/direct3ddxgi/d3d10-graphics-programming-guide-dxgi
static bool software_adapter(const DXGI_ADAPTER_DESC1& desc) {
    return (desc.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)!=0 || (desc.VendorId==0x1414&&desc.DeviceId==0x8c);
}

static void check(HRESULT value,const char* operation) {
    if(FAILED(value)) { std::ostringstream out; out<<operation<<" failed (HRESULT 0x"<<std::hex<<uint32_t(value)<<")"; throw std::runtime_error(out.str()); }
}
static void require(bool value,const char* message) { if(!value) throw std::runtime_error(message); }
static std::string utf8(const wchar_t* text) {
    int size=WideCharToMultiByte(CP_UTF8,0,text,-1,nullptr,0,nullptr,nullptr);
    if(size<=0) return ""; std::string result(size,'\0');
    WideCharToMultiByte(CP_UTF8,0,text,-1,result.data(),size,nullptr,nullptr);result.pop_back();return result;
}
static std::string json_string(const std::string& value) {
    std::ostringstream out;out<<'"';for(unsigned char c:value) {
        if(c=='"'||c=='\\')out<<'\\'<<char(c);
        else if(c<32)out<<"\\u"<<std::hex<<std::setw(4)<<std::setfill('0')<<int(c)<<std::dec;
        else out<<char(c);
    }out<<'"';return out.str();
}
struct Input {
    std::vector<uint8_t> bytes; uint32_t n,t,b,inf,morph,adj,tangent;
    std::array<size_t,10> offsets{},sizes{};
    const std::array<UINT,10> strides={16,4,8,16,4,32,16,8,4,4};
    explicit Input(const std::filesystem::path& path) {
        std::ifstream in(path,std::ios::binary|std::ios::ate);require(bool(in),"Input file is missing");
        auto length=in.tellg();require(length>=48&&length<=600000000,"Input allocation is outside its bound");
        bytes.resize(size_t(length));in.seekg(0);in.read(reinterpret_cast<char*>(bytes.data()),length);require(bool(in),"Truncated input file");
        require(!std::memcmp(bytes.data(),"IMDGPU01",8),"Input ABI magic mismatch");
        const auto* h=reinterpret_cast<const uint32_t*>(bytes.data()+8);
        require(h[0]==1&&h[8]==0&&h[9]==0,"Unsupported input ABI");
        n=h[1];t=h[2];b=h[3];inf=h[4];morph=h[5];adj=h[6];tangent=h[7];
        require(n>0&&n<=4000000&&t>0&&t<=4000000&&b>0&&b<=65536&&inf>0&&inf<=4000000&&morph<=4000000&&adj<=12000000&&tangent<=1,"Input counts exceed bounds");
        require(adj==3ull*t,"Normal adjacency omits actual incident faces");
        std::array<uint64_t,10> counts={n,uint64_t(n)+1,inf,4ull*b,uint64_t(n)+1,morph,t,n,uint64_t(n)+1,adj};
        size_t offset=48;for(size_t i=0;i<10;++i) { offsets[i]=offset;sizes[i]=size_t(counts[i]*strides[i]);offset+=sizes[i]; }
        require(offset==bytes.size(),"Complete input table sizes do not match the actual file");
        uint64_t input_allocations=0;for(size_t i=0;i<10;++i)input_allocations+=std::max<size_t>(sizes[i],strides[i]);
        uint64_t native_bytes=bytes.size()+2*input_allocations+16*(6ull*n+3ull*t+4ull*((n+255)/256))+64;
        require(native_bytes+128000000<=512000000,"Native buffers exceed the worker allocation budget");
        auto u=[&](size_t table)->const uint32_t* {return reinterpret_cast<const uint32_t*>(bytes.data()+offsets[table]);};
        auto f=[&](size_t table)->const float* {return reinterpret_cast<const float*>(bytes.data()+offsets[table]);};
        for(size_t table:{size_t(0),size_t(3),size_t(7)})for(size_t i=0;i<sizes[table]/4;++i)require(std::isfinite(f(table)[i]),"Nonfinite floating input");
        for(uint32_t i=0;i<b;++i) {
            const float* m=f(3)+16*i;require(m[12]==0&&m[13]==0&&m[14]==0&&m[15]==1,"Palette is not affine");
            double det=double(m[0])*(double(m[5])*m[10]-double(m[6])*m[9])-double(m[1])*(double(m[4])*m[10]-double(m[6])*m[8])+double(m[2])*(double(m[4])*m[9]-double(m[5])*m[8]);
            require(std::isfinite(det)&&det!=0,"Packed palette is singular");
        }
        for(uint32_t i=0;i<inf;++i)require(u(2)[2*i]<b&&std::isfinite(f(2)[2*i+1])&&f(2)[2*i+1]>=0,"Invalid late influence");
        for(uint32_t i=0;i<morph;++i) {for(int k=0;k<4;++k)require(std::isfinite(f(5)[8*i+k]),"Nonfinite morph");require(u(5)[8*i+4]<=1,"Invalid morph convention");}
        for(uint32_t i=0;i<t;++i) {
            for(int k=0;k<3;++k)require(u(6)[4*i+k]<n,"Invalid late triangle index");
            auto a=u(6)[4*i],b0=u(6)[4*i+1],c=u(6)[4*i+2];require(a!=b0&&a!=c&&b0!=c,"Triangle repeats a vertex");
            if(tangent) {
                float ux=f(7)[2*b0]-f(7)[2*a],uy=f(7)[2*b0+1]-f(7)[2*a+1],vx=f(7)[2*c]-f(7)[2*a],vy=f(7)[2*c+1]-f(7)[2*a+1];
                float det=ux*vy-uy*vx;require(std::isfinite(det)&&std::abs(det)>1e-12f,"Required packed UV tangent map is degenerate");
            }
        }
        for(size_t table:{size_t(1),size_t(4),size_t(8)}) {
            uint32_t count=table==1?inf:table==4?morph:adj;
            require(u(table)[0]==0&&u(table)[n]==count,"CSR does not cover complete data");
            for(uint32_t v=0;v<n;++v)require(u(table)[v]<=u(table)[v+1]&&u(table)[v+1]<=count,"Late CSR is invalid");
        }
        for(uint32_t v=0;v<n;++v) {
            require(u(1)[v]<u(1)[v+1]&&u(8)[v]<u(8)[v+1],"Vertex has no influences or normal adjacency");
            double sum=0;for(uint32_t i=u(1)[v];i<u(1)[v+1];++i)sum+=f(2)[2*i+1];
            require(std::abs(sum-1.)<=2e-6,"Complete influence weights do not sum to one");
            uint32_t previous=0;bool first=true;
            for(uint32_t i=u(8)[v];i<u(8)[v+1];++i) {
                uint32_t face=u(9)[i];require(face<t,"Late normal adjacency index is invalid");
                require(first||face>previous,"Normal adjacency must have a stable unique order");first=false;previous=face;
                require(u(6)[4*face]==v||u(6)[4*face+1]==v||u(6)[4*face+2]==v,"Normal adjacency crosses an undeclared seam");
            }
        }
    }
};
static ComPtr<ID3D12Resource> buffer(ID3D12Device* device,uint64_t bytes,D3D12_HEAP_TYPE heap,D3D12_RESOURCE_STATES state,D3D12_RESOURCE_FLAGS flags=D3D12_RESOURCE_FLAG_NONE) {
    D3D12_HEAP_PROPERTIES properties{};properties.Type=heap;properties.CreationNodeMask=1;properties.VisibleNodeMask=1;
    D3D12_RESOURCE_DESC desc{};desc.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;desc.Width=std::max<uint64_t>(bytes,32);desc.Height=1;desc.DepthOrArraySize=1;desc.MipLevels=1;
    desc.SampleDesc.Count=1;desc.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;desc.Flags=flags;
    ComPtr<ID3D12Resource> out;check(device->CreateCommittedResource(&properties,D3D12_HEAP_FLAG_NONE,&desc,state,nullptr,IID_PPV_ARGS(&out)),"CreateCommittedResource");return out;
}
static D3D12_RESOURCE_BARRIER transition(ID3D12Resource* resource,D3D12_RESOURCE_STATES from,D3D12_RESOURCE_STATES to) {
    D3D12_RESOURCE_BARRIER out{};out.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;out.Transition.pResource=resource;out.Transition.StateBefore=from;out.Transition.StateAfter=to;out.Transition.Subresource=D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;return out;
}
static void uav_barrier(ID3D12GraphicsCommandList* list) {D3D12_RESOURCE_BARRIER barrier{};barrier.Type=D3D12_RESOURCE_BARRIER_TYPE_UAV;list->ResourceBarrier(1,&barrier);}
static ComPtr<IDXGIAdapter1> select_adapter(IDXGIFactory4* factory,bool warp) {
    ComPtr<IDXGIAdapter1> adapter;
    if(warp) {check(factory->EnumWarpAdapter(IID_PPV_ARGS(&adapter)),"EnumWarpAdapter");return adapter;}
    for(UINT index=0;factory->EnumAdapters1(index,adapter.ReleaseAndGetAddressOf())!=DXGI_ERROR_NOT_FOUND;++index) {
        DXGI_ADAPTER_DESC1 desc{};check(adapter->GetDesc1(&desc),"GetDesc1");
        if(!software_adapter(desc)&&SUCCEEDED(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,__uuidof(ID3D12Device),nullptr)))return adapter;
    }
    throw std::runtime_error("No physical Direct3D 12 adapter is available; software substitution is not permitted");
}
static std::string adapter_json(IDXGIAdapter1* adapter) {
    DXGI_ADAPTER_DESC1 desc{};check(adapter->GetDesc1(&desc),"GetDesc1");
    std::ostringstream out;out<<"{\"description\":"<<json_string(utf8(desc.Description))<<",\"vendor_id\":"<<desc.VendorId<<",\"device_id\":"<<desc.DeviceId
        <<",\"hardware_gpu\":"<<(software_adapter(desc)?"false":"true")<<",\"software_flag\":"<<((desc.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)?"true":"false")
        <<",\"basic_render_identity\":"<<((desc.VendorId==0x1414&&desc.DeviceId==0x8c)?"true":"false")<<",\"dedicated_video_bytes\":"<<desc.DedicatedVideoMemory
        <<",\"luid_low\":"<<desc.AdapterLuid.LowPart<<",\"luid_high\":"<<desc.AdapterLuid.HighPart<<"}";return out.str();
}
static void run(const Input& input,const std::filesystem::path& output,const std::filesystem::path& shader,bool warp) {
    auto started=Clock::now();ComPtr<IDXGIFactory4> factory;check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"CreateDXGIFactory1");
    auto adapter=select_adapter(factory.Get(),warp);DXGI_ADAPTER_DESC1 description{};check(adapter->GetDesc1(&description),"GetDesc1");
    ComPtr<ID3D12Device> device;check(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,IID_PPV_ARGS(&device)),"D3D12CreateDevice");
    D3D12_COMMAND_QUEUE_DESC queue_desc{};queue_desc.Type=D3D12_COMMAND_LIST_TYPE_DIRECT;
    ComPtr<ID3D12CommandQueue> queue;check(device->CreateCommandQueue(&queue_desc,IID_PPV_ARGS(&queue)),"CreateCommandQueue");
    ComPtr<ID3D12CommandAllocator> allocator;check(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT,IID_PPV_ARGS(&allocator)),"CreateCommandAllocator");
    ComPtr<ID3D12GraphicsCommandList> list;check(device->CreateCommandList(0,D3D12_COMMAND_LIST_TYPE_DIRECT,allocator.Get(),nullptr,IID_PPV_ARGS(&list)),"CreateCommandList");
    std::array<D3D12_DESCRIPTOR_RANGE,2> ranges{};ranges[0]={D3D12_DESCRIPTOR_RANGE_TYPE_SRV,10,0,0,D3D12_DESCRIPTOR_RANGE_OFFSET_APPEND};ranges[1]={D3D12_DESCRIPTOR_RANGE_TYPE_UAV,7,0,0,D3D12_DESCRIPTOR_RANGE_OFFSET_APPEND};
    std::array<D3D12_ROOT_PARAMETER,3> parameters{};parameters[0].ParameterType=D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;parameters[0].Constants={0,0,4};
    for(int i=0;i<2;++i) {parameters[i+1].ParameterType=D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;parameters[i+1].DescriptorTable={1,&ranges[i]};}
    D3D12_ROOT_SIGNATURE_DESC root_desc{};root_desc.NumParameters=UINT(parameters.size());root_desc.pParameters=parameters.data();
    ComPtr<ID3DBlob> root_bytes,errors;check(D3D12SerializeRootSignature(&root_desc,D3D_ROOT_SIGNATURE_VERSION_1,&root_bytes,&errors),"D3D12SerializeRootSignature");
    ComPtr<ID3D12RootSignature> root;check(device->CreateRootSignature(0,root_bytes->GetBufferPointer(),root_bytes->GetBufferSize(),IID_PPV_ARGS(&root)),"CreateRootSignature");
    const std::array<const char*,4> entries={"Deform","Triangles","Gather","ReduceBounds"};std::array<ComPtr<ID3D12PipelineState>,4> pipelines;
    for(size_t i=0;i<entries.size();++i) {
        ComPtr<ID3DBlob> code;HRESULT hr=D3DCompileFromFile(shader.c_str(),nullptr,D3D_COMPILE_STANDARD_FILE_INCLUDE,entries[i],"cs_5_1",D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_IEEE_STRICTNESS|D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&code,&errors);
        if(FAILED(hr))throw std::runtime_error(errors?std::string(static_cast<char*>(errors->GetBufferPointer()),errors->GetBufferSize()):"HLSL compilation failed");
        D3D12_COMPUTE_PIPELINE_STATE_DESC pso{};pso.pRootSignature=root.Get();pso.CS={code->GetBufferPointer(),code->GetBufferSize()};
        check(device->CreateComputePipelineState(&pso,IID_PPV_ARGS(&pipelines[i])),"CreateComputePipelineState");
    }
    D3D12_DESCRIPTOR_HEAP_DESC heap_desc{};heap_desc.Type=D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV;heap_desc.NumDescriptors=17;heap_desc.Flags=D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE;
    ComPtr<ID3D12DescriptorHeap> heap;check(device->CreateDescriptorHeap(&heap_desc,IID_PPV_ARGS(&heap)),"CreateDescriptorHeap");
    UINT increment=device->GetDescriptorHandleIncrementSize(heap_desc.Type);auto cpu=heap->GetCPUDescriptorHandleForHeapStart();
    std::array<ComPtr<ID3D12Resource>,10> inputs,uploads;
    for(size_t i=0;i<inputs.size();++i) {
        size_t size=std::max<size_t>(input.sizes[i],input.strides[i]);
        uploads[i]=buffer(device.Get(),size,D3D12_HEAP_TYPE_UPLOAD,D3D12_RESOURCE_STATE_GENERIC_READ);
        void* target=nullptr;D3D12_RANGE empty{0,0};check(uploads[i]->Map(0,&empty,&target),"Map upload");std::memset(target,0,size);std::memcpy(target,input.bytes.data()+input.offsets[i],input.sizes[i]);uploads[i]->Unmap(0,nullptr);
        inputs[i]=buffer(device.Get(),size,D3D12_HEAP_TYPE_DEFAULT,D3D12_RESOURCE_STATE_COPY_DEST);
        list->CopyBufferRegion(inputs[i].Get(),0,uploads[i].Get(),0,size);
        auto barrier=transition(inputs[i].Get(),D3D12_RESOURCE_STATE_COPY_DEST,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);list->ResourceBarrier(1,&barrier);
        D3D12_SHADER_RESOURCE_VIEW_DESC srv{};srv.ViewDimension=D3D12_SRV_DIMENSION_BUFFER;srv.Shader4ComponentMapping=D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
        srv.Buffer.NumElements=UINT(size/input.strides[i]);srv.Buffer.StructureByteStride=input.strides[i];device->CreateShaderResourceView(inputs[i].Get(),&srv,cpu);cpu.ptr+=increment;
    }
    uint32_t groups=(input.n+255)/256;std::array<uint32_t,7> counts={input.n,input.t,input.t,input.t,input.n,input.n,2*groups};
    std::array<ComPtr<ID3D12Resource>,7> outputs;
    for(size_t i=0;i<outputs.size();++i) {
        outputs[i]=buffer(device.Get(),16ull*counts[i],D3D12_HEAP_TYPE_DEFAULT,D3D12_RESOURCE_STATE_UNORDERED_ACCESS,D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS);
        D3D12_UNORDERED_ACCESS_VIEW_DESC uav{};uav.ViewDimension=D3D12_UAV_DIMENSION_BUFFER;uav.Buffer.NumElements=counts[i];uav.Buffer.StructureByteStride=16;
        device->CreateUnorderedAccessView(outputs[i].Get(),nullptr,&uav,cpu);cpu.ptr+=increment;
    }
    size_t output_bytes=(3ull*input.n+2ull*groups)*16+64;
    auto readback=buffer(device.Get(),output_bytes,D3D12_HEAP_TYPE_READBACK,D3D12_RESOURCE_STATE_COPY_DEST);
    D3D12_QUERY_HEAP_DESC query_desc{};query_desc.Type=D3D12_QUERY_HEAP_TYPE_TIMESTAMP;query_desc.Count=8;
    ComPtr<ID3D12QueryHeap> query;check(device->CreateQueryHeap(&query_desc,IID_PPV_ARGS(&query)),"CreateQueryHeap");
    UINT64 frequency=0;check(queue->GetTimestampFrequency(&frequency),"GetTimestampFrequency");require(frequency>0,"Timestamp frequency unavailable");
    ID3D12DescriptorHeap* heaps[]={heap.Get()};list->SetDescriptorHeaps(1,heaps);list->SetComputeRootSignature(root.Get());
    uint32_t constants[]={input.n,input.t,input.b,input.tangent};list->SetComputeRoot32BitConstants(0,4,constants,0);
    auto gpu=heap->GetGPUDescriptorHandleForHeapStart();list->SetComputeRootDescriptorTable(1,gpu);gpu.ptr+=10ull*increment;list->SetComputeRootDescriptorTable(2,gpu);
    for(UINT stage=0;stage<4;++stage) {
        list->SetPipelineState(pipelines[stage].Get());list->EndQuery(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,2*stage);
        UINT work=stage==1?(input.t+127)/128:stage==3?groups:(input.n+127)/128;require(work<=65535,"Dispatch exceeds native group capacity");
        list->Dispatch(work,1,1);list->EndQuery(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,2*stage+1);uav_barrier(list.Get());
    }
    size_t destination=0;
    for(size_t index:{size_t(0),size_t(4),size_t(5),size_t(6)}) {
        auto from=D3D12_RESOURCE_STATE_UNORDERED_ACCESS;
        if(index!=6) {
            auto ready=D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE|D3D12_RESOURCE_STATE_VERTEX_AND_CONSTANT_BUFFER;
            auto barrier=transition(outputs[index].Get(),from,ready);list->ResourceBarrier(1,&barrier);from=ready;
        }
        auto barrier=transition(outputs[index].Get(),from,D3D12_RESOURCE_STATE_COPY_SOURCE);list->ResourceBarrier(1,&barrier);
        size_t size=16ull*counts[index];list->CopyBufferRegion(readback.Get(),destination,outputs[index].Get(),0,size);destination+=size;
    }
    list->ResolveQueryData(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,0,8,readback.Get(),destination);
    check(list->Close(),"Close command list");ComPtr<ID3D12Fence> fence;check(device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(&fence)),"CreateFence");
    HANDLE event=CreateEventW(nullptr,FALSE,FALSE,nullptr);require(event!=nullptr,"Could not create fence event");
    auto before_submit=Clock::now();ID3D12CommandList* commands[]={list.Get()};queue->ExecuteCommandLists(1,commands);check(queue->Signal(fence.Get(),1),"Signal fence");
    check(fence->SetEventOnCompletion(1,event),"SetEventOnCompletion");DWORD wait=WaitForSingleObject(event,120000);CloseHandle(event);
    require(wait==WAIT_OBJECT_0&&fence->GetCompletedValue()>=1,"Native work has not completed its fence");check(device->GetDeviceRemovedReason(),"Device state after completion");
    auto after_fence=Clock::now();void* data=nullptr;D3D12_RANGE readable{0,output_bytes};check(readback->Map(0,&readable,&data),"Map actual readback");
    std::ofstream file(output,std::ios::binary|std::ios::trunc);require(bool(file),"Could not retain output");file.write("IMDOUT01",8);
    uint32_t header[]={1,input.n,input.t,groups};file.write(reinterpret_cast<char*>(header),sizeof(header));file.write(static_cast<char*>(data),std::streamsize(output_bytes));file.close();require(bool(file),"Output write failed");
    D3D12_RANGE not_written{0,0};readback->Unmap(0,&not_written);
    std::cout<<"{\"adapter\":"<<adapter_json(adapter.Get())<<",\"hardware_gpu\":"<<(software_adapter(description)?"false":"true")
        <<",\"backend\":"<<json_string(warp?"d3d12_warp":"d3d12")<<",\"fence_submitted\":1,\"fence_completed\":"<<fence->GetCompletedValue()
        <<",\"timestamp_frequency\":"<<frequency<<",\"dispatch_count\":4,\"uav_barriers\":4,\"readback_after_fence\":true,\"upload_and_compile_seconds\":"
        <<std::chrono::duration<double>(before_submit-started).count()<<",\"submit_and_wait_seconds\":"<<std::chrono::duration<double>(after_fence-before_submit).count()<<"}\n";
}
int wmain(int argc,wchar_t** argv) {
    try {
        if(argc==2&&std::wstring(argv[1])==L"--probe") {
            ComPtr<IDXGIFactory4> factory;check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"CreateDXGIFactory1");std::cout<<"{\"adapters\":[";bool first=true;
            ComPtr<IDXGIAdapter1> adapter;for(UINT i=0;factory->EnumAdapters1(i,adapter.ReleaseAndGetAddressOf())!=DXGI_ERROR_NOT_FOUND;++i) {
                if(FAILED(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,__uuidof(ID3D12Device),nullptr)))continue;
                if(!first)std::cout<<',';std::cout<<adapter_json(adapter.Get());first=false;
            }std::cout<<"],\"probe_only\":true}\n";return 0;
        }
        require(argc==5,"Expected input, output, shader and explicit backend");std::wstring backend=argv[4];require(backend==L"d3d12"||backend==L"d3d12_warp","Unknown native backend");
        Input input(argv[1]);run(input,argv[2],argv[3],backend==L"d3d12_warp");return 0;
    }catch(const std::exception& error) {std::cerr<<error.what()<<'\n';return 1;}
}
