# Hợp đồng quy trình Studio v0.4.0

## Nguồn và trách nhiệm

ProjectStore tiếp tục là nơi sở hữu source, revision và undo/redo. workflow trong source chứa goal, criteria, CPS repair và accepted NCL state. Không có một scene store thứ hai để model sửa song song. Receipt dưới history/workflow là dữ liệu dẫn xuất từ source và phép kiểm đã chạy.

Các thao tác nhẹ như đọc cảnh, selection và lưu bản nháp không render lại toàn bộ. Mutation kiểm cấu trúc và repair scope trong giao dịch. Compute kiểm dependency và compatibility phù hợp. Xuất cuối kiểm tiêu chí bắt buộc, identity của candidate và dữ liệu hiện tại trước khi công bố.

## Mục tiêu tác vụ

workflow.configure nhận goal, criteria, cps và tùy chọn new_goal. goal.intent giữ văn bản yêu cầu. Các profile hiện có là generic, asset và reference_asset. Asset tạo bộ camera bao quanh mặc định; goal.views có thể khai báo camera và thời điểm riêng. required_parts giữ ID đối tượng hoặc part cần có. Tiêu chí bổ sung phải có id, kind và required.

Ba tiêu chí native source.structure, source.dependencies và source.geometry luôn được giữ. Tiêu chí bắt buộc đã có không được đổi thành optional trong cùng goal. Đổi mục tiêu là thao tác rõ ràng bằng new_goal, không tự thay vì cảnh hiện tại thiếu chức năng.

Các kind hiện được hiểu gồm structure, dependencies, geometry, parts, views, temporal, likeness, recording, ncl và custom. Provider còn thiếu tạo UNKNOWN cùng lý do. required là phép AND: tất cả tiêu chí bắt buộc phải PASS. Optional UNKNOWN được ghi nhưng không tự chặn xuất.

workflow.check mặc định tạo những native observation còn thiếu rồi đo. workflow.status đọc trạng thái và kiểm lại identity. Render frame thành công chỉ nói producer đã tạo được frame, không nói goal đã được chấp nhận.

## Quan sát theo không gian và thời gian

Bộ view mặc định bao gồm trước, sau, trái, phải, trên, dưới và ba phần tư. Camera được tính từ bounds thế giới của các phần có hiệu lực. Mỗi bằng chứng phải gắn native job, camera, nguồn nội dung, identity triển khai và hash file output. Ảnh có tồn tại nhưng khác dữ liệu, khác camera, bị sửa bytes hoặc không có producer record phù hợp không được nhận.

Coverage này chứng minh các camera đã được render. Nó không chứng minh mọi điểm bề mặt được nhìn thấy, không đo likeness và không cho model tự ghi PASS về vẻ ngoài. Reference_asset giữ yêu cầu likeness ở UNKNOWN cho đến khi có evaluator đúng loại.

Temporal evidence phải đến từ media producer và giải mã thực, không lấy observed_intervals do caller tự viết làm chứng cứ. Session recording yêu cầu provider riêng; khi chưa có receipt hợp lệ, yêu cầu record_process vẫn chưa hoàn thành.

## Sửa có phạm vi

repair.begin bắt buộc expected_revision và contract. Contract chứa allowed_targets, với mỗi target là danh sách field path được phép đổi, cùng protected_targets. Target entity và light dùng ID hiện có; material dùng tiền tố material:, còn camera, environment và timeline có target riêng.

Mọi mutation thông thường và source.replace từ recipe đều phải qua cùng phép so before/after. Sửa đúng target nhưng vượt field vẫn bị từ chối. Bản sửa gắn revision hiện tại; một giao dịch hợp lệ tiến expected_revision lên bước kế tiếp và ghi các field thực sự đã đổi. repair.end đóng hợp đồng ở revision được xác nhận.

Đây là kiểm phạm vi bằng source diff. Nó không tự nhận rằng một chỉnh sửa vật liệu chắc chắn làm hình ảnh tốt hơn. Effect report liệt kê domain bị ảnh hưởng để các consumer dùng khi kiểm lại; full dependency fingerprint vẫn là điều kiện cuối.

## Dependency và tái lập

source_basis kết hợp source, byte của dependency đã khai báo và identity triển khai. Selection không làm đổi revision hoặc identity cảnh. Các file glTF buffer/image, OBJ/MTL, import record và recipe input được đi theo quan hệ dependency thực. Thiếu file đã khai báo là lỗi, không được bỏ qua để tạo ZIP thiếu tài nguyên.

Job giữ closure đầu vào trước compile và closure đã compile trước render. Current/stale không chỉ so revision. Sửa file texture ở cùng đường dẫn và cùng revision vẫn thay basis. Receipt cũ không trở lại hợp lệ chỉ bằng cách đổi một nhãn trong source.

Recipe chạy trên phần dữ liệu riêng của lượt thực thi, giữ script và input khai báo, rồi công bố output bằng đường dẫn theo nội dung trước khi commit. Runner từ chối commit khi quan sát được Python đọc file ngoài closure đã khai báo. Recipe Python vẫn là chương trình Python tùy ý; các đường đọc trong thư viện native, mạng và môi trường chưa có chứng minh closure. Record ghi phạm vi đó, không gọi nó là sandbox hoặc hermetic execution.

## Xuất và tiêu thụ

export.glb nhận export_mode source, animated hoặc static_snapshot; time xác định pose cho static_snapshot. Nếu binding imported clip đã bị retime, đường mặc định chuyển sang kiểm animated để không xuất thư viện nguồn và bỏ lịch đã sửa. require_material_fidelity yêu cầu không còn material semantic loss được phát hiện.

GLB và project ZIP được tạo tại candidate path, kiểm bằng consumer phù hợp, rồi mới được chuyển sang requested_path khi acceptance đạt và input basis còn hiện tại. Kết quả trả path là file thực người dùng có thể mở, requested_path là đích đã yêu cầu, status và acceptance là trạng thái goal.

Video có cả trạng thái producer và goal. Decode đủ khung hình, kích thước và FPS là điều kiện media; các yêu cầu như bộ phận, quan sát hoặc recording vẫn được đánh giá riêng. Khi goal chưa đạt, bản candidate cùng receipt được giữ để xem và sửa tiếp.

## CPS và NCL

CPS trong bản này cung cấp hợp đồng goal, repair scope, effect và evidence. MCP initialize mô tả cách host khai goal một lần và dùng các route chung. Host không cần tự nhớ gọi compile, bake hoặc validator nội bộ trước mỗi export. Host vẫn chịu phần hiểu yêu cầu và suy luận sáng tạo; chưa có toàn bộ CPS execution kernel trong Studio.

ncl.commit nhận event_id, expected_version, kind, delta và branch tùy chọn. subjective còn cần actor_id và có thể giữ stimulus_refs. NCL không chấp nhận physical outcome như một event do text tự khẳng định. ncl.branch nhận name, parent, expected_version và activate; nhánh lưu version và digest của parent tại thời điểm tạo. ncl.replay đọc branch và giảm accepted deltas tất định, không gọi model.

HMAC của receipt giúp phát hiện sửa nhầm record cục bộ. Nó không phải ranh giới chống người sở hữu filesystem hoặc một Python recipe có quyền đọc cùng dữ liệu. Quyền tác vụ và kiểm source vẫn do host cùng ứng dụng đang chạy quản lý.

## Qualification và phạm vi thiết kế

Các test phải chứng minh predicate bằng dữ liệu thật: source thay đổi, file bytes thay đổi, asset được xuất và đọc lại, native frame có hash, video được decode, source revision cũ vẫn dùng đúng dữ liệu cũ. Test cấu trúc và test mô phỏng thiết bị được ghi riêng với lượt native chạy thực.

Bản kế hoạch toàn Studio giữ 841 bước, 83 unit, 57 case và 48 mục audit. v0.4.0 triển khai phần cơ sở nguồn, job, producer và acceptance có kiểm chạy trong đợt này. Nó không thay hoặc xóa các prerequisite chưa hoàn thành của thiết kế lớn.
