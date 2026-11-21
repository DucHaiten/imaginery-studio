// Owned finite queue kernel. The 192-byte records remain opaque except for
// their stable ID in words 0/1 and an explicitly selected integer state word.
// This module does not implement optical path generation or scattering.
cbuffer Frame : register(b0) {
    uint Count;
    uint Capacity;
    uint Operation;
    uint Word;
    uint Operand;
    uint SourceCount;
    uint Epoch;
    uint Reserved;
};
StructuredBuffer<uint> ScanValues : register(t0);
StructuredBuffer<uint> Flags : register(t1);
StructuredBuffer<uint> Records : register(t2);
StructuredBuffer<uint> FinalOffsets : register(t3);
StructuredBuffer<uint> DenseInput : register(t4);
StructuredBuffer<uint> SourceMapInput : register(t5);
RWStructuredBuffer<uint> ScanOffsets : register(u0);
RWStructuredBuffer<uint> BlockSums : register(u1);
RWStructuredBuffer<uint> DenseOutput : register(u2);
RWStructuredBuffer<uint> SourceMap : register(u3);
RWStructuredBuffer<uint> NextState : register(u4);
RWStructuredBuffer<uint> Visits : register(u5);
RWStructuredBuffer<uint> Control : register(u6);
RWByteAddressBuffer IndirectArgs : register(u7);

groupshared uint SharedScan[256];

[numthreads(256, 1, 1)]
void ScanBlocks(uint3 dispatchId : SV_DispatchThreadID,
                uint3 localId : SV_GroupThreadID, uint3 groupId : SV_GroupID) {
    uint lane = localId.x;
    uint loaded = 0;
    [branch] if (dispatchId.x < Count) loaded = ScanValues[dispatchId.x];
    SharedScan[lane] = loaded;
    GroupMemoryBarrierWithGroupSync();
    // Blelloch up-sweep, including zero-valued inactive tail lanes.
    [unroll] for (uint stride = 1; stride < 256; stride <<= 1) {
        uint target = (lane + 1) * stride * 2 - 1;
        if (target < 256) SharedScan[target] += SharedScan[target - stride];
        GroupMemoryBarrierWithGroupSync();
    }
    if (lane == 255) {
        BlockSums[groupId.x] = SharedScan[255];
        SharedScan[255] = 0;
    }
    GroupMemoryBarrierWithGroupSync();
    [unroll] for (uint stride = 128; stride > 0; stride >>= 1) {
        uint target = (lane + 1) * stride * 2 - 1;
        if (target < 256) {
            uint left = SharedScan[target - stride];
            SharedScan[target - stride] = SharedScan[target];
            SharedScan[target] += left;
        }
        GroupMemoryBarrierWithGroupSync();
    }
    if (dispatchId.x < Count) ScanOffsets[dispatchId.x] = SharedScan[lane];
}

[numthreads(256, 1, 1)]
void AddBlockOffsets(uint3 dispatchId : SV_DispatchThreadID) {
    uint index = dispatchId.x;
    [branch] if (index < Count) ScanOffsets[index] += ScanValues[index / 256];
}

[numthreads(1, 1, 1)]
void BuildArguments(uint3 dispatchId : SV_DispatchThreadID) {
    uint total = 0;
    [branch] if (SourceCount > 0) total = FinalOffsets[SourceCount - 1] + Flags[SourceCount - 1];
    uint overflow = total > Capacity ? 1 : 0;
    uint groups = overflow != 0 ? 0 : (total + 255) / 256;
    Control[0] = total;
    Control[1] = overflow;
    Control[2] = 0; // Written only by actual indirect consumer invocations.
    Control[3] = 0; // Device-side invalid source association.
    Control[4] = Epoch;
    Control[5] = groups;
    Control[6] = SourceCount;
    Control[7] = Capacity;
    IndirectArgs.Store3(0, uint3(groups, 1, 1));
}

[numthreads(256, 1, 1)]
void Scatter(uint3 dispatchId : SV_DispatchThreadID) {
    uint source = dispatchId.x;
    [branch] if (source >= SourceCount) return;
    if (Control[1] != 0 || Flags[source] == 0) return;
    uint destination = FinalOffsets[source];
    // Retain a device-side capacity control even though BuildArguments has
    // already rejected the complete scatter when the total exceeds capacity.
    if (destination >= Capacity) {
        InterlockedOr(Control[3], 1);
        return;
    }
    [loop] for (uint wordIndex = 0; wordIndex < 48; ++wordIndex)
        DenseOutput[destination * 48 + wordIndex] = Records[source * 48 + wordIndex];
    SourceMap[destination] = source;
}

[numthreads(256, 1, 1)]
void ConsumeNextWave(uint3 dispatchId : SV_DispatchThreadID) {
    uint destination = dispatchId.x;
    if (destination >= Control[0] || Control[1] != 0) return;
    if (destination >= Capacity || SourceMapInput[destination] >= SourceCount) {
        InterlockedOr(Control[3], 2);
        return;
    }
    // A bounded reusable integer continuation operation. Unsigned arithmetic
    // is modulo 2^32; IDs in words 0/1 cannot be selected for mutation.
    [loop] for (uint wordIndex = 0; wordIndex < 48; ++wordIndex) {
        uint value = DenseInput[destination * 48 + wordIndex];
        if (wordIndex == Word && Operation == 1) value += Operand;
        if (wordIndex == Word && Operation == 2) value ^= Operand;
        NextState[destination * 48 + wordIndex] = value;
    }
    Visits[destination] = 1;
    InterlockedAdd(Control[2], 1);
}
