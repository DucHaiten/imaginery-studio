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

17 gói WP00 đến WP16 là cách tổ chức công việc. Các nghĩa vụ gốc, 841 bước, 83 đơn vị tính toán, 57 ca sử dụng, 29 gói nâng cấp, Q01 đến Q15 và các nghĩa vụ v0.5.1 được giữ để truy vết trong kế hoạch tổng thể. Phạm vi chứng minh năng lực và cách phát hành hiện hành tuân theo [chính sách ngày 23/11/2026](qualification_policy_2026_11_23.md); các tập bài cũ không được cộng thành yêu cầu mở rộng bộ đại diện mới. Kết quả của một bài chỉ đóng được phần nó thực sự kiểm.

## Phạm vi kiểm chứng hiện hành

Giữ mục tiêu chất lượng cao trong một bộ sản phẩm hữu hạn: nam, nữ và sinh vật trong hai phong cách photoreal và anime 3D nhìn như 2D; một game hoàn chỉnh có vòng chơi rõ trong một thị trấn nhỏ; một cảnh phim khoảng một phút do người dùng chọn được tái hiện bằng code; và video tạo bằng code từ prompt của người dùng. Phạm vi nhỏ cho phép tập trung vào hình ảnh, chi tiết, hành động, tương tác, câu chuyện và âm thanh của sản phẩm thực.

Thực hiện từ dễ đến khó và dùng lại công cụ, tài sản, dữ liệu giữa các bài. Mỗi lần cập nhật repo có một phiên bản tiến độ riêng theo [REPOSITORY_VERSION.json](../../REPOSITORY_VERSION.json). Có thể phát hành phần đã làm tròn vai trước khi đạt chất lượng cuối hoặc hoàn tất cả bộ đại diện. Phạm vi thay đổi và bằng chứng của mỗi bản phải được ghi đúng; nghiệm thu sản phẩm cuối là quyết định riêng.

Hướng dựng và hoàn thiện bề mặt dùng chung nguồn khối hoặc mesh cho biểu diễn Ink và lưới chỉnh sửa được ghi trong [quyết định kỹ thuật](ink_surface_authoring_direction.md). Phần đã tồn tại và phần cần triển khai được tách rõ trong tài liệu đó.

## Trạng thái phải đọc trước khi tiếp tục

Đọc [chỉ mục triển khai](execution_index.json), [chính sách hiện hành](qualification_policy_2026_11_23.md), [hợp đồng kế hoạch đã xác nhận](master_plan_contract.json) và bằng chứng của mốc đang xử lý. Kiểm HEAD thực tế trước khi sửa mã. Giữ các lượt thất bại và đánh dấu kết quả bị mất hiệu lực khi source, implementation hoặc consumer đổi.

Mỗi mốc phải ghi mục tiêu đang xử lý, đầu vào, thay đổi, phép kiểm, file thật, phạm vi đạt và việc còn mở. Chỉ ghi hoàn thành khi nghĩa vụ tương ứng có bằng chứng. Không dùng số dòng mã, số test hoặc việc export được một file để thay cho chất lượng sản phẩm.

Người dùng đã nhắc lại ngày 22/11/2026 rằng hoàn tất một đợt cập nhật không phải điểm dừng của mục tiêu tổng thể. Sau khi một phần đã qua kiểm, tiếp tục phần việc có đủ đầu vào và quyền thực hiện. Chỉ đạo ngày 23/11/2026 xác lập quy mô bộ đại diện và cho phép công bố từng mốc có tiến bộ thực trước chất lượng cuối.

Mốc đã kiểm gần nhất bổ sung vùng miệng có chủ vào cùng nguồn actor: vành môi, khớp hàm, răng trên và dưới, niêm mạc cùng lưỡi. Lời nói public dùng chung đồng hồ với biểu cảm và chuyển động thân. Hình học được đọc độc lập trong GLB ở cả keyframe và thời điểm giữa key; ảnh, 175 khung video và bản mở lại đã được quan sát thực. PNG cùng raw EXR portable trùng với nguồn đã giữ. Mẫu vẫn là bằng chứng cơ chế, chưa đóng nghiệm thu nhân vật hoàn chỉnh hoặc diễn xuất lời nói.

Bằng chứng nối native attempt D với phần hậu kiểm riêng, giữ nguyên các lỗi runtime, ghi báo cáo và checker của từng lượt. Phép sửa ownership normal chỉ thay điều kiện đã xác định sai; các điều kiện khác giữ nguyên. Nguồn, số đo, consumer và phạm vi nghiệm thu nằm trong [chỉ mục vùng miệng](oral_region_work_index.json).

Phần tiếp nối đưa mắt và mí vào cùng nguồn nhân vật: giữ vùng mí trên và dưới theo nguồn giải phẫu, làm hướng đồng tử nhìn thấy được, và phối hợp chớp mắt với khẩu hình cùng chuyển động thân trên một đồng hồ. Code và nguồn socket, rim, chi tiết mắt, khung mắt và trọng số mí đã có; điều kiện còn thiếu là binding theo vùng cùng phép phối hợp kênh điều khiển. [Khảo sát nguồn và điều kiện tiếp nối](ocular_region_continuation.md) giữ phạm vi này trong bộ đại diện đã xác nhận.

Các mốc normal biểu cảm, bề mặt actor, sơn trên lưới cứng, tài sản, phòng, miền bề mặt và chân dung trước đó giữ nguyên implementation cùng trạng thái nghiệm thu của chúng.
