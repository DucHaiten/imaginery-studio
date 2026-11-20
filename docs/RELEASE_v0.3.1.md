# Imaginery Studio v0.3.1: sửa nhiễu còn lại trong video R2

Bản v0.3.0 đã tích lũy radiance giữa các khung nhưng vẫn để lại biến động sau bước OIDN và có vùng bị loại lịch sử quá thường xuyên. Bản v0.3.1 bổ sung bước ổn định ảnh sau OIDN, sửa kiểm tra diện tích pixel trên bề mặt và đối chiếu chiều sâu khi camera nhìn nghiêng, đồng thời chuẩn bị guide albedo/normal cho OIDN.

## Đường xử lý

R2DENOISE tiếp tục giữ lịch sử radiance tuyến tính trước lọc không gian. OIDN xử lý dữ liệu tích lũy với guide đã chuẩn bị. R2TAA dùng bộ lịch sử riêng cho ảnh hiển thị dạng float sau OIDN, trước khi lượng tử thành PNG 8 bit hoặc mã hóa video. Bước này đối chiếu chuyển động và loại lịch sử không còn tương ứng. Hai bộ lịch sử có mục đích và dữ liệu riêng.

Ngưỡng footprint và phép đối chiếu chiều sâu được sửa trong đường renderer. Các phép kiểm mới phải xác nhận giữ lịch sử hợp lệ khi bề mặt vẫn tương ứng và bỏ lịch sử ở vùng mới lộ ra. R2UPSCALE chưa được triển khai; độ phân giải đầu ra giữ nguyên.

Phần chuẩn bị guide theo [tài liệu chính thức Open Image Denoise](https://www.openimagedenoise.org/documentation.html), mục Denoising with Prefiltering: chạy RT filter riêng cho albedo và normal trước, rồi dùng cleanAux=true khi lọc ảnh màu. Các bước tích lũy và đối chiếu lịch sử thuộc mã R2 của Studio.

## Nguồn video

Hai clip cần sửa dùng chuỗi PNG không mất dữ liệu đã xuất từ lượt native trước: bồ nông 72 khung, 1920 × 1080, 24 fps, 3 giây; bờ biển 426 khung, 960 × 540, 30 fps, 14,2 giây. Bước xử lý lại chạy cùng phần ổn định ảnh của renderer mới trên các khung đó. Lượt xử lý lại không được ghi là đã tính lại toàn bộ ánh sáng native.

Một đoạn native mới kiểm đường xử lý đầy đủ trên renderer sửa đổi. Metadata và bằng chứng riêng phân biệt lượt tính ánh sáng mới với lượt xử lý lại các PNG cũ. Không dùng nội suy hoặc lặp frame để thay đổi thời lượng.

## Gói ứng dụng

Imaginery_Studio_Application_Update_v0.3.1.zip dùng cho Windows x64 hoặc Linux x86-64 đã có Studio v0.2.0 hoặc v0.3.0. Trình đóng gói suy ra phiên bản từ ứng dụng; manifest, tên ZIP, tag và ghi chú phát hành phải khớp phiên bản đó. Trình cài giữ runtime, dự án và tài nguyên, kiểm checksum và có rollback.

[Hướng dẫn cài v0.3.1](APPLICATION_UPDATE_v0.3.1.md). Các gói và tag v0.3.0 giữ nguyên.

## Trạng thái nghiệm thu

Đây là ghi chú của ứng viên v0.3.1 đang được kiểm tra. Số liệu so sánh, danh tính hai video cuối và kết quả Windows/Linux được bổ sung từ báo cáo thực tế trước khi phát hành. Chưa ghi nhận rằng mọi nhiễu, nhấp nháy hoặc ghosting đã bị loại bỏ.
