# Imaginery Studio v0.5.0

v0.5.0 nối các producer mới vào nguồn dự án, workflow nghiệm thu và đường gọi chung của Studio, CLI, MCP. Các thay đổi quan trọng nằm ở việc tạo đầu ra thực, giữ nghĩa vụ của mục tiêu và kiểm lại đúng dữ liệu trước khi công bố hoàn thành.

## Phần triển khai

- Tái tạo từ ảnh và video: calibration, triangulation, depth, camera từ correspondence, visual hull, anatomical portrait và các phần semantic chỉnh sửa được. Evaluator chiếu mesh hiện tại vào ảnh quan sát; heldout giữ riêng khỏi dữ liệu fit và texture. Chi tiết thuật toán, prior về tỷ lệ và từng kênh quan sát nằm trong [REFERENCE_v0.5.0.md](REFERENCE_v0.5.0.md).
- Hình học và không gian: mesh repair, simplify, UV, kiểm giao cắt, field displacement, contact/clearance, room layout và floorplan từ pixel. Kết nối giữa các phòng được kiểm bằng native navigation sau chỉnh sửa và khi chuyển asset sang project khác.
- Actor và motion: autorig hình học cho chain và upright humanoid, skin diffusion, FK/IK, retarget, gait, motion từ video và native world, face morph từ video hoặc audio. Rest frame, joint limits, support/contact và glTF consumer có các phép kiểm riêng.
- EngineHost: một native owner cho rigid body, soft body và fluid; world action, game inventory, door, navigation, save/replay và TCP peer state. NCL chỉ nhận world outcome đã được native owner chấp nhận. Event identity gồm world ID; outbox giữ branch gốc khi retry.
- Media: editable vector, timeline 2D, sprite atlas giữ alpha/anchor/duration, projection từ native scene, PCM/DSP, local speech/transcription/alignment và face performance. Particle checkpoint giữ đầy đủ dynamics, lifetime, trạng thái sống, số va chạm và byte identity để resume tạo cùng kết quả với chạy liên tục.
- Runtime và đóng gói: CPython, native renderer/physics, local model, codec, nguồn và giấy phép được pin trong manifest. Công cụ kiểm chạy từ runtime đã di chuyển, bỏ PYTHONPATH của môi trường phát triển và kiểm actual inference/render/encode.

## CPS và nghiệm thu trên đường sử dụng thường

CPS có kernel phiên được version hóa, 25 gate, source utterance append-only, quyền ghi theo vai trò và core lock. Khi CPS đang active, workflow tự thêm nghĩa vụ OutputContract và delivery. Export/finalize phải kiểm S10, core hiện tại, source/dependency basis và bytes của candidate. Artifact cũ hoặc PASS gắn với scene trước sửa không đủ để giao scene mới.

Native delivery evidence là dữ liệu dẫn xuất. Việc ghi receipt không sửa source revision, nên export không tạo vòng lặp khiến chính bằng chứng vừa tạo hết hiệu lực. Goal parts và OutputContract required IDs vẫn được kiểm trên source hiện tại. Các đánh giá ý nghĩa và sáng tạo giữ mức assurance M0; code không tự biến nhận định của host thành quan sát con người.

Task có yêu cầu quay quá trình tự nối producer với workflow.observe rồi recording.stop trước nghiệm thu cuối. workflow.observe tạo đủ native views khi capture còn chạy. GLB/MP4 đã được producer kiểm có thể chờ ở trạng thái produced_pending_delivery nếu recording là nghĩa vụ duy nhất còn thiếu. Sau khi bản ghi được encode và decode, workflow.publish kiểm lại sealed receipt, source basis và chính bytes của candidate để công bố. Task chỉ hoàn thành khi bước này đạt; video job nhận cùng trạng thái publication. Việc tiếp tục task không render hay encode lại candidate còn hiệu lực.

Recording evidence giữ content fingerprint lúc dừng, source revision, event/capture chain, file video, ảnh capture và decoder identity. Đổi asset bytes ngoài revision hoặc thay file bằng chứng làm mất hiệu lực acceptance hiện tại, kể cả khi chỉ gọi workflow.status.

Factory chạy code body thực trong subprocess, đo đầu ra trên ít nhất hai qualification input khác nhau rồi theo dõi hai lượt dùng thường độc lập. TaskDriver giữ graph công việc, suy dependency từ kết quả producer, chạy song song các body độc lập, chờ video/native job hoàn thành và kiểm bytes trước khi dùng lại kết quả. Đổi implementation phụ thuộc, input hoặc artifact làm mất hiệu lực các kết quả liên quan. Plan không được xóa operation bắt buộc đã ghi trong goal.

Producer giữ trạng thái chưa đạt khi QEM không đạt đích tam giác, retarget phải clamp joint hoặc gait không giải được contact. Task không công bố hoàn thành trong các trường hợp này; CLI trả exit 3 và candidate chỉnh sửa được vẫn còn. Resolver áp dụng kiểm units/frame/input/output cho cả core native route.

TaskDriver nhận graph typed từ host đang kết nối và có profile dựng lại từ ảnh. Mục tiêu đa domain được host phân giải thành các producer cùng API. Gói không chứa language model để tự viết body Factory ngoài host đó.

## Hợp đồng CLI và phiên tương tác

- Exit 0: operation thành công, query thành công, hoặc đã nhận một job async được yêu cầu rõ.
- Exit 1: lỗi thực thi hoặc validation.
- Exit 2: đã tạo candidate hoặc kết quả stale. File candidate vẫn được giữ; nó chưa thay bản giao đã được chấp nhận.
- Exit 3: công việc hoặc nghiệm thu chưa hoàn thành, gồm needs_repair, requires_implementation, WAIT_HOST_PULL và task còn việc sau giới hạn bước.

Query status/state/list trả exit 0 khi đọc thành công, kể cả trạng thái được đọc là candidate hay cần sửa. UI dùng cùng phân loại khi nhận kết quả từ tiến trình nền.

Observer/Play thuộc tiến trình StudioService đang giữ phiên. Studio và MCP giữ owner qua nhiều lời gọi; hai tiến trình CLI độc lập không chia sẻ mode hoặc camera tương tác. Native world có world ID, accepted events và checkpoint riêng. Retry session input cùng event ID trả lại kết quả đã chấp nhận, không chạy thêm thao tác native; đổi input của cùng event ID bị phát hiện.

## Bằng chứng và phạm vi của từng kết quả

[coverage.json](../evidence/scope_v050/coverage.json) nối đủ 29 work package và 1.269 requirement đã lập chỉ mục tới implementation, test và report. Bộ kiểm tính toàn vẹn đã xác nhận giữ nguyên 841 step ID, 83 unit, 57 case, cả dependsOn lẫn executionDependsOn, status lịch sử và toàn bộ object hợp đồng case. Các file spec gốc không bị sửa thành bảng tiến độ mới.

[qualification.xml](../evidence/cps_ncl_v050/qualification.xml) ghi 63 phép kiểm đạt trong bộ regression CPS, NCL, EngineHost, Factory, CLI/MCP, TaskDriver, workflow, recording và media của lượt khôi phục. Các ca dùng actual GLB, MCP protocol, CLI process, multi-view object reconstruction, native MP4, Factory subprocess và particle state. [session-retry-tests.xml](../evidence/resume_v050/session-retry-tests.xml) ghi các phép kiểm input retry và isolation của phiên.

[task-recording.xml](../evidence/resume_v050/task-recording.xml) ghi 7 phép kiểm đạt về chuỗi producer, native view và capture. [task-recording-publication.xml](../evidence/resume_v050/task-recording-publication.xml) ghi 4 phép kiểm đạt về GLB/MP4 cùng bytes qua resume, publication retry, giữ nghĩa vụ geometry còn thiếu và vô hiệu evidence bị thay bytes.

[ui-recording-session-tests.xml](../evidence/resume_v050/ui-recording-session-tests.xml) ghi 14 phép kiểm đạt, gồm task chạy ở tiến trình nền, capture cửa sổ Qt thật, encode/decode và final acceptance; GUI timer tiếp tục chạy. [native-shutdown-tests.xml](../evidence/resume_v050/native-shutdown-tests.xml) kiểm owner đã thoát và thả khóa native trước khi đóng manager.

[producer-completion.xml](../evidence/resume_v050/producer-completion.xml) ghi 27 phép kiểm đạt trên actor, geometry, observed motion và world gait. Bốn counterexample trước sửa đều báo completed dù không đạt ràng buộc producer. [typed-instance.xml](../evidence/resume_v050/typed-instance.xml) kiểm typed resolver, field/material binding và frame cửa khi semantic asset chuyển sang project khác; mesh và native collider được chạy lại trên bản sao.

Mỗi report chỉ chứng minh các input, predicate và miền thực thi được ghi trong report đó. Mapping module và số test không được dùng để tuyên bố toàn bộ 841 bước hoặc 57 case gốc đã nghiệm thu. Bộ đóng gói dùng tools/run_v050_checks.py để kiểm candidate đã freeze, so identity trước/sau, thực thi native/model/media và chạy toàn bộ test suite. CPU evidence, GPU hardware evidence, OS input và human review giữ danh tính riêng. Mức tăng tốc 2 đến 3 lần chỉ thuộc một benchmark khi có số đo cùng tiêu chí.

Các kết quả v0.4.0 và hồ sơ governance cũ tiếp tục giữ nhãn lịch sử. Chúng không thay bằng chứng thực thi của candidate v0.5.0.
