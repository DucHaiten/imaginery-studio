# Bằng chứng gói Windows v0.2.0 đầy đủ

Nguồn ứng dụng được chạy và đóng gói tại commit 7b748b1a653c41fc7c723fde4602f3a6eecd279d. [Lượt Windows số 9](https://github.com/DucHaiten/imaginery-studio/actions/runs/44564226621) đã hoàn thành với kết quả success.

- native-report.json ghi 10 nhóm kiểm tra đã chạy và đều thoát với mã 0. Hệ điều hành thực tế là Windows Server 2022 x64.
- ui-result.json ghi Qt dùng platform plugin windows và công việc render trong cửa sổ đã hoàn thành. ui-windows.png là ảnh cửa sổ đó.
- content-result.json và source-projects.json ghi bảy dự án được đọc, 106 tệp tài nguyên đã đăng ký khớp SHA256, revision và tệp nguồn không đổi.
- pelican-source-path-check.png là frame chức năng 96 × 54 ở 2 samples từ dự án bồ nông thực. Ảnh này dùng để kiểm tra đường dẫn/tài nguyên/material trên Windows; video minh họa 1080p gốc nằm trong media/videos.
- build.json, curve-plugin.json và drjit-core.json ghi phiên bản, nguồn và hash bộ chạy native. CUDA đã được biên dịch và đăng ký; runner không có GPU vật lý để kiểm tra CUDA/OpenCL.
- published-release.json ghi release, commit đã kiểm tra và các tệp Windows đã tải lên cùng byte count/SHA256 do GitHub trả về. Archive đầy đủ đã qua SHA256 và kiểm CRC mọi thành viên ZIP trước khi xuất bản.

Bản Windows được phân phối tại [release v0.2.0](https://github.com/DucHaiten/imaginery-studio/releases/tag/v0.2.0). Windows 10/11 x64 là nền tảng đích; không được ghi là đã kiểm thử chỉ từ kết quả của Windows Server 2022.
