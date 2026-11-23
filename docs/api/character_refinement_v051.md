# API và adapter hoàn thiện nhân vật trong v0.5.1

Tài liệu này mô tả các đường gọi và quy tắc dữ liệu đang có trong code: gắn bề mặt con vào actor, tạo khẩu hình từ audio, giữ dependency khi chuyển dự án, tạo tọa độ và texture mí/mắt, cùng cấu hình thread của renderer. Các cơ chế này dùng chung nguồn ProjectStore và các consumer native/GLB hiện có. Kết quả kiểm hình ảnh, chuyển động và quyết định nghiệm thu được ghi riêng theo đúng implementation và source đã chạy.

Schema công khai nằm trong [tool_schemas_v050.py](../../app/imaginery/tool_schemas_v050.py); việc phân tuyến nằm trong [extension_routes.py](../../app/imaginery/extension_routes.py). Các hàm appearance_makehuman, appearance_texture và appearance_eye bên dưới là adapter Python, không phải tên operation mới của StudioService.

## actor.attach_surface: quyền sở hữu và đầu vào

Operation yêu cầu actor_id, parent_part_id và entity_id. Các trường bổ sung gồm attachment_id, profile, anchor_vertex_indices, exclude_joint_ids, replace_identity và expected_revision. attachment_id mặc định dùng entity_id. profile công khai nhận explicit hoặc makehuman_hm08_cards; khi bỏ profile, runtime dùng explicit. vertex_lbs là tên quy tắc biến dạng trong binding được tạo, không phải một giá trị profile đầu vào của schema công khai.

Actor cha phải là native actor gốc, có một chủ sở hữu duy nhất trên entity của nó, rig và skin hợp lệ, cùng cấu hình deformation CPU/skin. parent_part_id phải chỉ đúng một part trong rest_mesh của actor. Entity con là một entity riêng, có parent bằng entity của actor cha, position và rotation bằng không, scale bằng một. Entity con không được đồng thời có native actor độc lập hoặc attachment khác làm chủ biến dạng.

Với profile explicit, entity con đã tồn tại trong dự án. anchor_vertex_indices, nếu được cung cấp, có đúng một chỉ số đỉnh cho mỗi đỉnh con. Chỉ số tính cục bộ trong part gốc của actor cha, trước các phép tách đỉnh phục vụ UV xuất bản. Nếu không cung cấp danh sách này, binder chọn đỉnh hợp lệ gần nhất; khi bằng khoảng cách, chỉ số nhỏ hơn được chọn. Đây là một quy tắc gắn được tạo có chủ đích và được ghi vào binding.

exclude_joint_ids loại các joint được nêu cùng hậu duệ của chúng khỏi miền chọn anchor. Đỉnh ứng viên phải xuất hiện trong các tam giác hiện có của part cha và không có trọng số dương trên joint bị loại. Consumer kiểm lại điều kiện này khi đọc skin hiện hành; đổi skin khiến anchor có ảnh hưởng từ vùng bị loại làm binding bị từ chối.

Đầu vào thực đọc gồm rest_mesh, topology, rig, skin, part cha, mesh hiện hành của entity con, transform và các attachment đã có. Thao tác ghi một binding có định danh nội dung vào actor_attachments, cùng NPZ tọa độ và JSON nguồn phụ thuộc bất biến. Actor cha được giữ nguyên. expected_revision được kiểm trước khi tạo proposal; commit dùng source.replace trên revision đã đọc. Kết quả trả identity, binding, số đỉnh, khoảng cách offset và ownership_policy. visual_quality_accepted vẫn là false.

## vertex_lbs: biến dạng và sửa nguồn về sau

Mỗi đỉnh con giữ một anchor duy nhất và offset nghỉ so với anchor đó. Khi compiler dựng snapshot, đỉnh con nhận displacement của các facial target tại anchor, rồi dùng đúng bốn joint indices và bốn skin weights hiện hành của đỉnh cha. Offset cũng đi qua cùng phép biến đổi tuyến tính có trọng số. Binder không lấy trung bình một nhóm skin rows và không suy ra một joint cứng thay cho skin thật.

Consumer đọc rig, skin, pose, facial basis và clock hiện hành của actor cha. Với facial composition, body_motion_id đã chọn và các điều khiển oral/ocular đi qua các reader hiện có. Native tạo actor dẫn xuất trong snapshot riêng; actor dẫn xuất không được ghi ngược thành nguồn authoring. GLB dùng skin và morph thông thường, đồng thời dùng lại các sampler joint của actor cha. Binding không lưu chuyển động thành một chuỗi frame thay thế.

Nếu số đỉnh và thứ tự tam giác vẫn giữ, sửa vị trí đỉnh con làm thay đổi offset; sửa vị trí nghỉ của đỉnh cha dịch vị trí nghỉ được neo tương ứng. UV và normal được đọc từ nguồn con đang có. Khi topology hoặc tương ứng đỉnh cha/con đổi, cần gắn lại rõ ràng. Việc thay binding đã có dùng profile explicit, cùng entity_id và replace_identity khớp identity cũ. Profile makehuman_hm08_cards không tạo lại hình học đè lên entity đã gắn.

Các quy tắc này được thực thi trong [appearance_hair.py](../../app/imaginery/appearance_hair.py). Chúng mô tả attachment với một anchor trên mỗi đỉnh; chúng không mô tả mô phỏng sợi tóc, va chạm tóc hay biến dạng theo một cage nhiều đỉnh.

## makehuman_hm08_cards: dựng mesh nghỉ từ tài sản nguồn

Profile này tạo entity con và material mới rồi gắn chúng bằng vertex_lbs. Nó đọc correspondence makehuman_hm08 đã giữ trên anatomy của actor, OBJ nền đã ghim, mapping template, và các tham chiếu sources gồm obj, mhclo, material, diffuse, license. normal là tham chiếu tùy chọn được giữ, nhưng adapter hiện không dùng texture normal đó. Các tệp phải nằm trong dự án và khớp hash. MHCLO và material phải có khai báo CC0 mà profile yêu cầu; ảnh diffuse phải là RGBA.

OBJ cung cấp topology cùng UV ở từng góc. MHCLO cung cấp các hệ số affine có dấu, offset và thang nguồn để fit vị trí nghỉ lên hm08. Phép biến đổi canonical đưa kết quả sang hệ tọa độ actor. Các hệ số MHCLO chỉ tham gia dựng vị trí nghỉ; chúng không trở thành skin weights. Sau bước fit, quy tắc anchor explicit hoặc nearest eligible của actor.attach_surface mới quyết định biến dạng.

Adapter giữ tương ứng góc OBJ khi tách đỉnh tại đường ráp UV, đổi V thành 1 trừ V gốc, tính normal trên topology nguồn và lưu trace đối chiếu. Alpha lấy nguyên giá trị từ kênh A sang ảnh opacity riêng, không threshold. Material được tạo là principled hai mặt, dùng diffuse sRGB và opacity linear; roughness do caller chọn trong khoảng 0 đến 1, mặc định 0,62. IOR được tạo là 1,55. Đây là các lựa chọn vật liệu hiện hành của adapter, không phải phép tái hiện đầy đủ shader litsphere hoặc BSDF sợi tóc của nguồn.

Phần được ghi gồm entity con, material mới, mesh PLY, ảnh opacity, correspondence NPZ và binding attachment. Geometry, rig, skin và clock của actor cha không bị thay. Profile chỉ nhận anatomy còn correspondence hm08 canonical hợp lệ; một mesh tùy ý hoặc anatomy đã đổi khỏi correspondence đó cần adapter riêng.

## face.from_audio: audio, alignment và hai chế độ khẩu hình

face.from_audio đọc target hiện hành của entity hoặc actor cùng audio và các khoảng viseme đã căn theo mẫu. audio hoặc path chỉ tệp âm thanh; audio_id có thể chọn bản ghi media_assets. alignment nhận một object hoặc đường dẫn JSON. Khi bỏ alignment, bản ghi được chọn từ audio_id phải tự có dữ liệu visemes cần thiết. Khi chưa chọn đường dẫn audio, runtime còn có thể tìm media asset khớp audio_sha256 của alignment.

Operation đọc thông tin thực của tệp qua soundfile. audio_sha256 nếu có trong alignment phải khớp tệp. sample_rate phải là số nguyên dương, và sample_rate/sample_count phải khớp số mẫu cùng sample rate giải mã thực. Các khoảng start_sample, end_sample phải có thứ tự, không chồng lấn, có độ dài dương và nằm trong audio. Khoảng hở có giá trị neutral. Audio và mốc mẫu không bị dời để làm animation.

media.align có thể phân loại các phoneme đã căn thành năm target open, round, wide, teeth, closed. Chính sách ipa_context_v1 giữ từng khoảng đầu vào, xử lý token trọng âm, độ dài, thanh điệu và phụ âm theo ngữ cảnh liền kề; khoảng nghỉ hoặc gap ngăn việc truyền ngữ cảnh. Ký hiệu không nhận dạng được giữ trong báo cáo và cho neutral. Nếu chỉ có các khoảng năng lượng mà không có phoneme đã căn, media.align không tự tạo ra phoneme để face.from_audio dùng. Đây là quy tắc animation được tạo từ âm vị, không phải phép đo chuyển động mặt của người nói. Chi tiết nằm trong [speech_articulation.py](../../app/imaginery/speech_articulation.py) và [media_tools.py](../../app/imaginery/media_tools.py).

articulation_mode mặc định là continuous_v1. Các target liền nhau chuyển tuyến tính giữa giá trị của chúng, không bắt buộc đi qua zero. Những khoảng cùng target, strength và loại đóng môi được nối thành đoạn giữ. Một khoảng closed có articulation_role là phoneme đạt giá trị đóng đã khai ngay tại start_sample và giữ qua end_sample; chuyển vào hoặc ra đặt ở khoảng kề. transition_seconds phải hữu hạn, dương, mặc định 0,06 giây. Bề rộng chuyển được giới hạn theo độ dài các khoảng kề. Tổng hệ số target oral không vượt một.

isolated_v1 giữ quy tắc tam giác của clip cũ: mỗi khoảng bắt đầu ở zero, đạt đỉnh tại giữa khoảng và trở về zero ở cuối khoảng. Chế độ này cũng giữ nguyên clock audio. Cả hai chế độ tạo các hệ số piecewise linear dùng chung cho native và GLB; lựa chọn chế độ không tự xác nhận độ chính xác khẩu hình khi xem và nghe.

## Giữ kênh mặt, normal correction và timeline

preserve_other_channels mặc định true. Với một native actor đã có facial composition, các kênh cũ không trùng tên với target oral mới được giữ cùng basis của chúng. Consumer lấy hợp của hai bộ thời điểm và nội suy tuyến tính; giá trị tại mọi key cũ của các kênh giữ lại phải khớp chính xác. Clock mới phải có cùng điểm đầu và điểm cuối với clock cũ khi thực sự giữ các kênh này. Đặt preserve_other_channels thành false bỏ bước ghép giữ kênh, không phải lựa chọn mặc định.

Khi thay clip native đã có, body_motion_id, normal_policy, start_seconds và loop được lấy từ binding cũ nếu caller không ghi đè. Trạng thái timeline.evaluate được giữ khi thay clip cũ với preserve_other_channels. Timeline duration tiếp tục theo quy tắc composition: chỉ mở rộng đến độ dài cần cho mặt hoặc body đã chọn, không tự rút ngắn timeline. Vì vậy tài liệu không nhận toàn bộ timeline bất biến cho mọi lời gọi.

Nếu actor có normal_correction, operation kiểm binding cũ, tạo facial composition mới trên proposal và bake lại normal correction cho đúng part_ids cùng max_angle_error_degrees cũ. normal_correction_max_samples giới hạn số mẫu lần bake lại, từ 2 đến 512, mặc định 512 trên đường face.from_audio. Binding v1 vẫn yêu cầu target_linear, CPU/skin, start_seconds bằng 0 và clip/body không loop. Không đạt giới hạn mẫu hoặc điều kiện admission thì operation không trả proposal mới để commit. Receipt ghi prior identity, identity mới, part ownership và báo cáo rebuild. Những tệp dẫn xuất đã tạo có thể vẫn tồn tại để truy vết lần thử.

Phần được ghi là facial performance mới, binding composition của actor, normal correction mới khi cần và các trường timeline thuộc quy tắc trên. Audio, mesh nghỉ, rig, skin, motion body và các basis/kênh được giữ vẫn thuộc nguồn cũ. Hành vi nằm trong [face_performance.py](../../app/imaginery/face_performance.py), [face_body_composition.py](../../app/imaginery/face_body_composition.py) và [actor_normal_correction.py](../../app/imaginery/actor_normal_correction.py).

## Chuyển đường dẫn alignment và giữ identity

Kết quả media được đăng ký trong media_assets; path, manifest, preview, alignment_path và recipe_path nằm trong dự án được đổi sang đường dẫn tương đối và thêm vào danh sách assets khi cần. Các WAV và manifest tiếp tục được giữ theo dữ liệu thực như mô tả trong [speech_asset_retention.md](speech_asset_retention.md).

Dependency closure nhận hai cặp path/hash có khai báo rõ: path với sha256, và alignment_path với alignment_sha256. Nó không suy ra cặp hash bằng hậu tố tên trường. Khi capture hoặc đóng gói chuyển một JSON có các đường dẫn con, payload JSON dẫn xuất có thể đổi byte. Relocator tính lại hash từ payload đã chuyển và cập nhật cả cặp alias alignment_path/alignment_sha256; một trường trỏ cùng dependency không được giữ hash của JSON trước khi chuyển. Dữ liệu nguồn tại chỗ vẫn được giữ, còn WAV được sao chép theo byte. Với tham chiếu immutable, retained hoặc hash_policy required, hash khai báo được kiểm trong closure trước khi nhận dependency. Code nằm trong [provenance.py](../../app/imaginery/provenance.py).

## Adapter tọa độ và texture mí

appearance_makehuman.makehuman_coordinates(actor, root, part_ids=None, lid_chart_layout=..., source_image_dimensions=...) trả một mảng Float32 uv_corners cho mỗi part được chọn cùng báo cáo nguồn. Hàm không ghi tệp hoặc sửa actor. Nó đọc OBJ nền đã ghim và ancestry NPZ từ oral/ocular binding, đối chiếu template_vertex_indices, crop, seam và topology hiện hành. Anatomy và collar lấy UV từ đúng góc tam giác nguồn. Quy ước UV là gốc ảnh phía trên.

lid_chart_layout mặc định source_socket_v1, giữ hành vi cũ. rectangular_v2 là lựa chọn rõ cho mô mí mới: phải cung cấp kích thước ảnh nguồn nguyên và chọn đầy đủ các mí trên/dưới đã giữ. Mỗi sleeve dùng chart riêng theo tham số cung và tỷ lệ hướng tâm của lưới nguồn; collar trỏ vào khối pixel nguồn được chép vào atlas. Profile bố trí span 1024 × 256 pixel cho mỗi sleeve, gutter 16 pixel và atlas vuông lũy thừa hai không quá 4096 pixel. Kích thước đầu vào được kiểm từ 2 đến 3072, đồng thời toàn bộ bố trí phải thực sự vừa atlas. V2 không tự viết lại NPZ v1 đã ghim.

appearance_texture.extend_periocular_texture(source_path, expected_sha256, adapter_report, destination) đọc ảnh RGB gốc đã ghim và recipe của adapter. Với báo cáo v2, producer giữ nguyên texel RGB trong khối nguồn, tạo phần mô mới từ các mẫu da bên ngoài hốc mắt trong linear RGB, rồi ghi một atlas mới. Từng footprint donor phải được các tam giác UV da nguồn hỗ trợ và nằm ngoài socket. Các chart có quyền sở hữu và gutter riêng; canthus và đường tiếp xúc mí được ghép màu tại các probe đã ghi. Vị trí source block, sai số tọa độ collar và sai số lọc dọc attachment được đo riêng. Source block nguyên byte không đồng nghĩa mọi mẫu bilinear ở attachment đều bằng chính xác.

Ảnh cũ và actor được giữ nguyên; destination đã tồn tại bị từ chối. Caller lưu NPZ uv_corners, ghim hash, rồi gắn bằng material_coordinates của authoring.edit hoặc authoring.step và sửa material trong cùng quyền authoring phù hợp. Nguồn surface_domain và paint theo mét tiếp tục có owner riêng. Nội dung da trên sleeve là phần được tạo từ nguồn xung quanh, không phải ảnh chụp đã đo của chính mô mí đó. Xem [appearance_makehuman.py](../../app/imaginery/appearance_makehuman.py), [appearance_texture.py](../../app/imaginery/appearance_texture.py) và [material_coordinates_v051.md](material_coordinates_v051.md). Phần texture mí trong tài liệu material_coordinates mô tả mặc định v1; lựa chọn rectangular_v2 được mô tả tại đây.

## appearance_eye: chi tiết bề mặt trên mắt đang có

appearance_eye.makehuman_eye_appearance(actor, root, sources, posterior_color, destination) trả tọa độ góc cho hai sclera và hai iris cùng báo cáo; chỉ ghi một atlas RGB mới. sources có đúng obj, mhclo, material, diffuse và license, đều là tham chiếu ghim nằm trong dự án. Profile hiện ghim đúng OBJ/MHCLO high-poly hm08 và yêu cầu actor còn correspondence canonical nền cùng ocular owners hợp lệ. Nó không nhận tùy ý một mesh mắt khác dưới cùng tên profile.

Adapter fit source qua MHCLO và transform canonical, chọn hai thành phần mắt opaque, rồi lấy giao điểm tam giác nguồn đầu tiên theo tia hướng tâm từ centre của mắt hiện có. UV tại đỉnh đích được nội suy barycentric trên tam giác nguồn. Khi render, target triangle nội suy các UV góc này. Mọi tam giác iris phải có source support. Tam giác sclera thiếu source support chỉ được dùng fill nếu cả ba góc thuộc bán cầu phía sau; một góc phía trước khiến admission thất bại. Fill lấy từ posterior_color do caller khai và báo rõ sai số lượng tử hóa sRGB.

Khối RGB nguồn được giữ nguyên pixel, có gutter, không rescale. Adapter kiểm vùng lọc của thành phần nguồn hoàn toàn opaque; thành phần transparent riêng không được nhận vào phép chuyển này. Các tam giác UV suy biến, đổi dấu trong vùng mapped hoặc ra ngoài atlas bị từ chối. Profile chỉ nhận thành phần mắt hình cầu đang giữ; nó không thay radius, geometry, pupil hoặc control để làm khớp texture.

Caller lưu bốn NPZ và dùng đường authoring vật liệu/tọa độ hiện có. Helper tích hợp gắn atlas vào base_color texture của material sclera/iris và đặt factor base_color thành [1, 1, 1]; roughness và các scalar khác giữ như nguồn trước đó. Adapter không dựng giác mạc, không tái hiện shader litsphere, alpha hoặc SSS của MakeHuman và không tự nhận chất lượng mắt hoàn chỉnh. Code và giới hạn đầu vào nằm trong [appearance_eye.py](../../app/imaginery/appearance_eye.py).

## Renderer: thread được yêu cầu và thread thực chạy

render_snapshot chọn threads theo thứ tự: settings của lời gọi, render.threads của source, biến IMAGINERY_RENDER_THREADS nếu có, rồi giá trị mặc định nhỏ hơn hoặc bằng 8 và số CPU khả dụng. Giá trị yêu cầu phải là số nguyên hữu hạn từ 1 trở lên. IMAGINERY_RENDER_THREADS đồng thời là trần của worker; nếu caller yêu cầu cao hơn trần, cấu hình thực dùng giá trị trần. Hàm không sửa biến môi trường của tiến trình.

Trước khi render, runtime đặt Dr.Jit CPU worker pool rồi kiểm lại drjit.thread_count. Metadata frame ghi requested, request_source, environment_limit, configured, observed và request_honored trong renderer.thread_configuration; renderer.thread_count là số được đọc thực. request_honored có thể false khi trần worker thấp hơn yêu cầu. threads không nằm trong frame.settings dùng cho cấu hình lấy mẫu ảnh, nên không lấy riêng trường này để kết luận số thread đã chạy.

export.video chuyển threads từ source render và settings lời gọi đến từng lần native render, kể cả các mẫu thời gian. Hợp đồng này nói về CPU worker pool của Dr.Jit, không phải số thread giải mã audio/video hoặc số GPU. Nó cũng không tự bảo đảm ảnh khác cấu hình lấy mẫu sẽ bằng byte. Code nằm trong [renderer.py](../../app/imaginery/renderer.py), [video.py](../../app/imaginery/video.py); phép kiểm riêng nằm trong [test_render_thread_contract_v051.py](../../tests/test_render_thread_contract_v051.py).

## Truyền sáng qua opacity mask và khoảng dịch tia

Renderer đọc BSDFFlags.Null trên các material native thực sự được dùng. Nếu yêu cầu volpath và có null surface, compiler giữ volpath. Chỉ khi không có participating medium và không có null surface, lựa chọn volpath mới được chuyển sang path theo đường xử lý cảnh opaque đã có. Yêu cầu path rõ ràng trong cảnh có null surface vẫn được giữ là path và audit không nhận hai integrator tương đương. Cảnh có participating medium tiếp tục yêu cầu volpath. [Tài liệu opacity mask của Mitsuba 3.9.1](https://mitsuba.readthedocs.io/en/v3.9.1/src/generated/plugins_bsdfs.html#opacity-mask-mask) mô tả phần trong suốt bằng phân bố truyền thẳng và cách lấy mẫu của volpath.

Với cảnh null surface dùng volpath, compiler tải plugin riêng imaginery_null_volpath. Plugin giữ mã truyền sáng volpath của Mitsuba 3.9.1; bản vá chỉ đổi khoảng dịch tại các bản sao interaction dùng để tạo tia bề mặt, từ 1.500 thành 16 bước làm tròn Float32. Nguồn lưới, normal phục vụ shading, vật liệu, BSDF, MIS, giới hạn độ sâu, roulette và cơ chế tán xạ trong môi trường được giữ. Giá trị khoảng dịch vẫn phụ thuộc vị trí bề mặt trong hệ mét; đây là chính sách số của plugin, không phải một ngưỡng khoảng cách cố định cho mọi cảnh.

Mã gốc, bản vá, giấy phép, manifest và binary nằm trong app/imaginery/native/null_surface_transport. Loader kiểm SHA256 của binary và manifest nguồn, phiên bản Mitsuba/Dr.Jit, nền tảng, kiến trúc và variant. Các byte native này tham gia implementation_hash. Thiếu plugin hoặc ABI không khớp làm lời gọi báo lỗi; công cụ tools/build_null_surface_plugin.py hỗ trợ xây lại từ nguồn đã ghim. Việc biên dịch một variant không tự xác nhận đã chạy trên thiết bị tương ứng.

scene_audit.integrator_selection ghi requested, native, native_plugin, has_participating_media, has_null_surfaces, null_surface_material_ids và reason. scene_audit.native_null_surface_backend và renderer.native_null_surface_backend ghi plugin, hash, variant và chính sách khoảng dịch thực đã dùng.

Nguồn nhân vật trước tích hợp giữ render.integrator là path. Công cụ tools/author_render_profile_v051.py tạo bản tiếp tục, lưu nguồn và dependency, rồi gọi render.set để chọn volpath ngay trong dự án. Báo cáo source-preservation kiểm đúng hai trường được ghi là render.integrator và revision; các trường hình học, vật liệu, attachment, diễn hoạt và timeline giữ nguyên sau capture. Các bộ đọc native, GLB và portable tiếp tục kiểm dự án này trên implementation riêng đã ghi. Kết quả hình ảnh và video thuộc hồ sơ của từng lượt chạy, được ghi tách khỏi mô tả API.
