# Kiểm điều phối phát triển

Ngày áp dụng: 24/11/2026. Mục tiêu kế thừa: IS-MASTER-2026-11-22-R1.

## Nguồn để tiếp tục

Đọc AGENTS.md, MASTER_GOAL.md, chính sách nghiệm thu và development_control.json. Chạy `python tools/development_guard.py next` trước khi chọn việc. Kết quả chỉ ra mã việc, nghĩa vụ gốc, điều kiện kết thúc và phần đang chờ. `execution_index.json` tiếp tục giữ lịch sử triển khai; phần hiện hành phải khớp chỉ mục điều phối.

Trước khi thực hiện một đầu việc, chạy `python tools/development_guard.py admit --task MA_VIEC`. Đầu việc phải có tiêu chí gốc, phụ thuộc đã hoàn thành, phạm vi sửa và phép kiểm hữu hạn. Khi chọn nhánh khác pha đang ưu tiên, ghi căn cứ independent_ready_reason theo chính sách cho phép làm nhánh độc lập. Việc hoàn thiện chi tiết không tự nhận ưu tiên chỉ vì nó là việc cuối cùng được làm ở phiên trước.

Một nhiệm vụ mới có thể được bổ sung cùng căn cứ và phụ thuộc; không cần người dùng phê duyệt lại các việc đã nằm trong ủy quyền. Chỉ đạo mới của người dùng được ghi đúng phạm vi, có ngày và nguồn, rồi mới đối chiếu các trường bị tác động. Không sửa hợp đồng lịch sử để làm cho trạng thái hiện hành tự đạt.

## Bằng chứng và điều kiện đóng

Mỗi yêu cầu giữ liên kết tới nội dung nguồn đã ghim. Sáu hành động first_slice và exit P1 phải tồn tại đủ. Mỗi việc đã hoàn thành có bằng chứng được đối chiếu hash, implementation, mã việc được bao phủ và kết quả tại các trường JSON đã khai. Một cờ passed đứng riêng không đủ.

Bằng chứng về ứng dụng dùng basis_kind=application và phải khớp implementation hiện hành. Bằng chứng về công cụ điều phối hoặc đối chiếu tài liệu dùng basis_kind=inputs: giữ implementation quan sát lúc lập bản ghi và đối chiếu byte của từng đầu vào thực đã dùng. Thay đổi ứng dụng không liên quan không buộc chạy lại review tài liệu; thay một đầu vào đã khai vẫn làm kiểm tra tương ứng không đạt. Chỉ bằng chứng application hiện hành mới đóng tiêu chí của pha sản phẩm.

Chỉ đóng một yêu cầu khi các phép kiểm của chính yêu cầu đó có bằng chứng hiện hành. Đổi implementation hoặc input liên quan phải xem lại hiệu lực bằng chứng. Các bản ghi lịch sử giữ nguyên hash và phạm vi của chúng; không gán chúng sang phiên bản mới. Chỉ mục hiện hành có thể trỏ tới bản ghi mới giải thích phần còn dùng được và phần cần chạy lại.

P1 chỉ hoàn tất khi bảy yêu cầu P1 đã đóng. Full P2 và nghiệm thu sản phẩm có yêu cầu riêng. Số test hoặc số file được xuất không thay cho điều kiện đóng. Bộ kiểm đọc bằng chứng và tính tính nhất quán của các tuyên bố; người hoặc AI review vẫn phải thực sự xem đầu ra khi hợp đồng yêu cầu.

## Kiểm trước xuất bản

Chạy `python tools/development_guard.py check --base COMMIT_GOC` trên checkout Git thực. Phép kiểm so diff thật, gồm file thêm, sửa, xóa hoặc đổi tên, với phạm vi những việc hoàn thành trong publication.completed_tasks. selected_next là việc sẽ làm tiếp, được giữ riêng với công việc vừa xuất bản.

Với workspace chỉ có một phần nguồn, `check --changed-paths TEP_JSON` nhận danh sách thay đổi được tính từ cây Git đầy đủ đã xác minh. Báo cáo phải ghi rõ dùng danh sách cung cấp, không gọi đó là diff Git trực tiếp. Việc xuất bản vẫn ghép thay đổi vào đúng cây cha, kiểm HEAD và cập nhật nhánh bằng expected_sha, không suy ra file bị xóa từ những gì chưa tải về máy.

Workflow Development continuation guard chạy trên push và pull request, kiểm bộ quy tắc, ca thử và diff giữa các commit. Workflow chỉ checkout các tệp điều phối và bằng chứng cần đọc, giữ kho render lớn ở ngoài working tree. Một kết quả CI không đạt là lỗi phải xử lý trước khi tiếp tục hoặc công bố mốc đã kiểm.

## Phạm vi cơ chế

Đây là bộ kiểm điều phối repo, dùng cùng nguyên tắc nghĩa vụ, phụ thuộc và bằng chứng với cơ chế kiểm bên trong Studio. Nó chưa biến CPS/NCL thành tác nhân tự điều khiển việc phát triển repo. Nó phát hiện thiếu liên kết, dữ liệu sai, tuyên bố đóng không đủ bằng chứng và sửa ngoài phạm vi đã khai. Tính phù hợp về nội dung và chất lượng cảm nhận vẫn cần review có căn cứ.

Identity ứng dụng được đối chiếu giữa phiên bản và chỉ mục; bộ kiểm này không tự dựng lại hash từ toàn bộ ứng dụng. Hash từng input đã khai được kiểm trực tiếp. Khai đủ input liên quan và đo đúng implementation vẫn là nghĩa vụ của công việc tạo bằng chứng, như hợp đồng producer hiện có trong Studio.

Bộ kiểm CI không tự thiết lập branch protection và không ngăn một người cố ý bỏ qua công cụ. Quy trình khởi động trong AGENTS.md và kết quả CI tạo điểm kiểm chung cho các phiên tiếp tục.

[Đối chiếu P1 và quyết định hiện hành](p1_exit_reconciliation_2026_11_24.md).
