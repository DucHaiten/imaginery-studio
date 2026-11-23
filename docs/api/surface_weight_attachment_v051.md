# Truyền trường biến dạng qua bề mặt cha

Các thao tác đi qua StudioService, ProjectStore và đường xuất nhân vật hiện có. Nguồn cha tiếp tục sở hữu rig, skin, biểu cảm, chuyển động mắt, miệng và đồng hồ. Kết quả render và GLB cùng dùng actor dẫn xuất từ nguồn đó.

## actor.attach_surface

profile chọn đầu vào: explicit dùng mesh con đã có; makehuman_hm08_cards dùng nguồn OBJ/MHCLO được giữ cùng dự án. deformation_profile chọn cách truyền biến dạng. Giá trị mặc định vertex_lbs giữ hành vi cũ. surface_weight_lbs là lựa chọn mới, được lưu bằng schema imaginery.actor-surface-weight-attachment.v1.

Với mỗi đỉnh con, thao tác tìm điểm gần nhất trên các tam giác đủ điều kiện của bộ phận cha. Nó lưu chỉ số mặt, ba chỉ số đỉnh, ba trọng số barycentric không âm, vị trí tam giác ban đầu và khoảng lệch của đỉnh con. Các khớp bị loại cùng nhánh con của chúng không được tham gia vùng bám.

Khi đọc lại, tọa độ đã lưu lấy mẫu trường skin và từng target biểu cảm hiện hành của cha. Đóng góp từ ba đỉnh được cộng theo ID khớp, sắp theo trọng số rồi ID để có thứ tự ổn định. Đường actor hiện tại có bốn ô ảnh hưởng. Nếu kết quả có hơn bốn khớp với trọng số dương, thao tác từ chối; không bỏ ảnh hưởng hoặc chuẩn hóa lại để ép vừa.

Vị trí nghỉ hiện hành của con bằng vị trí nguồn của con cộng phần dịch chuyển của điểm bám trên nguồn cha kể từ lúc bind. Sau đó actor con dùng cùng phép morph trước skin, rig và đồng hồ với cha. Đây là nội suy trường rồi áp dụng LBS lên đỉnh con; nó không đồng nhất với nội suy các điểm đã skin của tam giác cha.

Đổi từ binding cũ sang binding mới cần attachment_id và replace_identity đúng với binding hiện hành. expected_revision bảo vệ giao dịch nguồn. Thay topology cha hoặc con yêu cầu bind lại rõ ràng. Các binding vertex_lbs đã lưu tiếp tục được đọc theo schema cũ.

## Kiểm bằng consumer

[Bộ đọc attachment độc lập](../../tools/qualify_character_hair_v051.py) đọc trực tiếp binding, NPZ, PLY và GLB. Nó dựng lại trường skin, target vị trí, target pháp tuyến và đồng hồ từ dữ liệu nguồn, rồi so với bộ đọc GLB ở cả thời điểm giữa các key. [Bộ đọc vật liệu](../../tools/consume_material_coordinates_v051.py) chấp nhận đúng hai cặp schema/profile, đồng thời giữ kiểm tra ownership của thực thể, bộ phận và skin.

Các phép thử gồm cả một màng trên cấu trúc dạng vây, nên phương thức truyền trường không phụ thuộc vào tên hay hình dáng đầu người. Hồ sơ của mốc tiến độ ghi riêng phép kiểm nguồn, consumer, ảnh native và nhận xét hình thực. Việc giảm méo tam giác không tự xác nhận chất lượng tóc đã đạt.

Mã: [appearance_hair.py](../../app/imaginery/appearance_hair.py), [appearance_surface_attachment.py](../../app/imaginery/appearance_surface_attachment.py).
