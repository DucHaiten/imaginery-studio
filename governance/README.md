# Hồ sơ thiết kế và thực thi

Đích chạy hiện tại là máy ảo Linux CPU của assistant, theo phần sửa của người dùng. Đọc vm-execution.json cho trạng thái thực thi, BUILD.json và RELEASE_STATUS.json ở thư mục ứng dụng cho bản đã đóng gói, cùng các báo cáo trong evidence/.

baseline/ giữ nguyên byte của thiết kế và quy trình được khóa trước triển khai. targets/, profiles/ và protocol/ giữ các mục tiêu cùng phép thử gốc. Giả định phần cứng Windows/RTX4090 đã được thay bằng đích máy ảo; mục tiêu chất lượng chưa được tự giảm để ghi đạt.

ledger/workflow-state.json là hồ sơ preflight Windows/DXR của giai đoạn trước, được giữ để truy nguyên. Nó không phải danh sách chức năng hiện tại của ứng dụng CPU. Các mục DAT trong đó chỉ áp dụng cho phạm vi và bằng chứng ghi tại từng bước.

Ứng dụng có thể chạy và vượt các phép kiểm chức năng trong khi phần nghiệm thu hình ảnh, hội tụ và đối chứng model còn thiếu bằng chứng. Không tự chuyển kết quả kiểm chức năng thành trạng thái đạt cho toàn bộ 107 bước.
