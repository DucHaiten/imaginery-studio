# Vùng mắt tiếp nối vùng miệng

Mục tiêu đang giữ là IS-MASTER-2026-11-22-R1. Phần này đưa điều khiển mắt và mí vào cùng nguồn nhân vật, tương ứng nhìn, chớp mắt và nói trên một đồng hồ trong [hợp đồng kế hoạch](master_plan_contract.json) và [AC15](accepted_plan/acceptance.json). Bộ đại diện sáu nhân vật giữ nguyên. [Audit chỉ đọc](../../evidence/oral_region_continuation_audit_v051/README.md) lưu danh tính của 23 đầu vào; chưa có kết quả native mới cho vùng mắt.

## Phần đã có

Nguồn của oral attempt D có hai phần eye-0 và eye-1, mỗi phần 325 đỉnh, dùng vật liệu đồng màu. Actor có hai khớp thân và một khớp hàm, chưa có binding mí hoặc khớp điều khiển hướng mắt. Dữ liệu và cách khôi phục nằm trong [hồ sơ vùng miệng](../../evidence/oral_region_v051/README.md).

[reconstruction_portrait.py](../../app/imaginery/reconstruction_portrait.py) đã có nhận diện socket và vành mắt, cùng hàm tạo khẩu độ thật và thành trong mí. [portrait_detail.py](../../app/imaginery/portrait_detail.py) đã dựng được tròng trắng, mống mắt và đồng tử liên tục. Phần tiếp nối là đưa hình học này vào chủ sở hữu và chuyển động của actor.

Nguồn MakeHuman đã kiểm giữ mỗi socket với 734 tam giác, 388 đỉnh gốc và vành 40 đỉnh. Skeleton có eye.L/R, orbicularis03.L/R và orbicularis04.L/R; trọng số mí trên và dưới tác động lên 173 và 206 đỉnh crop mỗi bên. Marker và helper cung cấp khung cùng đối chiếu nguồn, không thay hình học nhìn thấy.

## Điều kiện tích hợp

[oral_region.control_binding](../../app/imaginery/oral_region.py) hiện chỉ nhận các tên thuộc VISEMES. [face_body_composition.py](../../app/imaginery/face_body_composition.py) sẽ không gắn oral_control cho basis có tên blink bổ sung. Binding tiếp nối phải khai rõ kênh thuộc vùng mắt và vùng miệng trong cùng clip, giữ nguyên hệ số điều khiển hàm và đồng hồ đã lưu.

Giữ nguồn ngoài vùng mắt đã khai, skin cũ trước khi gắn lại, hình học vùng miệng, nét sơn và ownership normal. Khẩu độ, khả năng khép mí và tiếp xúc với nhãn cầu cần được đo trên hình học thực. Nếu quan sát xác nhận cần thay topology socket, phép thay đó phải lưu ancestry của đỉnh và mặt, rồi gắn lại skin, miền bề mặt, vùng miệng và normal biểu cảm tương ứng.

## Kết quả cần kiểm

Dùng cùng mẫu đầu, lời nói và chuyển động thân để quan sát mắt mở, khép một phần, khép và mở lại ở góc chính diện cùng góc nghiêng; hướng đồng tử phải nhìn thấy được. Kiểm vành mí với nhãn cầu trên toàn chuyển động, gồm thời điểm giữa keyframe. Giữ các phép kiểm oral, normal, vật liệu và portable hiện có; thêm trường hợp làm sai chuyển động mắt ở giữa key và xác nhận bộ đọc phát hiện được. Việc thêm kênh blink phải giữ nguyên tín hiệu hàm đã lưu.

Chi phí video hiện có được ghi trong audit như một quan sát thời gian. Chưa có phép đo phân bổ chi phí để kết luận nút thắt của renderer hoặc bước chuẩn bị cảnh.
