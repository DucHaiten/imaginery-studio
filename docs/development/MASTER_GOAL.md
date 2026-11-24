# Mục tiêu và trách nhiệm bảo trì Imaginery Studio

Mã mục tiêu: IS-MASTER-2026-11-22-R1. Ngày xác nhận: 22/11/2026.

## Mục tiêu dài hạn

Imaginery là một Studio dành cho AI trực tiếp vận hành để nhận yêu cầu, tạo, quan sát, chỉnh sửa và hoàn thành tài sản 3D, đồ vật, căn phòng, thế giới, người và sinh vật, chuyển động, phim và sản phẩm tương tác trên cùng nguồn dự án. Người dùng giao mục tiêu và phản hồi; AI có các công cụ để thực hiện toàn bộ quy trình. Mục tiêu sản phẩm là thay thế các công việc hiện cần Blender, Unity và Unreal, với chất lượng và năng lực được chứng minh qua đầu ra thực. Chân dung từ ảnh là một bài kiểm trong phạm vi đó.

Một lượt làm phải giữ được cảnh và tiến trình: dựng đến checkpoint có nghĩa, xem đầu ra thật, nhận ra sai lệch, thử để xác định nguyên nhân, sửa phần liên quan, kiểm quan hệ không gian và tiếp tục từ phần đã sửa. Chỉnh sửa thủ công và phần không bị ảnh hưởng phải được giữ. Các thao tác lặp lại phải trở thành công cụ hoặc recipe dùng lại qua đường gọi thông thường của Studio.

Cấu trúc và chi tiết được dựng theo loại đối tượng. Khối, trục đo, bề dày, lớp bề mặt, quan hệ bộ phận và khung điều khiển được nối với nhau. Khuôn mặt có biểu cảm và khẩu hình; toàn thân có biến dạng và tiếp xúc; sinh vật có cấu trúc phù hợp body plan của nó. Khi mở từ cận mặt sang toàn thân hay cảnh lớn, mật độ chi tiết nguồn của vùng đã đạt được giữ; chi phí dữ liệu, bộ nhớ và thời gian phải có phép đo.

Mục tiêu hoàn thành là sản phẩm dùng được, sửa được và mở lại được. Renderer, vật lý, animation, timeline, audio, game và bản xuất phải cùng đọc đúng dữ liệu và thời gian có thẩm quyền. Các file bàn giao phải qua consumer thực, với chất lượng hình ảnh, chuyển động và hiệu năng được kiểm trên build và máy đích đã khai báo.

## Quyết định bảo trì

Tiếp tục từ ProjectStore, Service, AuthoringSession, vòng kiểm chứng, renderer, rig, vật lý, timeline và thư viện hiện có. Phần mới phải có đầu vào, chủ ghi, checkpoint, nguồn phụ thuộc và consumer cụ thể trong các đường đó.

Tài liệu và repo tham khảo hỗ trợ quyết định thiết kế. Chúng không tự thay mục tiêu hoặc xác nhận một tính năng đã có. Khi chọn áp dụng một phần, ghi phần mã được tích hợp, cách gọi lại và bằng chứng kiểm tương ứng.

17 gói WP00 đến WP16 là cách tổ chức công việc. Các nghĩa vụ gốc, 841 bước, 83 đơn vị tính toán, 57 ca sử dụng, 29 gói nâng cấp, Q01 đến Q15 và các nghĩa vụ v0.5.1 được giữ để truy vết trong kế hoạch tổng thể. Phạm vi chứng minh năng lực và cách phát hành hiện hành tuân theo [chính sách ngày 23/11/2026](qualification_policy_2026_11_23.md); các tập bài cũ không được cộng thành yêu cầu mở rộng bộ đại diện mới. Kết quả của một bài chỉ đóng được phần nó thực sự kiểm.

## Phạm vi kiểm chứng hiện hành

Giữ mục tiêu chất lượng cao trong một bộ sản phẩm hữu hạn: nam, nữ và sinh vật trong hai phong cách photoreal và anime 3D nhìn như 2D; một game hoàn chỉnh có vòng chơi rõ trong một thị trấn nhỏ; một cảnh phim khoảng một phút do người dùng chọn được tái hiện bằng code; và video tạo bằng code từ prompt của người dùng. Phạm vi nhỏ cho phép tập trung vào hình ảnh, chi tiết, hành động, tương tác, câu chuyện và âm thanh của sản phẩm thực.

Thực hiện từ dễ đến khó và dùng lại công cụ, tài sản, dữ liệu giữa các bài. Mỗi lần cập nhật repo có một phiên bản tiến độ riêng theo [REPOSITORY_VERSION.json](../../REPOSITORY_VERSION.json). Có thể phát hành phần đã làm tròn vai trước khi đạt chất lượng cuối hoặc hoàn tất cả bộ đại diện. Phạm vi thay đổi và bằng chứng của mỗi bản phải được ghi đúng; nghiệm thu sản phẩm cuối là quyết định riêng.

Hướng dựng và hoàn thiện bề mặt dùng chung nguồn khối hoặc mesh cho biểu diễn Ink và lưới chỉnh sửa được ghi trong [quyết định kỹ thuật](ink_surface_authoring_direction.md). Phần đã tồn tại và phần cần triển khai được tách rõ trong tài liệu đó.

## Trạng thái phải đọc trước khi tiếp tục

Điểm tiếp tục hiện hành là P2-PORTRAIT-HAIR-01 trong [development_control.json](development_control.json). Mốc v0.5.1-progress.20 đã đối chiếu đủ điều kiện gốc của P1, Ink, miền bề mặt rèm, pháp tuyến rèm, bề mặt chân dung và render CPU trên cùng bản mã hiện hành. Nhận xét chân dung cuối ghi các khe tóc mái ở giữa trán; công việc mới sẽ chẩn đoán và sửa vùng này trên nguồn đã giữ, qua đường quan sát, owned edit, native, GLB và portable chung. Khuôn mặt, nét sơn, rig và các attachment khác phải được giữ. Chưa triển khai phép sửa tóc trong mốc này. P1 đã hoàn thành; P2 tổng thể và nghiệm thu sản phẩm còn mở.

Đọc [chỉ mục triển khai](execution_index.json), [chính sách hiện hành](qualification_policy_2026_11_23.md), [hợp đồng kế hoạch đã xác nhận](master_plan_contract.json) và bằng chứng của mốc đang xử lý. Kiểm HEAD thực tế trước khi sửa mã. Giữ các lượt thất bại và đánh dấu kết quả bị mất hiệu lực khi source, implementation hoặc consumer đổi.

Mỗi mốc phải ghi mục tiêu đang xử lý, đầu vào, thay đổi, phép kiểm, file thật, phạm vi đạt và việc còn mở. Chỉ ghi hoàn thành khi nghĩa vụ tương ứng có bằng chứng. Không dùng số dòng mã, số test hoặc việc export được một file để thay cho chất lượng sản phẩm.

Người dùng đã nhắc lại ngày 22/11/2026 rằng hoàn tất một đợt cập nhật không phải điểm dừng của mục tiêu tổng thể. Sau khi một phần đã qua kiểm, tiếp tục phần việc có đủ đầu vào và quyền thực hiện. Chỉ đạo ngày 23/11/2026 xác lập quy mô bộ đại diện và cho phép công bố từng mốc có tiến bộ thực trước chất lượng cuối.

Mốc v0.5.1-progress.7 đã kiểm vùng mắt trên cùng nguồn nhân vật có vùng miệng, lời nói và chuyển động thân. Mí khép rồi mở lại, hướng nhìn thay đổi, nhãn cầu theo khớp đỡ suy ra từ skin nguồn. Bộ đọc độc lập đối chiếu 17 trạng thái hình học và 39 thời điểm khớp đỡ cho mỗi mắt. Các vị trí, UV, vùng skin được bảo vệ, dữ liệu miệng và hệ số khẩu hình gốc được giữ theo phạm vi đã đo.

Phần tiếp tục B hoàn thành video 88 khung ở 48 fps sau khi giữ đúng 62 khung cũ. Bản ghép tiếng riêng được kiểm pixel, thời điểm và độ lệch âm thanh nguồn bằng 0 mẫu. Đánh giá thực đã xem đủ các khung cùng hai ảnh mở lại; PNG và raw EXR của hai trạng thái portable trùng nguồn. [Chỉ mục vùng mắt](ocular_region_work_index.json) nối nguồn, các lần lỗi, consumer, nhận xét hình thực, bản mở lại và quyết định nghiệm thu cơ chế. Lượt E gốc cùng lần tiếp tục A bị từ chối giữ nguyên trạng thái; kết quả B và bản helper tiếp tục được kiểm sau đó có danh tính riêng.

Vùng miệng ở v0.5.1-progress.6 giữ nguyên bằng chứng và phạm vi đã công bố trong [chỉ mục vùng miệng](oral_region_work_index.json): vành môi, khớp hàm, răng, niêm mạc, lưỡi và lời nói dùng chung đồng hồ. Những lỗi native, hậu kiểm, ghi báo cáo và điều kiện ownership normal trước đó vẫn được giữ riêng theo từng lượt.

Tại mốc progress.7, phần việc tiếp theo là truy nguyên đường tối ở biên hàm và cổ trong ảnh góc nghiêng khi khép mắt. So sánh đúng nguồn, tư thế và camera sẽ xác định phần hình học, skin hoặc shading liên quan trước khi sửa, đồng thời giữ vùng mắt, miệng và nét sơn đã kiểm. Sau đó tiếp tục cấu trúc, biểu cảm và diện mạo nhân vật trên cùng nguồn chỉnh sửa được. Bề mặt xám với lưới hiệu chuẩn, nhiễu hạt và chất lượng diễn xuất hiện còn mở. Bộ sáu nhân vật, game thị trấn và hai năng lực phim giữ nguyên, chưa được nghiệm thu hoàn chỉnh.

Các mốc normal biểu cảm, bề mặt actor, sơn trên lưới cứng, tài sản, phòng, miền bề mặt và chân dung trước đó giữ nguyên implementation cùng trạng thái nghiệm thu của chúng.

## Điểm tiếp tục sau progress.11

Progress.8 đã xử lý đường tối hàm/cổ bằng track normal có nguồn; progress.9 giảm khâu chuẩn bị; progress.10 thêm da và tọa độ shader riêng. Progress.11 tích hợp tóc, lông mày, atlas mí và mắt, khẩu hình liên tục, sửa luồng render cùng đường truyền qua lớp alpha. Bốn ảnh tĩnh, 88 khung native, 19 trạng thái GLB độc lập và dự án mở lại có bằng chứng riêng; một cặp PNG/EXR portable trùng byte. Mỗi kết quả giữ đúng implementation của mốc tạo ra nó.

Điểm hiện hành là hoàn thiện hình học tóc khi chuyển động, vùng cổ/vai và diện mạo, đồng thời giảm chi phí chuẩn bị và xuất chuỗi bằng các ứng viên được đối chiếu đầu ra. [Chỉ mục nhân vật](character_refinement_work_index.json) ghi bước đã kiểm, giới hạn và phụ thuộc. Kiểm cảm nhận diễn xuất bằng clip thực là một nghĩa vụ riêng. Việc phát hành progress.11 không đóng mục tiêu nhân vật, game, phim hay P1/P2.

## Điểm tiếp tục sau progress.12

Progress.12 bổ sung tái sử dụng dữ liệu trong thao tác, tiến trình dựng raw có giới hạn, sửa ghi EXR một luồng và đưa bề mặt đang biến dạng vào lịch sử R2. Các cặp đối chiếu, lần chạy thất bại và đoạn chạy công khai trên bản mã cuối được giữ riêng theo danh tính implementation. Điểm tiếp tục về nguồn vẫn là tóc, mí, cổ/vai, giải phẫu và diễn xuất; sáu kết quả nhân vật, game thị trấn và hai chế độ phim giữ nguyên mục tiêu.

## Điểm tiếp tục sau progress.13

Progress.13 bổ sung truyền trường skin và biểu cảm liên tục qua tam giác cha cho attachment. Bộ 52 phép kiểm, GLB với sáu thời điểm attachment và sáu thời điểm phần cha, bảy trạng thái hình học mở lại và cặp ảnh native có danh tính riêng. Độ co tam giác đo được giảm, còn vệt tối tóc vẫn hiện trong ảnh. Lần chia nhỏ bilinear được giữ như thử nghiệm chưa đạt mục tiêu hình ảnh. Đối chứng tư thế nghỉ và xoay cứng xác định nếp gập nguồn là phần cần xử lý tiếp; phép làm mượt hình học có thể dùng bộ chia bề mặt đã tồn tại. [Chỉ mục attachment](surface_attachment_work_index.json) ghi phạm vi và chứng cứ. Cổ/vai, mí, giải phẫu, diễn xuất và bộ sản phẩm đại diện tiếp tục mở.

## Điểm tiếp tục sau progress.14

Progress.14 đưa Catmull-Clark vào actor.smooth_surface. Lệnh đã vận hành công khai trên phần tóc của nguồn surface_weight_lbs, giữ mesh và binding gốc cùng ánh xạ hình học, UV trong dự án. Thao tác đổi một revision; phần cha, rig, skin, điều khiển khuôn mặt, timeline, vật liệu và nét sơn được bảo toàn theo các biên bản nguồn. Phạm vi hiện tại là một lần làm mượt trên một cage hợp lệ; metadata sở hữu thêm hoặc dấu vết smoothing có trước chưa được chuyển sang topology mới.

78 ca kiểm triển khai, 22 phép kiểm nguồn độc lập, GLB tại sáu thời điểm attachment và sáu thời điểm phần cha, ZIP khôi phục trong tiến trình mới cùng 133 phép đối chiếu mesh ở bảy thời điểm đã đạt. Một cặp raw PNG/EXR sau khôi phục ZIP trùng từng byte ở cấu hình cố định. Hai vệt tối hẹp dựng đứng phía phải trán đã mất trong ảnh native đối chiếu. [Chỉ mục smoothing](attachment_smoothing_work_index.json) giữ nguồn vận hành cuối riêng với thử nghiệm C trước đó và clip progress.11.

Chuỗi mới có 45 khung native ở 24 fps, dài 1,875 giây, 360 × 450 và 24 spp. R2 dùng lịch sử của 18 bộ phận biến dạng; cả render hình và thu dữ liệu chuyển động thực dùng hai luồng đã yêu cầu. Bộ đọc độc lập kiểm đủ đồng hồ hình và âm thanh. Bản chỉ OIDN được ghép từ các khung đối chứng đã có, giữ riêng clip R2 và toàn bộ raw. Đã xem đủ 45 khung của mỗi bản; chất lượng cảm nhận R2 và nhân vật chưa được nghiệm thu.

Cơ chế xuất và mở lại không thay cho nghiệm thu hình ảnh. Chất lượng cảm nhận của R2 còn false; các đường trên trán, mặt cổ và phần sai lệch rõ hơn sau tái dựng được đối chiếu riêng với cùng khung native hoặc chỉ OIDN. Cổ/vai bị cắt, mí lõm, quang học mắt, giải phẫu và diễn xuất tiếp tục mở. Mục tiêu sáu nhân vật, game thị trấn và hai chế độ phim giữ nguyên; phát hành mốc này không đóng mục tiêu sản phẩm.

## Điểm tiếp tục sau progress.18

P1 đã đạt exit gốc trên cùng nguồn phòng: sửa mép bàn 40 mm, sinh tiếp từ checkpoint đã sửa, giữ phần không phụ thuộc, kiểm cửa và đường đi, thử vật liệu/đèn, đóng rồi mở tiến trình mới, xuất và đọc lại độc lập. Hai AI đã xem đủ bảy ảnh native và ghi 56 nhận xét. Năm gate cùng bảy phép kiểm cuối qua hai lượt gọi riêng. Mã ứng dụng không đổi.

Chỉ mục chọn INK-SOURCE-01 để nối một nguồn đồ vật với lưới chỉnh sửa được và quan sát Ink, dùng SurfaceDomain cùng dữ liệu sơn hiện có. P2 và nghiệm thu sản phẩm còn mở theo đúng hợp đồng hiện hành.

## Điểm tiếp tục sau progress.19

ink.observe đã quan sát nguồn lưới cứng qua cùng bước biên dịch vật liệu dùng cho native và GLB. Đồ vật 14 part giữ nét sơn sau thêm bộ phận, atlas, refinement cục bộ, chỉnh hình học 12 mm và mở lại portable. Lỗi vật liệu của part được chọn và bằng chứng quan sát cũ sau thay đổi nguồn đã được sửa. Hai AI xem ảnh thực; các khe lấy mẫu còn hiện ở mật độ thấp và góc nhìn thay đổi, với phạm vi riêng trong hồ sơ.

P1 được thực thi lại bằng helper và hợp đồng gốc trên implementation mới, đạt chín điều kiện, hai lượt review đủ bảy góc, xuất GLB và mở lại dự án trong tiến trình mới. Bằng chứng progress.18 giữ nguyên danh tính. [Hồ sơ progress.19](../../evidence/ink-surface-v051/README.md) nối nguồn, số đo, ảnh, bản xuất và dữ liệu khôi phục.

Đối chiếu P2 tìm thấy khe tích hợp cụ thể ở rèm phòng hiện có: UV của mặt trước và sau làm các tam giác cạnh có diện tích tọa độ bằng 0; phép gắn miền bề mặt bị từ chối, còn producer chưa chuyển miền và nét sơn qua lưới chi tiết. P2-CLOTH-SURFACE-01 xử lý một tấm rèm bằng các đường nguồn, native, GLB và portable đã tồn tại. Hình học bề dày, nếp gấp, giá đỡ và chỉnh sửa coarse của rèm được giữ làm nền. P2 toàn bộ cùng mục tiêu nhân vật, game và phim tiếp tục mở.


## Điểm tiếp tục sau v0.5.1-progress.20

Sáu phạm vi đã được kiểm bằng các bằng chứng gắn đúng implementation hiện hành. Các điều kiện P1/P2/P6 và sản phẩm gốc không đổi; bằng chứng e502 cùng các lượt chưa đạt được giữ nguyên. [Hồ sơ hợp nhất](../../evidence/progress20/qualification-decision.json) nối các phép đo, review ảnh thực và archive đã kiểm.

Điểm tiếp tục hiện hành là P2-PORTRAIT-HAIR-01 trong [development_control.json](development_control.json). Mốc v0.5.1-progress.20 đã đối chiếu đủ điều kiện gốc của P1, Ink, miền bề mặt rèm, pháp tuyến rèm, bề mặt chân dung và render CPU trên cùng bản mã hiện hành. Nhận xét chân dung cuối ghi các khe tóc mái ở giữa trán; công việc mới sẽ chẩn đoán và sửa vùng này trên nguồn đã giữ, qua đường quan sát, owned edit, native, GLB và portable chung. Khuôn mặt, nét sơn, rig và các attachment khác phải được giữ. Chưa triển khai phép sửa tóc trong mốc này. P1 đã hoàn thành; P2 tổng thể và nghiệm thu sản phẩm còn mở.

## Điểm tiếp tục sau v0.5.1-progress.21

Đã hoàn thành P2-ACTOR-REGION-MUTATION-01: thao tác làm sai điều kiện nguồn sau khi nối vùng bị từ chối trước khi ghi nguồn hoặc tạo tệp từ producer. Các chỉnh sửa hợp lệ, bake lại normal và undo/redo giữ đường vận hành hiện có. 113 ca nguồn và điều phối cùng 46 ca renderer đã đạt.

Bốn lượt xuất GLB của toàn bộ chân dung đã lưu, gồm một lượt qua StudioService và ba lượt gọi trực tiếp bộ xuất hiện có, đều bị hệ thống dừng trong môi trường kiểm này. Chưa có GLB chân dung đầy đủ, lượt mở portable hay cặp PNG/EXR native mới được xác nhận trên bản mã hiện hành. Các lượt lỗi được giữ riêng; kết quả xuất của dự án kiểm cơ chế không thay cho các bước này.

Một dự án kiểm cơ chế có vùng actor được nối đã xuất GLB có hoạt ảnh qua StudioService trước và sau các lần từ chối thao tác, rồi được đọc và đối chiếu độc lập. Trên chân dung đã lưu, phép đổi pose bị từ chối và sáu trạng thái thời gian vẫn chuẩn bị được. Năm dự án đã lưu được đối chiếu tại mười mẫu thời gian, kèm đối chiếu mã của bộ dựng cảnh và bộ xuất. Sáu phạm vi trước giữ các review ảnh đúng implementation cũ; hồ sơ mới ghi rõ suy luận bảo toàn từ dữ liệu đầu vào trùng khớp và mã không đổi, không coi đó là chạy lại các bài gốc. Không có tuyên bố cải thiện diện mạo mới. [Hồ sơ progress.21](../../evidence/actor-region-mutation-v051/qualification-decision.json) ghi đủ các căn cứ này.

Chỉ mục tiếp tục chọn P2-PORTRAIT-HAIR-01 từ khe tóc mái giữa trán đã quan sát. Chưa triển khai sửa tóc ở mốc này. P1 hoàn thành; P2 tổng thể, P3, P6 và nghiệm thu sản phẩm còn mở theo hợp đồng gốc.
