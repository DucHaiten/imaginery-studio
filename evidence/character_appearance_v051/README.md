# Bằng chứng diện mạo nhân vật, progress.10

Mốc này thay lưới hiệu chuẩn bằng texture da trên nhân vật hiện có và bổ sung tọa độ shader độc lập trong ứng dụng. Mesh nguồn, rig, skin, biểu cảm, timeline, nét đỏ trên má và track hiệu chỉnh normal được giữ. Phạm vi nghiệm thu là cơ chế nguồn và phần tiến bộ diện mạo đã quan sát; chất lượng nhân vật hoàn chỉnh và mục tiêu sản phẩm còn mở.

Mã ứng dụng: bfc3acd45dab56eea1f33cbb56a9e1c74c09e7b12480616b4f1f7717d0ef7358. Commit cha: 2e4681f76dcf576d6f88f1402aafe8a7aed416f0. Các kết quả cũ giữ nguyên trên mã ứng dụng đã tạo ra chúng.

## Quan sát native

![Nhân vật với texture da](native/front-skin.png)

[Ảnh trước ở cùng góc và thời điểm](native/front-before.png), [góc nghiêng khi mí khép](native/oblique-closed-skin.png) và [video kiểm tra có tiếng](video/native-front-speech-review.mp4?raw=true) là bản sao đúng byte của đầu ra được giữ trong gói bằng chứng. [Chỉ mục ảnh](native/index.json) ghi nguồn và hash.

Ảnh tĩnh có độ phân giải 640 × 800, 64 mẫu mỗi pixel, seed 183, không khử nhiễu, CPU hai luồng. Góc trước ở 0,6 giây; góc nghiêng ở 0,5161795918367347 giây. Video có 23 khung, 384 × 480, 24 mẫu mỗi pixel, 12 fps. Thời lượng mã hóa là 23/12 giây. Cả 23 PNG native đã được xem riêng; không có tuyên bố đã xem playback mã hóa hoặc nghe âm thanh. Tương ứng âm thanh được kiểm trên dữ liệu đã giải mã, độ lệch đo được là 0 mẫu.

## Kết quả và nguồn kiểm chứng

- [160 ca hồi quy](verification/regressions.json) đạt trên cùng mã ứng dụng; [stdout đầy đủ](verification/regressions.log) được giữ.
- [Bảo toàn nguồn](verification/source-preservation.json) xác nhận chỉ thêm năm binding tọa độ, đổi giá trị hai material giữ nguyên ID và ghi nguồn gốc diện mạo. Actor, face performances, timeline và stack nét sơn trùng nguồn trước giao dịch.
- [Đối chiếu hình học native](verification/native-geometric-control.json) giữ chính xác vị trí và normal của các góc hình học ở hai thời điểm đã kiểm.
- [Bộ đọc GLB độc lập](verification/independent-coordinate-consumer.json) kiểm 16 bộ phận tại 17 thời điểm, tổng 272 đối chiếu. Sai khác vị trí lớn nhất là 23,9619 nm. Ánh xạ đỉnh, skin, 41 target khuôn mặt và 196 target hiệu chỉnh normal được đối chiếu với nguồn. Tám material và năm bộ tọa độ NPZ cũng được kiểm.
- [Đối chiếu atlas thực](verification/atlas-source-review.json) kiểm sáu thành phần được chép bằng pixel nguyên vào atlas 2048 × 2048. Khoảng đệm nhỏ nhất 16,0344 pixel. Hai phía của đường ráp theo mét được giữ riêng vì nét sơn nguồn có alpha khác nhau tại cùng vị trí hình học.
- [Hậu kiểm video](verification/motion-postcheck.json) xác nhận 23 khung, 86 tài sản nguồn và toàn bộ 23 closure dữ liệu đã biên dịch, dưới điều kiện thực đo được là tám luồng. [Bộ đọc media](verification/media-consumer.json) và dữ liệu giải mã tương ứng nằm trong gói lưu giữ.
- [Đánh giá ảnh tĩnh](verification/still-review.json) và [23 khung chuyển động](verification/motion-review.json) ghi rõ những gì đã xem, những gì chưa được nghiệm thu.

Đối chiếu material của GLB kiểm dữ liệu đã xuất và pixel đã giải mã. Nó không tuyên bố chứng minh độc lập toàn bộ phương trình nét sơn trên nguồn thực. Phương trình có kiểm thử fixture; nguồn thực còn có kiểm stack nét sơn và quan sát native riêng.

## Hai phép kiểm chưa đạt

[Mở lại trong tiến trình mới](verification/portable-native-consumer.json) giữ chính xác 17 file PLY đã tiêu thụ và byte texture. Các tham số shader trùng sau khi chuẩn hóa đường dẫn texture theo SHA và bỏ các trường id, name, surface_paint dùng để định danh và ghi nguồn gốc. Camera, thời điểm và điều kiện render trùng nhau. PNG trùng byte. EXR có 3 giá trị kênh màu trên tổng 1.536.000 giá trị khác nhau một mức Float32. [Báo cáo so sánh raw ban đầu](verification/portable-raw-exact-comparison.json) vẫn ghi chưa đạt; không có lượt render được chọn lại để thay báo cáo này.

Producer video gốc yêu cầu hai luồng, trong khi metadata của cả 23 khung ghi tám luồng. [Bộ kiểm gốc](verification/original-motion-verification.json) đã dừng đúng ở điều kiện này. [Nghĩa vụ sửa tham số luồng](verification/motion-thread-request-obligation.json) được giữ riêng. Hậu kiểm chỉ xác nhận ảnh, nguồn và media dưới điều kiện tám luồng thực tế; không xác nhận hiệu năng hoặc yêu cầu hai luồng. Producer dùng cho lần chạy gốc và producer đã sửa cho lần chạy tương lai đều được lưu, với hash riêng.

## Phần chất lượng còn mở

Mí đã khép về hình học nhưng còn vùng tối giống khe mắt. Đánh giá riêng đo mép mí và kiểm tám tia camera đều chạm bề mặt mí; màu nền, hình dạng hốc mắt và shading còn góp phần vào diện mạo hiện tại. Khẩu hình có các lần mở ngắn rồi về gần khép ở khung kế tiếp. Tóc chưa có hình học, quang học mắt còn đơn giản, ảnh còn nhiễu lấy mẫu và phần chân tượng còn thấy các mặt phẳng.

[Quyết định phạm vi](../../qualification-receipts/character-appearance-qualification-decision-v051.json), [ghi chú phát triển](../../docs/development/character_appearance_v051.vi.md) và [API](../../docs/api/material_coordinates_v051.md) giữ các giới hạn này. Mục tiêu sáu nhân vật, game thị trấn chi tiết và hai chế độ phim không đổi.

## Dữ liệu có thể khôi phục

[Hướng dẫn khôi phục](RESTORE.md) dùng 57 container để dựng lại đúng manifest và 512 phần archive gốc. Archive có 511.479.036 byte; dữ liệu sau khôi phục gồm 6.188 file, 4.072.721.169 byte logic và 44 EXR raw. Dữ liệu trùng nhau được lưu theo nội dung để giảm dung lượng truyền.

[Báo cáo roundtrip đầy đủ](retention/roundtrip-full.json) đối chiếu toàn bộ tập file cùng kích thước và SHA256; [báo cáo ghép container](retention/transport-assembly.json) kiểm lại chính xác đầu vào của công cụ khôi phục. [Bản tóm tắt lưu giữ](retention/summary.json) và [manifest vận chuyển](retained-transport/transport-manifest.json) ghi hash và từng phần.

Gói có nguồn chỉnh sửa được của các lần thử, GLB động, portable project, tất cả ảnh PNG/EXR, dữ liệu cảnh đã tiêu thụ, fixture, kiểm tra độc lập, báo cáo lỗi và mã producer tương ứng. Các lần thử thất bại được giữ nguyên. Có 62 đường dẫn được loại theo chính sách đã công bố, gồm khóa ký HMAC cục bộ và dữ liệu phối hợp tiến trình tạm thời. Danh sách và lý do nằm trong báo cáo roundtrip. Receipt JSON không bị sửa; gói công khai không chứa khóa để ký lại hoặc tái kiểm HMAC của phiên cũ. Khôi phục byte không đồng nghĩa di chuyển phiên authoring đang chạy.
