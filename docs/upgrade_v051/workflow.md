# Vòng làm, kiểm, sửa của v0.5.1

Mục tiêu là giữ công việc đang làm trong một quy trình dùng lại: biết phải tạo gì, bằng chứng nào cho phép qua từng cửa, lỗi nào còn mở và bước nào phải làm lại. Một tác vụ chạy xong lệnh cuối chưa đủ để kết luận sản phẩm đạt yêu cầu.

## Giữ nguyên đích đến

verification.create nhận ý định gốc, các yêu cầu có nguồn, các cửa theo thứ tự, công việc tạo ra đầu ra, phép kiểm và kiểm cuối. Mỗi yêu cầu phải được nối với cửa và kiểm cuối. Hợp đồng được lưu theo nội dung. Goal, tiêu chí và vòng đang sở hữu công việc không được thay bằng một hợp đồng nhẹ hơn để tiếp tục cùng tác vụ.

Hợp đồng nâng cấp giữ đầy đủ phạm vi v0.5 đã nhập và nghĩa vụ từ chân dung R19. Một vòng kiểm riêng của một model hoặc một nhóm tính năng không tự đóng những nghĩa vụ còn lại.

## Một cửa đang làm

verification.run thực hiện công việc ở cửa hiện tại, lưu lời gọi, đầu vào, đầu ra, file thực và nguồn mã đã dùng. Sau đó nó gọi từng phép kiểm ở hai lượt riêng. Cả hai lượt phải qua đúng các điều kiện đã ghi, không có lỗi đang mở, không có thay đổi nguồn hoặc file làm mất hiệu lực bằng chứng.

Cửa chưa qua thì không mở cửa tiếp theo. Công việc đang chạy nền được theo dõi bằng danh tính job đã có. Dừng, hết ngân sách và lời gọi có kết quả chưa biết đều giữ trạng thái chưa hoàn thành; chúng không bị đổi thành thành công hoặc tự gửi lại tác động chưa xác định.

## Khi kiểm thất bại

Lỗi ngay tại một cửa giữ lại bằng chứng của các cửa trước còn nguyên. Ví dụ, thiếu nhận xét về ảnh render được giải quyết bằng bản nhận xét thật cho đúng ảnh đó, rồi kiểm lại cửa nhận xét.

Lỗi ở kiểm cuối đọc lại toàn bộ chuỗi lịch sử và các quan hệ dùng đầu ra. Vòng kiểm ghi các giả thuyết nguyên nhân, quay về cửa nguyên nhân sớm nhất còn chưa giải quyết, rồi mở lại những cửa thật sự phụ thuộc vào phần đã đổi. Một nhánh không dùng đầu ra bị lỗi và vẫn còn đủ bằng chứng có thể giữ kết quả cũ.

verification.repair phải chỉ rõ lỗi đang mở, cửa nguyên nhân và thay đổi thực: sửa thao tác tạo dữ liệu hoặc thay đúng đầu vào/mã producer đã được sử dụng. Việc chỉ gọi lại cùng thao tác, sửa phần đuôi, bỏ yêu cầu hoặc sửa checker để lấy kết quả qua đều không được nhận là sửa nguyên nhân. Sau bản sửa, cửa liên quan và kiểm cuối phải chạy lại. Lỗi cũ chỉ được đánh dấu đã giải quyết khi kiểm cuối qua trên dữ liệu hiện tại.

## CPS, NCL và host tiếp tục công việc

CPS dùng kernel hiện có để giữ ý định, ràng buộc, hợp đồng đầu ra, VerificationRecord và bản ghi sửa. NCL nhận các sự kiện vận hành với danh tính và hash của lịch sử. Hai phần này lưu được điều gì đã xảy ra và vì sao vòng kiểm chuyển trạng thái. Chúng không tự chấm ngoại hình model hoặc chứng minh một nhận xét chủ quan đúng.

task.create nhận verification_plan cho công việc được mô tả riêng. Profile reference mặc định tự tạo hợp đồng sản xuất từ ảnh. task.run chạy cùng vòng đã gắn với tác vụ, giữ nguyên danh tính khi retry hoặc resume. Host continuation được cấu hình có thể đọc lỗi, truy lại hợp đồng, gửi bản sửa đúng vòng và tiếp tục task.run. Host không được tự khai báo completed.

verification.status trả trạng thái hiện tại. verification.read đọc chính xác snapshot lịch sử, hợp đồng hoặc effective_work theo sequence, event_hash, selector và trang byte. verification.result đọc đầu ra đầy đủ của một receipt. Các trang nêu số byte trả về, phần chưa đọc, SHA và vị trí tiếp theo. Tóm tắt có giới hạn luôn giữ handle để đọc phần còn lại.

Kết quả lớn được lưu trong receipt thay vì sao chép vào mọi snapshot. Tham chiếu $result đọc lại nội dung đầy đủ từ receipt, không lấy phần tóm tắt làm dữ liệu cho công đoạn sau. Khi kết nối lại, host tiếp tục đọc lịch sử đã lưu, không cần khôi phục mục tiêu từ một bản kể lại ngắn.

## Cửa sản phẩm thật

Tác vụ dựng từ ảnh phải đi qua cấu trúc chỉnh sửa được, đối chiếu ảnh theo ngưỡng gốc, bảy góc render native, nhận xét theo từng ảnh, GLB đọc bằng consumer độc lập và ZIP dự án mở lại từ đường dẫn khác. Khi có yêu cầu ghi quá trình, video thực còn phải đóng và giải mã được.

Nhận xét trực quan gắn với SHA của ảnh, nguồn cảnh, câu hỏi và danh tính reviewer. Nhận xét thiếu, không chắc hoặc có lỗi nhìn thấy đều giữ cửa chưa qua. Một nhận xét tích cực thêm sau không xóa lỗi cũ trên chính ảnh đó. Thay nguồn thì cần ảnh và nhận xét mới.

goal.visual_requirements giữ riêng ID, nội dung gốc, nguồn yêu cầu và các góc phải nhìn cho từng chi tiết. Mỗi chi tiết tạo thêm câu hỏi bắt buộc trên đúng góc đó, được nối vào cửa nhận xét và kiểm cuối. Tên mesh có trong dự án không thay thế được việc quan sát phần tương ứng. Không được xóa hoặc đổi một yêu cầu đang thuộc cùng goal. Với chân dung R19, 14 phần gốc được giữ thành 14 yêu cầu quan sát riêng, gồm cả cổ áo, vai áo và áo trong.

Kiểm cuối còn gọi workflow.check trên toàn bộ goal của người dùng. Các bộ phận, thao tác bắt buộc và tiêu chí được bổ sung ngoài profile vẫn phải qua. Thiếu một nghĩa vụ ở đây làm vòng kiểm truy ngược đến bước nguồn, kể cả khi các consumer GLB và ZIP riêng lẻ đã qua.

File xuất ban đầu là candidate trong thư mục của vòng kiểm. workflow.publish chỉ nhận đúng file đã có điều kiện FILE trong cả hai lượt kiểm cuối và có bằng chứng còn hiệu lực. Việc phát hành ứng dụng đầy đủ còn phải qua phạm vi nâng cấp và các lần chạy platform riêng, theo qualification.md.

## Mở lại và tiếp tục sửa dự án

ZIP dự án giữ nguyên mục tiêu, tiêu chí, hợp đồng kiểm và nguồn gốc thao tác trong một bản ghi bất biến. Khi mở ở thư mục mới, Studio tạo vòng đánh giá riêng gắn với bản ghi đó. Kết quả đạt của phiên nguồn không được chuyển thành kết quả đạt của phiên đang sửa.

Các thao tác dựng được profile tự suy ra chuyển sang đọc model hiện có, để vòng kiểm đánh giá đúng các chỉnh sửa trong dự án mở lại. Các thao tác mà người dùng yêu cầu rõ vẫn là nghĩa vụ bắt buộc. Render, nhận xét, consumer và kiểm toàn bộ goal đều chạy lại trên dữ liệu hiện tại. Nếu thiếu file, không xác định được cách dùng lại đầu ra hoặc mất lịch sử đã bắt đầu, vòng giữ trạng thái chưa hoàn thành.

Phân loại thao tác tự suy ra chỉ được tạo từ plan do Studio đã kiểm hoặc từ nguồn gốc dự án đã xác minh. Lời gọi cấu hình công khai không thể tự gắn một thao tác bắt buộc thành thao tác tự suy ra để bỏ việc chạy nó khi mở lại dự án.

## Phạm vi của bằng chứng

Hai lần kiểm một bộ điều kiện cho biết các điều kiện đó ổn định trên dữ liệu đã ghi. Điều kiện còn thiếu phải được bổ sung vào phạm vi cần giải quyết, không được suy ra rằng không thể còn lỗi khác. Custom operation phải khai đúng các nguồn nó đọc và tạo; file, biến môi trường hoặc dịch vụ ngoài không được khai chưa có bằng chứng tái lập. Các phép kiểm chân dung native dùng nguồn cảnh, ảnh, geometry, texture, mã ứng dụng và consumer thực.
