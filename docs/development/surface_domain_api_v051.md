# Miền bề mặt có đơn vị mét trong authoring

## Nguồn và đầu ra

SurfaceDomain giữ tọa độ vật liệu riêng cho từng phần lưới. PLY nguồn tiếp tục giữ UV đang chỉnh sửa; mỗi miền có định danh ổn định, entity và part sở hữu, biểu đồ bề mặt cùng các tham chiếu bất biến tới nguồn và lịch sử ánh xạ.

Phạm vi hiện hành là lưới tam giác cứng, chỉnh được, có UV đã khai rõ đơn vị. Actor, skin, morph và tài sản nhập còn thuộc đường bảo toàn deformation có chủ dữ liệu riêng. Việc gắn miền bề mặt từ chối những chủ đó. Một lưới cứng đã tách tường minh có thể dùng đường authoring này.

## Thao tác công khai

authoring.edit và authoring.step nhận danh sách surface_domains. Mỗi mục cần entity_id, expected_mesh_sha256, uv_units và metre_scale; part_id xác định phần khi có nhiều phần. Những thao tác này dùng nguyên session_id, base_revision, expected_checkpoint và action_id của phiên authoring.

- uv_units bằng metres: UV nguồn đã theo mét; metre_scale phải là hai giá trị 1.
- uv_units bằng scaled: metre_scale là hai hệ số mét trên một đơn vị UV, hữu hạn và dương.
- expected_mesh_sha256 xác định đúng PLY hiện tại. Thao tác kiểm chủ, dữ liệu và đơn vị của toàn bộ danh sách trước khi ghi miền.
- Mỗi giao dịch chọn một nhóm thao tác hình học, UV, refinement hoặc gắn miền. Các patch nguồn khác tiếp tục qua kiểm chủ và các trường được bảo vệ của phiên.

Kết quả surface_measurements giữ tham chiếu miền, PLY nguồn và phép đo diện tích, mật độ hình học cùng Jacobian của miền. Gắn miền không đổi đỉnh, mặt, normal hay UV nguồn. Gọi lại cùng action_id với cùng yêu cầu dùng cơ chế idempotency của phiên.

authoring.read với geometry.include_surface_domain bằng true trả định danh miền, tọa độ vật liệu của trang đỉnh được chọn và phép đo hiện tại. geometry.include_uv vẫn trả UV của PLY nguồn. Hai loại tọa độ được đọc riêng để AI biết điều đang chỉnh và điều vật liệu đang dùng.

## Giữ chi tiết khi thay lưới

uv_atlas ghi ánh xạ chính xác từ đỉnh seam mới về đỉnh nguồn và từ mặt mới về mặt nguồn. topology_refinements ghi các đỉnh được thêm bằng trọng số barycentric hữu tỉ. Các bước có thể xen kẽ trong cùng lịch sử, vẫn đọc được witness centroid v1 đã có.

Miền bề mặt chuyển tọa độ theo các ánh xạ đó. Mỗi witness phải dựng lại được từ các file nguồn đã ghim hash. Một phép remap giữ đủ miền của mỗi mặt bằng một bản sao tam giác hoặc một quạt tam giác nội tiếp đầy đủ; miền thiếu, chồng, đảo hướng hoặc tham chiếu không khớp bị từ chối.

Khi producer dựng lại một baseline tương thích, lịch sử atlas đã tác giả chấp nhận được giữ, rồi chuyển delta vị trí và UV sang baseline mới. Các nét nặn cục bộ và miền vật liệu vẫn thuộc phần nguồn của chúng. Đổi số đỉnh hoặc mặt ngoài correspondence đã lưu cần một adapter tương ứng trước khi tái sinh.

## Renderer, GLB và dự án di động

prepare_snapshot sinh PLY consumer có hình học và normal giữ nguyên, còn UV vật liệu lấy từ miền. Renderer native và export GLB cùng dùng snapshot này. Snapshot không ghi ngược các tọa độ vật liệu vào UV đang chỉnh trong nguồn.

Các tham chiếu miền, root, parent, PLY và ánh xạ đi qua DependencyClosure hiện có. Di chuyển hoặc đóng gói dự án có thể đổi đường dẫn; định danh miền dựa vào nội dung gốc và chủ, nên vẫn ổn định. Consumer đọc lại file thực, kiểm byte, hình học và tọa độ vật liệu.

Đường export giữ skin, morph hoặc animation nhập không được lấy lại UV cũ thay cho một miền đã gắn. Export từ chối sự phối hợp chưa có adapter; static_snapshot tường minh tiếp tục dùng mesh đã compile khi được gọi trực tiếp với snapshot hợp lệ.

## Đo và kiểm

Phép đo miền dùng hệ tọa độ cục bộ theo mét. Báo cáo phân biệt diện tích bề mặt, diện tích miền, mật độ đỉnh/mặt và mức co giãn của tọa độ. Mật độ texel còn phụ thuộc kích thước texture và phép biến đổi vật liệu; công cụ đo miền không tự nhận đã kiểm mật độ pixel hay chất lượng hình ảnh.

Bài mẫu la bàn bổ sung phép đo thực của các texture được dùng, các điểm lấy mẫu gốc, vùng được bảo vệ, ảnh native cùng góc nhìn, chỉnh lưới, thêm part và tái sinh. Kết quả đã chạy, giới hạn lưới cứng và công việc tiếp nối được theo dõi trong [surface_domain_work_index.json](surface_domain_work_index.json).
