# Bằng chứng làm mượt attachment v0.5.1

Mốc này đưa phép làm mượt hình học vào actor.smooth_surface và kiểm trên nguồn nhân vật thật qua GLB, gói dự án portable cùng renderer native. Việc nghiệm thu cơ chế trong phạm vi đã đo được ghi riêng với chất lượng nhân vật, diễn xuất và sản phẩm cuối.

## Nguồn đã vận hành

Nguồn đầu vào là kết quả surface_weight_lbs của progress.13. Thao tác công khai chọn face-actor-scalp-hair, profile retained_makehuman_quads, levels 2 và revision 64. Kết quả có revision 65; chỉ hình học tóc, binding được chọn cùng revision thay đổi. Mọi trường được bảo vệ của actor cha, vật liệu, timeline và các file đầu vào giữ nguyên theo [biên bản tạo nguồn](verification/public-author.json) và [kiểm nguồn độc lập](verification/source-independent.json).

Danh tính ứng dụng cuối là 71c2e05a8524a706628354ecf3732b7dd65aa390a663b6e780b905970bd7542b. SHA256 của project.json được vận hành là 1c6c74df4a275c20049672cfea54de31c8e7da3dd3254fea36446d579b43623a. [Bản ghi đóng băng mã](verification/implementation-freeze.json), [tham số và kết quả lệnh](verification/public-operation.json) cùng [kiểm byte cuối](verification/final-byte-audit.json) nối đúng nguồn, producer, consumer và helper đã dùng.

Thử nghiệm C trước đó dùng helper chẩn đoán và source.replace trên ứng dụng cũ. Đối chiếu xác nhận mesh tóc của C và lệnh công khai cuối trùng byte, song đó là hai thao tác trên hai danh tính nguồn khác nhau. Bằng chứng của C chỉ dùng để truy nguyên lựa chọn hình học. [Biên bản đối chiếu C với thao tác công khai](verification/diagnostic-to-public-source-equivalence.json) không thay cho các consumer của bản cuối. Clip 88 khung progress.11 cũng giữ nguyên danh tính lịch sử.

## Hình học, UV và quyền chỉnh sửa

Phép làm mượt dùng vị trí và UV đang được chỉnh sửa, mang độ dời tư thế nghỉ hiện hành của cha vào lưới điều khiển rồi gắn lại theo profile biến dạng cũ. Pháp tuyến được dựng lại trên bề mặt đã làm mượt. UV vẫn theo từng tam giác gốc, giữ các bản sao ở đường ráp và chủ sở hữu của từng góc UV.

Lưới tóc đầu vào có 2.061 đỉnh hiển thị, tương ứng 1.755 đỉnh điều khiển sau nối seam. Kết quả có 28.962 đỉnh hiển thị và 53.504 tam giác. Consumer độc lập tự đọc binary PLY và tự dựng phép chia theo mặt, cạnh, đỉnh, không import mã Imaginery. 22 phép kiểm đạt gồm nguồn được bảo vệ, tư thế nghỉ hiệu dụng, topology, sparse correspondence, gốc tam giác, UV, pháp tuyến và vật liệu. Toán tử còn được đối chiếu bằng sáu kênh thử xác định trước ngoài hình học thật. Số đo đầy đủ nằm trong [source-independent.json](verification/source-independent.json).

[Bộ kiểm triển khai](verification/tests-final.xml) có 78 ca đạt: 26 ca mới và 52 ca liên quan. Phạm vi gồm hai profile attachment, chỉnh sửa hiện hành, seam UV, biên, đầu vào không hợp lệ, yêu cầu cũ, undo, GLB động và relocation. API hiện chỉ nhận một bộ phận với metadata hình học, vật liệu thông thường. Dữ liệu sở hữu thêm, gồm chính dấu vết smoothing đã có, sơn hay tọa độ vật liệu riêng, bị từ chối. Vì vậy các phép kiểm này không nghiệm thu làm mượt lặp lại trên đầu ra của lệnh. [Hợp đồng API](../../docs/api/attachment_smoothing_v051.md) ghi điều kiện chi tiết.

## GLB và bản portable thực

Bản GLB được tạo qua lệnh xuất công khai, kích thước 103.266.664 byte, SHA256 2c0b175fb8d99bda20ffea37e10b8cf46ac7811a313f84cb02ec21f8edc2e8c1. Gói .imaginery.zip do project.bundle tạo có 47.348.451 byte, SHA256 9a4c9c6c0468f014dc47b6fe7d5dff9a1e734a38d3253a3f55452f5457c45c42. [Tóm tắt consumer](verification/actual-consumer-summary.json) nhận diện cả hai tệp cùng config và từng helper.

Consumer kiểm sáu thời điểm attachment: 0; 0,37; 25/48; 1,2; 29.952/22.050 và 87/48 giây. Phần cha dùng cùng năm mốc đầu và mốc cuối 1,7999999523162842 giây. Hai mốc cuối được giữ riêng để kiểm đúng đồng hồ của từng phần.

- Hai bộ phận attachment mỗi thời điểm: sai khác vị trí lớn nhất 19,66 nm; sai khác thành phần pháp tuyến lớn nhất 0,05947 ppm; UV khớp chính xác.
- 16 bộ phận cha mỗi thời điểm: sai khác vị trí lớn nhất 35,97 nm; sai khác thành phần pháp tuyến lớn nhất 0,40212 ppm.
- 19 gán vật liệu hiển thị, 10 vật liệu: sai khác kênh lớn nhất được ghi là 0,00196072; các nhóm kiểm vật liệu đều đạt.
- Tập thời điểm native gồm bảy thời điểm. 19 bộ phận mỗi thời điểm tạo 133 phép so sánh mesh, tất cả trùng byte giữa dự án gốc và bản mở lại.

Gói ZIP được khôi phục bằng consumer archive độc lập trong một tiến trình Python mới. SHA256 project.json sau đổi vị trí là 6d710787482a53fce2f3079d7c07bf258d0d2717a747bddb8fc534d3982fef54. Consumer kiểm lại GLB, vật liệu, đồng hồ và nguồn trên bản này; 137 tệp archive không thay đổi, mọi đường phụ thuộc đã nằm trong dự án khôi phục, tham chiếu âm thanh và alignment được giữ. [Số đo gốc](verification/actual-consumer-measurements.json) ghi kết quả của cả hai phía. Kiểm byte cuối còn đối chiếu 134 tệp phụ thuộc của mỗi phía.

## Ảnh native và phạm vi quan sát

[Ảnh trước chính diện](native/before-front-critical.png), [ảnh sau chính diện](native/after-front-critical.png), [ảnh trước góc nghiêng](native/before-oblique-critical.png) và [ảnh sau góc nghiêng](native/after-oblique-critical.png) được dựng tại 25/48 giây. Hai vệt tối hẹp dựng đứng phía phải trán trong nguồn trước không còn ở ảnh sau. Mép tóc phía trước và đường bao bớt gãy góc; các mảng shading góc cạnh lớn trên cap giảm. [Ảnh neutral](native/after-front-neutral.png) và [ảnh return](native/after-front-return.png) vẫn giữ nét đỏ trên má, hình cổ/vai đang bị cắt và cổ áo xanh. [Biên bản xem ảnh](verification/still-visual-review.json) ghi rõ các giới hạn quan sát.

Một ảnh chính diện được dựng lại sau khi giải nén ZIP vào dự án mới. Điều kiện chung là Mitsuba CPU, 480 × 600, 64 spp, hai luồng, seed 183, max depth 5, không denoise và không AOV. [Ảnh mở lại](native/reopened-front-critical.png) cùng ảnh gốc có PNG 387.156 byte, SHA256 85bb1948c9ae483887436e499d8878349f16beedd2d36cd0b55af96059ed2011. Raw EXR ở hai phía có 2.593.257 byte, SHA256 be5c4fb97b1fded880031cf52e87723aa8df3dd42521cf417323f5fd7a19b133. [Biên bản PNG/EXR](verification/native-reopen.json) xác nhận cả hai định dạng trùng từng byte. Phạm vi này là một camera, một tư thế và cấu hình CPU cố định.

## Chuỗi chuyển động

Chuỗi mới có 45 khung native ở 24 fps, dài 1,875 giây, 360 × 450 và 24 spp. R2 dùng lịch sử của 18 bộ phận biến dạng; cả render hình và thu dữ liệu chuyển động thực dùng hai luồng đã yêu cầu. Bộ đọc độc lập kiểm đủ đồng hồ hình và âm thanh. Bản chỉ OIDN được ghép từ các khung đối chứng đã có, giữ riêng clip R2 và toàn bộ raw. Đã xem đủ 45 khung của mỗi bản; chất lượng cảm nhận R2 và nhân vật chưa được nghiệm thu.

Chất lượng cảm nhận của R2 chưa được nghiệm thu. Quan sát cùng khung trong lượt chốt cho thấy một phần đường trán và mặt cổ đã có ở ảnh chỉ OIDN hoặc raw, còn dải ngang bên phải tóc và mảng tối cổ ở một số khung rõ hơn sau R2 kết hợp OIDN. Biên bản chẩn đoán và bản xem chỉ OIDN được hoàn tất riêng từ những khung native đã giữ. Replay từ dữ liệu đã giữ tái tạo đúng kết quả R2. Đối chiếu cùng khung 256 spp đo được RMSE RGB tuyến tính của R2 bằng 1,23349 lần bản chỉ OIDN trong vùng tóc đã chọn và 1,36021 lần trong vùng cổ đã chọn. Một pixel tóc được lấy mẫu lại cải thiện dưới R2; pixel cổ được kiểm cho thấy giữ lịch sử sáng quá mức trước OIDN cuối. Đây là phép đối chiếu hữu hạn, không quy mọi khác biệt thành artifact. [Chẩn đoán nhân quả](verification/r2-frame6-causal-findings.json) và [đối chiếu 256 spp](verification/frame6-reference256-comparison.json) giữ đầy đủ điều kiện và số đo.

## Lượt thất bại được giữ

Lần consumer A thiếu đường runtime cho trimesh, dừng trước xuất GLB. [Lỗi A](verification/consumer-a-failure.json) và [kiểm bảo toàn sau lỗi](verification/consumer-a-preservation.json) giữ nguyên. Lần B dùng môi trường đã định danh rồi hoàn thành các kiểm nêu trên.

Lần mở lại native đầu tiên lỗi import helper, giữ tại [native-reopen-a-failure.json](verification/native-reopen-a-failure.json). Kết quả native_reopened_b có biên bản riêng. Các lần sửa kỳ vọng hoặc fixture trong test triển khai cũng được nhận diện trong bản đóng băng; không gộp thành kết quả đạt của lượt cuối.

## Phạm vi đạt và còn mở

Đã có bằng chứng cho một thao tác làm mượt có nguồn gốc trên cage hợp lệ, bảo toàn các trường được bảo vệ, GLB động, portable ZIP mở lại và cặp PNG/EXR ở điều kiện nêu trên. Hai vệt tối dọc là mục tiêu hình ảnh đã được quan sát xử lý trong các ảnh đối chiếu.

Toàn bộ trạng thái tóc, cổ/vai, mí khép, quang học mắt, giải phẫu và diễn xuất chưa được nghiệm thu. Các kiểm cơ chế không đóng mục tiêu sáu nhân vật, game thị trấn, hai chế độ phim hay chất lượng sản phẩm cuối. [Chỉ mục công việc](../../docs/development/attachment_smoothing_work_index.json) giữ từng nghĩa vụ cùng bằng chứng và phần còn mở.

## Lưu bằng chứng và mở lại

[Biên bản mở lại archive](retention/development.json) xác nhận mọi file được giữ có đúng byte và mode đã khai báo. Từng nhóm file được tạo lại và đọc kiểm trong các batch tạm; toàn bộ cây không được giữ đồng thời trên đĩa. Chế độ replay toàn cây vẫn được cung cấp riêng. Gói mới lưu phần thay đổi và tham chiếu chính xác các object đã công bố trong progress.13. [Manifest vận chuyển](retained-development/transport-manifest.json) cùng manifest predecessor xác định toàn bộ archive part. Công cụ tools/retain_incremental_evidence_v051.py mở lại các part này; không đọc những đường scratch lịch sử. Dự án portable thực và GLB nguyên byte nằm trong public-operation/actual_consumer_b/original/candidates của tập mở lại. Lệnh replay của công cụ liệt kê tham số qua --help.
