# Imaginery Studio: kết quả chuẩn bị nguồn cho S007 và S008

Ngày: 19/11/2026. Đây là nghiên cứu nguồn để chuẩn bị thực hiện, chưa là checkout đầy đủ, chưa configure/build, chưa chạy GPU.

## Trạng thái chính xác

- S007 chưa đạt. Đã có metadata cây Git của ba nguồn chính, Donut và bộ asset; đã tải 12 file build, tài liệu, license và interop làm bằng chứng. SHA Git của cả 12 file khớp chính xác nguồn tại commit đã chốt. Chưa có toàn bộ checkout, submodule closure, SDK binary và LFS payload.
- S008 chưa thực hiện. Capability Windows/DX12/RTX 4090 phải được đọc từ máy đích bằng API thật; yêu cầu từ README không thay thế device profile.
- Không đổi renderer, backend hay ngưỡng chất lượng. Không ghi bất kỳ bước G02 nào là đạt.

## Nguồn chính đã đối chiếu

- Ink: siliconjungle/shapeshift-labs-ink-studio, commit 14f79c2d062b101fe5f8f69db46ae7f71b801d4a. Cây có 489 blob, không có submodule. Package yêu cầu Node từ 18, không khai dependency npm trong package.json. License MIT có bản gốc đã kiểm hash.
- RTXPT: NVIDIA-RTX/RTXPT, commit 303b408ab81790a5051abd7573830b7a4112eb8e, phiên bản 1.9.0. Có chín submodule trực tiếp. License gốc là NVIDIA RTX SDKs LICENSE, không gán nhãn MIT cho toàn bộ renderer.
- OpenPBR: adobe/openpbr-bsdf, commit c91aad1d1ce1693e803f039d7c92c2965c4eb013. Không có CMakeLists.txt hoặc .gitmodules ở gốc tại commit này. License Apache-2.0. Interop C++ dùng GLM; manifest S007 còn phải chốt phiên bản GLM và đường adapter shader được dùng thật.

## Yêu cầu native có trong đúng pin RTXPT

- Windows 10 20H1, phiên bản 2004/build 19041 hoặc mới hơn.
- Visual Studio 2022 với toolset v143 hoặc mới hơn; Windows SDK 10.0.20348.0 hoặc 10.0.26100.0 hoặc mới hơn theo README.
- CMake từ 4.1, C++20.
- Driver GeForce từ 595.71 theo README của pin.
- Mức DX12 cơ sở: DXR 1.1, Shader Model 6.6, Resource Binding Tier 3.
- Agility SDK mặc định 1.619.6 cần DXR 1.2 và Shader Model 6.9. Source cho phép đặt RTXPT_D3D_AGILITY_SDK_VERSION_NAME thành rỗng rồi clean/reconfigure/rebuild khi không có capability mới. Việc chọn cấu hình phải dựa trên phép probe S008.

## Vulkan có thật nhưng không giải quyết thiếu Windows/GPU

README có backend DX12 và Vulkan; CMake có DONUT_WITH_VULKAN, mặc định OFF; runtime dùng tham số --vk. Vulkan biên dịch SPIR-V bằng DXC nhúng. README ghi chỉ Windows build đang được hỗ trợ đầy đủ, Linux còn là kế hoạch. CMake tại pin vẫn trỏ dxc.exe, NVAPI .lib và tiện ích Denoiser.exe. Vì vậy không được suy rằng bật Vulkan là đã có build Linux được hỗ trợ hoặc đã thỏa S008.

## Dependency đã lấy được pin

Chín gitlink RTXPT: Assets, Donut, NVAPI, NRD, OMM, RTXDI-Library, RTXTF-Library, SHARC và cxxopts. Sáu gitlink con của Donut đã đọc: ShaderMake, NVRHI, cgltf, glfw, imgui và stb. Mỗi commit cụ thể có trong source_dependency_preflight.json. Đây chưa phải toàn bộ closure đệ quy.

Configure còn lấy các binary sau:

- Streamline v2.14.16, bản x64 có SHA-256 được source cố định: 32041e51db0cab709a271b72a352281b690c2abbd669a827809401a5dd23956b.
- DXC 1.9.2609.5 từ NuGet.
- Agility SDK 1.619.6 từ NuGet khi profile chọn bật.
- OptiX Denoiser executable 3.0 cho tiện ích photo reference.

Chưa tải các binary này. Chưa có hash payload của DXC, Agility và Denoiser; không điền hash suy đoán. Phiên bản compiler/Windows SDK cài thực tế cũng chưa được đọc.

## Asset và bản trích Ink cũ

RTXPT-Assets được pin tại a56be4ed65029d2733fd02f00f4027ffd541eda8. Cây có 1.502 entry và tổng kích thước Git blob khoảng 2,77 MB, nhưng nhiều glTF, GLB, texture và HDRI là Git LFS pointer. Tổng đó không phải dung lượng asset thật. Chưa tải LFS payload và chưa biết tổng byte payload cần materialize.

research/ink-src cũ chỉ chứa 28 trong 489 blob, không có metadata .git. Cả 28 file khớp nội dung nguồn sau khi bỏ một newline thêm cuối file. Đây là bản trích phục vụ đọc mã, không được ghi thành checkout hoàn chỉnh của S007.

## Bằng chứng và phần còn thiếu

source_dependency_preflight.json ghi repository/commit/tree SHA, từng file đã tải với SHA-256 và Git blob SHA, submodule đã xác minh, binary URL/version, trạng thái chưa tải và danh sách công việc còn thiếu. Các cây Git được lưu trong thư mục từng nguồn. Tất cả chỉ là bằng chứng đọc nguồn, không phải bằng chứng build hoặc GPU chạy.

Nguồn đọc trực tiếp:

- https://github.com/NVIDIA-RTX/RTXPT/blob/303b408ab81790a5051abd7573830b7a4112eb8e/README.md
- https://github.com/NVIDIA-RTX/RTXPT/blob/303b408ab81790a5051abd7573830b7a4112eb8e/CMakeLists.txt
- https://github.com/NVIDIA-RTX/RTXPT/blob/303b408ab81790a5051abd7573830b7a4112eb8e/.gitmodules
- https://github.com/NVIDIA-RTX/Donut/tree/e50042f4bbd762971cc90431261e967404855b81
- https://github.com/NVIDIA-RTX/RTXPT-Assets/blob/a56be4ed65029d2733fd02f00f4027ffd541eda8/.gitattributes
- https://github.com/siliconjungle/shapeshift-labs-ink-studio/tree/14f79c2d062b101fe5f8f69db46ae7f71b801d4a
- https://github.com/adobe/openpbr-bsdf/tree/c91aad1d1ce1693e803f039d7c92c2965c4eb013
