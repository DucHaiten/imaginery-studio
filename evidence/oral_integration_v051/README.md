# Kiểm tích hợp vùng miệng

Nhánh chính nhận đúng 13 tệp từ bản mã đã đóng của native attempt D: tám tệp ứng dụng, ba tệp kiểm mới và hai công cụ. [Bản ghi tích hợp](code-integration.json) giữ hash trước và sau của từng tệp, HEAD cha và hash toàn ứng dụng. [Danh sách đầu vào](code-preflight.json) xác nhận mọi khác biệt trong thư mục app đều được chọn tường minh.

Sau tích hợp, ứng dụng có hash 6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de, trùng đúng mã của các nhóm kiểm 72 và 62 ca cùng native attempt D. Việc so khớp byte khi tích hợp không được ghi thành một lần chạy lại các nhóm kiểm đó.

## Lần gọi public trên nhánh chính

[Attempt C của phép giữ nguồn giọng nói](../oral_speech_runtime_v051/repeated-speech-attempt-c/summary.json) chạy qua media.speech, media.align và mở lại ProjectStore trên bản tích hợp. Hai yêu cầu giống nhau tạo hai WAV khác nhau, mỗi WAV có 23.296 mẫu ở 22.050 Hz. Cả 10 điều kiện đạt. WAV đầu, manifest âm vị, bản ghi media và asset được giữ qua lần tạo sau; căn âm đầu tiếp tục dùng được và các bản ghi vẫn tồn tại sau khi mở lại dự án.

Toàn bộ 18 tệp của lần kiểm này được [chép và so khớp từng byte](../oral_speech_runtime_v051/repeated-speech-attempt-c-copy.json). Kết quả này kiểm dữ liệu và các đường gọi public trên bản tích hợp. Các ảnh, video, GLB và phép mở gói native có nguồn và bằng chứng riêng trong [hồ sơ vùng miệng](../oral_region_v051/README.md).

## Bộ tải model

[Lần tích hợp metadata giọng](runtime-registration-integration.json) ghi đúng cấu hình, provenance và tài liệu nguồn đã chọn. Bộ tải kế thừa sau đó được sửa một dòng chuẩn hóa root, cùng ba ca kiểm về đường dẫn tương đối, đường dẫn tuyệt đối và đường dẫn vượt phạm vi. [Lệnh kiểm sau tích hợp](fetcher-root-fix-integration.json) chạy với root tương đối trên nhánh chính và xác minh cả bốn tệp thật, tổng 63.207.012 byte, không tải hoặc đổi dữ liệu model. Mã ứng dụng 6793af9a giữ nguyên trong thay đổi công cụ này.
