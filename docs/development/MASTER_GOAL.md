# Mục tiêu và trách nhiệm bảo trì Imaginery Studio

Mã mục tiêu: IS-MASTER-2026-11-22-R1. Ngày xác nhận: 22/11/2026.

## Mục tiêu dài hạn

Imaginery là một Studio dành cho AI trực tiếp vận hành để nhận yêu cầu, tạo, quan sát, chỉnh sửa và hoàn thành tài sản 3D, đồ vật, căn phòng, thế giới, người và sinh vật, chuyển động, phim và sản phẩm tương tác trên cùng nguồn dự án. Người dùng giao mục tiêu và phản hồi; AI có các công cụ để thực hiện toàn bộ quy trình. Mục tiêu sản phẩm là thay thế các công việc hiện cần Blender, Unity và Unreal, với chất lượng và năng lực được chứng minh qua đầu ra thực. Chân dung từ ảnh là một bài kiểm trong phạm vi đó.

Một lượt làm phải giữ được cảnh và tiến trình: dựng đến checkpoint có nghĩa, xem đầu ra thật, nhận ra sai lệch, thử để xác định nguyên nhân, sửa phần liên quan, kiểm quan hệ không gian và tiếp tục từ phần đã sửa. Chỉnh sửa thủ công và phần không bị ảnh hưởng phải được giữ. Các thao tác lặp lại phải trở thành công cụ hoặc recipe dùng lại qua đường gọi thông thường của Studio.

Cấu trúc và chi tiết được dựng theo loại đối tượng. Khối, trục đo, bề dày, lớp bề mặt, quan hệ bộ phận và khung điều khiển được nối với nhau. Khuôn mặt có biểu cảm và khẩu hình; toàn thân có biến dạng và tiếp xúc; sinh vật có cấu trúc phù hợp body plan của nó. Khi mở từ cận mặt sang toàn thân hay cảnh lớn, mật độ chi tiết nguồn của vùng đã đạt được giữ; chi phí dữ liệu, bộ nhớ và thời gian phải có phép đo.

Mục tiêu hoàn thành là sản phẩm dùng được, sửa được và mở lại được. Renderer, vật lý, animation, timeline, audio, game và bản xuất phải cùng đọc đúng dữ liệu và thời gian có thẩm quyền. Các file bàn giao phải qua consumer thực, với chất lượng hình ảnh, chuyển động và hiệu năng được kiểm trên build và máy đích đã khai báo.

## Quyết định bảo trì

Tiếp tục từ ProjectStore, Service, AuthoringSession, vòng kiểm chứng, renderer, rig, vật lý, timeline và thư viện hiện có. Phần mới phải có đầu vào, chủ ghi, checkpoint, nguồn phụ thuộc và consumer cụ thể trong các đường đó.

Tài liệu và repo tham khảo hỗ trợ quyết định thiết kế. Chúng không tự thay mục tiêu hoặc xác nhận một tính năng đã có. Khi chọn áp dụng một phần, ghi phần mã được tích hợp, cách gọi lại và bằng chứng kiểm tương ứng.

17 gói WP00 đến WP16 là cách tổ chức công việc. Các nghĩa vụ gốc, 841 bước, 83 đơn vị tính toán, 57 ca sử dụng, 29 gói nâng cấp, Q01 đến Q15 và các nghĩa vụ v0.5.1 vẫn được giữ trong kế hoạch tổng thể. Kết quả của một ca phòng hoặc chân dung chỉ đóng được phần nó thực sự kiểm.

## Trạng thái phải đọc trước khi tiếp tục

Đọc [chỉ mục triển khai](execution_index.json), [hợp đồng kế hoạch đã xác nhận](master_plan_contract.json) và bằng chứng của mốc đang xử lý. Kiểm HEAD thực tế trước khi sửa mã. Giữ các lượt thất bại và đánh dấu kết quả bị mất hiệu lực khi source, implementation hoặc consumer đổi.

Mỗi mốc phải ghi mục tiêu đang xử lý, đầu vào, thay đổi, phép kiểm, file thật, phạm vi đạt và việc còn mở. Chỉ ghi hoàn thành khi nghĩa vụ tương ứng có bằng chứng. Không dùng số dòng mã, số test hoặc việc export được một file để thay cho chất lượng sản phẩm.

Người dùng đã nhắc lại ngày 22/11/2026 rằng hoàn tất một đợt cập nhật không phải điểm dừng của mục tiêu tổng thể. Sau khi một phần đã qua kiểm, tiếp tục phần việc có đủ đầu vào và quyền thực hiện. Mốc báo cáo giữ tiến độ liên tục; nó không tự đổi yêu cầu hoàn thành thành một bài kiểm nhỏ hơn.

Mốc hiện hành bắt đầu từ P1: cảnh phòng có cửa, bàn, ghế, đèn và rèm qua producer chung có checkpoint. Phạm vi triển khai và kết quả cụ thể nằm trong [tài liệu procedural authoring](../upgrade_v051/procedural_room_authoring.md).
