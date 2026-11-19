# Nguồn và giấy phép

Kho giữ thông tin tác giả, phiên bản và giấy phép của từng thành phần được tái sử dụng. Việc gom vào Imaginery Studio không thay đổi giấy phép của mã và asset upstream.

- vendor/ink/LICENSE: giấy phép MIT của Ink; commit tích hợp được ghi trong BUILD.json.
- runtime/THIRD_PARTY_NOTICES.txt và runtime/licenses/: giấy phép và thông tin phần mềm native, Python, Qt, OIDN, FFmpeg/x264 và các dependency.
- runtime/sources/imaginery-bsplinecurve/: mã đường cong Mitsuba, bản sửa endpoint, nguồn trước sửa, header và giấy phép. Các source archive FFmpeg/x264 dùng cho binary đã giao nằm trong runtime/sources/ của bản phát hành đầy đủ.
- assets/library/NOTICES.txt và manifest.json: tác giả, URL nguồn, giấy phép và hash của asset.
- assets/library/licenses/ và các file giấy phép trong models/: điều khoản đi kèm texture, HDRI và model.
- assets/fonts/DejaVu-LICENSE.txt: giấy phép font giao diện.

Không đặt một giấy phép mới bao trùm mã riêng của Imaginery trong đợt chuyển này. Các giấy phép upstream vẫn áp dụng cho đúng thành phần của chúng.

Ảnh tham khảo GTA VI, Bodycam và Epic trong tài liệu thiết kế thuộc nguồn được dẫn. Bản đọc docs/design/ chỉ giữ văn bản cùng liên kết nguồn, không đưa lại pixel của các ảnh đó vào cây mã Git. Gói tài liệu riêng giữ tài liệu gốc của dự án; ảnh tham khảo không được ghi là ảnh do Imaginery tạo.

Các ảnh bồ nông dùng để tham khảo giải phẫu trong quá trình làm và model nghiên cứu không được dùng trong kết quả cuối không nằm trong mã nguồn phát hành này. Model bồ nông và xe của clip cuối do recipe trong dự án tạo ra.
