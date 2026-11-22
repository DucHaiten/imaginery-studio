# Dựng khối, lưới và chi tiết bề mặt từ nguồn chung

Ngày quyết định: 23/11/2026. Phạm vi bản cập nhật: nghiên cứu nguồn và hướng triển khai. Tài liệu này chưa xác nhận một tính năng tích hợp mới hoặc kết quả hình ảnh mới.

Áp dụng cùng [chính sách kiểm chứng hiện hành](qualification_policy_2026_11_23.md). Ý tưởng của người dùng là dùng cách tạo hình của Ink cho khối và nét ban đầu, chuyển sang lưới ít mặt để tiếp tục nặn, rồi dùng các mẫu nhỏ để tạo màu, hạt, vân và hoa văn.

## Quyết định

Chọn hướng này và giữ khối nguồn trong suốt quá trình. Một trường khoảng cách có dấu, gọi là SDF, hoặc mesh đã được tác giả chỉnh sẽ cung cấp dữ liệu cho cả bản xem bằng splat và lưới chỉnh sửa. Trích lưới trực tiếp từ bề mặt của khối nguồn thay cho một bước tự nối các điểm lấy mẫu. Đường này tận dụng cấu trúc hình học đã có trong Ink và giữ được dữ liệu để dựng lại.

Độ phân giải hình học và mật độ chi tiết bề mặt được điều khiển riêng. Lưới nhận đủ cạnh và mặt cho đường viền, khớp và biến dạng đã chọn; màu, hạt và nét nhỏ được lấy mẫu từ miền bề mặt. Khi chi tiết thực sự đổi hình thể hoặc đường viền, nó thuộc displacement hoặc hình học. Thêm chi tiết màu không tự buộc tăng số mặt của toàn bộ vật thể.

## Những gì đã có và đã đọc trong mã

Bản vendored của Studio tham chiếu Ink 14f79c2d062b101fe5f8f69db46ae7f71b801d4a. Upstream được đối chiếu tại commit 9d896c2889cc825d23b4e3606ccab15c0536359d ngày 23/11/2026 theo Asia/Saigon. Những mô tả sau dựa trên mã, không thay cho một lần nghiệm thu sản phẩm của Studio.

- [sculpt.js](../../vendor/ink/src/sculpt.js) xây các khối SDF và lấy mẫu bề mặt thành splat. [builder.js](../../vendor/ink/src/builder.js) giữ vị trí, mật độ, covariance, màu và thông tin chuyển động của mỗi splat. Biểu diễn này có vị trí và hướng trong không gian 3D.
- [pz-export-model.js](../../vendor/ink/src/kit/pz-export-model.js) có fromSdf và fromSculpt, các phương pháp trích lưới, giảm mặt, topology guides, partTags và sampleSurface. [Tài liệu upstream](https://github.com/siliconjungle/shapeshift-labs-ink-studio/blob/9d896c2889cc825d23b4e3606ccab15c0536359d/README.md) mô tả đường xuất mesh từ khối sculpt và giữ seam, sai số hình học, hướng dẫn topology.
- [worker.cjs](../../vendor/ink/worker.cjs) hiện gọi fromSdf với Surface Nets cho các dạng được hỗ trợ, dùng đơn vị mét và xuất mesh; [geometry.py](../../app/imaginery/geometry.py) giữ nhận diện compiler và phụ thuộc. Đây là adapter source mesh đang dùng, chưa phải toàn bộ quy trình authoring bằng splat.
- [fields.py](../../app/imaginery/fields.py) đã lấy mẫu theo tọa độ bề mặt có đơn vị mét và tạo các kênh vật liệu. [authoring_topology.py](../../app/imaginery/authoring_topology.py) có witness cho refinement và chuyển delta; [authoring_uv.py](../../app/imaginery/authoring_uv.py) có correspondence cho atlas. Việc ghép atlas đổi topology với chuỗi refinement còn mở.
- [glb-bake.js](../../vendor/ink/cli/glb-bake.js) có đường bake vật liệu từ mẫu bề mặt. Adapter Studio hiện xuất GLB với textureSize bằng 0 và cung cấp vật liệu dự án theo đường riêng; khả năng bake của Ink không được ghi thành một tích hợp đã nghiệm thu của Studio.

Upstream mới có voxel/relief từ SDF, adaptive sculpt sampling, surface brushwork và stable detail theo kích thước chiếu. Các module đó chưa có trong vendor hiện tại; quyết định này không nâng dependency hoặc mặc nhận chúng đã được tích hợp. Nguồn đối chiếu: [voxel surface](https://github.com/siliconjungle/shapeshift-labs-ink-studio/blob/9d896c2889cc825d23b4e3606ccab15c0536359d/docs/voxel-surface.md), [adaptive sampling](https://github.com/siliconjungle/shapeshift-labs-ink-studio/blob/9d896c2889cc825d23b4e3606ccab15c0536359d/docs/adaptive-sculpt-sampling.md), [surface brushwork](https://github.com/siliconjungle/shapeshift-labs-ink-studio/blob/9d896c2889cc825d23b4e3606ccab15c0536359d/docs/surface-brushwork.md) và [stable detail](https://github.com/siliconjungle/shapeshift-labs-ink-studio/blob/9d896c2889cc825d23b4e3606ccab15c0536359d/docs/stable-detail.md).

## Phần triển khai tiếp nối

Thực hiện trên đường ProjectStore, StudioService và AuthoringSession hiện có. Khối hoặc mesh nguồn giữ entity ID, part ID, revision và các chỉnh sửa đã chấp nhận. Splat preview, mesh và texture là các đầu ra đọc cùng nguồn; chúng không tạo các bản cảnh có quyền ghi cạnh tranh.

- Dựng khối và nét chính, giữ nguồn có thể sửa. Sinh lưới ít mặt bằng adapter đã có, với sai số hình học và vùng cần giữ cạnh được khai báo theo bài cụ thể.
- Bổ sung SurfaceDomain bền vững cho từng phần: đơn vị mét, chart ID, seam, hướng tiếp tuyến và liên kết về mặt nguồn. Đặt nét, pattern và các kênh vật liệu vào miền này. Khi refinement hoặc atlas đổi topology, lưu correspondence để chuyển phần đã nặn và vẽ.
- Nối việc sửa lưới và bề mặt qua checkpoint sở hữu tác vụ; sau mỗi thay đổi có thể xem, sửa tiếp, mở lại và xuất bằng đường thường của Studio. Dùng một đồ vật hữu hạn để kiểm cơ chế trước khi mở rộng sang nhân vật và biến dạng.

Đây là ba phần của một quy trình, không phải yêu cầu phải hoàn tất mọi khả năng của Ink trước khi có phiên bản tiến độ. Chọn phần đã đủ phụ thuộc, tạo đầu ra quan sát được và công bố đúng phạm vi đã kiểm.

## Màu, vân và phản ứng ánh sáng

Màu, hoa văn và hạt đi vào base color. Độ nhám và phản ứng vi bề mặt đi vào roughness cùng normal hoặc bump. Chi tiết đổi hình thể đi vào displacement hoặc mesh. Các kênh đọc cùng miền và seed để chi tiết nằm cùng vị trí khi sửa hoặc dựng lại. Đèn, camera và vật liệu của cảnh quyết định ánh sáng ở lần render; kết quả vẫn phản ứng khi thay đèn và góc nhìn.

Mật độ lấy mẫu có thể tăng tại vùng cần chi tiết mà không tăng đồng loạt toàn bộ vật thể. Mức tăng, sai số giữ hình và chi phí được đo trên bài cụ thể. Khả năng tiết kiệm thời gian, token hoặc công nặn là giả thuyết của hướng triển khai, chưa có số đo so sánh mới trong bản này.

## Bằng chứng cho mốc triển khai đầu tiên

Giữ cùng một vùng bề mặt để đối chiếu trước và sau thêm part, sửa lưới, tạo atlas và dựng lại. Kiểm chi tiết đã vẽ, vị trí nét, kích thước vật lý, hình thể và các chỉnh sửa được chấp nhận. Quan sát ảnh từ camera đã khai báo, thay ánh sáng để xem phản ứng vật liệu, rồi mở và giải mã bản xuất bằng consumer tương ứng. Đo thời gian, dữ liệu và bộ nhớ khi thực sự chạy; chỉ kết luận lợi ích tiết kiệm nếu có phép so sánh cùng đầu vào và mức chất lượng.

Bằng chứng hiện tại tiếp tục là các cơ chế tài sản và refinement trên implementation 419b2063a7bbe8f1946ba084ef658decff8b4b67aef781434ed099287a5994ef, được liệt kê trong [chỉ mục công việc](production_asset_work_index.json). Chưa có lần chạy mới trong quyết định này chứng minh chất lượng nhân vật, game thị trấn hoặc hai bài phim.
