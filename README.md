# Imaginery Studio

Phiên bản repo: [v0.5.1-progress.3](REPOSITORY_VERSION.json), ngày 23/11/2026, múi giờ Asia/Saigon. Phiên bản ứng dụng: 0.5.1.

Bản này bổ sung nét sơn màu và độ nhám có thể thêm, thay hoặc xóa qua authoring thông thường. Nét sơn bám vào miền vật liệu theo mét và được giữ khi đổi UV, chia lưới hoặc dựng lại khối nguồn. Một dự án đã mở lại có thể tiếp tục bằng phiên dựng mới trên đúng tài sản đã lưu, giữ các chỉnh sửa trước đó.

Bài kiểm la bàn có 13 bộ phận, 6.843 đỉnh và 7.158 tam giác. Khi thay độ dày đáy, toàn bộ 278 đỉnh mặt trên được bảo vệ, nét sơn và 12 bộ phận còn lại giữ nguyên. Phép thử riêng độ nhám ghi nhận 587 pixel thay đổi ở ngưỡng bức xạ tuyến tính 0,01. Khôi phục nét sơn và ánh sáng cho dữ liệu render trùng từng byte. GLB đã được đọc độc lập theo đúng bộ phận, hình học, tọa độ vật liệu và các kênh ảnh; PNG cùng EXR từ gói dự án mở bằng tiến trình mới cũng trùng từng byte với nguồn cuối.

![La bàn với nét sơn được giữ qua dựng lại và mở gói](evidence/surface_paint_v051/consumer_attempt_f/portable-native.png)

[GLB la bàn, manifest hai phần](evidence/surface_paint_v051/native_attempt_e/candidates/painted-compass-3cb5be536730.glb.parts.json) · [Dự án có thể mở lại](evidence/surface_paint_v051/native_attempt_e/candidates/painted-compass.imaginery-3c422e5b613c.zip?raw=true) · [Bằng chứng và phạm vi](evidence/surface_paint_v051/README.md) · [API nét sơn](docs/development/surface_paint_api_v051.md)

GLB được chia thành hai phần nhị phân để tải qua repo. [Hướng dẫn ghép và kiểm SHA256](evidence/surface_paint_v051/README.md#reconstruct-the-downloadable-glb) tạo lại đúng file 14.655.296 byte đã qua kiểm; dữ liệu hình học và ảnh không đổi.

Hồi quy ứng dụng 808bbf44: 489 ca đạt trong 33 module, không có lỗi, một ca bỏ qua vì thiếu đúng file head.OBJ gốc. [Receipt hồi quy](evidence/surface_paint_v051/affected_regression_attempt_b/summary.json) giữ nguyên mã đã chạy; [25 ca kiểm bộ đọc cuối](evidence/surface_paint_v051/harness_recheck_attempt_c/summary.json) có receipt riêng. Hai tập kiểm có phần giao nhau và không được cộng thành một tổng. Nguồn native thuộc lần E; [lần kiểm consumer F](evidence/surface_paint_v051/consumer_attempt_f/consumer-summary.json) dùng đúng GLB, ZIP và ảnh của E, kiểm lại nguồn cùng bằng chứng rồi mở gói trong tiến trình mới. Phạm vi được xác nhận là sơn trên lưới cứng, tiếp tục dựng và các consumer đã khai báo. Các mốc nhân vật, game và phim tiếp tục theo mục tiêu đã xác nhận.

Studio 3D chỉnh sửa được với bộ chạy Windows x64 và Linux x86_64, lựa chọn CPU hoặc GPU trong giao diện, CLI và MCP. Ứng dụng có giao diện Qt, nguồn cảnh có revision, recipe Python, timeline, nhập model, xuất ảnh/video và các adapter render Mitsuba, LuxCore. Công cụ hình học Ink được giữ cùng nguồn và giấy phép MIT.

[Tải bản đóng gói](https://github.com/DucHaiten/imaginery-studio/releases) · [Windows](docs/WINDOWS.md) · [Cập nhật Linux](docs/LINUX_GPU_UPDATE.md) · [Thiết bị render](docs/NATIVE_RENDER_BACKENDS.md) · [Ảnh và video thử nghiệm](docs/GALLERY.md) · [Hướng dẫn sử dụng](docs/RUNNING.md)

[Mục tiêu dài hạn](docs/development/MASTER_GOAL.md) và [chỉ mục triển khai hiện tại](docs/development/execution_index.json) giữ kế hoạch, bằng chứng và phần việc còn mở.

## Nhánh đang phát triển: v0.5.1

Studio đang phát triển theo hướng để AI nhìn, suy nghĩ, sửa và dựng tiếp trên cùng một cảnh đang hình thành. Trạng thái trung gian phải chỉnh được và các bước sau phải nhận chính dữ liệu đã sửa. [Định hướng phát triển](docs/DEVELOPMENT_DIRECTION.md).

Vòng authoring mới mở các chặng dựng chân dung thành checkpoint: khớp hình, dựng bề mặt, xử lý tiếp xúc, chi tiết và ngoại hình. Host đọc hình học, nhận ảnh native, sửa cục bộ và quyết định tiếp tục ngay giữa quá trình dựng. Tác vụ mặc định nối vào cùng phiên này, giữ chỉnh sửa qua các chặng và khi mở lại bằng tiến trình mới. [Cơ chế và phạm vi đã triển khai](docs/upgrade_v051/continuous_authoring.md).

Phần chỉnh hình đã nối thêm authoring.step: sửa cục bộ bằng brush, đo khoảng cách và giao cắt giữa các bộ phận đã khai báo, rồi trả ảnh native của chính lần sửa đó. Phiên giữ nguyên thao tác khi thử lại sau gián đoạn; dời đối tượng cha không được âm thầm làm dịch chuyển đối tượng con ngoài phạm vi sửa. Bản kiểm mới có 242 ca đạt trên Linux CPU, cùng cảnh ghế được chỉnh, render, mở lại và đối chiếu GLB độc lập. [Mã, bằng chứng và giới hạn đã kiểm](docs/upgrade_v051/spatial_authoring.md).

Đợt P1 của mục tiêu IS-MASTER-2026-11-22-R1 nối producer procedural vào cùng phiên, với recipe room và biến thể desk qua ba chunk blockout, structure và detail. Chunk sau đọc geometry đã sửa; các reads và dependency đã khai báo quyết định phần cần chạy lại. Service có pause, continue, inspect, kiểm khoảng mở cửa bằng swept clearance và khoảng hở giữa rèm với bệ cửa sổ; task profile procedural giữ các gate sản phẩm cuối. Bộ kiểm cuối có 302 ca đạt; native lần B đã giữ sửa tay qua các chặng, mở lại tiến trình, xuất GLB và render gói portable ở vị trí mới. Cửa và tường cũng được kiểm bằng capsule từ bản sao portable. Đây là mốc cơ chế đã đo; toàn bộ P1 và chất lượng thành phẩm chưa được nghiệm thu. [Cơ chế room và trạng thái bằng chứng](docs/upgrade_v051/procedural_room_authoring.md).

Phần chẩn đoán P1 đã nối phép thử riêng cho hình học, vật liệu và ánh sáng với renderer thật. diagnosis.probe trả ảnh gốc và số đo của cảnh thử; diagnosis.repair kiểm lại toàn bộ vùng đã khai trước khi sửa qua phiên authoring. Host của task gọi được cùng các thao tác này; vòng verification giữ nguyên các check gốc và mở lại khi bằng chứng bị thay đổi. Camera, thời gian, trạng thái bật/tắt animation và điều kiện lấy mẫu được ghim theo ảnh quan sát. [Cách hoạt động, bằng chứng và phạm vi hiện tại](docs/upgrade_v051/native_diagnosis.md).

v0.5.1 đưa vòng làm, kiểm, sửa vào command service và TaskDriver. Hợp đồng giữ yêu cầu gốc, tiêu chí từng cửa và kiểm cuối; mỗi cửa cần hai lượt kiểm riêng còn hiệu lực. Kiểm cuối thất bại sẽ đọc lại lịch sử, mở lại nguyên nhân sớm và các bước thực sự dùng đầu ra của nó. CPS giữ bản ghi kiểm/sửa; NCL giữ các sự kiện vận hành đã nhận. Lịch sử, kết quả lớn và hợp đồng đều đọc lại được theo trang có định danh, để host tiếp tục sửa cùng công việc.

Tác vụ dựng từ ảnh theo đường mặc định dùng cùng vòng kiểm, gồm dữ liệu nguồn, cấu trúc chỉnh sửa được, ảnh render native, nhận xét trực quan, GLB đọc bằng consumer khác và dự án ZIP mở lại sau khi di chuyển. Chỉ file ứng với bằng chứng kiểm cuối còn hiệu lực mới được xuất thành kết quả hoàn thành. [Quy trình v0.5.1](docs/upgrade_v051/workflow.md) · [Phạm vi gốc](docs/upgrade_v051/contract.md) · [Cửa phát hành](docs/upgrade_v051/qualification.md).

Đây là nhánh phát triển. Trạng thái từng cửa nằm trong [chỉ mục công việc](docs/upgrade_v051/work_index.json). Các phép kiểm cơ chế vòng lặp không xác nhận toàn bộ nâng cấp hoặc chất lượng chân dung.

Đợt nối quy trình ngày 22/11/2026 đưa các producer media vào Service và danh sách năng lực, nối depth với surface, speech với alignment và face, face với skin thân, cùng layout với world. Lệnh UI đi qua Service chung. Khi đã cấu hình host, `task.run` tiếp tục vòng kiểm/sửa sau khi nhả khóa tác vụ và dùng lại ngân sách đã giữ. Manifest và byte ảnh kiểm được chuyển tới host bằng handle có hash; Diagnosis có adapter cho phép sửa transform đã đo và giữ nguyên các check gốc.

Các adapter actor, raster preview và queue có request dữ liệu cụ thể và nhánh native riêng. Workflow Windows dựng ba worker trong stage, giữ đúng byte đã kiểm để bước đóng gói phục hồi cùng candidate. `verification.bind_scope` lưu kế hoạch đầy đủ từ binding tường minh; nghĩa vụ chưa có producer/check tiếp tục ở trạng thái mở. [Chi tiết nối quy trình](docs/upgrade_v051/wiring.md) · [Trạng thái từng mối nối](docs/upgrade_v051/wiring_implementation.json).

## Phạm vi kế thừa từ v0.5.0

Mã nguồn 0.5.0 bổ sung tái tạo ảnh/video thành geometry chỉnh sửa được, calibration và đánh giá heldout, rig/skin/IK/gait, không gian từ layout/floorplan, native world/cloth/fluid, media/audio/face performance và thư viện semantic. Factory chạy implementation thực và TaskDriver nối các producer bằng graph có dependency, cancel/retry/resume và bằng chứng đầu ra. [Ghi chú v0.5.0](docs/RELEASE_v0.5.0.md) · [Reference engine](docs/REFERENCE_v0.5.0.md) · [Bản đồ 29 work package](evidence/scope_v050/coverage.json).

CPS có kernel versioned, 25 gate, core lock và native delivery checks trên đường export/finalize. NCL nhận accepted native world outcome qua outbox giữ event/branch identity. Session recording, background jobs và Observer/Play dùng owner riêng; source authoring giữ revision và undo. Studio, CLI và MCP đi qua cùng command service. CLI phân biệt success, execution failure, candidate và công việc còn chưa đạt hợp đồng.

Spec v1.5 giữ nguyên 841 step, 83 unit và 57 case; status lịch sử được giữ trong spec, implementation và các kết quả đã chạy nằm ở evidence riêng. Tên module hoặc số lượng test không tự chứng minh mọi predicate của các case gốc. Bộ kiểm package v0.5.0 chạy từ runtime đã di chuyển và kiểm identity của candidate trước/sau. [Lịch sử v0.4.0](docs/RELEASE_v0.4.0.md) và [hợp đồng workflow](docs/WORKFLOW_v0.4.0.md) vẫn được giữ để đối chiếu.

## Bản đã phát hành: v0.3.0 R2

[Phát hành v0.3.0](https://github.com/DucHaiten/imaginery-studio/releases/tag/v0.3.0) · [Tải ZIP cập nhật cho Windows x64 / Linux x86-64](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Application_Update_v0.3.0.zip) · [SHA-256](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Application_Update_v0.3.0.zip.sha256) · [Cách cài và khôi phục](docs/APPLICATION_UPDATE_v0.3.0.md)

Cài gói này lên Studio v0.2.0 đã có. R2 dùng dữ liệu hình học và chuyển động để giảm nhiễu và nhấp nháy giữa khung hình, rồi lọc không gian bằng OIDN. Gói cập nhật thay mã ứng dụng và đường xử lý video; các thư viện native trong runtime v0.2.0 tiếp tục được sử dụng, còn dự án, model, texture và tài nguyên của bản cài được giữ nguyên.

R2UPSCALE chưa được triển khai trong v0.3.0. Phần R2 hiện có xử lý lịch sử giữa các khung ở độ phân giải render gốc. [Phạm vi đã triển khai và hai video](docs/R2_VIDEO.md).

## Video thử nghiệm

### Bồ nông đạp xe

Bản R2 mới: 1920 × 1080, 24 fps, 3 giây.

https://github.com/user-attachments/assets/80d64ef1-d40d-4f5c-83ce-7be7e018565d

[Tải MP4 đời trước để đối chiếu](media/videos/Pelican_Bicycle_Imaginery_3s.mp4?raw=true)

### Bờ biển R2

960 × 540, 30 fps, 14,2 giây, 426 khung hình. Clip dùng đúng 426 khung đầu đã render bằng R2, với 32 samples/pixel; không nội suy hoặc lặp khung để kéo dài.

https://github.com/user-attachments/assets/12e0e9ea-0d03-4daa-b08b-25a648582146

[Tải MP4 R2](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Coast_R2_14p2s_30fps.mp4) · [MP4 đời trước, 15 giây, để đối chiếu](media/videos/coast-15s.mp4?raw=true)

### Thao tác giao diện Studio

1600 × 980, 8 fps, 58,25 giây.

https://github.com/user-attachments/assets/59ef12c8-98ec-4cf5-9838-6fef85d77f6c

[Tải MP4 gốc](media/videos/functional-walkthrough.mp4?raw=true)

## Runtime nền v0.2.0

Bản v0.2.0 bổ sung runtime Windows riêng, đường render NVIDIA CUDA/OptiX và LuxCore OpenCL cho thiết bị AMD, Intel, NVIDIA có driver tương thích. Tab Render / Render device liệt kê thiết bị được runtime phát hiện. Chọn thiết bị rồi bấm Apply render settings; lựa chọn được lưu vào dự án và dùng cho ảnh, preview, video. Cấu hình Automatic ưu tiên GPU khả dụng, rồi dùng CPU nếu không có GPU. Yêu cầu GPU cụ thể báo lỗi nếu thiết bị không sử dụng được.

Bộ Windows đầy đủ chứa runtime cùng bảy dự án. Giải nén và chạy run-studio.cmd; không phải cài Python hoặc Visual Studio để dùng bản đã đóng gói. Bản cập nhật Linux v0.2.0 được áp dụng lên gói Linux hiện có và giữ nguyên dự án của người dùng. Giới hạn theo backend và bằng chứng kiểm tra nằm trong tài liệu GPU và hồ sơ platform; phần cứng GPU không được coi là đã chạy thử chỉ từ kết quả dò thiết bị.

## Gói Linux 0.1.0 gốc

Gói Imaginery Studio VM 0.1.0 chứa runtime, asset và sáu dự án: hành lang, phòng ban ngày, motel ban đêm, rừng, bờ biển, chân dung/vật liệu. Tải đủ 15 phần của archive cùng script phục hồi tại Releases. Gói đã được chạy trên Linux x86_64, glibc 2.41, CPU có AVX2/FMA3. Render không yêu cầu GPU.

Dự án bồ nông đạp xe được phát hành riêng trong Pelican_Bicycle_Imaginery_Project.zip. Đây là bản nguồn revision 5 đã dùng cho clip 3 giây, 1920 × 1080, 24 fps. Archive ứng dụng 0.1.0 được đóng trước dự án này, nên cần tải ZIP bổ sung để mở cảnh bồ nông.

Thư mục mã nguồn của GitHub không chứa toàn bộ thư viện native, texture, mesh và cache render. Bản đầy đủ để mở trực tiếp nằm trong Releases. Sau khi giải nén ứng dụng, chạy ./run-studio.sh.

## Chức năng

- Chỉnh đối tượng, camera, đèn, vật liệu và hình học; lưu revision, undo/redo.
- Dựng cảnh bằng Python recipe hoặc qua CLI/MCP; cùng một command service được dùng bởi giao diện và agent.
- Nhập model glTF/GLB/OBJ, giữ nguồn asset, tính skin/morph và animation khi render.
- Đọc ảnh render, crop theo pixel và pick bề mặt theo đúng snapshot đã tạo ảnh.
- Render native PNG, EXR tuyến tính và AOV; khử nhiễu bằng OIDN.
- Chọn backend và thiết bị CPU/GPU, xem danh tính thiết bị thực trong metadata của từng frame; các renderer native chạy trong tiến trình phù hợp để không xung đột allocator.
- Xuất GLB, ZIP dự án và MP4; video tính hình học tại từng thời điểm, tích lũy ánh sáng trong thời gian phơi sáng.

## Bằng chứng hiện có

Đợt nâng cấp v0.2.0 có kiểm tra mới trong evidence/platform, tests/test_devices.py và tests/test_luxcore_backend.py. Bộ dựng Windows lưu kết quả thực thi tại evidence/windows/report.json trong từng archive; runtime/WINDOWS_BUILD.json ghi commit nguồn và hệ điều hành. Kết quả CPU và kết quả dò GPU được ghi riêng. Tài liệu v0.3.0: [kiểm thử Windows](evidence/r2/windows-full-source-validation.json) và [cài đúng cùng ZIP trên Linux](evidence/r2/linux-shared-package-validation.json). Clip bồ nông R2 không phải bằng chứng đã thử GPU vật lý.

Build ứng dụng: vm-cpu-db41a6aa079a8038. Báo cáo đã có ghi 59/59 phép kiểm chức năng và 21 lệnh kiểm trên gói đã di chuyển. Những kết quả này thuộc các lượt đã lưu trong evidence/release, không phải một lượt kiểm mới khi chuyển lên GitHub.

Ảnh chân dung đã render native 3840 × 2160 ở 256 samples. Clip bờ biển bản gốc dài 15 giây; bản R2 mới dài 14,2 giây với 426 khung ở 960 × 540, 30 fps. Clip bồ nông dài 3 giây ở 1920 × 1080, 24 fps, gồm 72 frame render 3D riêng.

Mức hình ảnh ngang Bodycam/GTA VI, toàn bộ quy trình 107 bước và lợi thế model trong đối chứng A/B/C chưa được xác lập. Clip bồ nông còn lộ hình dáng và bề mặt lông CG, chưa đạt yêu cầu siêu chân thực. Studio kết nối model bên ngoài qua CLI/MCP; gói không chứa trọng số language model.

## Mã nguồn và tài liệu

- app/imaginery: nguồn cảnh, renderer adapter, UI, command service, CLI/MCP, recipe, animation và xuất file.
- vendor/ink: nguồn Ink đã pin, gồm worker hình học được tích hợp.
- runtime/sources/imaginery-bsplinecurve: bản sửa endpoint đường cong, mã upstream, header và giấy phép.
- tools và tests: công cụ build/đóng gói cùng các phép kiểm đã dùng.
- projects: project.json của bảy cảnh đã giao; dữ liệu lớn đi kèm bản đóng gói tương ứng.
- experiments/pelican_bicycle: recipe và chương trình render clip bồ nông đã giao.
- docs: hướng dẫn sử dụng, API, bằng chứng chức năng, hồ sơ và gallery.
- governance: mục tiêu và hồ sơ quy trình gốc; đọc README trong thư mục để phân biệt giai đoạn preflight với trạng thái bản CPU.

[API agent](docs/AGENT_API.md) · [API recipe](docs/RECIPE_API.md) · [Ghi chú v0.3.0](docs/RELEASE_v0.3.0.md) · [Ghi chú v0.2.0](docs/RELEASE_v0.2.0.md) · [Ghi chú v0.1.0](docs/RELEASE_NOTES.md) · [Kiểm tra chức năng](docs/FUNCTIONAL_QA.md) · [Nguồn và giấy phép](docs/LICENSING.md)
