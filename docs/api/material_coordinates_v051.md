# Tọa độ vật liệu độc lập trong v0.5.1

authoring.edit và authoring.step nhận trường material_coordinates để gắn một cặp UV cho từng góc tam giác của bộ phận được chọn. UV này phục vụ shader. Mesh nguồn, UV trình bày cũ, miền nét vẽ theo mét, rig, trọng số và dữ liệu biểu cảm tiếp tục thuộc nguồn hiện có.

## Yêu cầu

Mỗi phần tử có entity_id, part_id khi bộ phận có định danh, expected_mesh_sha256 và coordinate_file. coordinate_file là tham chiếu path và sha256 tới NPZ nằm trong dự án; trường immutable được phép trong tham chiếu. NPZ chứa đúng một mảng uv_corners, kích thước số tam giác × 3 × 2. Consumer chuẩn hóa giá trị thành Float32 trước khi tính định danh.

Một giao dịch nhận từ 1 đến 128 binding. Cùng bộ phận chỉ được chọn một lần. Session phải sở hữu entity và checkpoint hiện hành; quyền sửa vật liệu vẫn được kiểm riêng nếu giao dịch đồng thời đổi material. Kết quả trả material_coordinate_measurements với định danh binding, SHA mesh nguồn, số tam giác và SHA mảng UV.

Binding v1 nhận mesh cứng chỉnh sửa được hoặc native actor có retained surface binding hợp lệ. Dữ liệu nhập có skin, morph hay animation, kể cả bộ phận cứng cùng tài sản nhập có biến dạng, cần adapter sở hữu riêng. Đường xuất giữ nguyên tài sản nhập từ chối binding này thay vì phục hồi UV cũ từ nguồn GLB.

Mỗi lần đọc kiểm lại nguồn đang có. Sửa source_mesh, thay owner, thay mesh giữ lại, thay NPZ hoặc làm mất actor surface binding khiến binding cũ không còn hợp lệ. Với nguồn cứng, compiler còn đối chiếu đúng thứ tự góc, vị trí và normal của packet với nguồn.

## Native và GLB

Native tạo PLY dẫn xuất sau biến dạng hình học. Mỗi góc tam giác nhận đúng UV đã gắn; vị trí và normal ở các góc được kiểm trùng chính xác với packet trước bước này. Định danh bộ phận được giữ, kể cả mesh inline chỉ có một bộ phận.

GLB động tách đỉnh tại những đường ráp UV cần thiết. Mỗi đỉnh xuất giữ ánh xạ về chỉ số đỉnh gốc. Vị trí nghỉ, JOINTS, WEIGHTS, target vị trí và normal của khuôn mặt cùng target hiệu chỉnh normal đều lấy qua cùng ánh xạ đã kiểm. Nguồn actor vẫn dùng mesh indexed ban đầu. Bộ đọc độc lập dựng lại ánh xạ từ các góc tam giác và dữ liệu đỉnh, sau đó đối chiếu metadata ánh xạ đã xuất.

## Nét vẽ theo mét

surface_paint tiếp tục dùng miền theo mét được giữ trong surface_domain. Hai miền tọa độ được nối bằng cùng các góc tam giác nguồn; mặt nạ nét vẽ được raster vào atlas vật liệu mới. Vùng không nhận nét vẽ giữ pixel texture nguồn.

Profile hiện tại yêu cầu toàn bộ chart nằm trong một tile vật liệu và giới hạn tổng phân bổ ở 16.777.216 giá trị mặt nạ. Tam giác UV suy biến có nét vẽ chạm vào bị từ chối, kể cả nét nằm hoàn toàn trong lòng tam giác. Các mặt dùng chung texel phải thống nhất alpha. Nét đang có tác dụng và footprint của bộ lọc còn phải có khoảng đệm khỏi đảo chart khác; các cạnh liên tục trong cả hai miền vẫn nối được. Consumer không tự chọn một mặt thắng khi hai mặt đòi nội dung khác nhau.

Nội dung cache được ghim theo mã triển khai, mảng Float32, ánh xạ lấy mẫu, kích thước ảnh và đầy đủ nét vẽ. Các dependency được kiểm lại trước khi công bố texture dẫn xuất.

material_atlas.pack_material_atlas cung cấp cách tách các thành phần liên tục trong cả hai miền khi chúng cần giá trị sơn khác nhau tại một đường ráp. Mỗi thành phần được đưa vào một hình chữ nhật có khoảng đệm 16 pixel nguồn. Công cụ chép nguyên texel từ ảnh nguồn và chỉ dịch tọa độ theo số pixel nguyên; không đổi kích thước ảnh từng mảng hay trộn tọa độ theo mét. Báo cáo ghi đầy đủ phạm vi tam giác, vùng cắt, vị trí mới và sai lệch tọa độ lấy mẫu sau chuẩn hóa Float32.

## Adapter MakeHuman và texture mí

appearance_makehuman.makehuman_coordinates đọc OBJ và ancestry đã ghim, trả UV của anatomy và các mí được chọn. Anatomy và phần collar giữ đúng tọa độ góc từ nguồn. Phần sleeve của mí mới dùng một miền được tạo có chủ đích, nối đúng biên nguồn và hai khóe mắt; báo cáo ghi rõ phần được tạo này.

appearance_texture.extend_periocular_texture tạo một atlas riêng cho mí bằng cách lấy da xung quanh hốc mắt theo phép phản xạ xuyên tâm trong linear RGB. Ảnh diffuse gốc giữ nguyên. Pixel ngoài biên hốc mắt và dải 1,5 pixel sát biên giữ nguyên; vùng từ 1,5 đến 3,5 pixel chuyển dần sang phần tạo mới. Dải giữ nguyên bao phủ footprint bilinear tại biên. Đây là cách tạo diện mạo cho mô mí mới, không phải dữ liệu da mí đã đo.

## Phạm vi kiểm

Các bộ kiểm riêng bao phủ quyền sở hữu, nguồn thay đổi, lỗi UV, dấu vẽ, phép kéo dữ liệu skin và morph qua đường ráp, pixel của texture mí và tính liên tục biên. Bằng chứng nhân vật thật, GLB động, mở lại dự án và đánh giá hình ảnh được ghi riêng trong evidence/character_appearance_v051. Những kiểm này không tự xác nhận chất lượng nhân vật hoàn chỉnh hay toàn bộ mục tiêu Studio.
