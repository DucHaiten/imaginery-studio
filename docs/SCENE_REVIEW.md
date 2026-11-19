# Ghi nhận hình ảnh của sáu cảnh

Cập nhật: 2026-11-19 11:04:15 UTC.

Tài liệu này được tạo từ frame.json của các lượt native render completed và ghi nhận xem ảnh lưu theo mã SHA-256. HTML trình bày ở ../REVIEW.html. Bản PNG đầy đủ được sao chép nguyên bytes vào evidence/review/frames; thumbnail chỉ dùng trong HTML.

## Cách chọn ảnh

Ưu tiên revision mới nhất có đầu ra hoàn thành; trong cùng revision, ưu tiên độ phân giải rồi số mẫu mỗi pixel. Nếu các thông số này bằng nhau, dùng lượt hero ghi trong báo cáo final-review, sau đó mới dùng thời gian ghi file. Job đang chạy, cancelled, failed và preview chưa hoàn thành không được chọn. Gallery không tự xác nhận ảnh mới đã được xem.

## 01_hallway: Hành lang sau mưa

Tên dự án: Service corridor at dawn.

- Nguồn hiện tại: revision 2. Ảnh: revision 2.
- Job: render_2fb88597461b. PNG native: 960 × 540 px, 48 spp.
- Renderer: Mitsuba 3.9.1, CPU LLVM/Embree, 4 luồng.
- Thời gian đo: dựng scene 8,09 s; native render 237,60 s; toàn lượt 249,76 s.
- Bộ lọc nhiễu: Intel Open Image Denoise.
- [PNG native](../evidence/review/frames/01_hallway/frame.png) · [Metadata gốc](../evidence/review/frames/01_hallway/frame.json).

Đã xem ảnh được chọn: render_2fb88597461b. 

Quan sát trên ảnh đã ghi nhận:

- Khung hình cho thấy hành lang dài, tường xanh có lớp bong và vệt ố, khung cửa, đường ống và tủ điện có nhãn 230 V.
- Ánh sáng cửa sổ đi vào không gian kín; các vũng nước trên sàn phản chiếu cửa sổ. Nhãn chữ hiện đúng chiều.
- Biên ảnh trong lượt này không còn dải pixel bị kéo dài do lấy mẫu ngoài vùng ảnh.

Phần chưa được xác nhận:

- Ảnh được xem ở 960 × 540 px. Lượt này chưa xác nhận độ chi tiết của toàn cảnh tại 3840 × 2160 px hoặc toàn bộ góc kiểm tra.

Mã SHA-256 của PNG được chọn: 29cef256faa42d6e0118a5f36521babb93f9c80856395574463c91b767eddaba.

## 02_dayroom: Phòng làm việc ven biển

Tên dự án: Coastal study in afternoon light.

- Nguồn hiện tại: revision 2. Ảnh: revision 2.
- Job: render_7380de77c73d. PNG native: 960 × 540 px, 48 spp.
- Renderer: Mitsuba 3.9.1, CPU LLVM/Embree, 4 luồng.
- Thời gian đo: dựng scene 10,29 s; native render 395,66 s; toàn lượt 409,43 s.
- Bộ lọc nhiễu: Intel Open Image Denoise.
- [PNG native](../evidence/review/frames/02_dayroom/frame.png) · [Metadata gốc](../evidence/review/frames/02_dayroom/frame.json).

Đã xem ảnh được chọn: render_7380de77c73d. 

Quan sát trên ảnh đã ghi nhận:

- Khung hình có hai cửa sổ nhìn ra bờ biển, rèm xếp nếp, tường sơn xanh cũ, sàn gỗ, bàn làm việc và ghế gỗ bọc đen.
- Bóng khung cửa đi qua thảm và sàn. Vải xanh vắt trên tay ghế; mép bàn và đồ vật tạo bóng tiếp xúc.
- Cảnh ngoài cửa sổ hiện xuyên qua khoảng mở, không bị một tấm đèn hình chữ nhật che toàn bộ.

Phần chưa được xác nhận:

- Ảnh ở 960 × 540 px chưa xác nhận chi tiết vải, cạnh vật thể và bề mặt sơn tại độ phân giải 4K; phần đệm ghế có vùng tối sâu ở góc máy này.

Mã SHA-256 của PNG được chọn: 97daa4e7eb6e561ea5fb568a77e5a255f812f141250bb96314d501b125f6d36e.

## 03_nightstreet: Đêm ở nhà nghỉ

Tên dự án: 03 / Rain at the motor court.

- Nguồn hiện tại: revision 36. Ảnh: revision 36.
- Job: render_2612bde630a2. PNG native: 960 × 540 px, 48 spp.
- Renderer: Mitsuba 3.9.1, CPU LLVM/Embree, 8 luồng.
- Thời gian đo: dựng scene 1,71 s; native render 47,13 s; toàn lượt 51,89 s.
- Bộ lọc nhiễu: Intel Open Image Denoise.
- [PNG native](../evidence/review/frames/03_nightstreet/frame.png) · [Metadata gốc](../evidence/review/frames/03_nightstreet/frame.json).

Đã xem ảnh được chọn: render_2612bde630a2. Parent đã xem toàn bộ PNG native 960 × 540 px ở revision 36.

Quan sát trên ảnh đã ghi nhận:

- Xe đỏ, biển MOTEL và phối sáng lạnh/ấm giữ bố cục của revision 34.
- Các vũng nước phản xạ ánh sáng xanh và đỏ. Không thấy dải pixel lỗi trong khung hình đã xem; metadata của lượt render ghi finite = true.

Phần chưa được xác nhận:

- Chưa có crop 4K của cảnh này được xem ở tỷ lệ 1:1. Lượt này chưa kiểm chứng toàn bộ vật liệu của xe và mép nước ở cự ly gần.

Mã SHA-256 của PNG được chọn: d522f8b486d704c473a8e847bfc39c0fc1c72733def4cde3a9aa4be70b2266b0.

## 04_forest: Dưới tán rừng

Tên dự án: 04 / Forest floor.

- Nguồn hiện tại: revision 3. Ảnh: revision 3.
- Job: render_1e7f230c54c2. PNG native: 960 × 540 px, 48 spp.
- Renderer: Mitsuba 3.9.1, CPU LLVM/Embree, 8 luồng.
- Thời gian đo: dựng scene 8,11 s; native render 91,18 s; toàn lượt 102,11 s.
- Bộ lọc nhiễu: Intel Open Image Denoise.
- [PNG native](../evidence/review/frames/04_forest/frame.png) · [Metadata gốc](../evidence/review/frames/04_forest/frame.json).

Đã xem ảnh được chọn: render_1e7f230c54c2. Đã xem ảnh native 960 × 540 px của revision 3.

Quan sát trên ảnh đã ghi nhận:

- Địa hình phía sau cụm rễ đã có độ dốc và đường biên uốn lượn; dải tiếp giáp nằm ngang thấy ở revision 2 không còn xuất hiện theo hình cũ trong khung hình này.
- Cụm rễ, thân cây, dương xỉ, đá và lá rơi vẫn hiện trong cùng cảnh. Phần đất dốc nhận vùng sáng tối và có cây mọc trên mặt đất.
- Hậu cảnh vẫn chứa ảnh môi trường HDRI; đây là kiểm tra một góc camera cụ thể.

Phần chưa được xác nhận:

- Chưa xác nhận tính liên tục giữa địa hình và hậu cảnh trên cả sáu góc kiểm tra hoặc dọc toàn bộ camera path.
- Chưa có ảnh 4K của cảnh này và chưa kiểm nhấp nháy lá, mép alpha trong video.

Mã SHA-256 của PNG được chọn: 6a63501c2051eeedd69900f00c915c0d2a43567331f42288a50ae9f8c3833842.

## 05_coast: Đá ven bờ

Tên dự án: 05 / Tidal rocks.

- Nguồn hiện tại: revision 7. Ảnh: revision 7.
- Job: render_303d8377de4c. PNG native: 960 × 540 px, 48 spp.
- Renderer: Mitsuba 3.9.1, CPU LLVM/Embree, 4 luồng.
- Thời gian đo: dựng scene 8,06 s; native render 39,33 s; toàn lượt 50,94 s.
- Bộ lọc nhiễu: Intel Open Image Denoise.
- [PNG native](../evidence/review/frames/05_coast/frame.png) · [Metadata gốc](../evidence/review/frames/05_coast/frame.json).

Đã xem ảnh được chọn: render_303d8377de4c. Đã xem ảnh hero native 960 × 540 px ở revision 7. Bố cục giữ như revision 6.

Quan sát trên ảnh đã ghi nhận:

- Tiền cảnh có cát và đá nhỏ; cụm đá lớn trải ngang khung hình, phía sau là mặt biển cùng bầu trời nhiều mây.
- Bề mặt đá có màu và vết bám không đồng nhất; các vùng ướt có phản xạ sáng. Có thể thấy đường chân trời và những dải sóng thấp ở xa.

Phần chưa được xác nhận:

- Ảnh 960 × 540 px chưa chứng minh mức chi tiết của atlas nguồn khi nhìn cận ở 4K.
- Lượt tĩnh này không xác nhận mô phỏng sóng vỡ, bọt nước hoặc diễn biến mép nước theo thời gian.

Mã SHA-256 của PNG được chọn: 36736c4dada514e24722828868bdc7923fbad29e64820e360789252933f78b7f.

## 06_portrait: Nghiên cứu chân dung

Tên dự án: 06 / Material and portrait study.

- Nguồn hiện tại: revision 17. Ảnh: revision 17.
- Job: render_eeeb09086b14. PNG native: 3840 × 2160 px, 256 spp.
- Renderer: Mitsuba 3.9.1, CPU LLVM/Embree, 8 luồng.
- Thời gian đo: dựng scene 1,82 s; native render 1 062,95 s; toàn lượt 1 086,27 s.
- Bộ lọc nhiễu: Intel Open Image Denoise.
- [PNG native](../evidence/review/frames/06_portrait/frame.png) · [Metadata gốc](../evidence/review/frames/06_portrait/frame.json).

Đã xem ảnh được chọn: render_eeeb09086b14. Đã xem PNG toàn khung ở kích thước hiển thị và hai vùng cắt đúng pixel native: khuôn mặt 930 × 930 px, vải 930 × 670 px. Không coi đây là kiểm tra từng pixel của toàn khung 4K.

Quan sát trên ảnh đã ghi nhận:

- Khung hình có tượng bán thân với màu da và ánh sáng trên trán, má, cổ; bệ đen với mặt kim loại màu đồng, quả cầu kính bên trái và vải denim bên phải. Mẫu sợi tóc nằm riêng cạnh bệ.
- Crop khuôn mặt thể hiện hạt bề mặt, lỗ chân lông, lông mày, râu sát da và các vùng sắc độ da. Không thấy đường ghép UV hoặc vệt ranh giới tile trong hai vùng cắt đã xem.
- Crop vải thể hiện hướng dệt chéo, sợi dệt, đường may và biến đổi độ sáng theo nếp gấp. Các crop giữ nguyên pixel nguồn, không nâng độ phân giải.
- EXR tuyến tính đã được đọc header và giải mã toàn bộ: 3840 × 2160, ba kênh RGB FLOAT32, toàn bộ 24.883.200 giá trị kênh hữu hạn. Metadata ghi 256 spp, seed 174031, 2.048 batch native và 2.123.366.400 mẫu pixel hoàn thành.

Phần chưa được xác nhận:

- Đây là một lượt RAW4K 256 spp đã hoàn thành. Chưa có hai lần tăng mẫu liên tiếp và seed độc lập để xác nhận hội tụ toàn miền/tile/ROI theo protocol.
- Vật liệu da dùng mô hình hai nhánh bề mặt và thể tích đã triển khai; chưa có phép đo xác nhận BSSRDF theo cấu trúc giải phẫu.
- Khung hình mắt nhắm, không kiểm tra mắt mở, răng hoặc tóc dài trên đầu. Việc xem ảnh này không chấm tương đương Bodycam/GTA 6 và không tạo pass 107 bước.

Bằng chứng xem cận:

- [Crop khuôn mặt 256 spp, 1:1](../evidence/scenes/06_portrait/native4k-256-face-crop.png).
- [Crop vải 256 spp, 1:1](../evidence/scenes/06_portrait/native4k-256-fabric-crop.png).
- [Kiểm chứng pixel, source và plugin](../evidence/review/portrait4k-256-crop-provenance.json).
- [Kiểm EXR FLOAT32 và giá trị hữu hạn](../evidence/review/portrait4k-256spp-exr-verification.json).

Mã SHA-256 của PNG được chọn: e0ed1b6e47d76b8e25c271a6224d697bfcbb5b9c64d920451f576abb1a3c3a6b.

## Ảnh giao diện

- [Studio với ảnh native 4K, 256 spp](../evidence/release/studio-final.png): 1600 × 980 px; revision lúc chụp 17. Đây là ảnh cửa sổ Qt, không phải lượt native render mới.
- [Studio với cảnh hành lang](../evidence/ui/studio-hallway.png): 1600 × 980 px; revision lúc chụp 1. Đây là ảnh cửa sổ Qt, không phải lượt native render mới.
- [Studio với cảnh nội thất](../evidence/ui/studio-dayroom.png): 1600 × 980 px; revision lúc chụp 1. Đây là ảnh cửa sổ Qt, không phải lượt native render mới.
- [Soạn và chạy recipe](../evidence/ui/studio-recipes.png): 1600 × 980 px. Đây là ảnh cửa sổ Qt, không phải lượt native render mới.

## Phạm vi chưa được kiểm chứng

- Gallery ghi lại ảnh và số đo của các lượt render cụ thể. Chưa có phép đối chiếu cảm nhận hình ảnh có kiểm soát để xác nhận tương đương Bodycam hoặc GTA 6.
- Thời gian ở mỗi cảnh là số đo của một lượt native CPU trên máy ảo. Số luồng, cache và cảnh khác nhau; các số này không đại diện cho tốc độ khung hình tương tác.
- Ảnh nhúng được thu nhỏ từ PNG thật để xem bố cục. Kiểm tra chi tiết ở tỷ lệ 1:1 phải dùng PNG native; ảnh 4K được thêm tự động không đồng nghĩa đã được xem từng vùng ở tỷ lệ 1:1.
- Gallery này không nghiệm thu toàn bộ 107 bước, mọi góc máy, mọi vật liệu hoặc toàn bộ chuỗi video. Những hạng mục đó cần bằng chứng và kết quả riêng.

Số đo peak RSS thuộc tiến trình worker. Khi worker được tái sử dụng, đỉnh đã ghi có thể đến từ một lượt trước. Các timing không được chuẩn hóa thành phép so sánh giữa sáu cảnh.

## Đối chiếu bằng chứng với quy trình

Bản rà soát được ghi tại 2026-11-19T11:04:03.923681+00:00. Đây là đối chiếu các hồ sơ hiện có tại thời điểm đó, không phải kết quả chạy lại toàn bộ quy trình. Không sửa trạng thái gate và không tạo pass mới.

- Q03, Q05: Có ảnh xem trực tiếp và crop da/vải native 4K từ các lượt 64 spp và 256 spp. Chưa có chấm V01 đến V08 theo từng tiêu chí áp dụng, chưa có bộ cận cảnh đổi hướng sáng đủ mọi nhóm vật liệu. Bằng chứng hiện tại không xác nhận tương đương Bodycam/GTA 6 hoặc đầy đủ OpenPBR.
- Q04, Q06: Có frame hoàn thành của sáu cảnh. Gallery dùng một ảnh hero mỗi cảnh; việc đăng ký sáu góc và timeline trong source không thay cho bộ ảnh, sửa trước/sau và clip đã thực hiện cho từng cảnh. Chưa có bằng chứng đối chiếu đủ toàn bộ yêu cầu brief trong gallery.
- Q07: Portrait có PNG/EXR native 3840 × 2160, 256 spp, seed 174031, revision 17. Header EXR ghi RGB FLOAT32 và toàn bộ giá trị đã giải mã hữu hạn; source, snapshot, renderer và plugin hash đã đối chiếu. Hai crop mặt/vải giữ nguyên pixel và đã được xem. Đây là bằng chứng hoàn thành một lượt ở mức mẫu khởi đầu 256 spp; chưa có hai lần tăng mẫu liên tiếp và seed độc lập để xác nhận hội tụ RAW4K trên toàn miền/tile/ROI.
- Q08: Preset video gốc yêu cầu 3840 × 2160, 15 giây, 30 fps, 450 frame và giữ image sequence. Không có spp tối thiểu riêng trong mục video. Clip 960 × 540 / 16 spp có thể chứng minh chức năng, số frame và chuyển động ở cấu hình đó; không đủ để ghi pass toàn bộ preset video gốc. Audit này chưa có bộ clip đã decode và review đủ mọi cảnh.
- Q09: Mục tiêu RTX4090/Windows là giả định trước đó đã bị người dùng sửa thành máy ảo của assistant. Không lấy thiếu GPU làm blocker VM. Timing CPU được ghi riêng, không quy đổi thành tuyên bố 30 fps path tracing.
- Q12, Q13: Protocol A/B/C hiện ghi FROZEN_PROTOCOL_NOT_RUN. Chưa có kết quả 36 lượt và kết luận cặp; runtime-freeze vẫn có các trường null. Các cảnh do nhóm triển khai không thay cho thử nghiệm đối chứng dùng cùng model/prompt/ngân sách.
- Q14, Q15: Gallery không nghiệm thu mọi thao tác trên gói cuối hoặc xác nhận toàn bộ Q01 đến Q14 đạt. Kết quả portable/UI phải đọc từ các báo cáo tương ứng và đối chiếu đúng hash bản phát hành; không chuyển ảnh đã xem thành pass 107 bước.

[Báo cáo đối chiếu và đường dẫn bằng chứng](../evidence/review/qualification-evidence-audit.json).

## Cập nhật

Chạy tools/build_review_gallery.py từ gói studio. Script chỉ đọc các frame đã hoàn thành và tạo lại REVIEW.html, manifest cùng tài liệu này. Ghi nhận xem ảnh nằm trong evidence/review/observations.json; một PNG mới chỉ được đánh dấu đã xem khi có bản ghi trùng SHA-256.
