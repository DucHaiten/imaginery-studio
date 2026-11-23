# Khôi phục bằng chứng progress.10

Các công cụ khôi phục trong repo chỉ dùng thư viện chuẩn Python. Chạy từ thư mục gốc repo, với các thư mục đích mới chưa tồn tại. Giữ đầy đủ 57 file container và transport-manifest.json trong retained-transport.

## 1. Ghép lại các phần archive gốc

Chạy python tools/transport_retained_evidence.py assemble evidence/character_appearance_v051/retained-transport/transport-manifest.json /absolute/new/transport --expected-archive-sha256 d214facd4a77d4f7b5028a1e4704b233f8ec9e4b293cc135806dbc7e6cbe993a --proof /absolute/new/transport-proof.json.

Thay /absolute/new/transport và đường dẫn proof bằng đích cục bộ đã chọn. Dấu chấm kết thúc câu không thuộc lệnh. Công cụ kiểm hash container, tập member, đường dẫn an toàn, từng phần và archive đã nối theo đúng thứ tự. Kết quả gồm retained-data-manifest.json và 512 phần trong retained-data.

Archive gốc có 511.479.036 byte, SHA256 d214facd4a77d4f7b5028a1e4704b233f8ec9e4b293cc135806dbc7e6cbe993a. Manifest gốc có 130.737 byte, SHA256 8a142a229933f59b90ac590ef66d35aa36b350443e21f2bb7ddef12c3d106fca. Manifest vận chuyển có SHA256 ffc60e08aafc52edece40882721cd2a9ede7be7cd92be830bfeabf417b34648b.

## 2. Khôi phục các file bằng chứng

Chạy python tools/retain_native_diagnosis_evidence.py restore --manifest /absolute/new/transport/retained-data-manifest.json --destination /absolute/new/character-appearance.

Công cụ xác minh archive và từng đối tượng trước khi khôi phục. Tập đã kiểm có 6.188 file, 2.230 đối tượng nội dung riêng, 4.072.721.169 byte logic và 44 EXR raw. Có 62 đường dẫn loại trừ được ghi rõ trong chỉ mục. [Báo cáo roundtrip đã chạy](retention/roundtrip-full.json) và [báo cáo ghép lại đã chạy](retention/transport-assembly.json) là hai phép kiểm riêng: phép thứ nhất khôi phục đầy đủ file; phép thứ hai dựng lại đúng đầu vào của công cụ khôi phục.

## Vị trí cần đọc sau khôi phục

- attempt_d/project: nguồn hiện tại đã thêm diện mạo, cùng lịch sử ghi nhận và các dependency được giữ.
- attempt_d/candidates/appearance-animated-a103062dceab.glb: GLB động thực đã được bộ đọc độc lập kiểm.
- attempt_d/candidates/character-appearance.imaginery-d424a04e1f81.zip: bundle portable dùng cho phép mở lại trong tiến trình mới.
- attempt_d/front-before.png, front-skin.png và oblique-closed-skin.png, cùng các EXR tương ứng: ảnh native trước và sau.
- attempt_d/motion_review/native-front-frames: 23 khung native, metadata và cảnh đã tiêu thụ. Producer gốc ở attempt_d/motion_review/producer; báo cáo lỗi yêu cầu hai luồng giữ nguyên.
- attempt_d/motion_postcheck_3: hậu kiểm hoàn tất dưới điều kiện tám luồng thực tế. Hai lần thử hậu kiểm trước cũng được giữ riêng.
- current-implementation: mã ứng dụng hiện tại, kiểm thử và công cụ liên quan, cùng manifest. Đây là bản mã được giữ để kiểm chứng; repo là nguồn phát triển đang dùng.
- source_assets: các thành viên tài sản MakeHuman CC0 đã ghim, giấy phép và hồ sơ nguồn.
- diagnosis, visual_review và audit: chẩn đoán đường ráp, atlas, đánh giá ảnh, kiểm thử và các producer thất bại.

Các chuỗi đường dẫn tuyệt đối trong báo cáo lịch sử được giữ nguyên như lúc tạo bằng chứng. Không sửa chúng rồi gọi đó là byte gốc. Để tiếp tục trong một thư mục mới, dùng bundle portable qua đường restore của ứng dụng hoặc công cụ consume_asset_exports_v051.restore_archive, như lần mở lại đã ghi nhận. Kiểm tra khôi phục dữ liệu không xác nhận việc di chuyển phiên authoring đang hoạt động.

Khóa HMAC cục bộ không nằm trong archive công khai. Receipt JSON gốc được giữ, nhưng việc tái kiểm chữ ký HMAC cũ không thuộc phạm vi gói công khai này. [Phạm vi kết quả và hai phép kiểm chưa đạt](README.md) vẫn áp dụng sau khi khôi phục.
