# Diện mạo da và tọa độ vật liệu ở progress.10

Mốc này tiếp tục mẫu nhân vật đang có rig, vùng miệng, vùng mắt, lời nói, chuyển động thân và hiệu chỉnh normal. Ảnh native đã thay lưới hiệu chuẩn bằng texture da. Nét đỏ trên má vẫn thuộc cùng stack chỉnh sửa nguồn và đi theo khuôn mặt.

## Thay đổi trong ứng dụng

authoring.edit và authoring.step nhận binding material_coordinates cho từng bộ phận. Binding giữ một cặp UV Float32 cho mỗi góc tam giác nguồn. Mesh indexed, miền nét vẽ theo mét, rig, skin, biểu cảm và track hiệu chỉnh normal không đổi. Native dùng tọa độ này sau bước biến dạng; GLB tách các đỉnh cần thiết tại đường ráp và lấy toàn bộ dữ liệu biến dạng qua ánh xạ về đỉnh gốc đã được kiểm.

Phép kiểm quyền sở hữu được thực hiện khi gắn và khi đọc lại. Thay source_mesh, đổi owner, làm mất actor surface binding hoặc sửa dependency đã ghim khiến binding cũ bị từ chối. Đường xuất giữ rig nhập cũng từ chối trường hợp material_coordinates không có adapter biến dạng tương ứng. material.add và material.update đã nhận đúng các entity dùng vật liệu chỉ trong một bộ phận, thay vì chỉ xét material ở cấp entity.

Nét sơn vẫn được tính trên miền theo mét. Compiler dùng tương ứng góc tam giác để đưa mặt nạ vào atlas mới. Tam giác UV suy biến có nét sơn trong lòng và xung đột giữa footprint lấy mẫu của các chart được phát hiện. Bộ lọc không tự chọn một mặt để bỏ qua yêu cầu của mặt khác.

## Vấn đề thực tế đã xử lý

Miền hình trụ cũ có một đường ráp mà hai góc cùng vị trí hình học và cùng UV ảnh mang tọa độ theo mét chênh 471,238911 mm. Nét sơn giữ lại cho alpha 0 ở một phía và alpha 1 ở phía kia tại cùng điểm trên cạnh. Vì vậy không thể nhập hai phía thành một chart hay dùng chung texel mà vẫn giữ thao tác cũ.

material_atlas.pack_material_atlas tách sáu thành phần liên tục trong cả hai miền, chép các hình chữ nhật bằng số pixel nguyên và dành khoảng đệm riêng. Atlas thực vẫn là 2048 × 2048. Từng pixel RGB được chép từ ảnh nguồn không đổi; khoảng đệm nhỏ nhất là 16,0344 pixel. Chuyển tọa độ sang Float32 có sai lệch lấy mẫu tối đa 0,0000611 pixel. Báo cáo không tuyên bố mọi phép lấy mẫu lọc ở tọa độ bất kỳ đều trùng bit với ảnh trước khi xếp atlas.

Tọa độ anatomy và collar mí lấy từ đúng OBJ cùng ancestry đã giữ. Sleeve của mí là mô mới, nên có miền tọa độ được tạo riêng và một atlas mí được tổng hợp từ vùng ảnh xung quanh hốc mắt. Ảnh diffuse gốc được giữ nguyên. Dải 1,5 pixel sát biên hốc mắt không đổi, vùng 2 pixel kế tiếp chuyển dần sang phần tổng hợp để giữ mẫu bilinear tại biên.

Diffuse và giấy phép được giữ từ gói tài sản CC0 chính thức của MakeHuman. Roughness 0,48 và IOR 1,4 là giá trị tác giả chọn; không có tuyên bố đây là thông số da đã đo hoặc mô hình tán xạ mô da hoàn chỉnh. Tóc và lông mày được tải để tham khảo nhưng chưa được thêm vào nhân vật trong mốc này.

## Kết quả đã kiểm

- 160 ca hồi quy đạt trên cùng mã ứng dụng bfc3acd45dab56eea1f33cbb56a9e1c74c09e7b12480616b4f1f7717d0ef7358.
- Giao dịch nguồn chỉ thêm năm binding tọa độ, thay giá trị hai material giữ nguyên ID và ghi provenance diện mạo. Toàn bộ actor, face performances, timeline và stack nét sơn trùng nguồn trước giao dịch.
- Bộ đọc độc lập kiểm GLB tại 17 thời điểm, gồm endpoint và thời điểm giữa các key. Có 272 đối chiếu bộ phận; sai khác vị trí lớn nhất là 23,9619 nm.
- Ánh xạ đỉnh, POSITION, JOINTS, WEIGHTS, base normal, 41 target khuôn mặt và 196 target hiệu chỉnh normal được đối chiếu với nguồn gốc. Năm bộ tọa độ mới được kiểm trực tiếp từ NPZ đã ghim.
- Tám vật liệu thực dùng trong cảnh được đối chiếu với pixel, hệ số và chế độ lấy mẫu đã giải mã từ GLB.
- 23 khung native được dựng và xem riêng ở độ phân giải 384 × 480. Nét sơn giữ vị trí theo chuyển động; không thấy lưới cũ trở lại, nhảy texture hoặc lộ biên atlas trong tập khung đã xem. Đây là xem tuần tự từng ảnh, không phải đánh giá nghe hay xem playback đã mã hóa.

## Mở lại và điều kiện chạy thực tế

Dự án portable được mở bằng tiến trình mới và render lại góc nghiêng tại 0,5161795918367347 giây. Cả 17 file PLY đã tiêu thụ và byte texture trùng chính xác; các tham số shader trùng sau khi chuẩn hóa đường dẫn texture theo SHA và bỏ các trường id, name, surface_paint dùng để định danh và ghi nguồn gốc. PNG cũng trùng byte. EXR có ba giá trị kênh màu trong tổng 1.536.000 giá trị khác nhau một mức Float32; phép kiểm EXR trùng bit vẫn ghi false. Kết quả này được giữ nguyên và đo riêng, không thay bằng một lượt render được chọn lại.

Video có 23 khung ở 12 fps, thời điểm nguồn từ 0 đến 11/6 giây, thời lượng mã hóa 23/12 giây. Timeline gốc giữ nguyên. Lần dựng thực yêu cầu hai luồng nhưng mỗi metadata native ghi tám luồng; bộ kiểm gốc đã dừng đúng ở điều kiện này. Hồ sơ hậu kiểm tách riêng việc xác nhận ảnh và nguồn dưới điều kiện tám luồng thực tế với lỗi truyền tham số số luồng. Không có kết luận hiệu năng hoặc kết luận rằng yêu cầu hai luồng đã được đáp ứng. Bản dựng, lỗi và producer gốc đều được giữ.

## Chất lượng còn mở

Vùng mí khép còn có hình tối giống khe mắt. Hai điều khiển blink đã ở mức khép kín; mép mí gặp nhau trong sai khác dưới 0,700 nm và cả tám tia camera được kiểm đều chạm bề mặt mí. Màu nền của mí trên tối hơn mí dưới, đồng thời hình dạng hốc mắt và shading kế thừa còn góp phần vào diện mạo này. Hồ sơ không quy toàn bộ hiện tượng cho texture.

Khẩu hình có các lần mở ngắn rồi trở về gần khép ở khung tiếp theo. Mắt vẫn có quang học đơn giản; tóc chưa có hình học; ảnh còn nhiễu lấy mẫu và phần chân tượng còn thấy các mặt phẳng. Nhân vật hoàn chỉnh, chất lượng diễn xuất, toàn bộ P1 và P2 chưa được nghiệm thu.

[API tọa độ vật liệu](../api/material_coordinates_v051.md), [bằng chứng](../../evidence/character_appearance_v051/README.md) và [quyết định phạm vi](../../qualification-receipts/character-appearance-qualification-decision-v051.json) ghi các nguồn, consumer và giới hạn tương ứng. Mục tiêu sáu nhân vật, game thị trấn chi tiết và hai chế độ phim giữ nguyên.
