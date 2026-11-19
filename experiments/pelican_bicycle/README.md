# Bài thử bồ nông đạp xe

Clip cuối dùng projects/07_pelican_bicycle ở source revision 5. Bốn recipe đang dùng nằm trong projects/07_pelican_bicycle/recipes: meshkit.py, bicycle.py, pelican.py và scene.py. render_film.py gọi đường xuất video native của studio.

Kết quả đã giao: 1920 × 1080, 24 fps, 3 giây, 72 frame, 64 samples/pixel, hai thời điểm phơi sáng, shutter 1/96 giây. Camera bám theo xe; hình học và chuyển động được đánh giá lại ở từng thời điểm render. Video không dùng ảnh phóng lớn hoặc nội suy frame.

Trong bản đã giải nén đầy đủ, đặt thư mục này dưới experiments/pelican_bicycle. Chạy bằng runtime của ứng dụng với render_film.py --project projects/07_pelican_bicycle --output đường_dẫn_mới.mp4 --render. Bỏ --render chỉ ghi kế hoạch cấu hình. Runner không ghi đè output đã tồn tại. Một lần xuất mới thực sự tính lại 72 frame và mất thời gian theo CPU và scene.

Lượt cuối trên máy ảo CPU mất khoảng 105,9 phút. Đây là số đo của lượt đã giao, không phải tốc độ bảo đảm cho mọi máy.

alternatives/pelican_refined.py là biến thể tạo hình được thử riêng rồi loại vì kết quả nhìn như đất nặn và mất chi tiết lông. Nó không được dùng trong clip, project ZIP hoặc revision 5. Chất lượng clip cuối vẫn lộ CG ở hình dáng và lông; yêu cầu siêu chân thực chưa đạt.
