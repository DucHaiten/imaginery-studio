# Bằng chứng truyền trường qua bề mặt cha

Mốc này tích hợp surface_weight_lbs trên actor.attach_surface, giữ đường vertex_lbs cũ. Nguồn hiện hành chỉ đổi binding tóc và revision. Application 384bd14d9324bdcaccc93d7ecd1b3189c957894465ce737d852ae9cb60867c49.

verification/integrated-regression.json ghi 52 phép kiểm thực thi trên mã đã ghép vào repo. actual-character.json ghi GLB xuất công khai, sáu thời điểm attachment và sáu thời điểm phần cha gồm các mốc kết thúc biểu cảm và hiệu chỉnh pháp tuyến, cùng vật liệu và nguồn mở lại trong tiến trình mới. Các lần gọi phần cha vượt đồng hồ xuất hoặc thiếu mốc cuối được giữ riêng. native-reopen.json ghi cặp native đối chiếu PNG/EXR. source-preservation.json ghi phạm vi được giữ nguyên.

Ảnh native/nearest-vertex.png và native/continuous-surface.png dùng cùng tư thế và thiết lập. deformation-comparison.json ghi độ co mặt giảm; vệt tối dọc vẫn còn. diagnostics/rejected-bilinear.png thuộc ứng viên B với application riêng. Các phép kiểm B xác nhận cơ chế của lần thử, không xác nhận đã sửa hình ảnh. rest-shape-diagnosis.json đối chiếu OBJ gốc, fitting, tư thế nghỉ, tư thế chuyển động và đối chứng xoay cứng.

retention/development.json và retained-development/transport-manifest.json giữ code thử, nguồn, các lần lỗi, capture, log, ảnh raw, EXR, GLB và bản mở lại bằng archive có địa chỉ nội dung. Những receipt tham chiếu đường scratch ban đầu được giải theo đường nguồn và manifest đã giữ. Bản application dùng trong mỗi kết quả được ghi riêng. Lỗi đầy ổ đĩa ban đầu được giữ nguyên và không tính là một lần xuất thành công.

qualification-decision.json là quyết định của phạm vi cơ chế và consumer. Chất lượng tóc, giải phẫu, cổ/vai, mắt và diễn xuất chưa được nghiệm thu ở mốc này.
