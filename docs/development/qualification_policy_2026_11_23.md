# Phạm vi nghiệm thu và các phiên bản tiến độ Imaginery Studio

Ngày áp dụng: 23/11/2026.

Mục tiêu kế thừa: IS-MASTER-2026-11-22-R1, theo [MASTER_GOAL.md](MASTER_GOAL.md).

Tài liệu này ghi chỉ đạo mới của người dùng về bộ sản phẩm dùng để chứng minh năng lực và cách phát triển từng bước. Chỉ đạo này có ưu tiên khi cách diễn giải kế hoạch cũ làm tăng số bài nghiệm thu hoặc buộc hoàn thành toàn bộ sản phẩm trước mỗi lần cập nhật Git. Các hợp đồng, kết quả chạy và hồ sơ nghiệm thu gốc được giữ nguyên để đối chiếu.

## Mục tiêu sản phẩm và chất lượng cuối

Imaginery tiếp tục là Studio do AI trực tiếp vận hành, hướng tới thay thế các công việc hiện cần Blender, Unity và Unreal. AI nhận mục tiêu, tạo dữ liệu, quan sát kết quả, sửa, tiếp tục và bàn giao qua code cùng công cụ của Studio. Người dùng đưa yêu cầu, tài liệu tham chiếu và phản hồi. Bộ bài nghiệm thu dưới đây giới hạn quy mô chứng minh năng lực trong khi mục tiêu sản phẩm vẫn bao gồm tài sản, nhân vật, sinh vật, cảnh, chuyển động, phim và game.

Chất lượng cuối được xét trên sản phẩm người dùng thực sự nhìn, nghe và sử dụng. Với bài tái hiện, độ giống theo cảm nhận của người dùng là đích chất lượng cuối; cấu trúc dữ liệu đúng và file xuất hợp lệ là các điều kiện kỹ thuật đi cùng. Hình ảnh, chuyển động, phong cách và diễn biến phải được đánh giá trên đầu ra thật. Tài liệu này không tự đặt thêm điểm số hoặc ngưỡng thị giác chưa được xác lập.

## Bộ sản phẩm đại diện

### Nhân vật và sinh vật

Bộ nghiệm thu gồm sáu tổ hợp, mỗi tổ hợp có một mẫu đại diện:

- Nhân vật nam theo phong cách photoreal.
- Nhân vật nữ theo phong cách photoreal.
- Sinh vật theo phong cách photoreal.
- Nhân vật nam anime có nguồn 3D và hình render mang diện mạo 2D.
- Nhân vật nữ anime có nguồn 3D và hình render mang diện mạo 2D.
- Sinh vật anime có nguồn 3D và hình render mang diện mạo 2D.

Đích photoreal là mức hình ảnh có thể khiến người xem nhầm với cảnh quay thật. Đích anime là hình render có diện mạo 2D trong khi nguồn và chuyển động thực sự là 3D. Các mẫu giữ nguồn chỉnh được, cấu trúc phù hợp, khả năng biểu cảm và chuyển động thuộc yêu cầu của mẫu. Chất lượng được xem ở các góc và trạng thái có ý nghĩa đối với sản phẩm. Chi tiết đã đạt ở vùng cận được giữ khi mở rộng sang toàn thân hoặc đặt vào cảnh.

Được dùng lại hình học, rig, vật liệu, công cụ, recipe và tài sản giữa các bài khi chúng đáp ứng yêu cầu. Sáu tổ hợp không kéo theo thêm quần thể nhân vật, số kiểu sinh vật hoặc phép nhân giữa mọi mẫu với mọi cảnh, game và phim. Các body plan nhiều chi, cánh/đuôi, xúc tu và mẫu giữ lại được đề xuất trong AC16 là hướng mở rộng tùy chọn, không trở thành các mẫu bắt buộc bổ sung của bộ này.

### Game trong một thị trấn nhỏ

Bài game là một game hoàn chỉnh trong phạm vi thị trấn nhỏ, tập trung vào chi tiết, hình ảnh, gameplay, câu chuyện và cinematic. Phạm vi cảnh phục vụ một vòng chơi có mục tiêu, diễn biến và kết quả rõ; các hoạt động trong vòng chơi, câu chuyện và cảnh phim phải ăn khớp với nhau.

Input của người chơi tác động lên trạng thái thật. Tương tác, va chạm, điều hướng, sự kiện và lưu/mở tiếp tục được kiểm theo các chức năng game sử dụng. Cảnh, nhân vật và cinematic cùng đọc dữ liệu và thời gian có thẩm quyền của dự án. Bài nghiệm thu không đặt thêm chỉ tiêu diện tích thế giới, số khu vực, số nhiệm vụ hoặc chế độ nhiều người. Tuyến mạng chỉ được kích hoạt khi có yêu cầu tương ứng.

### Phim tái hiện và video từ prompt

Hai năng lực được chứng minh qua cùng đường sản xuất phim có thể chỉnh và chạy lại:

- Tái hiện hoàn toàn bằng code một đoạn phim khoảng một phút do người dùng chọn. Khi có đoạn tham chiếu, ghi các yêu cầu về hình ảnh, hành động, camera, nhịp cảnh và âm thanh liên quan, rồi đối chiếu với đầu ra thực.
- Nhận prompt và tạo video bằng code, thể hiện lựa chọn về bố cục, tạo hình, ánh sáng, diễn xuất, chuyển động camera, nhịp dựng và âm thanh theo yêu cầu. Thời lượng và số cảnh của bài này được xác định từ prompt, không tự đặt trước trong chính sách.

Nguồn cảnh, điều khiển chuyển động, timeline và quá trình dựng phim phải giải thích được đầu ra và cho phép sửa rồi render lại bằng code. Video và âm thanh được mở, giải mã và xem/nghe thực để kiểm thời gian cùng kết quả biểu đạt.

Người dùng sẽ chọn đoạn phim tham chiếu sau. Đây là đầu vào tương lai của bài tái hiện, không phải thông tin cần hỏi ngay hoặc điều kiện chặn những việc hiện đã đủ đầu vào.

## Thứ tự phát triển và đầu ra nhìn thấy được

Phát triển từ dễ đến khó, mỗi bước tạo ra phần có thể dùng và quan sát. Trước bài nhân vật, thực hiện một prototype hữu hạn trên đồ vật và chi tiết bề mặt: dựng hình, thêm chi tiết, quan sát ảnh, sửa vùng liên quan, giữ phần đã làm và mở lại kết quả. Prototype này là nơi nối và kiểm các cơ chế còn thiếu trước khi đưa chúng vào hình thể và biến dạng phức tạp hơn.

Sau đó mở rộng theo phụ thuộc sang nhân vật, chuyển động, tương tác, game và phim. Có thể tiếp tục nhánh đã đủ đầu vào khi nhánh khác còn chờ. Công cụ và tài sản đã tạo được dùng lại; mỗi bài mới chỉ bổ sung phần năng lực cần thiết cho mục tiêu của nó.

Mỗi lần cập nhật Git có một phiên bản tiến độ riêng, gắn commit và bản ghi phần đã thay đổi. Với mốc thay đổi hình ảnh hoặc sản phẩm, kèm ảnh, clip hoặc bản chạy thật để thấy kết quả. Mốc nền tảng ghi thao tác, đầu ra hoặc phép kiểm thực của cơ chế đã thay đổi; không dựng một bài thị giác không liên quan chỉ để đủ hình minh họa.

Một phiên bản tiến độ có thể còn thấp hơn chất lượng cuối. Bản ghi phải nói rõ nó đang chứng minh điều gì, phần nào đã đạt, sai lệch nào còn thấy và nghĩa vụ nào còn mở. Xuất bản phiên bản đó không tự chuyển trạng thái nghiệm thu sản phẩm cuối thành đạt.

## Điều kiện cập nhật tiến độ và nghiệm thu cuối

Để cập nhật một mốc tiến độ, hoàn thành phần việc đã khai, kiểm đầu ra thật của phạm vi đó và kiểm hồi quy những đường bị tác động. Những thay đổi liên quan đến source, render, chuyển động hoặc export phải qua consumer tương ứng. Khi thay đổi làm bằng chứng cũ mất hiệu lực, ghi đúng phần cần kiểm lại. Không yêu cầu chạy mọi test, hoàn thành cả sáu tổ hợp nhân vật, toàn bộ game, phim và mọi benchmark cũ trước mỗi lần cập nhật Git.

Bản ghi của mỗi phiên bản gồm mã phiên bản, commit, phạm vi thay đổi, đầu vào và implementation liên quan, phép kiểm đã chạy, đường dẫn đầu ra, kết luận đúng phạm vi và công việc đang tiếp nối. Kết quả chưa kiểm hoặc chưa đạt giữ đúng trạng thái đó.

Nghiệm thu cuối áp dụng khi tuyên bố hoàn thành phạm vi sản phẩm đã xác lập. Khi ấy các đầu ra bắt buộc trong bộ đại diện phải phối hợp được trên bản bàn giao, qua kiểm chức năng, chất lượng người dùng cảm nhận, lưu/mở/xuất và consumer thực. Các tuyên bố về nền tảng hoặc hiệu năng tiếp tục cần bằng chứng trên build và máy đã công bố.

## Quan hệ với kế hoạch và hợp đồng cũ

Các ID gốc tiếp tục dùng để truy vết năng lực, phụ thuộc và kết quả đã có. [Hợp đồng tổng thể](master_plan_contract.json), [bộ nghiệm thu gốc](accepted_plan/acceptance.json), dữ liệu trong [execution index](execution_index.json) và các receipt lịch sử giữ nguyên ý nghĩa theo thời điểm của chúng. Chính sách mới giới hạn bộ qualification hiện hành; không cộng toàn bộ các tập bài cũ vào bộ đại diện mới.

- Q15, FG05 và P7 mô tả điều kiện tuyên bố nghiệm thu sản phẩm cuối. Chúng không phải điều kiện phải hoàn thành toàn Studio trước mỗi phiên bản tiến độ trên Git.
- FG00 giữ khả năng truy vết nghĩa vụ gốc. Khi phạm vi chọn mẫu hoặc quy mô bài cũ khác chỉ đạo hiện tại, áp dụng phạm vi hữu hạn trong tài liệu này và giữ bản gốc để đối chiếu.
- Sáu cảnh Q04, sáu nguồn PA-SIX, ma trận A/B/C và sáu tổ hợp nhân vật là các tập khác nhau. Các tập cũ còn là tài liệu tham chiếu cho năng lực và phương pháp kiểm; không tạo tích chéo hay tự thêm chúng thành toàn bộ công việc bắt buộc của bộ qualification mới.
- AC15 và AC18 tiếp tục cung cấp các kiểm liên quan đến mặt, thân, biểu cảm, đồng bộ và giữ chi tiết. Các mẫu mở rộng được đề xuất trong AC16 chỉ được thực hiện khi phục vụ công việc đã chọn hoặc có yêu cầu mới.
- AC20 cung cấp kiểm input, trạng thái, tương tác và lưu/mở cho game thị trấn. AC31 giữ điều kiện kích hoạt riêng cho game qua mạng.
- AC03, AC04 và Q08 cung cấp kiểm nguồn phim, chuyển động, shot, tính liên tục và thời gian. Các clip cũ 15 giây vẫn có hợp đồng lịch sử của chúng; bài tái hiện mới dùng thời lượng khoảng một phút, còn bài từ prompt theo yêu cầu của prompt.
- Q14 tiếp tục cung cấp kiểm phiên dùng và gói bàn giao thực. Quy trình hiện hành do AI vận hành; không yêu cầu người dùng thực hiện các bước authoring bằng tay để hoàn thành bài kiểm.

## Các nghĩa vụ kỹ thuật và bằng chứng tiếp tục giữ nguyên

Giữ một nguồn dự án có thẩm quyền qua ProjectStore, StudioService và các đường authoring, render, vật lý, animation, timeline, audio, game và export hiện có. Các phần mới khai đầu vào thực đọc, phạm vi ghi, checkpoint và consumer. Chỉnh sửa đã chấp nhận, overrides, chi tiết nguồn và phần không bị ảnh hưởng được giữ khi tiếp tục sản xuất.

Quan sát phải gắn đúng implementation, revision, camera, thời gian và cấu hình liên quan. Người hoặc AI thực sự xem đầu ra được ghi đúng danh tính và phạm vi nhận xét. Các lượt thất bại, yêu cầu bị từ chối, dữ liệu đo gốc và bằng chứng lịch sử được giữ; kết quả cũ không được gán sang implementation mới.

Việc lưu/mở, tiếp tục từ checkpoint, dependency closure và giải mã đầu ra được kiểm bằng tiến trình hoặc consumer thực phù hợp. Kiểm tự động, ảnh render và nhận xét thị giác cung cấp bằng chứng cho phạm vi mà chúng thực sự kiểm. Tài liệu này thay đổi chính sách chọn bài và xuất bản tiến độ, không xác nhận thêm năng lực hoặc kết quả nghiệm thu nào đã hoàn thành.
