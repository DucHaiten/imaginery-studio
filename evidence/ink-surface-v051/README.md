# Ink đọc cùng nguồn đồ vật của Studio

Mốc v0.5.1-progress.19. Implementation e95f915898121ca13fb0592f0d64fe1de97f297a8e727c52365ae4eb29f437c5. Đầu việc INK-SOURCE-01, theo hướng kỹ thuật đã xác nhận ngày 23/11/2026.

## Kết quả đã chạy

Lệnh ink.observe đọc nguồn hiện hành qua ProjectStore, chuẩn bị cùng mesh và vật liệu mà native dùng, xuất GLB có đủ texture rồi lấy mẫu bằng bản Ink đã ghim. Nó giữ nguồn, bản biên dịch, GLB, ảnh, thông số và định danh consumer trong một observation riêng. Nguồn chỉnh sửa vẫn thuộc ProjectStore và AuthoringSession.

Đồ vật thử là một hộp thiết bị có mặt đồng hồ, quai, chân và nút. Trong lượt B, các thao tác thông thường đã gắn miền bề mặt có đơn vị mét, vẽ một nét đỏ, thêm tai bên hông, tạo lại atlas, chia nhỏ một vùng mặt rồi đẩy vùng đó 12 mm. Nguồn cuối có 14 bộ phận, 438 đỉnh và 366 tam giác, ở revision 6.

![Nguồn cuối qua native](attempt_b/native-final.png)

![Cùng nguồn cuối qua Ink](attempt_b/ink-final.png)

- Sau khi thêm bộ phận, 11 kiểm tra xác nhận toàn bộ metadata, phụ thuộc, miền bề mặt, nét sơn và bản đồ vật liệu của phần cũ giữ nguyên. Bộ đọc GLB độc lập tìm đủ 24 đỉnh và 12 tam giác của tai mới.
- Tạo atlas giữ tọa độ vật liệu của từng đỉnh. Ảnh Ink ngay sau thêm part và sau tạo atlas trùng từng byte.
- Chia nhỏ rồi sửa hình học giữ chính xác 117 đỉnh gốc được bảo vệ, các tọa độ vật liệu và phần không được chọn. Nét sơn và bản đồ vật liệu biên dịch giữ nguyên.
- Bộ đọc pygltflib, NumPy và Pillow đối chiếu đủ 14 part của GLB cuối. Vị trí, mặt, tọa độ vật liệu và pixel base color của panel khớp trong phạm vi đã khai.
- Dự án portable được giải nén ở đường dẫn khác và mở bằng tiến trình Python mới. Cả chín kiểm tra mở lại đạt; ảnh Ink cuối dựng lại trùng từng byte với ảnh trước khi đóng.

[Báo cáo lượt B](attempt_b/qualification-summary.json), [giữ nguồn khi thêm part](attempt_b/part-addition-retention.json), [giữ bề mặt](attempt_b/surface-retention.json), [bộ đọc GLB](attempt_b/independent-glb.json), [mở lại portable](attempt_b/portable-reopen-summary.json).

[GLB thiết bị](exports/instrument.glb), [dự án mở lại](exports/instrument.imaginery.zip).

## Quan sát ảnh và phạm vi đạt

Hai AI đã xem ảnh thực. Bản native và Ink đều thể hiện vỏ, quai, chân, đồng hồ, nét sơn và tai bên hông. Vùng bị đẩy làm nét đỏ và các đường gần đó gấp theo hình học. Nguồn này là vật thể kiểm cơ chế với vùng biến dạng được cố ý giữ rõ.

Ở khoảng lấy mẫu 18 mm, ảnh Ink có 3.803 splat và nhiều khoảng hở hình tam giác. Ở 8 mm có 18.268 splat; ở 6 mm có 32.534 splat. Tăng mật độ giảm khoảng hở. Góc nhìn thay đổi vẫn cho thấy khe chéo trên mặt trước; độ phủ liên tục và chất lượng tài sản hoàn chỉnh chưa được nghiệm thu.

[Mật độ thấp](attempt_b/ink-coarse.png), [mật độ cao](attempt_b/ink-fine.png), [đổi góc nhìn](attempt_b/ink-camera.png), [đổi đèn](attempt_b/ink-lighting.png), [nhận xét của root](host-review-root.json), [nhận xét độc lập](attempt_b/host-review-independent.json).

Hai điều kiện editable_source_splat_mesh_join và surface_edit_retention đã có bằng chứng cho đồ vật lưới cứng này. P2 toàn bộ và sản phẩm cuối tiếp tục mở. Chất lượng nhân vật, phim và game giữ nghĩa vụ gốc trong kế hoạch.

## API và giới hạn được đo

ink.observe được gọi trên StudioService của dự án đang mở. entity_id là bắt buộc; part_id chọn một bộ phận nếu cần. expected_revision và expected_basis dùng cơ chế kiểm nguồn hiện có. settings nhận width, height, spacing_m, max_splats, seed, yaw_degrees, pitch_degrees, light_direction và ambient.

- Entity phải là mesh cứng ở gốc cảnh, đang hiển thị, không có skin, morph hoặc chủ sở hữu actor. Các dữ liệu ngoài phạm vi này bị từ chối trước khi tạo quan sát.
- Kích thước ảnh mỗi chiều từ 64 đến 1.024 pixel, số splat tối đa 100.000; khoảng lấy mẫu từ 0,1 mm đến 1 m. Seed là số nguyên từ 0 đến 2.147.483.647.
- GLB vào consumer tối đa 1.048.576 byte, tối đa 3.072 đỉnh và 3.072 tam giác. Tọa độ sau nhập nằm trong 12 m mỗi trục; diện tích lưới tối đa 60 mét vuông.
- Importer Ink ghim hiện làm tròn tọa độ với bước 10 µm, đưa vật thể về gốc giữa và mặt đất Y-up. Sai khác vị trí lớn nhất đo trên lượt B sau bù phép tịnh tiến là 5,5612 µm. GLB nguồn giữ nguyên dữ liệu và đơn vị mét.
- Ba ảnh vật liệu của fixture giữ 128 × 96 pixel trong nguồn và GLB; consumer Ink lấy lại thành 64 × 48. Các kích thước và hash thực nằm trong từng receipt.
- Preview dùng ánh sáng hướng và ambient đã khai, cùng cách phản ứng roughness của bản Ink ghim. Đèn cảnh native, phản ứng metallic và occlusion map không được tiêu thụ trong đường này. Bằng chứng không ghi tương đương vật liệu PBR giữa hai renderer.
- Worker được nhận diện riêng theo file, Node, bundle và module thực tải. Nguồn hoặc file đầu vào đổi trong khi chạy làm quan sát thất bại; ảnh cũ không được dùng để thỏa kiểm yêu cầu nguồn hiện hành.

Các GLB tạo ở các quan sát có thể khác hash tệp do thứ tự vật liệu và tên vật liệu sơn nội bộ. Kiểm độc lập xác nhận phần nhị phân và liên kết vật liệu sau chuẩn hóa tương đương. Hồ sơ giữ hash thực của từng GLB, không ghi chúng trùng từng byte.

## Chi phí và hồi quy

Ba ảnh native chạy ở 640 × 480, 48 mẫu/pixel, hai luồng CPU, mất khoảng 4,60 đến 7,43 giây cho mỗi thao tác. Mười lần quan sát Ink, gồm lần mở lại portable, chạy ở 512 × 384 và mất khoảng 6,05 đến 8,31 giây mỗi lần. RSS lớn nhất đo ở worker Ink là 412,82 MB. Đây là số đo riêng của cấu hình và máy chạy, chưa phải phép so hiệu năng ở cùng chất lượng hình ảnh.

28 ca của observer, 37 ca miền bề mặt/sơn/tác vụ/provenance, 17 ca bằng chứng thao tác và 23 ca bộ kiểm điều phối đều đạt. Bốn ca native ngoài phạm vi của nhóm bằng chứng thao tác không được chạy trong nhóm đó. Cảnh P1 được thực thi riêng bằng native trên implementation mới.

[Số đo từng lần chạy](run-metrics.json), [28 ca observer](observer-tests-status.json), [37 ca hồi quy](existing-regression-summary.json), [17 ca bằng chứng thao tác](operation-regressions.txt), [23 ca điều phối](guard-tests-status.json).

## Nguồn và bằng chứng được giữ

Lượt A đã đạt các bước ban đầu nhưng chưa có bước thêm part sau khi sơn. Nó được giữ nguyên cùng bản runner thực đã tạo nó. Lượt B bổ sung bước còn thiếu và chạy lại toàn bộ chuỗi trên cùng implementation ứng dụng. Hai lỗi tìm thấy trong quá trình triển khai đã được sửa trước các lượt cuối: mất vật liệu hiệu lực khi chọn riêng một part, và bằng chứng ink.observe cũ chưa bị vô hiệu sau thay đổi nguồn.

Toàn bộ dữ liệu thô, lịch sử quan sát, nguồn, GLB, EXR, PNG, request/result và các lần kiểm nằm trong archive nội dung có địa chỉ theo hash. Các hồ sơ và ảnh được liên kết ở đây có bản trực tiếp trong repo. [Manifest](evidence-archive-manifest.json) ghi đủ từng phần và hash của archive ghép.

Chạy join_evidence.py với đường dẫn ZIP đích để kiểm và ghép archive. Chạy evidence_archive.py verify với ZIP đó để kiểm mọi payload; chế độ restore nhận thêm thư mục đích để khôi phục đúng cấu trúc và nội dung. Hai helper này giữ nguyên mã đã dùng ở progress.18.

Lần chạy lại P1 dùng runner riêng gắn implementation mới và gọi nguyên helper/hợp đồng đã xuất bản. [Biên bản P1 hiện hành](p1-revalidation/revalidation-receipt.json) và [bằng chứng P1 progress.19](p1-qualification-progress19.json) tách biệt với hồ sơ progress.18.

[Quyết định mốc này](qualification-decision-progress19.json), [bằng chứng Ink](qualification-progress19.json), [đối chiếu đầu việc tiếp tục](p2-next-frontier.json).
