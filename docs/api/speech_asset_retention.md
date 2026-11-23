# Lưu nguồn giọng nói theo dữ liệu thực

Các thao tác media.speech, media.align và producer media.speech_to_face dùng cùng dữ liệu WAV và căn âm đã lưu trong dự án. Một yêu cầu có thể tạo kết quả khác khi mô hình dùng noise. Định danh yêu cầu vì thế không được dùng làm tên tệp có thể ghi đè dữ liệu của lần tạo trước.

## Hành vi hiện tại

media.speech mã hóa kết quả thực thành WAV PCM 16 bit, lấy SHA256 của toàn bộ tệp rồi công bố tệp hoàn chỉnh bằng tên hash đó. Mỗi lần ghi có vùng tạm riêng. Kết quả trùng từng byte có thể dùng cùng WAV; kết quả khác có đường dẫn khác. Nếu tên theo hash đã chứa dữ liệu khác, thao tác thất bại thay vì thay tệp đang được tham chiếu.

Manifest âm vị và JSON do media.align sinh cũng được lưu theo hash của chính nội dung. Manifest giữ hash WAV, số mẫu, sample rate, âm vị và khoảng mẫu của chúng. elapsed_seconds nằm trong manifest của lần tạo; hai lần có cùng WAV vẫn có thể giữ hai manifest khác nhau. Những bản ghi đã nằm trong media_assets và assets tiếp tục trỏ tới dữ liệu ban đầu.

Các trường kết quả cũ được giữ. media.speech bổ sung model_config_sha256, alignment_sha256, synthesis_parameters và request_identity. Cache Piper được nhận dạng bằng đường dẫn model đã giải quyết, hash ONNX và hash tệp model.onnx.json. Hai tệp được kiểm lại sau khi load và sau khi tổng hợp. Thay đổi cấu hình không dùng lại voice đã load từ cấu hình cũ.

Đường dẫn cài model thuộc runtime. Chúng không được thêm thành dependency bên ngoài của dự án chỉ vì tạo giọng. WAV và dữ liệu căn âm đã tạo được đăng ký trong nguồn dự án để tiếp tục dùng và đóng gói.

## Giọng mặc định đã kiểm

Cấu hình tải hiện hành nằm tại runtime/models/piper-vi-vais1000/provenance.json. Bộ tải tools/fetch_models_v050.py kiểm kích thước và SHA256 trước khi nhận từng tệp.

Bộ tải chuẩn hóa tham số root thành đường dẫn tuyệt đối trước khi xử lý manifest. Đường dẫn tương đối và tuyệt đối vì thế dùng cùng phép kiểm, trong khi tệp vượt ra ngoài root qua tên đường dẫn hoặc symlink vẫn bị từ chối. Ba ca kiểm và lần xác minh thật bốn tệp giọng được giữ trong [hồ sơ sửa đường dẫn](../../evidence/oral_speech_runtime_v051/fetcher-root-fix/README.md).

Giọng được ghim ở rhasspy/piper-voices, tag v1.0.0, revision 375a0fe641dea077c2a47b4e9a056d6da521eed3. Model ONNX có SHA256 ec7c89e2c85f4d1edc24b6120c18aaf1bda614f06b511567eb9c7c0de15e2dab; cấu hình có SHA256 fafb9da1354ed4b77c31af228ed41fb41cd825c14cffa105454b25e6ae751ee0.

MODEL_CARD và README của nguồn được giữ cùng cấu hình tải. Khai báo giấy phép repository là MIT; MODEL_CARD dẫn tới bộ dữ liệu VAIS-1000 với CC-BY-4.0. Metadata giọng của progress.5 được giữ riêng trong evidence/oral_speech_runtime_v051/historical-progress5; các phép kiểm cũ giữ nguyên revision của chúng.

## Bằng chứng

Phép kiểm public với mô hình thật gọi media.speech hai lần bằng cùng câu và tham số mặc định, sau đó dùng lại căn âm của lần đầu và mở lại dự án. Attempt C chạy trên mã 6793af9a đã tích hợp vào nhánh chính. Hai WAV đều có 23.296 mẫu ở 22.050 Hz nhưng khác dữ liệu thực và được giữ ở hai đường dẫn riêng. Cả 10 điều kiện về dữ liệu, thời gian, nguồn và mở lại đều đạt. WAV, manifest, bản ghi media và asset của lần đầu không đổi sau lần tạo thứ hai; media.align vẫn dùng lại đúng nguồn đầu.

Attempt B trên ứng dụng e0c8a145 quan sát hai WAV khác nhau, lần lượt 24.064 và 23.296 mẫu ở 22.050 Hz. Kết quả 10 điều kiện của lần đó được giữ cùng mã nguồn riêng, không đổi nhãn thành bản tích hợp.

Nguồn, WAV, manifest, snapshot và kết quả nằm trong [bằng chứng runtime](../../evidence/oral_speech_runtime_v051/README.md). Các ca kiểm tập trung bổ sung tình huống output khác nhau, output trùng byte, thay config, công bố đồng thời và tệp theo hash bị đổi. Phép kiểm này xác nhận khả năng lưu và dùng lại nguồn lời nói. Chất lượng nghe và diễn xuất khẩu hình thuộc phép kiểm sản phẩm tương ứng.
