# P1: quy trình phòng thông thường trên bản mã hiện hành

Ngày 24/11/2026, giờ Việt Nam. Phiên bản repo v0.5.1-progress.18.

Kết quả: đủ chín điều kiện của P1-QUALIFY-01 và exit P1 gốc. TaskDriver hoàn thành trên cùng project, session và hợp đồng đã chốt. Mã ứng dụng giữ nguyên implementation 71c2e05a8524a706628354ecf3732b7dd65aa390a663b6e780b905970bd7542b.

## Cảnh và chỉnh sửa

- Phòng rộng 4,8 m, sâu 4,6 m, cao 2,9 m; 37 bộ phận, 8.685 đỉnh, 14.756 tam giác và 7 vật liệu đang dùng. Source cuối ở revision 17.
- Ba đỉnh trùng đường nối tại một góc bàn dịch khoảng 40 mm. Các đỉnh được bảo vệ, mặt tam giác và UV giữ nguyên. Chỉnh sửa còn nguyên sau kết cấu, chi tiết và mở lại bằng tiến trình mới.
- Bàn đặt vào vùng mở cửa bị từ chối trước khi ghi source hoặc render. Sau đề xuất đặt bàn ở vị trí hợp lệ, cửa mở 95 độ. Đường capsule lấy mẫu cách tối đa 20 mm: cửa đóng chặn, cửa mở cho qua, tường chặn. Hai đường cuối đo lại trên đủ 37 collider và revision 17.
- Đổi vật liệu và đèn tạo checkpoint mới, làm mất hiệu lực quan sát cũ; cả hai relation được tái dùng, không đo lại hình học. Ba thử nghiệm riêng kiểm hình học, vật liệu và cường độ đèn trên cùng source. Chỉ phương án cường độ đèn đạt bộ ngưỡng đã chốt trước khi tạo lỗi có kiểm soát.
- Áp sửa đèn đạt 21 phép kiểm. Sai khác RMS raw so với ảnh tham chiếu là 0,000000000507; hình học, vật liệu gốc và các trường được bảo vệ giữ nguyên.

## Kiểm cuối và bản xuất

- Năm gate nguyên bản và bảy phép kiểm cuối đều được giữ. Tổng cộng 26 lượt kiểm đạt trong hai vòng gọi riêng. Trạng thái chờ thiếu review và các lần chuẩn bị lỗi vẫn được lưu.
- Bảy ảnh native, mỗi ảnh 960 × 720, 64 mẫu/pixel, OIDN. Hai AI xem trực tiếp đủ ảnh, mỗi AI ghi 28 nhận xét theo bốn câu hỏi gốc; không có defect hoặc uncertain trong phạm vi bài phòng procedural đã chốt.
- GLB được đọc bằng pygltflib, Trimesh và bộ đọc mảng NumPy riêng. Sai khác tọa độ lớn nhất của mặt bàn là 44.30 nm, dưới ngưỡng 2 µm; mặt và UV trùng từng phần tử. Scene giải mã được 37 mesh. Các kiểm fidelity vật liệu gốc cũng đạt trong TaskDriver.
- Gói portable có 61 tệp trong manifest, 58 dependency. Một tiến trình mới mở ở đường dẫn khác và render lại, giữ project ID, revision, mesh đã sửa, camera và đèn; không đọc dependency của project bên ngoài gói.

## Chi phí đo được

- Bảy job ảnh cuối báo tổng 250.40 giây, trung bình 35.77 giây/ảnh, dùng 2 luồng CPU. RSS đỉnh do các job này báo là 749.51 MB.
- Tổng thời gian các lệnh kiểm thành công là 535.34 giây. Số này không bao gồm khôi phục môi trường, thời gian AI xem ảnh và xuất bản GitHub.
- 23 ca kiểm bộ điều phối đạt. Đây là kiểm công cụ điều phối; kết quả P1 dựa trên các output, consumer và review thực nêu trên.

## Bằng chứng và điểm tiếp tục

[Biên bản nghiệm thu](qualification-progress18.json), [đối chiếu độc lập](attempt_c/independent-p1-assessment.json), [số liệu](run-metrics.json), [review thứ nhất](attempt_c/final-review-workflow.json), [review thứ hai](attempt_c/final-review-independent.json).

[GLB](exports/room.glb) và [dự án portable](exports/room.imaginery.zip). [Ảnh tổng thể](final-images/interior.png), [góc thấp](final-images/low_table.png), [từ cửa](final-images/doorway.png), [cận bàn](final-images/table_detail.png), [góc ngược](final-images/reverse.png), [cửa sổ](final-images/window.png), [từ trên](final-images/top.png).

Toàn bộ 4.185 tệp bằng chứng được giữ trong archive có địa chỉ theo nội dung, gồm các lượt lỗi, nguồn/checkpoint, raw EXR, ảnh PNG, phép đo và receipt. [Manifest vận chuyển](evidence-archive-manifest.json) ghi hash từng phần và toàn archive. join_evidence.py ghép và kiểm các phần; evidence_archive.py kiểm hoặc khôi phục archive. Không loại tệp khỏi snapshot này.

P1 hoàn tất trong phạm vi exit gốc trên Linux/CPU. Công việc hiện hành là INK-SOURCE-01 thuộc P2: nối biểu diễn Ink và lưới chỉnh sửa trên một nguồn đồ vật dùng chung. P2 và nghiệm thu sản phẩm vẫn mở.
