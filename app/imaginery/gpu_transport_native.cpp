// Owned D3D12 queue worker. CPU uploads contain input and guard patterns only.
// https://learn.microsoft.com/windows/win32/direct3d12/indirect-drawing
// https://learn.microsoft.com/windows/win32/api/dxgi1_4/nf-dxgi1_4-idxgiadapter3-queryvideomemoryinfo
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
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_set>
#include <vector>
using Microsoft::WRL::ComPtr;
using Clock=std::chrono::steady_clock;
static constexpr uint32_t MAX_COUNT=262144, WORDS=48, GUARD=16, SENTINEL=0xD15EA5ED;
static constexpr uint64_t RAM_BUDGET=1024000000, DRIVER_ALLOWANCE=128000000;
static void require(bool v,const char* text) {if(!v)throw std::runtime_error(text);}
static void check(HRESULT hr,const char* text) {
    if(FAILED(hr)){std::ostringstream s;s<<text<<" (HRESULT 0x"<<std::hex<<uint32_t(hr)<<")";throw std::runtime_error(s.str());}
}
static std::string quoted(const std::string& text) {
    std::ostringstream s;s<<'"';for(unsigned char c:text){if(c=='"'||c=='\\')s<<'\\'<<char(c);
        else if(c<32)s<<"\\u"<<std::hex<<std::setw(4)<<std::setfill('0')<<int(c)<<std::dec;else s<<char(c);}s<<'"';return s.str();
}
static std::string utf8(const wchar_t* text) {
    int size=WideCharToMultiByte(CP_UTF8,0,text,-1,nullptr,0,nullptr,nullptr);require(size>0,"Invalid adapter name");
    std::string out(size,'\0');WideCharToMultiByte(CP_UTF8,0,text,-1,out.data(),size,nullptr,nullptr);out.pop_back();return out;
}
static bool software(const DXGI_ADAPTER_DESC1& d) {
    return (d.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)!=0||(d.VendorId==0x1414&&d.DeviceId==0x8c);
}
static std::string adapter_json(IDXGIAdapter1* adapter) {
    DXGI_ADAPTER_DESC1 d{};check(adapter->GetDesc1(&d),"GetDesc1");std::ostringstream out;
    out<<"{\"description\":"<<quoted(utf8(d.Description))<<",\"vendor_id\":"<<d.VendorId<<",\"device_id\":"<<d.DeviceId
       <<",\"hardware_gpu\":"<<(software(d)?"false":"true")<<",\"software_flag\":"<<((d.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)?"true":"false")
       <<",\"dedicated_video_bytes\":"<<d.DedicatedVideoMemory<<",\"shared_system_bytes\":"<<d.SharedSystemMemory
       <<",\"luid_low\":"<<d.AdapterLuid.LowPart<<",\"luid_high\":"<<d.AdapterLuid.HighPart<<"}";return out.str();
}
static ComPtr<IDXGIAdapter1> select_adapter(IDXGIFactory4* factory,bool warp) {
    ComPtr<IDXGIAdapter1> adapter;if(warp){check(factory->EnumWarpAdapter(IID_PPV_ARGS(&adapter)),"EnumWarpAdapter");return adapter;}
    for(UINT i=0;;++i){HRESULT hr=factory->EnumAdapters1(i,adapter.ReleaseAndGetAddressOf());if(hr==DXGI_ERROR_NOT_FOUND)break;check(hr,"EnumAdapters1");
        DXGI_ADAPTER_DESC1 d{};check(adapter->GetDesc1(&d),"GetDesc1");
        if(!software(d)&&SUCCEEDED(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,__uuidof(ID3D12Device),nullptr)))return adapter;}
    throw std::runtime_error("No physical Direct3D12 adapter is available; software substitution is not permitted");
}
struct Row {std::string name;uint32_t logical,words;};
struct Input {
    std::vector<uint8_t> bytes;uint32_t n,capacity,operation,word,operand,epoch,queries;
    std::vector<uint32_t> levels;std::vector<Row> rows;uint64_t readback_bytes;
    explicit Input(const std::filesystem::path& path) {
        std::ifstream in(path,std::ios::binary|std::ios::ate);require(bool(in),"Input file missing");auto length=in.tellg();
        require(length>=48&&length<=48ull+196ull*MAX_COUNT,"Input byte count outside finite profile");
        bytes.resize(size_t(length));in.seekg(0);in.read(reinterpret_cast<char*>(bytes.data()),length);require(bool(in),"Input truncated");
        require(!std::memcmp(bytes.data(),"IMQGPU01",8),"Input ABI magic mismatch");auto h=reinterpret_cast<const uint32_t*>(bytes.data()+8);
        require(h[0]==1&&h[3]==WORDS&&h[9]==0,"Input ABI version/stride mismatch");
        n=h[1];capacity=h[2];operation=h[4];word=h[5];operand=h[6];epoch=h[7];
        require(n<=MAX_COUNT&&capacity<=MAX_COUNT&&bytes.size()==48ull+196ull*n,"Input count/capacity/complete bytes mismatch");
        require(operation<=2&&word>=2&&word<WORDS&&(operation!=0||operand==0),"Unsupported continuation or stable-ID mutation");
        require(epoch==h[8],"Input queue generation is stale");std::unordered_set<uint64_t> ids;ids.reserve(n);
        auto flags=reinterpret_cast<const uint32_t*>(bytes.data()+48);auto records=reinterpret_cast<const uint32_t*>(bytes.data()+48+4ull*n);
        for(uint32_t i=0;i<n;++i){require(flags[i]<=1,"Invalid late live flag");uint64_t id=uint64_t(records[WORDS*i])|(uint64_t(records[WORDS*i+1])<<32);require(ids.insert(id).second,"Duplicate stable queue ID");}
        levels.push_back(n);while(levels.back()>256)levels.push_back((levels.back()+255)/256);
        for(size_t i=0;i<levels.size();++i){auto count=levels[i],groups=std::max(1u,(count+255)/256);
            rows.push_back({"prefix_"+std::to_string(i),count,count+GUARD});rows.push_back({"sums_"+std::to_string(i),groups,groups+GUARD});}
        rows.push_back({"dense",capacity*WORDS,(capacity+2)*WORDS});rows.push_back({"source_map",capacity,capacity+GUARD});
        rows.push_back({"next_state",capacity*WORDS,(capacity+2)*WORDS});rows.push_back({"visits",capacity,capacity+GUARD});
        rows.push_back({"control",8,8+GUARD});rows.push_back({"arguments",3,3+GUARD});
        queries=2*(2*uint32_t(levels.size())+2);readback_bytes=0;for(const auto& row:rows)readback_bytes+=4ull*row.words;
        readback_bytes=((readback_bytes+7)/8)*8+8ull*queries;
    }
};
static D3D12_RESOURCE_DESC buffer_desc(uint64_t bytes,bool writable) {
    D3D12_RESOURCE_DESC d{};d.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;d.Width=std::max<uint64_t>(4,bytes);d.Height=1;
    d.DepthOrArraySize=1;d.MipLevels=1;d.SampleDesc.Count=1;d.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    d.Flags=writable?D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS:D3D12_RESOURCE_FLAG_NONE;return d;
}
static uint64_t allocated(ID3D12Device* device,uint64_t bytes,bool writable) {
    auto d=buffer_desc(bytes,writable);auto info=device->GetResourceAllocationInfo(0,1,&d);
    require(info.SizeInBytes!=UINT64_MAX&&info.SizeInBytes>0,"Native allocation size unavailable");
    require(info.SizeInBytes==((std::max<uint64_t>(4,bytes)+65535)/65536)*65536,"Unexpected committed buffer alignment");return info.SizeInBytes;
}
static ComPtr<ID3D12Resource> buffer(ID3D12Device* device,uint64_t bytes,D3D12_HEAP_TYPE heap,D3D12_RESOURCE_STATES state,bool writable=false) {
    D3D12_HEAP_PROPERTIES p{};p.Type=heap;p.CreationNodeMask=1;p.VisibleNodeMask=1;auto d=buffer_desc(bytes,writable);
    ComPtr<ID3D12Resource> result;check(device->CreateCommittedResource(&p,D3D12_HEAP_FLAG_NONE,&d,state,nullptr,IID_PPV_ARGS(&result)),"CreateCommittedResource");return result;
}
struct Resource {ComPtr<ID3D12Resource> value,upload;D3D12_RESOURCE_STATES state;};
static void transition(ID3D12GraphicsCommandList* list,Resource& r,D3D12_RESOURCE_STATES state,uint32_t& count) {
    if(r.state==state)return;D3D12_RESOURCE_BARRIER b{};b.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;b.Transition.pResource=r.value.Get();
    b.Transition.StateBefore=r.state;b.Transition.StateAfter=state;b.Transition.Subresource=D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;list->ResourceBarrier(1,&b);r.state=state;++count;
}
static void uav_barrier(ID3D12GraphicsCommandList* list,uint32_t& count) {
    D3D12_RESOURCE_BARRIER b{};b.Type=D3D12_RESOURCE_BARRIER_TYPE_UAV;list->ResourceBarrier(1,&b);++count;
}
static Resource uploaded(ID3D12Device* device,ID3D12GraphicsCommandList* list,uint64_t bytes,const uint8_t* data,bool sentinel) {
    bytes=std::max<uint64_t>(4,bytes);Resource r;r.state=D3D12_RESOURCE_STATE_COPY_DEST;
    r.upload=buffer(device,bytes,D3D12_HEAP_TYPE_UPLOAD,D3D12_RESOURCE_STATE_GENERIC_READ);r.value=buffer(device,bytes,D3D12_HEAP_TYPE_DEFAULT,r.state,sentinel);
    void* target=nullptr;D3D12_RANGE empty{0,0};check(r.upload->Map(0,&empty,&target),"Map upload");
    if(sentinel)std::fill_n(static_cast<uint32_t*>(target),size_t(bytes/4),SENTINEL);else if(data)std::memcpy(target,data,size_t(bytes));else std::memset(target,0,size_t(bytes));
    r.upload->Unmap(0,nullptr);list->CopyBufferRegion(r.value.Get(),0,r.upload.Get(),0,bytes);return r;
}
static std::string reflection(ID3DBlob* code,const char* entry) {
    ComPtr<ID3D12ShaderReflection> r;check(D3DReflect(code->GetBufferPointer(),code->GetBufferSize(),IID_PPV_ARGS(&r)),"D3DReflect");
    D3D12_SHADER_DESC desc{};check(r->GetDesc(&desc),"Shader GetDesc");auto frame=r->GetConstantBufferByName("Frame");
    D3D12_SHADER_BUFFER_DESC cb{};check(frame->GetDesc(&cb),"Reflected Frame");
    require(cb.Type==D3D_CT_CBUFFER&&cb.Size==32&&cb.Variables==8,"Reflected queue constants differ from packed bytes");
    const std::array<const char*,8> fields={"Count","Capacity","Operation","Word","Operand","SourceCount","Epoch","Reserved"};
    for(UINT i=0;i<fields.size();++i){auto variable=frame->GetVariableByName(fields[i]);D3D12_SHADER_VARIABLE_DESC v{};check(variable->GetDesc(&v),"Reflected frame field");
        D3D12_SHADER_TYPE_DESC t{};check(variable->GetType()->GetDesc(&t),"Reflected frame type");require(v.StartOffset==4*i&&v.Size==4&&t.Type==D3D_SVT_UINT,"Reflected frame offset/type mismatch");}
    const std::array<const char*,6> srvs={"ScanValues","Flags","Records","FinalOffsets","DenseInput","SourceMapInput"};
    const std::array<const char*,8> uavs={"ScanOffsets","BlockSums","DenseOutput","SourceMap","NextState","Visits","Control","IndirectArgs"};
    std::ostringstream out;out<<"{\"entry\":"<<quoted(entry)<<",\"frame_bytes\":32,\"bindings\":[";
    for(UINT i=0;i<desc.BoundResources;++i){D3D12_SHADER_INPUT_BIND_DESC b{};check(r->GetResourceBindingDesc(i,&b),"Reflected binding");
        require(b.Space==0&&b.BindCount==1,"Unexpected queue descriptor array/space");
        if(b.Type==D3D_SIT_CBUFFER)require(std::string(b.Name)=="Frame"&&b.BindPoint==0,"Unexpected constant binding");
        else if(b.Type==D3D_SIT_STRUCTURED)require(b.BindPoint<srvs.size()&&std::string(b.Name)==srvs[b.BindPoint],"Unexpected SRV binding");
        else if(b.Type==D3D_SIT_UAV_RWSTRUCTURED)require(b.BindPoint<7&&std::string(b.Name)==uavs[b.BindPoint],"Unexpected UAV binding");
        else if(b.Type==D3D_SIT_UAV_RWBYTEADDRESS)require(b.BindPoint==7&&std::string(b.Name)==uavs[7],"Unexpected argument binding");
        else throw std::runtime_error("Unsupported queue shader resource type");
        if(i)out<<',';out<<"{\"name\":"<<quoted(b.Name)<<",\"register\":"<<b.BindPoint<<",\"type\":"<<int(b.Type)<<"}";}
    out<<"]}";return out.str();
}
struct Stage {std::string name;uint32_t count,groups;bool indirect;};
static void run(const Input& input,const std::filesystem::path& output,const std::filesystem::path& shader,bool warp) {
    auto started=Clock::now();ComPtr<IDXGIFactory4> factory;check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"CreateDXGIFactory1");
    auto adapter=select_adapter(factory.Get(),warp);DXGI_ADAPTER_DESC1 description{};check(adapter->GetDesc1(&description),"GetDesc1");
    bool hardware=!software(description);require(warp||hardware,"Physical request selected software");
    ComPtr<ID3D12Device> device;check(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,IID_PPV_ARGS(&device)),"D3D12CreateDevice");
    D3D12_FEATURE_DATA_ARCHITECTURE1 architecture{};check(device->CheckFeatureSupport(D3D12_FEATURE_ARCHITECTURE1,&architecture,sizeof(architecture)),"Architecture query");
    uint64_t default_bytes=allocated(device.Get(),4ull*input.n,false)+allocated(device.Get(),192ull*input.n,false);
    for(const auto& row:input.rows)default_bytes+=allocated(device.Get(),4ull*row.words,true);
    uint64_t upload_bytes=default_bytes,readback_allocation=allocated(device.Get(),input.readback_bytes,false);
    uint64_t known=input.bytes.size()+default_bytes+upload_bytes+readback_allocation+2*input.readback_bytes;
    require(known+DRIVER_ALLOWANCE<=RAM_BUDGET,"Actual allocations exceed worker RAM reservation");
    ComPtr<IDXGIAdapter3> adapter3;check(adapter.As(&adapter3),"IDXGIAdapter3");DXGI_QUERY_VIDEO_MEMORY_INFO local{},nonlocal{};
    HRESULT local_hr=adapter3->QueryVideoMemoryInfo(0,DXGI_MEMORY_SEGMENT_GROUP_LOCAL,&local);
    HRESULT nonlocal_hr=adapter3->QueryVideoMemoryInfo(0,DXGI_MEMORY_SEGMENT_GROUP_NON_LOCAL,&nonlocal);
    if(hardware){check(local_hr,"Local DXGI budget");uint64_t required=default_bytes+(architecture.UMA?upload_bytes+readback_allocation:0);
        require(local.Budget>=local.CurrentUsage&&required<=local.Budget-local.CurrentUsage,"Available DXGI local budget cannot admit complete buffers");
        if(!architecture.UMA){check(nonlocal_hr,"Nonlocal DXGI budget");require(nonlocal.Budget>=nonlocal.CurrentUsage&&upload_bytes+readback_allocation<=nonlocal.Budget-nonlocal.CurrentUsage,"Available DXGI nonlocal budget cannot admit upload/readback");}}
    D3D12_COMMAND_QUEUE_DESC qd{};qd.Type=D3D12_COMMAND_LIST_TYPE_DIRECT;ComPtr<ID3D12CommandQueue> queue;
    check(device->CreateCommandQueue(&qd,IID_PPV_ARGS(&queue)),"CreateCommandQueue");ComPtr<ID3D12CommandAllocator> allocator;
    check(device->CreateCommandAllocator(qd.Type,IID_PPV_ARGS(&allocator)),"CreateCommandAllocator");ComPtr<ID3D12GraphicsCommandList> list;
    check(device->CreateCommandList(0,qd.Type,allocator.Get(),nullptr,IID_PPV_ARGS(&list)),"CreateCommandList");
    std::array<D3D12_ROOT_PARAMETER,15> parameters{};parameters[0].ParameterType=D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;parameters[0].Constants={0,0,8};
    for(UINT i=0;i<6;++i){parameters[i+1].ParameterType=D3D12_ROOT_PARAMETER_TYPE_SRV;parameters[i+1].Descriptor={i,0};}
    for(UINT i=0;i<8;++i){parameters[i+7].ParameterType=D3D12_ROOT_PARAMETER_TYPE_UAV;parameters[i+7].Descriptor={i,0};}
    D3D12_ROOT_SIGNATURE_DESC rd{};rd.NumParameters=UINT(parameters.size());rd.pParameters=parameters.data();ComPtr<ID3DBlob> root_bytes,errors;
    check(D3D12SerializeRootSignature(&rd,D3D_ROOT_SIGNATURE_VERSION_1,&root_bytes,&errors),"SerializeRootSignature");ComPtr<ID3D12RootSignature> root;
    check(device->CreateRootSignature(0,root_bytes->GetBufferPointer(),root_bytes->GetBufferSize(),IID_PPV_ARGS(&root)),"CreateRootSignature");
    const std::array<const char*,5> entries={"ScanBlocks","AddBlockOffsets","BuildArguments","Scatter","ConsumeNextWave"};
    std::array<ComPtr<ID3D12PipelineState>,5> pipelines;std::vector<std::string> reflections;
    for(size_t i=0;i<entries.size();++i){ComPtr<ID3DBlob> code;errors.Reset();
        HRESULT hr=D3DCompileFromFile(shader.c_str(),nullptr,nullptr,entries[i],"cs_5_1",D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_IEEE_STRICTNESS|D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&code,&errors);
        if(FAILED(hr))throw std::runtime_error(errors?std::string(static_cast<char*>(errors->GetBufferPointer()),errors->GetBufferSize()):"Queue HLSL compilation failed");
        reflections.push_back(reflection(code.Get(),entries[i]));D3D12_COMPUTE_PIPELINE_STATE_DESC pso{};pso.pRootSignature=root.Get();pso.CS={code->GetBufferPointer(),code->GetBufferSize()};
        check(device->CreateComputePipelineState(&pso,IID_PPV_ARGS(&pipelines[i])),"CreateComputePipelineState");}
    uint32_t transitions=0,uav_barriers=0;
    auto flags=uploaded(device.Get(),list.Get(),4ull*input.n,input.n?input.bytes.data()+48:nullptr,false);
    auto records=uploaded(device.Get(),list.Get(),192ull*input.n,input.n?input.bytes.data()+48+4ull*input.n:nullptr,false);
    transition(list.Get(),flags,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,transitions);transition(list.Get(),records,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,transitions);
    std::vector<Resource> outputs;outputs.reserve(input.rows.size());
    for(const auto& row:input.rows){outputs.push_back(uploaded(device.Get(),list.Get(),4ull*row.words,nullptr,true));transition(list.Get(),outputs.back(),D3D12_RESOURCE_STATE_UNORDERED_ACCESS,transitions);}
    size_t base=2*input.levels.size(),dense=base,source=base+1,next=base+2,visits=base+3,control=base+4,args=base+5;
    auto readback=buffer(device.Get(),input.readback_bytes,D3D12_HEAP_TYPE_READBACK,D3D12_RESOURCE_STATE_COPY_DEST);
    D3D12_QUERY_HEAP_DESC query_desc{};query_desc.Type=D3D12_QUERY_HEAP_TYPE_TIMESTAMP;query_desc.Count=input.queries;ComPtr<ID3D12QueryHeap> query;
    check(device->CreateQueryHeap(&query_desc,IID_PPV_ARGS(&query)),"CreateQueryHeap");UINT64 frequency=0;
    check(queue->GetTimestampFrequency(&frequency),"GetTimestampFrequency");require(frequency>0,"Timestamp frequency unavailable");
    D3D12_INDIRECT_ARGUMENT_DESC argument{};argument.Type=D3D12_INDIRECT_ARGUMENT_TYPE_DISPATCH;
    D3D12_COMMAND_SIGNATURE_DESC signature_desc{};signature_desc.ByteStride=sizeof(D3D12_DISPATCH_ARGUMENTS);signature_desc.NumArgumentDescs=1;signature_desc.pArgumentDescs=&argument;
    ComPtr<ID3D12CommandSignature> signature;check(device->CreateCommandSignature(&signature_desc,nullptr,IID_PPV_ARGS(&signature)),"CreateCommandSignature");
    list->SetComputeRootSignature(root.Get());
    auto srv=[&](UINT slot,Resource& r){list->SetComputeRootShaderResourceView(slot+1,r.value->GetGPUVirtualAddress());};
    auto uav=[&](UINT slot,Resource& r){list->SetComputeRootUnorderedAccessView(slot+7,r.value->GetGPUVirtualAddress());};
    srv(0,flags);srv(1,flags);srv(2,records);srv(3,outputs[0]);srv(4,outputs[dense]);srv(5,outputs[source]);
    uav(0,outputs[0]);uav(1,outputs[1]);uav(2,outputs[dense]);uav(3,outputs[source]);uav(4,outputs[next]);uav(5,outputs[visits]);uav(6,outputs[control]);uav(7,outputs[args]);
    std::vector<Stage> stages;
    auto constants=[&](uint32_t count){uint32_t values[8]={count,input.capacity,input.operation,input.word,input.operand,input.n,input.epoch,0};list->SetComputeRoot32BitConstants(0,8,values,0);};
    auto dispatch=[&](size_t pipeline,uint32_t count,uint32_t groups,const std::string& name){constants(count);list->SetPipelineState(pipelines[pipeline].Get());UINT qi=UINT(2*stages.size());
        list->EndQuery(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,qi);list->Dispatch(groups,1,1);list->EndQuery(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,qi+1);
        stages.push_back({name,count,groups,false});uav_barrier(list.Get(),uav_barriers);};
    for(size_t level=0;level<input.levels.size();++level){
        if(level){transition(list.Get(),outputs[2*level-1],D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,transitions);srv(0,outputs[2*level-1]);}
        uav(0,outputs[2*level]);uav(1,outputs[2*level+1]);
        dispatch(0,input.levels[level],std::max(1u,(input.levels[level]+255)/256),"scan_"+std::to_string(level));}
    for(size_t level=input.levels.size()-1;level>0;--level){
        transition(list.Get(),outputs[2*level],D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,transitions);srv(0,outputs[2*level]);uav(0,outputs[2*(level-1)]);
        dispatch(1,input.levels[level-1],(input.levels[level-1]+255)/256,"add_offsets_"+std::to_string(level-1));}
    transition(list.Get(),outputs[0],D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,transitions);
    dispatch(2,input.n,1,"build_arguments");dispatch(3,input.n,(input.n+255)/256,"scatter");
    transition(list.Get(),outputs[dense],D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,transitions);
    transition(list.Get(),outputs[source],D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,transitions);
    transition(list.Get(),outputs[args],D3D12_RESOURCE_STATE_INDIRECT_ARGUMENT,transitions);
    constants(input.n);list->SetPipelineState(pipelines[4].Get());UINT qi=UINT(2*stages.size());
    list->EndQuery(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,qi);list->ExecuteIndirect(signature.Get(),1,outputs[args].value.Get(),0,nullptr,0);
    list->EndQuery(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,qi+1);stages.push_back({"consume_next_wave",input.n,0,true});uav_barrier(list.Get(),uav_barriers);
    require(stages.size()*2==input.queries,"Actual timestamp stage count mismatch");uint64_t offset=0,control_offset=0,args_offset=0;
    for(size_t i=0;i<outputs.size();++i){if(i==control)control_offset=offset;if(i==args)args_offset=offset;
        transition(list.Get(),outputs[i],D3D12_RESOURCE_STATE_COPY_SOURCE,transitions);auto bytes=4ull*input.rows[i].words;
        list->CopyBufferRegion(readback.Get(),offset,outputs[i].value.Get(),0,bytes);offset+=bytes;}
    // ResolveQueryData requires an eight-byte destination offset. Copy an
    // actual retained GPU guard into the possible four-byte alignment gap.
    if(offset%8){list->CopyBufferRegion(readback.Get(),offset,outputs[args].value.Get(),12,4);offset+=4;}
    list->ResolveQueryData(query.Get(),D3D12_QUERY_TYPE_TIMESTAMP,0,input.queries,readback.Get(),offset);check(list->Close(),"CommandList Close");
    ComPtr<ID3D12Fence> fence;check(device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(&fence)),"CreateFence");
    HANDLE event=CreateEventW(nullptr,FALSE,FALSE,nullptr);require(event!=nullptr,"CreateEvent failed");
    struct EventOwner{HANDLE value;~EventOwner(){CloseHandle(value);}} event_owner{event};
    auto before_submit=Clock::now();ID3D12CommandList* submitted[]={list.Get()};queue->ExecuteCommandLists(1,submitted);check(queue->Signal(fence.Get(),1),"Queue Signal");
    check(fence->SetEventOnCompletion(1,event),"Fence SetEventOnCompletion");require(WaitForSingleObject(event,60000)==WAIT_OBJECT_0,"Native fence wait failed or expired");
    auto completed=fence->GetCompletedValue();require(completed!=UINT64_MAX&&completed>=1,"Native device removed or fence pending");auto after_fence=Clock::now();
    D3D12_RANGE range{0,SIZE_T(input.readback_bytes)};void* mapped=nullptr;check(readback->Map(0,&range,&mapped),"Map readback after fence");
    auto control_values=reinterpret_cast<const uint32_t*>(static_cast<const uint8_t*>(mapped)+control_offset);
    auto arguments=reinterpret_cast<const uint32_t*>(static_cast<const uint8_t*>(mapped)+args_offset);
    uint32_t actual_live=control_values[0],actual_work=control_values[2];stages.back().groups=arguments[0];
    std::ofstream file(output,std::ios::binary|std::ios::trunc);require(bool(file),"Output file unavailable");file.write("IMQOUT01",8);
    uint32_t header[6]={1,input.n,input.capacity,uint32_t(input.levels.size()),input.queries,0};file.write(reinterpret_cast<char*>(header),sizeof(header));
    file.write(static_cast<const char*>(mapped),std::streamsize(input.readback_bytes));file.flush();require(bool(file),"Output write failed");
    D3D12_RANGE no_write{0,0};readback->Unmap(0,&no_write);auto after_copy=Clock::now();std::ostringstream receipt;receipt<<std::setprecision(17);
    receipt<<"{\"native_api\":\"Direct3D12\",\"backend\":"<<quoted(warp?"d3d12_warp":"d3d12")<<",\"hardware_gpu\":"<<(hardware?"true":"false")
        <<",\"adapter\":"<<adapter_json(adapter.Get())<<",\"architecture\":{\"uma\":"<<(architecture.UMA?"true":"false")<<",\"cache_coherent_uma\":"<<(architecture.CacheCoherentUMA?"true":"false")<<"}"
        <<",\"owned_buffer_bytes\":"<<default_bytes+upload_bytes+readback_allocation<<",\"owned_buffer_count\":"<<2*(2+input.rows.size())+1
        <<",\"default_bytes\":"<<default_bytes<<",\"upload_bytes\":"<<upload_bytes<<",\"readback_allocation_bytes\":"<<readback_allocation
        <<",\"memory_budget\":{\"local_query_succeeded\":"<<(SUCCEEDED(local_hr)?"true":"false")<<",\"local_budget\":"<<local.Budget<<",\"local_current_usage\":"<<local.CurrentUsage
        <<",\"nonlocal_query_succeeded\":"<<(SUCCEEDED(nonlocal_hr)?"true":"false")<<",\"nonlocal_budget\":"<<nonlocal.Budget<<",\"nonlocal_current_usage\":"<<nonlocal.CurrentUsage<<"}"
        <<",\"fence_submitted\":1,\"fence_completed\":"<<completed<<",\"readback_after_fence\":true,\"timestamp_frequency\":"<<frequency
        <<",\"transition_barriers\":"<<transitions<<",\"uav_barriers\":"<<uav_barriers<<",\"execute_indirect_calls\":1,\"actual_work_counter\":"<<actual_work
        <<",\"gpu_live_count\":"<<actual_live<<",\"compile_upload_seconds\":"<<std::chrono::duration<double>(before_submit-started).count()
        <<",\"submit_wait_seconds\":"<<std::chrono::duration<double>(after_fence-before_submit).count()<<",\"readback_copy_seconds\":"<<std::chrono::duration<double>(after_copy-after_fence).count()<<",\"stages\":[";
    for(size_t i=0;i<stages.size();++i){if(i)receipt<<',';const auto& stage=stages[i];receipt<<"{\"name\":"<<quoted(stage.name)<<",\"logical_count\":"<<stage.count<<",\"groups\":"<<stage.groups<<",\"indirect\":"<<(stage.indirect?"true":"false")<<"}";}
    receipt<<"],\"reflection\":[";for(size_t i=0;i<reflections.size();++i){if(i)receipt<<',';receipt<<reflections[i];}receipt<<"]}";std::cout<<receipt.str()<<'\n';
}
int wmain(int argc,wchar_t** argv) {
    try{
        if(argc==2&&std::wstring(argv[1])==L"--probe"){
            ComPtr<IDXGIFactory4> factory;check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"CreateDXGIFactory1");std::cout<<"{\"adapters\":[";bool first=true;
            for(UINT i=0;;++i){ComPtr<IDXGIAdapter1> adapter;HRESULT hr=factory->EnumAdapters1(i,&adapter);if(hr==DXGI_ERROR_NOT_FOUND)break;check(hr,"EnumAdapters1");
                if(FAILED(D3D12CreateDevice(adapter.Get(),D3D_FEATURE_LEVEL_11_0,__uuidof(ID3D12Device),nullptr)))continue;
                if(!first)std::cout<<',';std::cout<<adapter_json(adapter.Get());first=false;}
            std::cout<<"],\"probe_only\":true}\n";return 0;}
        require(argc==5,"Expected input, output, shader and explicit backend");std::wstring backend=argv[4];require(backend==L"d3d12"||backend==L"d3d12_warp","Unknown backend");
        Input input(argv[1]);run(input,argv[2],argv[3],backend==L"d3d12_warp");return 0;
    }catch(const std::exception& error){std::cerr<<error.what()<<'\n';return 1;}
}
