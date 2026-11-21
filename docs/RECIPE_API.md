# Recipe Python

Trong tab Recipes, một file Python định nghĩa hàm build(scene). scene là Builder chứa bản sao nguồn hiện tại. Bấm Run chạy file trong một tiến trình riêng; sau khi hàm kết thúc và source hợp lệ, studio commit một revision. Một lần Undo hoàn tác toàn bộ lần chạy. Save chỉ lưu mã và không thực thi.

Mỗi recipe được lưu theo ID từ tên file. Nội dung được hash và lưu bản bất biến trước khi chạy. Phiên bản bytes đã hash chính là phiên bản được thực thi. Lỗi hoặc hủy trước commit giữ nguyên source. Đây là Python do người dùng chạy có chủ ý, với quyền của tiến trình ứng dụng; không phải sandbox bảo mật.

## Chạy lại

Studio ghi danh sách entity và light do recipe tạo. Khi chạy lại cùng tên file, những đầu ra này được dựng lại với ID ổn định. Chỉnh tay position, rotation, scale, material, visible và parent trên đầu ra được giữ qua lần dựng lại. Sửa trực tiếp hình học trong mã dùng giá trị mới. Các đối tượng khác của dự án được giữ nguyên. Code không gọi finish(): studio tự commit sau build(scene).

## Đơn vị

Kích thước và vị trí tính bằng mét, Z hướng lên, rotation Euler theo độ. ID là chuỗi ổn định. Hình học nhập không bị tự chuẩn hóa kích thước.

## Vật liệu và tài nguyên

scene.material(id, **properties) tạo hoặc cập nhật material. Các thuộc tính chính: type, base_color, roughness, metallic, ior, transmission, clearcoat, anisotropic, sheen, opacity, textures, fields, medium và native.

scene.pbr(asset_id, id=None, size_m=None, **properties) dùng bộ texture đã đóng gói. size_m là kích thước vật lý mỗi lần lặp texture. Các normal map Poly Haven dùng metric UV được chuyển convention có provenance, giữ nguyên độ phân giải nguồn. Các bản đồ glTF/OBJ giữ convention nhập riêng.

scene.import_asset(asset_id, position, rotation, scale, instance, material_override, import_options) nhập một tài nguyên trong catalog. scene.hdri(asset_id, strength, rotation) gắn HDRI cục bộ.

Các ID PBR và model có trong assets/library/manifest.json. Mỗi asset ghi nguồn, giấy phép và SHA256.

## Hình học

scene.box(id, size, material, position, rotation, bevel) tạo hộp có bevel hình học. scene.plane(id, size, material, position, rotation) tạo mặt phẳng metric UV. scene.cylinder và scene.sphere tạo hình học native.

scene.wall(id, width, height, thickness, material, position, rotation, openings) dùng compiler Ink. Mỗi opening có id, kind, width, height, x, z. Có thể gắn frame, door_leaf và glass_pane bằng params.opening_binding với wall_id/opening_id; thay cửa sẽ cập nhật mesh và collider theo nguồn.

scene.add(id, kind, material, position, rotation, scale, params, geometry, tags) dùng các loại hình học đã hỗ trợ. params.source_mesh chứa vertices/faces và UV/normal tùy chọn cho mesh tự tạo. params.source_rounded_box chứa size/bevel cho hình học có kích thước chỉnh được.

scene.cloth tạo lưới nếp gấp xác định, không phải mô phỏng vải. scene.puddle tạo thể tích nước mỏng có mặt trên phẳng và normals cạnh riêng.

## Ánh sáng, camera, timeline

scene.light(id, position, intensity, color, size, rotation, kind, target) tạo light; target tự tính hướng phát. Area light là mặt phát sáng thật và có thể nhìn thấy nếu nằm trong khung hình.

scene.camera(position, target, fov, **properties) cập nhật camera. Aperture radius và focus distance tính bằng mét; exposure theo EV; shutter theo giây và áp dụng cho temporal integration khi xuất video.

scene.track(target, property, values) thêm track keyframe từ các cặp thời gian/giá trị. Timeline được đánh giá khi render, không ghi đè source gốc.

## Tương tác sâu

scene.source là dict nguồn đầy đủ có entities, materials, lights, camera, environment, timeline. Source phải qua validate trước commit. Sửa một source có revision cũ bị từ chối để không ghi đè thay đổi mới từ UI hoặc agent khác.

## Dữ liệu của recipe từ v0.4.0

recipe_run nhận input_files là mapping tên sang đường dẫn. File recipe có thể khai INPUT_FILES ở cấp module bằng literal mapping, với đường dẫn tương đối theo thư mục script. Trong build(scene), scene.input_path(tên) trả đường dẫn dữ liệu đã được giữ cho lượt chạy.

Runner giữ script, byte input khai báo và output theo nội dung. Một lần chạy sau ghi lại cùng tên mesh không làm đổi dữ liệu đã gắn với revision trước. Record recipe chứa input_files cùng SHA-256 và phạm vi dependency để bundle có thể chuyển máy và chạy lại từ input đã giữ.

Runner từ chối commit khi quan sát được Python đọc file ngoài closure đã khai báo. Các đường đọc trong thư viện native, mạng và môi trường chưa được xác minh; cơ chế lưu input không phải sandbox hoặc chứng minh hermetic cho mọi code Python. Recipe tạo hình procedural không cần catalog tài nguyên có thể chạy khi chưa có manifest library; recipe gọi asset catalog vẫn cần tài nguyên tương ứng.

Nếu project đang có active repair, source đề xuất từ recipe chịu cùng phép kiểm target và field như sửa từ UI/MCP. Mục tiêu và tiêu chí của project không được thay ngầm qua source.replace.
