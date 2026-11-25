# Kết quả xử lý nợ kiểm toán P1

Mốc v0.5.1-progress.23, ngày 25/11/2026. Đối chiếu với commit gốc `080a92108bf659e0920e345717ab92a31d1bd36a`. Mã ứng dụng được kiểm trên Linux CPU có mã định danh `ae457f96a03ffd79ae18f495e343f3925033a85d4ebbc0587f7192779a91f71b`.

- **P1-D01.** Thay byte ảnh tại cùng đường dẫn làm chạy lại bước phụ thuộc. Kiểm cả dạng chuỗi lẫn đối tượng, trong toàn cảnh, bản đồ texture và từng kênh. Tạm mất ảnh đưa tác vụ về `needs_repair` và cho tiếp tục sau khi ảnh được khôi phục. Bước đọc camera giữ lượt chạy cũ.
- **P1-D02.** Đổi mặt bàn và chạy lại phần kết cấu qua thao tác công khai. Chân bàn cao thêm 40 mm, vẫn giữ vật liệu và chính sách pháp tuyến của part. GLB đọc độc lập xác nhận độ nhám 0,65 và 36 pháp tuyến theo mặt.
- **P1-T01.** Công cụ kết thúc chỉ gửi lỗi còn cần sửa theo đúng cổng hình ảnh. Lỗi quan sát đã sửa được giữ để kiểm lại. Hồi quy dùng bộ điều phối thật và chạy đủ hai vòng kiểm cuối.
- **P1-V01.** Hai tiến trình dùng cùng chỉnh sửa, seed và chất lượng. Nhánh tiếp tục chạy 2 phần, nhánh dựng sạch chạy 3 phần. Dữ liệu mesh của tám đối tượng ngoài vùng sửa giữ nguyên byte. So hình học, vật liệu, quét va chạm và 37 part qua bộ đọc độc lập. PNG và EXR tuyến tính trùng byte giữa hai nhánh.
- **P1-V02.** Bộ đọc GLB kiểm riêng màu và cường độ phát sáng so với nguồn. Bản đúng qua kiểm. Bỏ hoặc đổi riêng từng thuộc tính bị từ chối.

Ca phòng gốc chạy đủ chín phép kiểm trên bản sửa, gồm xuất GLB, mở bản portable ở tiến trình mới và hai nhận xét hình ảnh được gắn với đúng ảnh đã xem. Bộ hồi quy tích hợp đạt 154 ca. [Biên bản và đầu ra](../../evidence/p1-debt-closure-v051/qualification-decision.json)

Chỉ mục đã ghi bằng chứng đóng từng mục. Các kết quả P2 cũ giữ đúng mã nguồn đã kiểm. Kiểm lại các điều kiện đầu vào P2 trên bản sửa trước khi dùng chúng để chứng nhận luồng xuất chân dung. [Chỉ mục hiện hành](development_control.json)
