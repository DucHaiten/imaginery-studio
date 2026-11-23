# Nguồn runtime và giọng nói công khai

Thư mục này giữ đúng nguồn cài đặt, metadata giọng và các lần gọi thật được dùng khi bổ sung vùng miệng cho actor. Những lần kiểm trước và sau thay đổi ứng dụng có tên riêng và giữ nguyên hash triển khai.

## Cài đặt đã quan sát

provisioning/runtime-additions.json ghi 2.069 tệp bổ sung, tổng 152.502.957 byte, không ghi đè tệp runtime đã có. Các gói được bổ sung là piper-tts 1.8.0, onnxruntime 1.32.0, onnx 1.23.2, protobuf 7.36.2, ml_dtypes 0.7.0, pathvalidate 3.3.1 và soundfile 0.14.0. Báo cáo pip giữ URL và hash của các wheel đã dùng.

provisioning/voice-source.json giữ revision, hash và nguồn trực tiếp của ONNX, cấu hình, MODEL_CARD và README. provisioning/installer-verification.json kiểm cả bốn payload, tổng 63.207.012 byte, bằng đúng bộ tải đã xuất bản. Model ONNX được tải theo manifest runtime; dữ liệu thực của từng lần tạo giọng nằm trong bằng chứng dự án dưới đây.

Giọng đã kiểm ở revision 375a0fe641dea077c2a47b4e9a056d6da521eed3 khác cặp model và cấu hình trước đó ở e9c8a39444359388adaa94255becb37a5a2b8e51. historical-progress5 giữ nguyên metadata và bộ tải của commit 45a3715f611e18f5e3f38258d567943bb9ac81a3. Không đổi nhãn nguồn hay kết quả của các mốc trước.

[Sửa đường dẫn của bộ tải](fetcher-root-fix/README.md) giữ lỗi thật khi truyền root tương đối và thay đổi một dòng chuẩn hóa root. Ba ca kiểm đạt trên mã sửa; lệnh xác minh tương đối và tuyệt đối nhận cùng bốn payload. Lần thu thập test đầu thiếu pytest và được giữ nguyên trước lần chạy thành công bằng runtime dự án. [Phép xác minh sau tích hợp](../oral_integration_v051/fetcher-root-fix-integration.json) cũng kiểm đủ bốn tệp thật, tổng 63.207.012 byte. Inventory giữ riêng ba liên kết của fixture; bản công bố trực tiếp giữ các tệp thường và bản ghi liên kết, không biến liên kết thành bản sao dữ liệu.

## Các lần kiểm thật

- public-speech-on-0d4: media.speech và media.align trên ứng dụng 0d4db13e; WAV 22.528 mẫu ở 22.050 Hz, 34 âm vị và 34 mốc khẩu hình. Đây là phép kiểm runtime trước khi sửa cách lưu kết quả.
- repeated-speech-attempt-a: hai yêu cầu bằng nhau trên ứng dụng 164f521e tạo WAV khác nhau; cả 10 điều kiện giữ nguồn đạt. Lần này giữ nguyên dù guard về điểm bắt đầu clip được bổ sung sau đó.
- repeated-speech-attempt-b: phép kiểm mới trên ứng dụng e0c8a145, với hai WAV thực khác nhau, 24.064 và 23.296 mẫu ở 22.050 Hz. WAV đầu, manifest âm vị, bản ghi media và asset không đổi sau lần tạo thứ hai. media.align dùng lại đúng WAV đầu; mở lại dự án vẫn giữ các bản ghi đầu. Cả 10 điều kiện đạt.

- repeated-speech-attempt-c: chạy lại qua API public trên mã 6793af9a đã tích hợp vào nhánh chính. Hai WAV đều dài 23.296 mẫu ở 22.050 Hz, có hash khác nhau và đường dẫn riêng. Cả 10 điều kiện đạt; WAV và manifest đầu, bản ghi media và asset được giữ qua lần tạo sau, dùng lại căn âm và mở lại dự án.

qualify_public_speech_retention.py giữ chương trình tạo phép kiểm. Mỗi attempt có contract, kết quả gọi API, snapshot nguồn, WAV, manifest và summary của chính nó. Log của các lượt đã ghi được giữ cùng lượt tương ứng. Các số ca hồi quy ở bộ kiểm khác có thể trùng phạm vi, không cộng thành một tổng mới.

Các lần này kiểm khả năng dùng runtime, đồng hồ theo mẫu âm thanh và độ bền của nguồn lời nói. Nghiệm thu nghe tự nhiên và diễn xuất nhân vật được ghi riêng trong bằng chứng sản phẩm.
