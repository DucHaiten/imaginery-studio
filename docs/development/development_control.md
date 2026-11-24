# Kiểm điều phối phát triển

Ngày áp dụng: 24/11/2026. Mục tiêu kế thừa: IS-MASTER-2026-11-22-R1.

## Nguồn để tiếp tục

Đọc AGENTS.md, MASTER_GOAL.md, chính sách nghiệm thu và development_control.json. Chạy `python tools/development_guard.py next` trước khi chọn việc. Kết quả chỉ ra mã việc, nghĩa vụ gốc, điều kiện kết thúc và phần đang chờ. `execution_index.json` tiếp tục giữ lịch sử triển khai; phần hiện hành phải khớp chỉ mục điều phối.

Trước khi thực hiện một đầu việc, chạy `python tools/development_guard.py admit --task MA_VIEC`. Đầu việc phải có tiêu chí gốc, phụ thuộc đã hoàn thành, phạm vi sửa và phép kiểm hữu hạn. Khi chọn nhánh khác pha đang ưu tiên, ghi căn cứ independent_ready_reason theo chính sách cho phép làm nhánh độc lập. Việc hoàn thiện chi tiết không tự nhận ưu tiên chỉ vì nó là việc cuối cùng được làm ở phiên trước.

Một nhiệm vụ mới có thể được bổ sung cùng căn cứ và phụ thuộc; không cần người dùng phê duyệt lại các việc đã nằm trong ủy quyền. Chỉ đạo mới của người dùng được ghi đúng phạm vi, có ngày và nguồn, rồi mới đối chiếu các trường bị tác động. Không sửa hợp đồng lịch sử để làm cho trạng thái hiện hành tự đạt.

## Bằng chứng và điều kiện đóng

Mỗi yêu cầu giữ liên kết tới nội dung nguồn đã ghim. Sáu hành động first_slice và exit P1 phải tồn tại đủ. Mỗi việc đã hoàn thành có bằng chứng được đối chiếu hash, implementation, mã việc được bao phủ và kết quả tại các trường JSON đã khai. Một cờ passed đứng riêng không đủ.

Bằng chứng về ứng dụng dùng `basis_kind=application` và phải khớp implementation hiện hành. Hồ sơ `application_basis` kê các tệp thực tạo ra identity của ứng dụng. Bộ kiểm đọc byte của các tệp kê khai, phát hiện module mới và tính lại identity. Bằng chứng công cụ và đối chiếu tài liệu dùng `basis_kind=inputs` và giữ hash từng đầu vào thực đã dùng. Khi một công cụ kiểm chứng được nâng cấp, `archived_inputs` có thể trỏ bằng chứng cũ đến bản sao đúng byte của công cụ lúc chạy.

Chỉ đóng một yêu cầu khi các phép kiểm của chính yêu cầu đó có bằng chứng hiện hành. Đổi implementation hoặc input liên quan phải xem lại hiệu lực bằng chứng. Các bản ghi lịch sử giữ nguyên hash và phạm vi của chúng; không gán chúng sang phiên bản mới. Chỉ mục hiện hành có thể trỏ tới bản ghi mới giải thích phần còn dùng được và phần cần chạy lại.

Mỗi pha có điều kiện từ kế hoạch gốc và các phép kiểm bắt buộc. Đóng pha cần các phép kiểm trong `executions` nối tới biên bản chạy thật, nằm trong đầu vào đã băm, cùng danh tính ứng dụng và kết quả từng phần đo. Hồ sơ bảo toàn đủ cho phạm vi công việc đã đối chiếu. P1 cần đủ bảy yêu cầu gốc. P2 cần P1 đã xác nhận cùng kết quả hình học, bề mặt, đối chiếu native và bản bàn giao của đồ vật cứng, vải và chân dung, có thử nguyên nhân. Nghiệm thu sản phẩm cần toàn bộ điều kiện áp dụng. Review hình ảnh dùng nhận xét thực của reviewer trên ảnh có danh tính xác nhận.

## Nợ kỹ thuật và phụ thuộc

Mỗi khoản nợ trong `technical_debt` gắn pha, tệp và trường chứa phát hiện, đầu việc xử lý, phép kiểm đóng và công việc lệ thuộc. Thêm khoản nợ khi phát hiện sai lệch source, producer, consumer hoặc khoảng trống nghiệm thu có thể truyền sang pha sau. Một khoản đang mở giữ pha và các việc lệ thuộc ở trạng thái chờ. Đổi trạng thái sang `resolved` sau khi đầu việc xử lý hoàn thành với biên bản consumer cùng implementation. `requires_phase_exits` dùng cho việc thật sự đọc kết quả đã nghiệm thu của một pha. Nhánh có đầu vào và phụ thuộc độc lập tiếp tục đi qua `admit`.

## Kiểm trước xuất bản

Chạy `python tools/development_guard.py check --base COMMIT_GOC` trên checkout Git thực. Phép kiểm đối chiếu diff với phạm vi những việc hoàn thành trong `publication.completed_tasks`, đồng thời so danh sách nợ với cây cha để giữ lại phát hiện, phép kiểm gốc và các phụ thuộc đã ghi. `selected_next` ghi việc sẽ làm tiếp.

Với workspace chỉ có một phần nguồn, `check --changed-paths TEP_JSON` nhận danh sách thay đổi được tính từ cây Git đầy đủ đã xác minh. Báo cáo phải ghi rõ dùng danh sách cung cấp, không gọi đó là diff Git trực tiếp. Việc xuất bản vẫn ghép thay đổi vào đúng cây cha, kiểm HEAD và cập nhật nhánh bằng expected_sha, không suy ra file bị xóa từ những gì chưa tải về máy.

Workflow Development continuation guard chạy trên push và pull request, kiểm bộ quy tắc, ca thử và diff giữa các commit. Workflow chỉ checkout các tệp điều phối và bằng chứng cần đọc, giữ kho render lớn ở ngoài working tree. Một kết quả CI không đạt là lỗi phải xử lý trước khi tiếp tục hoặc công bố mốc đã kiểm.

## Phạm vi cơ chế

Đây là bộ kiểm điều phối repo, dùng cùng nguyên tắc nghĩa vụ, phụ thuộc và bằng chứng với cơ chế kiểm bên trong Studio. Nó chưa biến CPS/NCL thành tác nhân tự điều khiển việc phát triển repo. Nó phát hiện thiếu liên kết, dữ liệu sai, tuyên bố đóng không đủ bằng chứng và sửa ngoài phạm vi đã khai. Tính phù hợp về nội dung và chất lượng cảm nhận vẫn cần review có căn cứ.

Identity ứng dụng được tính lại từ danh mục implementation đã đo. Khai đủ phụ thuộc native và cung cấp biên bản đo đúng build vẫn là nghĩa vụ của công việc tạo bằng chứng, theo hợp đồng producer và consumer của Studio.

Bộ kiểm CI không tự thiết lập branch protection và không ngăn một người cố ý bỏ qua công cụ. Quy trình khởi động trong AGENTS.md và kết quả CI tạo điểm kiểm chung cho các phiên tiếp tục.

[Đối chiếu P1 và quyết định hiện hành](p1_exit_reconciliation_2026_11_24.md).
