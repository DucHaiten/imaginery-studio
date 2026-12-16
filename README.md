# Imaginery Studio

> **Demo đang phát triển, chưa hoàn thiện (Work in Progress).** Đây là bản trình diễn sớm, chưa phải bản ổn định.

Phiên bản repo: [v0.5.1-progress.23](REPOSITORY_VERSION.json), ngày 25/11/2026. Phiên bản ứng dụng: 0.5.1.

## Đóng năm khoản nợ P1

Đã sửa tiếp tục tác vụ khi ảnh vật liệu đổi, bảo toàn gán vật liệu và pháp tuyến trên bộ phận phải dựng lại, và sửa cách công cụ nghiệm thu chọn lỗi cần xử lý. Bổ sung kiểm phát sáng của vật liệu trong GLB và chạy hai nhánh dựng cùng nguồn đã chỉnh để so kết quả.

Cả chín phép kiểm ca phòng P1 trên Linux CPU cùng 154 ca hồi quy tích hợp đã qua. Chỉ mục P2 giữ các bằng chứng cũ tại đúng bản đã đo và ghi điều kiện cần kiểm lại cho bản sửa hiện hành. [Chi tiết](docs/development/p1_debt_closure_2026_11_25.md) · [Biên bản](evidence/p1-debt-closure-v051/qualification-decision.json) · [GLB](evidence/p1-debt-closure-v051/ordinary/room.glb) · [Cảnh portable](evidence/p1-debt-closure-v051/ordinary/room.imaginery.zip)

Phiên bản repo: [v0.5.1-progress.22](https://github.com/DucHaiten/imaginery-studio/blob/080a92108bf659e0920e345717ab92a31d1bd36a/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## P1 đã chạy lại đến bản bàn giao

Đã chạy đủ chín phép kiểm P1 qua TaskDriver trên bản ứng dụng Linux CPU hiện hành. Mép bàn sửa 40 mm còn qua checkpoint và tiến trình mở lại. Các phép đo phân biệt cửa đóng, cửa mở và tường đặc. Phép thử ánh sáng khôi phục kết quả gốc và giữ hình học ngoài vùng sửa. GLB được đọc độc lập và bản portable được mở bằng tiến trình mới.

Bảy ảnh native 960 × 720 ở 64 mẫu/pixel trùng từng byte với ảnh đã được hai reviewer xem. Hồ sơ lưu lần render mới và giữ đúng xuất xứ của hai review.

Bộ kiểm giờ xác minh mã ứng dụng theo byte, đòi biên bản consumer hiện hành khi đóng pha, và giữ từng khoản nợ cùng phép kiểm đóng. P2 đã được rà theo năm gói công việc của kế hoạch. Năm khoản còn mở gồm xuất toàn bộ chân dung, nghiệm thu tham chiếu với góc giữ riêng, khe lấy mẫu Ink, khe tóc mái và vùng cổ áo/lưng. Bản này giữ nguyên ứng dụng và schema dự án.

[Đối chiếu P1 và P2](docs/development/phase_qualification_audit.md) · [Hồ sơ nghiệm thu](evidence/phase-qualification-v051/qualification-decision.json) · [GLB](evidence/phase-qualification-v051/p1/exports/room.glb) · [Cảnh portable](evidence/phase-qualification-v051/p1/exports/room.imaginery.zip)

Phiên bản repo: [v0.5.1-progress.21](https://github.com/DucHaiten/imaginery-studio/blob/927e28c5f01f7cc5ed9a2baf3b10afeac0be75c0/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Giữ nguồn actor hợp lệ sau khi nối vùng

Đã sửa lỗi thao tác đổi điều khiển actor được ghi vào dự án sau khi nối vùng, rồi chính bộ đọc từ chối nguồn vừa ghi. Thao tác thay đổi chưa được hỗ trợ giờ bị từ chối trước khi tăng revision hoặc ghi tệp từ producer. Các thao tác giữ nguyên điều khiển, chỉnh cảnh, bake lại normal và undo/redo của phép nối vùng tiếp tục hoạt động.

113 ca kiểm nguồn và điều phối cùng 46 ca renderer đã đạt trên bản mã này. Một dự án nhỏ có vùng actor được nối đã xuất GLB có hoạt ảnh qua StudioService trước và sau các thao tác bị từ chối. Bộ đọc độc lập đối chiếu hình học, vật liệu và hoạt ảnh của hai bản xuất; nguồn, revision, timeline và tệp thuộc dự án giữ nguyên qua các lần từ chối.

Năm dự án đã lưu, gồm phòng P1, đồ vật Ink, hai trạng thái rèm và chân dung, được đối chiếu tại mười mẫu thời gian. Dữ liệu đầu vào của bộ dựng cảnh và bộ xuất trùng khớp; mã các bộ đọc liên quan giữ nguyên. Trên chân dung đã lưu, thao tác đổi pose bị từ chối mà giữ nguyên nguồn, rồi đủ sáu trạng thái thời gian được chuẩn bị lại.

Bốn lượt xuất GLB của toàn bộ chân dung đã lưu, gồm một lượt qua StudioService và ba lượt gọi trực tiếp bộ xuất hiện có, đều bị hệ thống dừng trong môi trường kiểm này. Chưa có GLB chân dung đầy đủ, lượt mở portable hay cặp PNG/EXR native mới được xác nhận trên bản mã hiện hành. Các lượt lỗi được giữ riêng; kết quả xuất của dự án kiểm cơ chế không thay cho các bước này.

Sáu phạm vi của progress.20 giữ các phép đo và nhận xét ảnh đúng bản mã gốc. Hồ sơ mới suy luận việc bảo toàn trong phạm vi đã đo từ dữ liệu đầu vào trùng khớp và mã bộ đọc không đổi; đây không phải kết quả chạy lại toàn bộ sáu bài. Mốc này hoàn thành năm điều kiện gốc của việc sửa nhận nguồn, không ghi nhận cải thiện diện mạo mới. P1 đã hoàn thành, P2 tổng thể và nghiệm thu sản phẩm còn mở. Công việc được chọn vẫn là khe tóc mái giữa trán trong nhận xét chân dung đã giữ.

[Bằng chứng progress.21](evidence/actor-region-mutation-v051/qualification-decision.json) · [Kiểm nguồn actor](evidence/actor-region-mutation-v051/proofs/actor-region-mutation-qualification.json) · [Đối chiếu nguồn đã giữ](evidence/actor-region-mutation-v051/preservation/comparison.json) · [Công việc hiện hành](docs/development/development_control.json)

Phiên bản repo: [v0.5.1-progress.20](https://github.com/DucHaiten/imaginery-studio/blob/7cdbd7bff1fe488fa5dc2a4eadc608b6ea11c573/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Rèm, nguồn chân dung và mở lại trên cùng bản mã

P1, Ink, miền bề mặt rèm, sửa pháp tuyến rèm, bề mặt chân dung và đối chiếu render CPU đã được kiểm trên cùng bản mã hiện hành. Mỗi phạm vi giữ nguyên các điều kiện hoàn thành gốc, nguồn đo và nhận xét ảnh thực.

Nguồn rèm giữ hình học, miền bề mặt và nét sơn qua chỉnh sửa, GLB và dự án mở lại. Nguồn chân dung đi qua các góc quan sát riêng, phép sửa có chủ sở hữu, bộ đọc GLB độc lập và tiến trình mở portable mới. Các lượt lỗi, kết quả cũ và bản mã đã tạo ra chúng được giữ trong hồ sơ.

P1 đã hoàn thành theo hợp đồng gốc. P2 tổng thể và nghiệm thu sản phẩm còn mở. Điểm tiếp tục là chẩn đoán và sửa các khe tóc mái ở giữa trán đã ghi trong ảnh chân dung cuối, giữ khuôn mặt, nét sơn, rig và các attachment khác. Mốc này chưa triển khai việc tóc mới.

![Retained portrait before the bounded torso extension](evidence/progress20/inputs/portrait/current-baseline-front/frame.png)

![Retained portrait after the bounded torso extension](evidence/progress20/inputs/portrait/completed-front/frame.png)

![Retained cloth edge before the owned normal repair](evidence/progress20/inputs/retained/cloth-normal-v051/current/normal-final/baseline-edge-A/native/frame.png)

![Retained cloth edge after the owned normal repair](evidence/progress20/inputs/retained/cloth-normal-v051/current/normal-final/edge-A/native/frame.png)

[Bằng chứng hiện hành](evidence/progress20/qualification-decision.json) · [Nhận xét chân dung cuối](evidence/progress20/inputs/portrait/host-final-review.json) · [Công việc hiện hành](docs/development/development_control.json) · [Kế hoạch tóc mái](docs/development/portrait_hair_work_index.json)

Phiên bản repo: [v0.5.1-progress.19](https://github.com/DucHaiten/imaginery-studio/blob/a3360a525353b00891a6d2c6f08073fb36c01880/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Ink quan sát cùng nguồn đồ vật chỉnh sửa được

Lệnh ink.observe đã đi vào đường công cụ thông thường của Studio. Native và Ink đọc cùng mesh, miền bề mặt và vật liệu biên dịch từ nguồn dự án. Mỗi quan sát giữ GLB, ảnh, phụ thuộc và định danh consumer để kiểm lại.

Đồ vật cuối có 14 bộ phận, 438 đỉnh và 366 tam giác. Nét sơn giữ nguyên qua thêm part, tạo lại atlas, chia nhỏ cục bộ và đẩy một vùng 12 mm. Bộ đọc GLB độc lập kiểm đủ các part; mở dự án portable bằng tiến trình mới cho ảnh Ink trùng từng byte. Đã sửa lỗi mất vật liệu khi chọn riêng một part và lỗi dùng lại bằng chứng Ink sau khi nguồn thay đổi.

![Đồ vật cuối qua native](evidence/ink-surface-v051/attempt_b/native-final.png)

![Cùng nguồn cuối qua Ink](evidence/ink-surface-v051/attempt_b/ink-final.png)

105 ca kiểm triển khai và điều phối đạt. Toàn bộ P1 đã chạy lại trên mã mới, giữ hợp đồng gốc, chín điều kiện hoàn thành, hai lượt xem độc lập đủ bảy ảnh native, GLB và dự án mở lại.

Ink hiện còn khe lấy mẫu ở mật độ thấp và một số góc nhìn; texture preview của bài này giảm từ 128 × 96 xuống 64 × 48. Nguồn và GLB giữ bản đầy đủ. Mốc này xác nhận cơ chế trên đồ vật hữu hạn; P2 và nghiệm thu sản phẩm tiếp tục mở. Chỉ mục hiện chọn việc nối miền bề mặt và nét sơn qua refinement của tấm rèm đã có.

[Báo cáo, số đo và API](evidence/ink-surface-v051/README.md) · [Bằng chứng Ink](evidence/ink-surface-v051/qualification-progress19.json) · [P1 trên mã mới](evidence/ink-surface-v051/p1-qualification-progress19.json) · [GLB](evidence/ink-surface-v051/exports/instrument.glb) · [Dự án portable](evidence/ink-surface-v051/exports/instrument.imaginery.zip) · [Công việc hiện hành](docs/development/development_control.json)

Phiên bản repo: [v0.5.1-progress.18](https://github.com/DucHaiten/imaginery-studio/blob/d4f6a1cb2442168f63246de5a886948e6e9a49ac/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## P1 đã khép vòng trên cảnh phòng qua TaskDriver

Đường dựng, quan sát, sửa, tiếp tục, lưu/mở và xuất đã hoàn thành trên bản mã hiện hành với hợp đồng gốc. Mép bàn sửa 40 mm còn nguyên qua các checkpoint; cửa và đường đi được kiểm trên cùng nguồn; vật liệu/đèn được thử và sửa bằng ảnh native. Hai AI đã xem đủ bảy góc và ghi 56 nhận xét. Năm gate cùng bảy phép kiểm cuối qua hai lượt gọi riêng; GLB và dự án portable được đọc lại độc lập.

Cảnh cuối có 37 bộ phận, 8.685 đỉnh và 14.756 tam giác. Ảnh native 960 × 720, 64 mẫu/pixel. Mã ứng dụng và các bằng chứng cũ giữ nguyên. Chỉ mục đã đóng P1 và chọn INK-SOURCE-01 thuộc P2 để nối biểu diễn Ink với lưới chỉnh sửa trên một nguồn đồ vật dùng chung.

![Phòng native sau khi tiếp tục từ nguồn đã sửa](evidence/p1-ordinary-room-v051/final-images/interior.png)

[Báo cáo và số liệu](evidence/p1-ordinary-room-v051/README.md) · [Bằng chứng gắn nguồn](evidence/p1-ordinary-room-v051/qualification-progress18.json) · [GLB](evidence/p1-ordinary-room-v051/exports/room.glb) · [Dự án portable](evidence/p1-ordinary-room-v051/exports/room.imaginery.zip) · [Công việc hiện hành](docs/development/development_control.json)

Phiên bản repo: [v0.5.1-progress.17](https://github.com/DucHaiten/imaginery-studio/blob/3fafa2fdb9fad025c6f5d01fe1d48fca6b2d57af/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Kiểm điều phối trên checkout một phần của GitHub

Lượt Actions của progress.16 chạy đạt 23 ca thử, nhưng bước quét file chưa theo dõi bị lỗi sau khi checkout bỏ thông tin xác thực. Trong một bản clone có lọc blob, Git có thể phải đọc thêm quy tắc ignore từ index. Đã tái hiện trường hợp quét trả mã 128 khi không còn truy cập remote; sau khi lấy các tệp quy tắc, cùng phép quét chạy được khi remote đã ngắt.

Workflow hiện tải các tệp ignore và attributes đã theo dõi cùng các đầu vào kiểm chứng, rồi kiểm diff với lazy fetch bị tắt. Các bằng chứng và lần chạy của progress.16 giữ nguyên. Bộ kiểm tiếp tục chọn P1-QUALIFY-01; mã ứng dụng cùng tiêu chí P1/P2 và sản phẩm không đổi.

[Lỗi Actions đã ghi](evidence/development-control-v051/hosted-progress16-failure.json) · [Tái hiện và sửa](evidence/development-control-v051/git-rule-reproduction-progress17.json) · [Bằng chứng progress.17](evidence/development-control-v051/qualification-decision-progress17.json)

Phiên bản repo: [v0.5.1-progress.16](https://github.com/DucHaiten/imaginery-studio/blob/a8d32233d0367f7642ef73ceffc6a974cc5d5c86/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Nối công việc tiếp tục với tiêu chí và bằng chứng

Bổ sung bộ kiểm điều phối phát triển: đầu việc phải có tiêu chí gốc, phụ thuộc, phạm vi sửa và điều kiện kết thúc; bằng chứng được đối chiếu nội dung và implementation. Lệnh `python tools/development_guard.py next` trả về công việc hiện hành. Trước xuất bản, bộ kiểm so diff thực với phạm vi đã khai; GitHub Actions chạy kiểm tra này trên push và pull request.

Đối chiếu xác nhận vòng dựng phòng, sửa checkpoint, chẩn đoán và mở/xuất đã có bằng chứng lịch sử. Phần cần kiểm tiếp là đường TaskDriver procedural thông thường trên bản mã hiện tại, với các kiểm cuối vốn có. Công việc được chọn là P1-QUALIFY-01; full_P1_complete, full_P2_complete và product_accepted vẫn false. Nhánh độc lập đủ điều kiện vẫn được phép khi có căn cứ lựa chọn.

Mốc này thay công cụ điều phối, chỉ mục và CI. Mã ứng dụng cùng toàn bộ nguồn, ảnh và video đã công bố giữ nguyên. Hai workflow sửa ở progress.15 đã hoàn thành thành công; các job đóng gói Windows phiên bản cũ được bỏ qua đúng điều kiện hiện có.

[Quy trình tiếp tục](docs/development/development_control.md) · [Đối chiếu P1](docs/development/p1_exit_reconciliation_2026_11_24.md) · [Chỉ mục có kiểm](docs/development/development_control.json) · [Bằng chứng mốc này](evidence/development-control-v051/qualification-decision.json)

Phiên bản repo: [v0.5.1-progress.15](https://github.com/DucHaiten/imaginery-studio/blob/cdab317630d0365be85827812f81b2fa33445568/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Sửa lỗi hết dung lượng khi kiểm phiên bản trên GitHub Actions

Job application-version ở progress.14 dừng tại actions/checkout với lỗi No space left on device, trước khi đọc phiên bản. Cây repo chứa 9,300 GB dữ liệu tệp, trong đó 9,227 GB thuộc bằng chứng; bước kiểm chỉ cần app/imaginery/__init__.py, dung lượng 164 byte.

Hai workflow application-update và complete-v050 giờ dùng sparse checkout đúng một tệp tại commit đã kích hoạt lần chạy, với thời hạn 10 phút cho job kiểm phiên bản. Sáu ca thử bằng Git thực xác nhận đúng phiên bản 0.4.0, 0.5.0 và 0.5.1 dù nhánh main đã chuyển tiếp; không tải các blob bằng chứng 25,17 MB trong bộ thử. Kết quả GitHub Actions của commit mới được đối chiếu sau khi công bố.

Điều kiện đóng gói Windows cũ được giữ nguyên: windows-update dành cho 0.4.0 và windows-complete dành cho 0.5.0. Bỏ qua các job này khi ứng dụng là 0.5.1 là hành vi hiện có; bản sửa không xác nhận thêm nghiệm thu Windows 0.5.1. Mã ứng dụng, nguồn nhân vật và toàn bộ bằng chứng render của progress.14 giữ nguyên.

[Nguyên nhân đã xác nhận](evidence/ci-version-checkout-v051/failure-diagnosis.json) · [Kiểm sparse checkout](evidence/ci-version-checkout-v051/sparse-checkout-verification.json) · [Chỉ mục sửa lỗi](docs/development/ci_version_checkout_work_index.json)

Phiên bản repo: [v0.5.1-progress.14](https://github.com/DucHaiten/imaginery-studio/blob/6bb5cfe00e725081e995296695033c37c787ba9d/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Làm mượt bề mặt tóc trên nguồn chỉnh sửa được

Lệnh actor.smooth_surface đưa phép Catmull-Clark vào đường thao tác thông thường của Studio. Lệnh nhận lưới điều khiển tứ giác có nguồn gốc rõ, làm mượt bộ phận được chọn và gắn lại vào cùng actor trong một revision có thể hoàn tác. Hình học cũ, liên kết cũ cùng ánh xạ đỉnh và UV được giữ trong dự án để kiểm tra và mở lại.

Trên nguồn nhân vật hiện tại, lệnh chạy hai mức cho phần tóc đầu. Ảnh native trước và sau ở cùng tư thế cho thấy hai vệt tối hẹp dựng đứng phía phải ảnh đã biến mất, mép tóc phía trán và đường bao bớt gãy góc. Nguồn chỉ đổi hình học tóc, binding và revision từ 64 lên 65; rig, skin, mắt, miệng, timeline, vật liệu và nét đỏ trên má được giữ theo phép đối chiếu nguồn.

![Tóc sau thao tác làm mượt, ảnh native 64 spp ở tư thế 25/48 giây](evidence/attachment-smoothing-v051/native/after-front-critical.png)

[Ảnh trước cùng tư thế](evidence/attachment-smoothing-v051/native/before-front-critical.png) · [Góc nghiêng sau sửa](evidence/attachment-smoothing-v051/native/after-oblique-critical.png) · [API và phạm vi](docs/api/attachment_smoothing_v051.md) · [Bằng chứng](evidence/attachment-smoothing-v051/README.md) · [Chỉ mục](docs/development/attachment_smoothing_work_index.json)

78 ca kiểm triển khai và 22 phép kiểm nguồn độc lập đã đạt. Bộ đọc GLB kiểm sáu thời điểm cho attachment và sáu thời điểm cho phần cha, gồm hai mốc cuối khác nhau. Sai khác vị trí lớn nhất là 19,66 nm ở attachment và 35,97 nm ở phần cha; UV attachment khớp chính xác. Dự án xuất bằng project.bundle rồi mở lại từ ZIP trong tiến trình mới, giữ đủ 137 tệp và cho 133 phép so sánh mesh native trùng byte tại bảy thời điểm. Một cặp render raw 480 × 600, 64 spp sau mở lại có cả PNG lẫn EXR trùng từng byte.

Chuỗi mới có 45 khung native ở 24 fps, dài 1,875 giây, 360 × 450 và 24 spp. R2 dùng lịch sử của 18 bộ phận biến dạng; cả render hình và thu dữ liệu chuyển động thực dùng hai luồng đã yêu cầu. Bộ đọc độc lập kiểm đủ đồng hồ hình và âm thanh. Bản chỉ OIDN được ghép từ các khung đối chứng đã có, giữ riêng clip R2 và toàn bộ raw. Đã xem đủ 45 khung của mỗi bản; chất lượng cảm nhận R2 và nhân vật chưa được nghiệm thu.

[Video chỉ OIDN có tiếng](evidence/attachment-smoothing-v051/video/oidn-only-motion-speech.mp4?raw=true) · [Video R2 đối chiếu](evidence/attachment-smoothing-v051/video/r2-native-motion-speech.mp4?raw=true)

Phạm vi API hiện tại là một lần làm mượt trên một bộ phận có lưới tứ giác hợp lệ. Bộ phận có thêm dữ liệu sở hữu riêng, gồm dấu vết của lần làm mượt trước, sơn hoặc lớp tọa độ vật liệu riêng, bị từ chối ở bước kiểm đầu vào. Cơ chế chuyển những dữ liệu đó sang topology mới chưa được nghiệm thu.

Cổ/vai bị cắt, mí lõm ở tư thế khép, quang học mắt và diễn xuất vẫn còn mở. Chất lượng cảm nhận của R2 chưa được nghiệm thu; kết quả thực thi và đối chiếu tệp được ghi riêng với đánh giá hình ảnh. Thử nghiệm C trước đây và clip 88 khung của progress.11 giữ nguyên danh tính nguồn, ứng dụng và trạng thái của từng mốc. Sáu kết quả nhân vật, game thị trấn cùng hai chế độ phim giữ nguyên mục tiêu.

Phiên bản repo: [v0.5.1-progress.13](https://github.com/DucHaiten/imaginery-studio/blob/3a54b3e6df71eec392360c0b1d6d97c9cc5698e6/REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Truyền biến dạng liên tục cho bề mặt gắn trên actor

actor.attach_surface có lựa chọn surface_weight_lbs. Từng đỉnh con lấy trọng số khớp và biểu cảm từ một điểm trên tam giác cha, tiếp tục dùng cùng rig và đồng hồ. Binding cũ giữ hành vi đã có. Bộ đọc GLB độc lập dựng lại các trường này từ dữ liệu nguồn; bộ đọc vật liệu giữ kiểm tra đúng chủ sở hữu.

Ở tư thế 25/48 giây, tam giác tóc co nhiều nhất tăng từ 4,63% lên 78,43% diện tích nghỉ. Nguồn chỉ đổi binding tóc và revision; rig, skin, biểu cảm, mắt, miệng, timeline, vật liệu, nét sơn và hình học con được giữ. Có 52 phép kiểm tích hợp, GLB động với sáu thời điểm attachment và sáu thời điểm phần cha gồm các mốc kết thúc biểu cảm và hiệu chỉnh pháp tuyến, nguồn mở lại trong tiến trình mới và một cặp native PNG/EXR được đối chiếu.

Vệt tối dọc trên tóc vẫn còn trong ảnh thực. Lần chia nhỏ bilinear tăng số mặt nhưng không xử lý được vệt này; mã và nguồn thử được giữ riêng trong bằng chứng, không ghép vào ứng dụng hiện hành. Đo tư thế nghỉ và đối chứng xoay cứng cho thấy nếp gập cục bộ có sẵn trước chuyển động. Phần tiếp tục là chỉnh hình học nguồn cùng vùng cổ/vai, mí và diện mạo.

[API](docs/api/surface_weight_attachment_v051.md), [chỉ mục](docs/development/surface_attachment_work_index.json), [bằng chứng và quyết định](evidence/surface-attachment-v051/qualification-decision.json). Sáu kết quả nhân vật, game thị trấn và hai chế độ phim giữ nguyên mục tiêu.

Phiên bản repo: [v0.5.1-progress.12](https://github.com/DucHaiten/imaginery-studio/blob/b7a6e0adbc7d2e3c197d3efc45b4f512e292b4d2/REPOSITORY_VERSION.json), ngày 23/11/2026. Phiên bản ứng dụng: 0.5.1.

## Chuẩn bị dữ liệu, dựng chuỗi và giữ lịch sử chuyển động

Khâu chuẩn bị tái sử dụng dữ liệu trong từng thao tác, vẫn đọc lại byte phụ thuộc và kiểm tra nguồn khi kết thúc. Trong cặp thử đã lưu, thời gian chuẩn bị giảm từ 31,30 xuống 20,19 giây; PNG và EXR render từ hai kết quả trùng từng byte.

Xuất video có lựa chọn từ một đến bốn tiến trình dựng khung CPU, dành cho đường raw đã khai báo. Điều phối giữ thứ tự khung hoàn tất, ngân sách CPU/RAM, hủy tác vụ và tiếp tục phần đã ghi. Trên đoạn nhân vật bốn khung, hai tiến trình cho PNG và EXR giống cách tuần tự; thời gian toàn thao tác đo được là 145,09 và 115,94 giây. Đây là số đo của các lượt thử có công việc khác chạy cùng máy.

Đã sửa chỗ ghi EXR bị treo khi native pool chỉ có một luồng. Bản sửa cho luồng gọi xử lý tác vụ đang chờ, giữ codec PIZ, số luồng và giá trị pixel. Mã nguồn, binary, build và thư viện phụ thuộc đều được đối chiếu; phiên bản native đã nạp được kiểm tra lại khi dùng tiếp.

R2 theo dõi tam giác ở tư thế trước của nhân vật và tóc. Đoạn chạy công khai ba khung trên bản mã cuối nhận đủ 18 bộ phận biến dạng, có tái sử dụng lịch sử, các kiểm tra loại bỏ mẫu sai và OIDN. Cả render hình lẫn thu dữ liệu chuyển động thực dùng đúng một luồng đã yêu cầu. Đoạn này đạt 16 kiểm tra; nhóm kiểm tra native và nguồn gốc mã trên bản cuối đạt 51 ca. Nhóm 274 ca trước đó giữ nguyên danh tính bản tích hợp đã chạy.

[API và phạm vi](docs/api/render_execution_v051.md) · [Bằng chứng](evidence/render-execution-v051/README.md) · [Chỉ mục triển khai](docs/development/render_execution_work_index.json)

Clip nhân vật 88 khung phía dưới giữ nguyên kết quả của progress.11. Các mép tóc, nếp mí và hình học cổ/vai còn được theo dõi ở nguồn; mốc này hoàn thiện đường thực thi, chưa nghiệm thu nhân vật, game hay phim.

## Nhân vật đã công bố ở progress.11

Phiên bản repo: [v0.5.1-progress.11](https://github.com/DucHaiten/imaginery-studio/blob/de5add46534d60fcf0cc2a98344bb5fc20b7966a/REPOSITORY_VERSION.json), ngày 23/11/2026. Phiên bản ứng dụng: 0.5.1.

## Tóc, mí mắt và khẩu hình trên cùng nguồn nhân vật

Đã tích hợp tóc và lông mày có mesh, vật liệu, skin và xuất GLB động; atlas mí và màu mắt giữ quyền chỉnh sửa ở nguồn. Khẩu hình dùng đường điều khiển liên tục theo ngữ cảnh âm, giữ âm thanh gốc, các kênh khuôn mặt còn lại và timeline. Nét sơn đỏ trên má vẫn là chỉnh sửa thủ công được bảo toàn.

![Ảnh trình bày khử nhiễu từ raw native ở progress.11](evidence/character-refinement-v051/presentation/front.png)

[Video có tiếng, khử nhiễu riêng](evidence/character-refinement-v051/video/presentation-speech-review.mp4?raw=true) · [Video native thô](evidence/character-refinement-v051/video/native-front-speech-review.mp4?raw=true) · [Ảnh native](evidence/character-refinement-v051/native/front.png) · [API](docs/api/character_refinement_v051.md) · [Bằng chứng](evidence/character-refinement-v051/README.md)

Renderer thực dùng đúng hai luồng CPU đã yêu cầu. Đường truyền qua lớp tóc có alpha giữ integrator volpath; một plugin native riêng sửa trường hợp ray bỏ qua bề mặt nằm sát phía sau lớp trong suốt. Sáu phép thử khoảng hở 26, 50 và 75 µm trên hai loại bề mặt xác nhận tín hiệu thu được; các phép thử gốc bị lỗi vẫn được giữ.

260 ca hồi quy liên quan và tám ca của consumer tiếp tục đạt. GLB được đọc độc lập tại 19 thời điểm; sai khác vị trí lớn nhất của nhân vật là 23,96 nm, của tóc và lông mày là 20,20 nm. Ba trạng thái mở lại giữ đúng dữ liệu 19 bộ phận. Một cặp render ở tiến trình mới cho PNG và EXR thô trùng từng byte.

Lượt tiếp tục giữ đúng 50 khung cũ và dựng nốt 38 khung sau khi lượt đầu bị ngắt. Clip có 88 khung hình native ở 48 fps, 480 × 600, dài 1,833333 giây. Ghép tiếng giữ nguyên pixel và mốc hình; độ lệch âm thanh đo được là 0 mẫu. Bản xem dùng OIDN không gian ở đúng độ phân giải gốc, giữ riêng toàn bộ raw. Đã kiểm tra đủ ảnh của chuỗi, nhưng chưa ghi nhận nghiệm thu cảm nhận diễn xuất của người dùng.

Mép tóc khi chuyển động, nếp mí lõm và phần vai/cổ bị cắt còn hiện rõ. Màu mắt chưa phải mô hình giác mạc và màng lệ. Mẫu hiện tại chưa đạt nghiệm thu nhân vật hoàn chỉnh; sáu kết quả nhân vật, game thị trấn và hai chế độ phim giữ nguyên mục tiêu trong [chỉ mục triển khai](docs/development/execution_index.json).

## Da đã công bố ở progress.10

Phiên bản repo: [v0.5.1-progress.10](https://github.com/DucHaiten/imaginery-studio/blob/2d93f170e8221b570d6be6d29bfd990b04edb4c9/REPOSITORY_VERSION.json), ngày 23/11/2026. Phiên bản ứng dụng: 0.5.1.

## Da và tọa độ vật liệu trên nhân vật chỉnh sửa được

Ảnh native đã thay lưới hiệu chuẩn bằng texture da, giữ nguyên nét đỏ trên má, mesh nguồn, rig, trọng số, biểu cảm và timeline. Lớp tọa độ shader riêng dùng chung cho native và GLB động. Sáu vùng atlas được tách có khoảng đệm để giữ đúng nét sơn tại đường ráp của miền theo mét; ảnh nguồn giữ nguyên và các mảng được chép bằng số pixel nguyên.

![Nhân vật với texture da ở progress.10](evidence/character_appearance_v051/native/front-skin.png)

[Ảnh trước ở cùng góc và thời điểm](evidence/character_appearance_v051/native/front-before.png) · [Video kiểm tra có tiếng](evidence/character_appearance_v051/video/native-front-speech-review.mp4?raw=true) · [API](docs/api/material_coordinates_v051.md) · [Bằng chứng](evidence/character_appearance_v051/README.md)

160 ca hồi quy đạt. Bộ đọc độc lập kiểm GLB tại 17 thời điểm; sai khác vị trí lớn nhất là 23,96 nm. Đã xem đủ 23 ảnh native của đoạn chuyển động. Dự án mở lại giữ chính xác 17 file PLY, byte texture và PNG; các tham số shader trùng sau khi chuẩn hóa đường dẫn theo SHA và bỏ metadata định danh, nguồn gốc. EXR có ba giá trị kênh màu khác nhau một mức Float32, nên phép kiểm trùng bit của EXR vẫn ghi false. Video thực dùng tám luồng sau yêu cầu hai luồng; hồ sơ giữ lỗi yêu cầu này riêng với hậu kiểm ảnh và nguồn dưới điều kiện thực tế.

Mí khép còn có vùng tối, khẩu hình còn các lần mở ngắn; tóc hình học, quang học mắt và chất lượng nhân vật hoàn chỉnh chưa được nghiệm thu. [Ghi chú phát triển](docs/development/character_appearance_v051.vi.md) và [quyết định phạm vi](qualification-receipts/character-appearance-qualification-decision-v051.json) ghi rõ các giới hạn. Mục tiêu nhân vật, game và phim giữ nguyên.

## Hiệu năng đã công bố ở progress.9

Phiên bản repo: [v0.5.1-progress.9](https://github.com/DucHaiten/imaginery-studio/blob/2e4681f76dcf576d6f88f1402aafe8a7aed416f0/REPOSITORY_VERSION.json), ngày 23/11/2026. Phiên bản ứng dụng: 0.5.1.

## Giảm thời gian chuẩn bị khung hình

Đã đưa vào hai thay đổi: dùng lại kết quả kiểm tra khuôn mặt vừa hoàn tất trong cùng lượt xử lý và đọc nhanh các dòng OBJ/MTL đơn giản. Các consumer độc lập tiếp tục kiểm tra nguồn của mình.

Bốn lượt đối chiếu trên cùng nhân vật cho thời gian trung bình từ 48,82 xuống 32,57 giây, giảm 33,29%. Phần giảm nằm ở khâu chuẩn bị và lưu dữ liệu phụ thuộc. Cả 17 bộ phận PLY, 11 định nghĩa vật liệu, 11 tham chiếu texture, PNG và EXR thô đều giữ nguyên theo phép đối chiếu đã ghi. Đây là số đo cho khung hình 480 × 480, 24 spp trên máy thực hiện; thời gian service/giao diện nằm ngoài phép đo.

[Ghi chú hiệu năng](docs/development/actor_pipeline_performance_v051.vi.md), [bằng chứng](evidence/actor_pipeline_performance_v051/README.md) và [quyết định phạm vi](qualification-receipts/actor-pipeline-performance-qualification-decision-v051.json) ghi đầy đủ điều kiện và số đo. Bản sửa pháp tuyến progress.8 và các bằng chứng trước đó giữ nguyên định danh nguồn.

## Hiệu chỉnh pháp tuyến đã công bố ở progress.8

Phiên bản repo: [v0.5.1-progress.8](https://github.com/DucHaiten/imaginery-studio/blob/77c8fcfc4f344e802df4f32b3966392534937b55/REPOSITORY_VERSION.json), ngày 23/11/2026. Phiên bản ứng dụng: 0.5.1.

## Hiệu chỉnh pháp tuyến khi nhân vật chuyển động

Đã sửa nguyên nhân tạo dải đen dài ở hàm và cổ của mẫu nhân vật hiện tại. Chẩn đoán native xác định các tam giác da vẫn hướng về máy quay, còn pháp tuyến dùng tính ánh sáng đã quay ra sau sau khi skinning. Lệnh actor.bake_normal_correction bổ sung track hiệu chỉnh pháp tuyến cho bộ phận được chọn, dùng chung trong native và GLB động. Hình học, pháp tuyến nguồn, UV, khớp, trọng số, khẩu hình và đồng hồ chuyển động giữ nguyên.

Trên mẫu này, track gồm 196 key cho 3.804 đỉnh anatomy. Ngưỡng góc lấy mẫu là 0,5°. Phép kiểm hình học độc lập tại 212 thời điểm đo sai lệch lớn nhất 0.483885°. Consumer GLB kiểm 26 thời điểm; kiểm bảo toàn hình học so sánh 17 thời điểm. Có 91 ca kiểm duy nhất đã vượt qua, gồm 28 ca mới và 63 ca liên quan. Log lỗi môi trường ban đầu và lần chạy lại được giữ riêng.

[Video kiểm tra](evidence/actor_normal_correction_v051/video/native-oblique-speech-review.mp4) có 45 khung ở 24 fps. Đã xem đủ 45 khung giải mã; dải đen được chẩn đoán không xuất hiện trong tập khung đã xem. Ghép tiếng giữ nguyên pixel và mốc hình; độ lệch âm thanh đo được là 0 mẫu. Dự án mở lại ở tiến trình mới cho PNG và EXR thô trùng byte tại tư thế đối chiếu.

[API](docs/api/actor_normal_correction_v051.md), [bằng chứng](evidence/actor_normal_correction_v051/README.md) và [quyết định phạm vi](qualification-receipts/actor-normal-correction-qualification-decision-v051.json) ghi số đo và nguồn đầy đủ. Toàn bộ dữ liệu raw đã được đóng gói, khôi phục và đối chiếu định danh. Kết quả áp dụng cho nguồn và các thời điểm được kiểm.

Diện mạo xám hiệu chuẩn, nhiễu ảnh và diễn xuất nhân vật vẫn đang phát triển. Mục tiêu giữ nguyên sáu kết quả nhân vật, một game thị trấn nhỏ có vòng chơi, câu chuyện và cinematic, cùng hai chế độ phim đã chốt.

## Vùng mắt đã công bố ở v0.5.1-progress.7

Phiên bản repo: [v0.5.1-progress.7](https://github.com/DucHaiten/imaginery-studio/blob/9342a35e90d60ec1a38caac16849c50acfef9484/REPOSITORY_VERSION.json), ngày 23/11/2026, múi giờ Asia/Ho_Chi_Minh. Phiên bản ứng dụng: 0.5.1.

Bản này bổ sung vùng mắt chỉnh sửa được trên chính nguồn nhân vật đã có răng, lưỡi, hàm và lời nói. Hai lệnh face.bind_ocular_region và face.animate_ocular tạo liên kết mí với da, chớp mắt và đổi hướng nhìn; các điều khiển dùng chung timeline với khẩu hình và chuyển động thân.

Mí đi qua các trạng thái mở, khép một nửa, khép kín rồi mở lại. Nhãn cầu giữ hình dạng khi xoay; khớp đỡ mỗi mắt được suy ra từ chuyển động của nguồn skin tại các keyframe thân đã có. Vệt sơn trên má, mọi vị trí và UV cũ, trọng số da ngoài hai nhãn cầu cùng dữ liệu khẩu hình nguồn được giữ. Bề mặt mí có vật liệu riêng nhận ánh sáng ở hai mặt, sửa trạng thái mí khép hiện đen trong lượt chẩn đoán trước.

![Mắt mở trên mẫu native đang phát triển](evidence/ocular_region_v051/attempt_e/front-open.png)

![Mí khép kín trên cùng nguồn và timeline](evidence/ocular_region_v051/attempt_e/front-closed.png)

[Video native có tiếng](evidence/ocular_region_v051/attempt_e_continuation_b/native-speech-review.mp4?raw=true) · [GLB động trong ZIP](evidence/ocular_region_v051/attempt_e/animated-glb.zip?raw=true) · [Bằng chứng và dự án mở lại](evidence/ocular_region_v051/README.md) · [API vùng mắt](docs/api/ocular_region_v051.md)

Bộ đọc độc lập đã đối chiếu 17 trạng thái hình học, gồm mọi keyframe thân và thời điểm giữa chúng. Sai khác vị trí lớn nhất giữa native và GLB là 23,96 nm; khoảng hở nhỏ nhất từ tam giác mí tới nhãn cầu là 224,92 µm. Các tam giác da cũ sát vành mắt còn khoảng hở ít nhất 3,303 mm. Phương trình khớp đỡ và hướng nhìn được kiểm riêng tại 39 thời điểm cho mỗi mắt. Các số đo này thuộc những trạng thái đã kiểm; hồ sơ phân biệt chúng với chặn dưới liên tục của hình học chớp mắt ở tư thế nghỉ.

Video native có 88 khung hình ở 48 fps, dài 1,833333 giây, độ phân giải 384 × 384. Phần tiếp tục B giữ đúng 62 khung đã render trước khi gián đoạn và tạo thêm 26 khung. Cấu hình thực của nhóm cũ là 2 luồng CPU, nhóm tiếp tục là 8 luồng; cùng nguồn và điều kiện render có định danh được giữ. Bản ghép tiếng riêng giữ nguyên pixel cùng thời điểm của từng khung, dùng WAV nguồn 29.952 mẫu ở 22,05 kHz và đo được độ lệch nội dung bằng 0 mẫu.

[Đánh giá hình thực](evidence/ocular_region_v051/continuation_review/independent-final-visual-review.json) bao phủ đủ 88 khung đã giải mã cùng hai ảnh portable. Dự án mở lại bằng tiến trình mới, GLB được đọc độc lập lần nữa; PNG và EXR tuyến tính ở hai trạng thái khép mắt và trở về trung tính trùng chính xác với nguồn. [Hồ sơ tiếp tục B](evidence/ocular_region_v051/attempt_e_continuation_b/summary.json) giữ kết quả này riêng; lượt E gốc vẫn chưa hoàn tất trình nghiệm thu ban đầu, còn lần tiếp tục A giữ nguyên lỗi phạm vi sở hữu.

Công cụ tiếp tục đã được bổ sung khả năng khôi phục từng chặng sau gián đoạn. [12 ca kiểm bản helper chính thức](evidence/ocular_region_v051/continuation_tooling/canonical-resume-integration/receipt.json) được chạy sau khi B hoàn thành, giữ nguyên producer đã tạo kết quả B và mã ứng dụng. [Gói bằng chứng](evidence/ocular_region_v051/retention-roundtrip.json) đã được phục hồi và đối chiếu đúng byte trước [quyết định nghiệm thu cơ chế vùng mắt](qualification-receipts/ocular-region-qualification-decision-v051.json).

Ảnh góc nghiêng khi khép mắt còn một đường tối tại biên hàm và cổ; nguyên nhân chưa được xác định trong mốc này. Mẫu còn bề mặt xám với lưới hiệu chuẩn và ảnh còn nhiễu hạt. Cơ chế mắt đã được quan sát; diện mạo nhân vật hoàn chỉnh và chất lượng diễn xuất tiếp tục được xử lý.

[30 ca kiểm vùng mắt và chuyển động](evidence/ocular_region_v051/carrier_regressions/README.md) cùng [11 ca kiểm bộ đọc độc lập](evidence/ocular_region_v051/consumer_regressions/test-receipt.json) đạt trên mã 0e7939b2. Các nhóm hồi quy bề mặt và khẩu hình trước đó giữ đúng mã nguồn và phạm vi từng lượt, được ghi riêng trong [hồ sơ hồi quy](evidence/ocular_region_v051/regressions/README.md). Các lượt lỗi và nguồn chẩn đoán được giữ riêng, không đổi thành kết quả của lượt E.

Đây là mốc cơ chế vùng mắt trên mẫu giải phẫu có lưới hiệu chuẩn. Chất lượng nhân vật hoàn chỉnh, game và phim tiếp tục theo [mục tiêu đã xác nhận](docs/development/MASTER_GOAL.md).

## Vùng miệng ở v0.5.1-progress.6

Bản này bổ sung face.bind_oral_region để giữ vành môi, khớp hàm, răng trên, răng dưới, niêm mạc và lưỡi trong cùng nguồn actor chỉnh sửa được. Khẩu hình từ media.speech_to_face dùng thời gian của lời nói đã tạo; renderer native và GLB động đọc cùng các điều khiển. Dữ liệu gốc, tọa độ vật liệu và nét sơn trên má được giữ khi thêm vùng miệng.

Mẫu hiện có 10.256 đỉnh, 17.648 tam giác, tám bộ phận và ba khớp. Nguồn răng và lưỡi MakeHuman được đối chiếu với gói nguồn chính thức. Tại góc mở hàm 18°, khoảng cách giữa tâm hai vành môi là 19,30 mm. Ảnh native cho thấy răng trên và lưỡi qua khe miệng; góc nghiêng và trạng thái tròn môi cũng thấy phần răng dưới. Ở góc mở chính diện, lưỡi và môi còn che một phần hàng răng dưới.

![Vùng miệng có răng, lưỡi và hàm trên nguồn actor](evidence/oral_region_v051/attempt_d/peak-oblique.png)

[Video native có bản ghép tiếng riêng](evidence/oral_region_v051/attempt_d_continuation_a/native-speech-review.mp4?raw=true) · [GLB động](evidence/oral_region_v051/attempt_d/candidates/animated-cf53a60b72f4.glb?raw=true) · [GLB tư thế đã chọn](evidence/oral_region_v051/attempt_d/candidates/posed-a7e7871a458c.glb?raw=true) · [Bằng chứng và dự án mở lại](evidence/oral_region_v051/README.md) · [API vùng miệng](docs/api/oral_region_v051.md) · [Lưu nguồn giọng nói](docs/api/speech_asset_retention.md)

Bộ đọc độc lập đã kiểm hình học và vùng miệng tại chín thời điểm, gồm các thời điểm giữa keyframe; vật liệu và nét sơn được đối chiếu riêng trên snapshot tại 1,238 giây. Sai khác vị trí lớn nhất so với native là 93,59 nm. Răng trên giữ liên kết với đầu; răng dưới theo hàm và giữ hình dạng. Quy tắc MakeHuman mới chuyển tỷ lệ trọng số nguồn vào hàm trên 869 đỉnh có ảnh hưởng, lưu lại bộ skin cũ và giữ nguyên toàn bộ 4.411 hàng trọng số ngoài vùng đó. Thay đổi chuyển động thân trong vùng được gắn lại được ghi tường minh trong hồ sơ.

Video native có 175 khung hình ở 96 fps, dài 1,823 giây. [Nhận xét thực](evidence/oral_region_v051/attempt_d_continuation_a/actual-native-final-review.json) bao phủ toàn bộ các khung đã giải mã cùng bảy ảnh native và hai ảnh portable. Bản ghép tiếng riêng giữ nguyên từng khung và thời điểm của video, dùng đúng WAV nguồn 29.952 mẫu với độ lệch mẫu đo được bằng 0. Hai PNG mở lại từ dự án và các phép so sánh EXR tuyến tính đều trùng chính xác với ảnh nguồn.

Lượt D giữ nguyên trạng thái dừng sau khi tạo video vì thiếu dependency của bộ hậu kiểm. [Phần tiếp tục riêng](evidence/oral_region_v051/attempt_d_continuation_a/summary.json) dùng lại đúng dữ liệu đã tạo, giữ cả lỗi ghi JSON và nguồn của bước ghi báo cáo sau đó. [Bộ kiểm normal độc lập](evidence/oral_region_v051/ownership_correction_d_recheck_a/correction-summary.json) sửa đúng một điều kiện dùng nhầm vùng bảo vệ vị trí cho normal, kiểm các dependency theo nội dung sau khi renderer chuyển đường dẫn và giữ nguyên mọi điều kiện còn lại. Các kết quả cũ không bị đổi thành lượt chạy thành công mới.

Các nhóm kiểm trên mã 6793af9a gồm [72 ca về vùng miệng, giọng nói và normal](evidence/oral_region_v051/regressions/6793-focused.json), cùng [62 ca bổ sung về actor, biến dạng bề mặt và dự án portable](evidence/oral_region_v051/affected-regression-6793/summary.json). [Lần gọi public sau tích hợp](evidence/oral_speech_runtime_v051/repeated-speech-attempt-c/summary.json) tạo hai WAV thực khác nhau từ hai yêu cầu giống nhau, đạt cả 10 điều kiện giữ nguồn và dùng lại căn âm qua mở lại dự án. Bộ tải model cũng được sửa để xử lý cùng một root từ đường dẫn tương đối hoặc tuyệt đối. [Bộ kiểm công cụ cuối](evidence/oral_region_v051/qualifier-regression-6793/summary.json) đạt 27 ca, gồm kiểm quyền sở hữu normal, video ghép tiếng và ghi báo cáo; toàn bộ 254 tệp đầu vào giữ nguyên trong lượt chạy.

[Gói bằng chứng](evidence/oral_region_v051/retention-roundtrip.json) đã được phục hồi và đối chiếu đúng byte cho 25.063 tệp, gồm 248 EXR gốc. Bản này xác nhận cơ chế vùng miệng và các đường đọc dữ liệu trên mẫu đang phát triển. Nghiệm thu chất lượng nhân vật, diễn xuất khẩu hình, game và phim vẫn theo [mục tiêu đã xác nhận](docs/development/MASTER_GOAL.md). Các phần [normal biểu cảm](evidence/face_normal_v051/README.md), [bề mặt actor có khớp](evidence/actor_surface_v051/README.md) và [nét sơn cùng tiếp tục dựng tài sản đã lưu](evidence/surface_paint_v051/README.md) giữ nguồn và kết quả của từng bản tiến độ trước.

Studio 3D chỉnh sửa được với bộ chạy Windows x64 và Linux x86_64, lựa chọn CPU hoặc GPU trong giao diện, CLI và MCP. Ứng dụng có giao diện Qt, nguồn cảnh có revision, recipe Python, timeline, nhập model, xuất ảnh/video và các adapter render Mitsuba, LuxCore. Công cụ hình học Ink được giữ cùng nguồn và giấy phép MIT.

[Tải bản đóng gói](https://github.com/DucHaiten/imaginery-studio/releases) · [Windows](docs/WINDOWS.md) · [Cập nhật Linux](docs/LINUX_GPU_UPDATE.md) · [Thiết bị render](docs/NATIVE_RENDER_BACKENDS.md) · [Ảnh và video thử nghiệm](docs/GALLERY.md) · [Hướng dẫn sử dụng](docs/RUNNING.md)

[Mục tiêu dài hạn](docs/development/MASTER_GOAL.md) và [chỉ mục triển khai hiện tại](docs/development/execution_index.json) giữ kế hoạch, bằng chứng và phần việc còn mở.

## Nhánh đang phát triển: v0.5.1

Studio đang phát triển theo hướng để AI nhìn, suy nghĩ, sửa và dựng tiếp trên cùng một cảnh đang hình thành. Trạng thái trung gian phải chỉnh được và các bước sau phải nhận chính dữ liệu đã sửa. [Định hướng phát triển](docs/DEVELOPMENT_DIRECTION.md).

Vòng authoring mới mở các chặng dựng chân dung thành checkpoint: khớp hình, dựng bề mặt, xử lý tiếp xúc, chi tiết và ngoại hình. Host đọc hình học, nhận ảnh native, sửa cục bộ và quyết định tiếp tục ngay giữa quá trình dựng. Tác vụ mặc định nối vào cùng phiên này, giữ chỉnh sửa qua các chặng và khi mở lại bằng tiến trình mới. [Cơ chế và phạm vi đã triển khai](docs/upgrade_v051/continuous_authoring.md).

Phần chỉnh hình đã nối thêm authoring.step: sửa cục bộ bằng brush, đo khoảng cách và giao cắt giữa các bộ phận đã khai báo, rồi trả ảnh native của chính lần sửa đó. Phiên giữ nguyên thao tác khi thử lại sau gián đoạn; dời đối tượng cha không được âm thầm làm dịch chuyển đối tượng con ngoài phạm vi sửa. Bản kiểm mới có 242 ca đạt trên Linux CPU, cùng cảnh ghế được chỉnh, render, mở lại và đối chiếu GLB độc lập. [Mã, bằng chứng và giới hạn đã kiểm](docs/upgrade_v051/spatial_authoring.md).

Đợt P1 của mục tiêu IS-MASTER-2026-11-22-R1 nối producer procedural vào cùng phiên, với recipe room và biến thể desk qua ba chunk blockout, structure và detail. Chunk sau đọc geometry đã sửa; các reads và dependency đã khai báo quyết định phần cần chạy lại. Service có pause, continue, inspect, kiểm khoảng mở cửa bằng swept clearance và khoảng hở giữa rèm với bệ cửa sổ; task profile procedural giữ các gate sản phẩm cuối. Bộ kiểm cuối có 302 ca đạt; native lần B đã giữ sửa tay qua các chặng, mở lại tiến trình, xuất GLB và render gói portable ở vị trí mới. Cửa và tường cũng được kiểm bằng capsule từ bản sao portable. Đây là mốc cơ chế đã đo; toàn bộ P1 và chất lượng thành phẩm chưa được nghiệm thu. [Cơ chế room và trạng thái bằng chứng](docs/upgrade_v051/procedural_room_authoring.md).

Phần chẩn đoán P1 đã nối phép thử riêng cho hình học, vật liệu và ánh sáng với renderer thật. diagnosis.probe trả ảnh gốc và số đo của cảnh thử; diagnosis.repair kiểm lại toàn bộ vùng đã khai trước khi sửa qua phiên authoring. Host của task gọi được cùng các thao tác này; vòng verification giữ nguyên các check gốc và mở lại khi bằng chứng bị thay đổi. Camera, thời gian, trạng thái bật/tắt animation và điều kiện lấy mẫu được ghim theo ảnh quan sát. [Cách hoạt động, bằng chứng và phạm vi hiện tại](docs/upgrade_v051/native_diagnosis.md).

v0.5.1 đưa vòng làm, kiểm, sửa vào command service và TaskDriver. Hợp đồng giữ yêu cầu gốc, tiêu chí từng cửa và kiểm cuối; mỗi cửa cần hai lượt kiểm riêng còn hiệu lực. Kiểm cuối thất bại sẽ đọc lại lịch sử, mở lại nguyên nhân sớm và các bước thực sự dùng đầu ra của nó. CPS giữ bản ghi kiểm/sửa; NCL giữ các sự kiện vận hành đã nhận. Lịch sử, kết quả lớn và hợp đồng đều đọc lại được theo trang có định danh, để host tiếp tục sửa cùng công việc.

Tác vụ dựng từ ảnh theo đường mặc định dùng cùng vòng kiểm, gồm dữ liệu nguồn, cấu trúc chỉnh sửa được, ảnh render native, nhận xét trực quan, GLB đọc bằng consumer khác và dự án ZIP mở lại sau khi di chuyển. Chỉ file ứng với bằng chứng kiểm cuối còn hiệu lực mới được xuất thành kết quả hoàn thành. [Quy trình v0.5.1](docs/upgrade_v051/workflow.md) · [Phạm vi gốc](docs/upgrade_v051/contract.md) · [Cửa phát hành](docs/upgrade_v051/qualification.md).

Đây là nhánh phát triển. Trạng thái từng cửa nằm trong [chỉ mục công việc](docs/upgrade_v051/work_index.json). Các phép kiểm cơ chế vòng lặp không xác nhận toàn bộ nâng cấp hoặc chất lượng chân dung.

Đợt nối quy trình ngày 22/11/2026 đưa các producer media vào Service và danh sách năng lực, nối depth với surface, speech với alignment và face, face với skin thân, cùng layout với world. Lệnh UI đi qua Service chung. Khi đã cấu hình host, `task.run` tiếp tục vòng kiểm/sửa sau khi nhả khóa tác vụ và dùng lại ngân sách đã giữ. Manifest và byte ảnh kiểm được chuyển tới host bằng handle có hash; Diagnosis có adapter cho phép sửa transform đã đo và giữ nguyên các check gốc.

Các adapter actor, raster preview và queue có request dữ liệu cụ thể và nhánh native riêng. Workflow Windows dựng ba worker trong stage, giữ đúng byte đã kiểm để bước đóng gói phục hồi cùng candidate. `verification.bind_scope` lưu kế hoạch đầy đủ từ binding tường minh; nghĩa vụ chưa có producer/check tiếp tục ở trạng thái mở. [Chi tiết nối quy trình](docs/upgrade_v051/wiring.md) · [Trạng thái từng mối nối](docs/upgrade_v051/wiring_implementation.json).

## Phạm vi kế thừa từ v0.5.0

Mã nguồn 0.5.0 bổ sung tái tạo ảnh/video thành geometry chỉnh sửa được, calibration và đánh giá heldout, rig/skin/IK/gait, không gian từ layout/floorplan, native world/cloth/fluid, media/audio/face performance và thư viện semantic. Factory chạy implementation thực và TaskDriver nối các producer bằng graph có dependency, cancel/retry/resume và bằng chứng đầu ra. [Ghi chú v0.5.0](docs/RELEASE_v0.5.0.md) · [Reference engine](docs/REFERENCE_v0.5.0.md).

CPS có kernel versioned, 25 gate, core lock và native delivery checks trên đường export/finalize. NCL nhận accepted native world outcome qua outbox giữ event/branch identity. Session recording, background jobs và Observer/Play dùng owner riêng; source authoring giữ revision và undo. Studio, CLI và MCP đi qua cùng command service. CLI phân biệt success, execution failure, candidate và công việc còn chưa đạt hợp đồng.

Spec v1.5 giữ nguyên 841 step, 83 unit và 57 case; status lịch sử được giữ trong spec, implementation và các kết quả đã chạy nằm ở evidence riêng. Tên module hoặc số lượng test không tự chứng minh mọi predicate của các case gốc. Bộ kiểm package v0.5.0 chạy từ runtime đã di chuyển và kiểm identity của candidate trước/sau. [Lịch sử v0.4.0](docs/RELEASE_v0.4.0.md) và [hợp đồng workflow](docs/WORKFLOW_v0.4.0.md) vẫn được giữ để đối chiếu.

## Bản đã phát hành: v0.3.0 R2

[Phát hành v0.3.0](https://github.com/DucHaiten/imaginery-studio/releases/tag/v0.3.0) · [Tải ZIP cập nhật cho Windows x64 / Linux x86-64](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Application_Update_v0.3.0.zip) · [SHA-256](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Application_Update_v0.3.0.zip.sha256) · [Cách cài và khôi phục](docs/APPLICATION_UPDATE_v0.3.0.md)

Cài gói này lên Studio v0.2.0 đã có. R2 dùng dữ liệu hình học và chuyển động để giảm nhiễu và nhấp nháy giữa khung hình, rồi lọc không gian bằng OIDN. Gói cập nhật thay mã ứng dụng và đường xử lý video; các thư viện native trong runtime v0.2.0 tiếp tục được sử dụng, còn dự án, model, texture và tài nguyên của bản cài được giữ nguyên.

R2UPSCALE chưa được triển khai trong v0.3.0. Phần R2 hiện có xử lý lịch sử giữa các khung ở độ phân giải render gốc. [Phạm vi đã triển khai và hai video](docs/R2_VIDEO.md).

## Video thử nghiệm

### Bồ nông đạp xe

Bản R2 mới: 1920 × 1080, 24 fps, 3 giây.

https://github.com/user-attachments/assets/80d64ef1-d40d-4f5c-83ce-7be7e018565d

[Tải MP4 đời trước để đối chiếu](media/videos/Pelican_Bicycle_Imaginery_3s.mp4?raw=true)

### Bờ biển R2

960 × 540, 30 fps, 14,2 giây, 426 khung hình. Clip dùng đúng 426 khung đầu đã render bằng R2, với 32 samples/pixel; không nội suy hoặc lặp khung để kéo dài.

https://github.com/user-attachments/assets/12e0e9ea-0d03-4daa-b08b-25a648582146

[Tải MP4 R2](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Coast_R2_14p2s_30fps.mp4) · [MP4 đời trước, 15 giây, để đối chiếu](media/videos/coast-15s.mp4?raw=true)

### Thao tác giao diện Studio

1600 × 980, 8 fps, 58,25 giây.

https://github.com/user-attachments/assets/59ef12c8-98ec-4cf5-9838-6fef85d77f6c

[Tải MP4 gốc](media/videos/functional-walkthrough.mp4?raw=true)

## Runtime nền v0.2.0

Bản v0.2.0 bổ sung runtime Windows riêng, đường render NVIDIA CUDA/OptiX và LuxCore OpenCL cho thiết bị AMD, Intel, NVIDIA có driver tương thích. Tab Render / Render device liệt kê thiết bị được runtime phát hiện. Chọn thiết bị rồi bấm Apply render settings; lựa chọn được lưu vào dự án và dùng cho ảnh, preview, video. Cấu hình Automatic ưu tiên GPU khả dụng, rồi dùng CPU nếu không có GPU. Yêu cầu GPU cụ thể báo lỗi nếu thiết bị không sử dụng được.

Bộ Windows đầy đủ chứa runtime cùng bảy dự án. Giải nén và chạy run-studio.cmd; không phải cài Python hoặc Visual Studio để dùng bản đã đóng gói. Bản cập nhật Linux v0.2.0 được áp dụng lên gói Linux hiện có và giữ nguyên dự án của người dùng. Giới hạn theo backend và bằng chứng kiểm tra nằm trong tài liệu GPU và hồ sơ platform; phần cứng GPU không được coi là đã chạy thử chỉ từ kết quả dò thiết bị.

## Gói Linux 0.1.0 gốc

Gói Imaginery Studio VM 0.1.0 chứa runtime, asset và sáu dự án: hành lang, phòng ban ngày, motel ban đêm, rừng, bờ biển, chân dung/vật liệu. Tải đủ 15 phần của archive cùng script phục hồi tại Releases. Gói đã được chạy trên Linux x86_64, glibc 2.41, CPU có AVX2/FMA3. Render không yêu cầu GPU.

Dự án bồ nông đạp xe được phát hành riêng trong Pelican_Bicycle_Imaginery_Project.zip. Đây là bản nguồn revision 5 đã dùng cho clip 3 giây, 1920 × 1080, 24 fps. Archive ứng dụng 0.1.0 được đóng trước dự án này, nên cần tải ZIP bổ sung để mở cảnh bồ nông.

Thư mục mã nguồn của GitHub không chứa toàn bộ thư viện native, texture, mesh và cache render. Bản đầy đủ để mở trực tiếp nằm trong Releases. Sau khi giải nén ứng dụng, chạy ./run-studio.sh.

## Chức năng

- Chỉnh đối tượng, camera, đèn, vật liệu và hình học; lưu revision, undo/redo.
- Dựng cảnh bằng Python recipe hoặc qua CLI/MCP; cùng một command service được dùng bởi giao diện và agent.
- Nhập model glTF/GLB/OBJ, giữ nguồn asset, tính skin/morph và animation khi render.
- Đọc ảnh render, crop theo pixel và pick bề mặt theo đúng snapshot đã tạo ảnh.
- Render native PNG, EXR tuyến tính và AOV; khử nhiễu bằng OIDN.
- Chọn backend và thiết bị CPU/GPU, xem danh tính thiết bị thực trong metadata của từng frame; các renderer native chạy trong tiến trình phù hợp để không xung đột allocator.
- Xuất GLB, ZIP dự án và MP4; video tính hình học tại từng thời điểm, tích lũy ánh sáng trong thời gian phơi sáng.

## Bằng chứng hiện có

Đợt nâng cấp v0.2.0 có kiểm tra mới trong evidence/platform, tests/test_devices.py và tests/test_luxcore_backend.py. Bộ dựng Windows lưu kết quả thực thi tại evidence/windows/report.json trong từng archive; runtime/WINDOWS_BUILD.json ghi commit nguồn và hệ điều hành. Kết quả CPU và kết quả dò GPU được ghi riêng. Tài liệu v0.3.0: [kiểm thử Windows](evidence/r2/windows-full-source-validation.json) và [cài đúng cùng ZIP trên Linux](evidence/r2/linux-shared-package-validation.json). Clip bồ nông R2 không phải bằng chứng đã thử GPU vật lý.

Build ứng dụng: vm-cpu-db41a6aa079a8038. Báo cáo đã có ghi 59/59 phép kiểm chức năng và 21 lệnh kiểm trên gói đã di chuyển. Những kết quả này thuộc các lượt đã lưu trong evidence/release, không phải một lượt kiểm mới khi chuyển lên GitHub.

Ảnh chân dung đã render native 3840 × 2160 ở 256 samples. Clip bờ biển bản gốc dài 15 giây; bản R2 mới dài 14,2 giây với 426 khung ở 960 × 540, 30 fps. Clip bồ nông dài 3 giây ở 1920 × 1080, 24 fps, gồm 72 frame render 3D riêng.

Mức hình ảnh ngang Bodycam/GTA VI, toàn bộ quy trình 107 bước và lợi thế model trong đối chứng A/B/C chưa được xác lập. Clip bồ nông còn lộ hình dáng và bề mặt lông CG, chưa đạt yêu cầu siêu chân thực. Studio kết nối model bên ngoài qua CLI/MCP; gói không chứa trọng số language model.

## Mã nguồn và tài liệu

- app/imaginery: nguồn cảnh, renderer adapter, UI, command service, CLI/MCP, recipe, animation và xuất file.
- vendor/ink: nguồn Ink đã pin, gồm worker hình học được tích hợp.
- runtime/sources/imaginery-bsplinecurve: bản sửa endpoint đường cong, mã upstream, header và giấy phép.
- tools và tests: công cụ build/đóng gói cùng các phép kiểm đã dùng.
- projects: project.json của bảy cảnh đã giao; dữ liệu lớn đi kèm bản đóng gói tương ứng.
- experiments/pelican_bicycle: recipe và chương trình render clip bồ nông đã giao.
- docs: hướng dẫn sử dụng, API, bằng chứng chức năng, hồ sơ và gallery.
- governance: mục tiêu và hồ sơ quy trình gốc; đọc README trong thư mục để phân biệt giai đoạn preflight với trạng thái bản CPU.

[API agent](docs/AGENT_API.md) · [API recipe](docs/RECIPE_API.md) · [Ghi chú v0.3.0](docs/RELEASE_v0.3.0.md) · [Ghi chú v0.2.0](docs/RELEASE_v0.2.0.md) · [Ghi chú v0.1.0](docs/RELEASE_NOTES.md) · [Kiểm tra chức năng](docs/FUNCTIONAL_QA.md) · [Nguồn và giấy phép](docs/LICENSING.md)
