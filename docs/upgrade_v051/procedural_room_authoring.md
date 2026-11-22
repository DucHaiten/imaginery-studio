# Dựng phòng liên tục bằng source chỉnh sửa được

## Vị trí và trạng thái của đợt triển khai

Đợt này bổ sung một cơ chế thuộc P1 của mục tiêu IS-MASTER-2026-11-22-R1: dựng một phần cảnh, quan sát và sửa chính geometry đang dùng, rồi để công đoạn sau nhận phần đã sửa. Producer procedural đã nối vào AuthoringSession, Service, CLI, MCP và đường production của TaskDriver. Recipe room cùng biến thể desk dùng chung bộ dựng và cùng source dự án.

Lượt kiểm cuối có 302 ca đạt trên Linux CPU, không lỗi hoặc bỏ qua. Native attempt B đã đi qua ba chunk, sửa và mở lại phiên, GLB consumer độc lập, gói dự án chuyển thư mục và render lại. Bản sao portable cũng đã qua ba đường capsule và hai góc native. Đây là kết quả của cơ chế đã khai báo; toàn bộ P1 và chất lượng thành phẩm vẫn chưa được nghiệm thu.

Các mục tiêu, criteria, gate và điều kiện kiểm cuối kế thừa vẫn giữ hiệu lực. Các số 165 ca của đợt continuous authoring và 242 ca của đợt spatial authoring là kết quả lịch sử của hai đợt đó. Chúng không được đổi tên thành kết quả của đợt room.

## Đường gọi công khai

Service là đường thực thi chung. CLI và MCP chuyển cùng operation và arguments vào đường này.

- `authoring.create`: đặt `producer` là `procedural`, `producer_args.recipe` là `room`, cùng `base_revision` hiện tại và một `action_id`. Có thể đặt `producer_args.prefix` để tạo namespace riêng. Phiên nhận ownership, danh sách chunk và quan hệ mặc định từ plan đã kiểm. Lúc tạo phiên, stage là `planned`; chưa sinh một cảnh phụ ngoài source.
- `authoring.advance`: chạy một chunk đang cần thực hiện. Lệnh dùng `session_id`, `base_revision`, `expected_checkpoint` và `action_id`. Chunk đầu tạo geometry để quan sát. Khi đã có geometry, một observation và quyết định `advance` còn hiệu lực của host cho phép đi thêm một chunk.
- `authoring.read`: đọc checkpoint, stage, các chunk còn cần chạy, các chunk được dùng lại, spatial report và trang geometry. Việc đọc không chạy producer.
- `authoring.edit` và `authoring.step`: dùng source patches, geometry edits hoặc brush hiện có. `authoring.step` giữ edit và native observation như hai thao tác con có thể phục hồi. Một chỉnh sửa làm đổi đầu vào đã khai báo sẽ đánh dấu các chunk liên quan cần chạy lại.
- `authoring.observe` và `authoring.review`: giữ ảnh native đúng checkpoint và nhận quyết định của host đã xem ảnh. Hoàn tất một chunk không tự tạo nhận xét trực quan.
- `authoring.pause`: dừng việc cho chạy chunk tiếp theo tại checkpoint đã công bố, giữ source, lịch sử và lý do tạm dừng. Đây là ranh giới checkpoint; lệnh không ngắt một vòng tính đang chạy bên trong solver.
- `authoring.continue`: bỏ trạng thái tạm dừng. Lệnh này không tự chạy chunk và không thay thế observation hoặc review đang cần.
- `authoring.inspect`: kiểm producer receipt, trạng thái hoàn tất, source hiện tại khớp checkpoint, trạng thái pause và các quan hệ đã giữ. `PASS` của lệnh chỉ xác nhận các điều kiện này; `goal_status` vẫn là `not_assessed`.

`authoring.produce` nhận `producer` là `procedural` và một `producer_args` chứa recipe. Đường này tạo hoặc mở lại phiên production đã nhận, thực hiện blockout đầu nếu chưa có geometry và được phép chạy, rồi trả `waiting_host` khi cần quan sát hoặc quyết định. `authoring.resume` nhận `session_id` để tiếp tục đúng phiên đó; nó chỉ advance nếu phiên hiện tại cho phép.

Để dùng đường task thông thường, `task.create` nhận `intent`, `profile` là `procedural`, và recipe parameters trong `args`. Ví dụ cấu hình trường gồm `args.recipe` là `room`, `args.prefix` là `study`; thêm `args.variant` là `desk` để dùng bố trí bàn khác. `task.run` nhận `task_id` của task đã tạo. Profile tạo hợp đồng production có các kiểm geometry chỉnh sửa được, closure của phiên và quan hệ, material, native views, visual review, consumer GLB và portable project. Yêu cầu ghi quá trình hoặc visual requirements của goal tiếp tục được mang vào hợp đồng.

Mã đường gọi: [AuthoringSession](../../app/imaginery/authoring_session.py), [production adapter](../../app/imaginery/authoring_production.py), [task profiles](../../app/imaginery/capabilities.py), [production contract](../../app/imaginery/production_plan.py), [schema công khai](../../app/imaginery/tool_schemas_v050.py).

## Recipe room và desk

Recipe nhận tham số theo mét và độ cho kích thước phòng, độ dày tường và sàn, cửa, bàn, ghế, đèn và rèm. Bàn, ghế, đèn, rèm và toàn phòng có pose khai báo được. `variant` chọn bộ tham số ban đầu room hoặc desk; cả hai đi qua cùng các hàm dựng. `prefix` khác cho phép thêm một instance vào dự án đang có mà không dùng lại ID của instance trước.

Ba chunk có ID ổn định theo prefix:

- `blockout`: tạo sàn, bốn tường, lỗ cửa và cửa sổ bằng compiler Ink, bệ cửa sổ thật, lá cửa có pivot bản lề, mặt bàn, mặt ghế, chân đế đèn, rèm thô và thanh đỡ. Lỗ cửa là phần rỗng trong geometry tường. Bệ cửa sổ và rèm cùng có mặt ở checkpoint đầu để đo quan hệ giữa chúng. Các mesh để sửa đã là file PLY thực được native renderer và bước sau sử dụng.
- `structure`: thêm khung cửa, bản lề, chân và giằng bàn, chân và lưng ghế, thân và chụp đèn, giá thanh rèm; cập nhật bệ theo opening nguồn hiện tại khi cần. Kích thước các phần phụ thuộc được lấy từ geometry và pose nguồn hiện tại. Khung cửa dùng opening binding hiện có; lá cửa giữ pivot riêng để quay được. Giá thanh rèm nối rod với mặt trong của tường theo transform thực, với đầu gắn vào tường 3 mm.
- `detail`: thêm tay nắm, ngăn kéo, tay kéo và bóng đèn; tăng chi tiết rèm từ lưới 12 × 16 ô sang 48 × 64 ô. Mỗi bề mặt rèm có mặt trước, mặt sau và các mặt nối biên, tạo volume có độ dày. Mép trên có thanh đỡ thực.

Với prefix mặc định room, các đối tượng chính là `room-table-top`, `room-chair-seat`, `room-door-leaf` và `room-curtain`. Part ID tương ứng là `table_top`, `chair_seat`, `door_leaf` và `curtain`. ID của entity và part giữ nguyên qua các chunk. Đèn do recipe tạo có ID `room-lamp-light` và nằm trong ownership đã khai báo của phiên.

Mặt bàn, mặt ghế và lá cửa đã sửa giữ nguyên geometry của chúng khi các chunk sau bổ sung chi tiết. Rèm lưu baseline NPZ và correspondence: displacement trên lưới thô được nội suy sang các điểm mới, còn mọi mẫu cũ được đặt đúng vào đỉnh tương ứng. Khi rèm đã ở lưới chi tiết, chạy lại detail giữ geometry đã chỉnh ở mức đó. Thay topology hoặc thay UV ngoài correspondence hiện có cần adapter riêng và được báo lỗi thay vì phục hồi mesh cũ.

Mã recipe và phép kiểm geometry: [room_authoring.py](../../app/imaginery/room_authoring.py), [test_room_authoring_v051.py](../../tests/test_room_authoring_v051.py).

## Source, phạm vi ghi và tính lại phần phụ thuộc

AuthoringSession là nơi công bố source qua transaction hiện có. Coordinator procedural giữ plan, receipt và checkpoint; nó không sở hữu một bản cảnh riêng. Mỗi lần execute nhận source hiện tại, bao gồm các chỉnh sửa đã được công bố.

Plan khai báo entity IDs, light IDs, từng chunk, thứ tự phụ thuộc, trường nguồn đọc, entity được ghi và light được ghi. Coordinator kiểm các tập ghi này trước khi công bố. Một producer không được thêm đối tượng ngoài ownership đã giữ. Guard hiện có tiếp tục bảo vệ goal, criteria, các trường được bảo vệ và đối tượng ngoài phạm vi, kể cả chuyển động gián tiếp do parent.

Dấu vân tay đầu vào gồm các trường đã khai báo cùng hash byte của file mà chúng tham chiếu. Dấu vân tay dependency dùng receipt của chunk trước. Các lý do `not_built`, `input_changed`, `dependency_changed` và `dependency_dirty` được đọc lại cùng danh sách chunk. Sau một edit, coordinator reconcile với source đã sửa; một producer trước đó đã complete có thể trở lại trạng thái còn chunk cần chạy.

Camera, material hoặc đối tượng không nằm trong reads của một chunk không tự buộc chunk geometry đó chạy lại. Những thay đổi này vẫn có thể làm mất hiệu lực observation hoặc kiểm cuối theo dependency của chúng. Cơ chế này dựa trên reads do adapter khai báo; nó chưa tự suy ra mọi quan hệ phụ thuộc trong cảnh hoặc trong một solver bất kỳ.

File PLY và baseline NPZ có identity theo nội dung và được tham chiếu trong source. Cơ chế giữ dependency hiện có đưa các byte này vào checkpoint và gói dự án. Việc giữ các file cần thiết và việc phục hồi toàn bộ một phiên đang chạy sau khi di chuyển là hai điều kiện kiểm riêng.

Mã coordinator và giữ byte: [procedural_progress.py](../../app/imaginery/procedural_progress.py), [provenance.py](../../app/imaginery/provenance.py).

## Khoảng mở cửa và quan hệ được khai báo

Plan room/desk mặc định giữ hai quan hệ từ geometry có thật trong blockout. Quan hệ `swept_clearance` giữa lá cửa và mặt bàn yêu cầu khoảng cách tối thiểu 10 mm trong cung quay 95 độ, với bước góc tối đa 10 độ và ngân sách 256 phép đo. Quan hệ `clearance` giữa rèm và bệ cửa sổ yêu cầu khoảng hở tối thiểu 10 mm và kiểm giao cắt, containment của hai khối. Giá treo rèm mặc định cách mặt trong tường 220 mm; khoảng hở cuối vẫn được đo từ mesh đã tạo. Đây là điều kiện cụ thể của recipe, không thay ngưỡng của một yêu cầu sản phẩm đã có.

Pivot được khai báo trong tọa độ cục bộ của entity và chuyển qua transform hiện tại. Trục quay được khai báo theo thế giới. Các góc là độ lệch so với pose nguồn hiện tại. Geometry được chọn quay cứng trong phép đo, còn endpoint kia đứng yên. Entity con không tự trở thành một phần của endpoint; nếu cần đo chúng phải có selector hoặc quan hệ thích hợp.

Mỗi khoảng góc đạt phải có phép đo khoảng cách geometry native tại trung điểm và giới hạn dịch chuyển bao phủ mọi vị trí trong khoảng. Khi khoảng chưa đủ điều kiện, phép đo chia nhỏ nó trong ngân sách. Va chạm được giữ cùng góc làm chứng. Thiếu ngân sách hoặc sai số sát ngưỡng cho kết quả `unknown`, không công bố một khoảng đã đạt từ vài pose rời rạc. Phân hoạch ban đầu vượt ngân sách được trả về trước khi cấp phát danh sách khoảng lớn.

Các quan hệ vẫn được giới hạn vào endpoints, ancestry và binding mà chúng dùng. Endpoints chưa được producer tạo chỉ được deferred theo ownership tường minh tại trạng thái planned phù hợp. Part bị thiếu trên entity đã có là lỗi chọn geometry. Sau khi đã có geometry, rule phải được đo trên source hiện tại trước khi công bố candidate.

Quan hệ giữ nguyên từ lúc tạo phiên; một edit không được giảm ngưỡng hoặc thay danh sách rule để tự vượt kiểm. Thay camera, material hoặc geometry không liên quan có thể dùng lại một kết quả đo khi dấu vân tay endpoints, rule và implementation còn nguyên. `unknown` được thử đo lại.

Phép đo này phục vụ quay cứng của geometry hiện tại. Rig đang biến dạng, clip đang chạy, cloth đang mô phỏng, contact động và quan hệ với toàn bộ cảnh cần hợp đồng và consumer tương ứng của chúng. Các kiểm clearance và surface gap đã có tiếp tục giữ đúng ý nghĩa riêng.

Mã và phép kiểm: [authoring_sweep.py](../../app/imaginery/authoring_sweep.py), [authoring_relations.py](../../app/imaginery/authoring_relations.py), [test_authoring_sweep_v051.py](../../tests/test_authoring_sweep_v051.py).

## Gián đoạn, replay và kiểm hoàn tất

Các thao tác thay đổi phiên dùng revision, checkpoint và action ID. Pause giữ checkpoint. Mở lại bằng process khác đọc trạng thái đã giữ. Replay của action đã công bố trả lại kết quả của action đó; nó không lặp displacement hoặc sinh thêm cùng đối tượng. Một chunk thất bại giữ source và checkpoint đã công bố trước đó, đồng thời lưu failure receipt.

Điều kiện `producer_complete` chỉ nói rằng producer không còn chunk cần thực hiện theo plan và dependency hiện tại. `authoring.inspect` kiểm thêm receipt hiện hành, source basis, pause và spatial report. Nó không phát quyết định về mức giống ảnh, chất lượng bề mặt hay hình ảnh cuối.

Profile procedural giữ các kiểm native views, visual reviews, GLB consumer và portable project trong đường production thông thường. Một observation ở giữa quá trình không thay bộ views của kiểm cuối. Fixture review trong một test điều phối chỉ cho phép kiểm luồng trạng thái; nhận xét của host đã xem ảnh native được giữ riêng trong qualification.

## Bằng chứng của đợt này

Bộ hồi quy cuối có 302/302 ca đạt trong 320,210 giây, gồm 242 ca kế thừa và 60 ca mới. Mã ứng dụng và mã của 22 module kiểm giữ nguyên trong lượt chạy. Các số này chỉ mô tả bộ kiểm của phần đang được mở rộng. [Bản ghi lỗi lần A](../../evidence/continuous_room_v051/native_probe/observed-defects.json) giữ các ảnh có bệ cửa sổ xuyên rèm, phép đo xác nhận giao cắt và lỗi compiler khi mở lại một cache không đầy đủ trong bản portable. Các ảnh, log và kết quả lần A giữ nguyên; lần B có thư mục riêng.

- [Bản tổng hợp regression cuối](../../evidence/continuous_room_v051/final_validation/summary.json): dùng để ghi đúng danh sách ca, kết quả, runtime và identity của source đã kiểm. Không cộng lại các lần chạy lặp như các ca khác nhau.
- [Đích bản tổng hợp native audit lần B](../../evidence/continuous_room_v051/native_probe_attempt_b/audit-summary.json): dùng để ghi các phép đo của chính cảnh đã quan sát, chỉnh, dựng tiếp và đưa qua consumer sau sửa lỗi.
- [Probe có thể chạy lại](../../tools/qualify_room_authoring_v051.py): các pha create, edit, pause, reopen, review, advance, audit và portable-reopen giữ receipt riêng. Pha review nhận nhận xét thực của host; probe không tự tạo phán đoán về hình ảnh.
- [Kiểm coordinator](../../tests/test_procedural_authoring_v051.py), [kiểm room qua public routes](../../tests/test_continuous_room_routes_v051.py) và [kiểm geometry recipe](../../tests/test_room_authoring_v051.py) tách phép kiểm điều phối khỏi bằng chứng native và tiêu chuẩn sản phẩm.

Lượt native B nâng một góc bàn 40 mm tại ba đỉnh trùng vị trí do seam UV; 21 đỉnh còn lại, faces và UV giữ nguyên. Byte của lưới đã sửa được giữ qua structure/detail và mở lại tiến trình. Đổi material, light và camera dùng lại hình học cùng hai phép đo quan hệ. Edit làm bàn vướng cửa bị từ chối tại góc làm chứng 14,25 độ mà không đổi source hoặc tạo render.

Ảnh lần A đã chỉ ra rèm xuyên bệ cửa sổ. Phép đo riêng xác nhận surface intersection và solid overlap. Recipe hiện giữ khoảng hở tối thiểu 10 mm từ blockout, đưa rèm ra trước và kéo dài giá đỡ theo tường. Khoảng hở đo ở detail lần B là 49,481 mm. Lượt A còn phát hiện lỗi cache partial khi mở gói; compiler đã được sửa và hai regression của lỗi này nằm trong bộ 302 ca.

Consumer độc lập đọc GLB có 37 mesh; phần bàn khớp 24 đỉnh, 12 tam giác, faces và UV. Sai khác vị trí thế giới lớn nhất là 39,984 nm trong ngưỡng 2 µm; một bản thử bị sửa sai 10 mm đã bị phát hiện. Gói portable giữ 57 dependency files, được mở và render bằng interpreter mới. Kết quả này xác nhận cảnh portable, chưa xác nhận di chuyển một authoring session đang hoạt động.

[Space consumer](../../evidence/continuous_room_v051/space_probe/space-summary.json) kiểm capsule bán kính 200 mm, cao 1,7 m, bước tối đa 20 mm: cửa đóng chặn, cửa mở 95 độ cho đi hết 1,55 m, tường chặn đường cắt tường. Đủ 37 collider parts được sử dụng. Đây là ba đường lấy mẫu hữu hạn, chưa phải chứng nhận chuyển động capsule liên tục hoặc navmesh.

[Chỉ mục bằng chứng](../../evidence/continuous_room_v051/README.md) giữ phạm vi các trạng thái accepted, ảnh native, lượt lỗi và archive phục hồi dữ liệu. Goal generic của probe chỉ có bốn criteria đo tự động. Trạng thái accepted của goal đó không thay hai final visual reviews mà profile task procedural vẫn yêu cầu. Session B còn needs_review và goal_status=not_assessed.

## Phần còn ngoài kết quả cơ chế này

Cơ chế đã có một adapter room thực cùng biến thể desk. Việc đưa producer tái tạo ảnh khác, rig, vật liệu động, chuyển động hoặc các công cụ khác vào cùng vòng chunk còn cần dữ liệu trung gian và dependency của từng producer. Pause hiện tại ở ranh giới checkpoint, chưa phải điều khiển từng vòng lặp bên trong mọi thuật toán.

Chẩn đoán nguyên nhân lỗi hình học, vật liệu và ánh sáng bằng các phép thử đối chứng; tự rút công cụ sửa dùng lại từ kinh nghiệm; bảo toàn chi tiết ở mọi mức toàn thân và cảnh rộng; và các yêu cầu còn lại của IS-MASTER-2026-11-22-R1 vẫn nằm trong mục tiêu tổng thể. Một room recipe hoàn tất không thay các điều kiện này.

Đợt này không xác nhận chất lượng chân dung cuối, không thay benchmark v0.3 trước đó, và không đóng toàn bộ hợp đồng phát hành v0.5.1. Kết quả Windows, GPU vật lý, tốc độ sản xuất và chất lượng thành phẩm chỉ được ghi khi có phép kiểm tương ứng. Bằng chứng lịch sử của chân dung và ghế tiếp tục giữ nguyên trong [continuous authoring](continuous_authoring.md) và [spatial authoring](spatial_authoring.md).
