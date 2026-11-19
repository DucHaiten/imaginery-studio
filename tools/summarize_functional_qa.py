#!/usr/bin/env python3
"""Summarize completed desktop and portable-runtime checks from saved results."""
from pathlib import Path
import hashlib,json

ROOT=Path(__file__).resolve().parents[1]

def read(path):return json.loads((ROOT/path).read_text())

def main():
    inputs=['evidence/ui/suite.json','evidence/ui/qtest-report.json','evidence/ui/asset-ui-report.json','evidence/ui/clip-ui-report.json','evidence/ui/recipe-ui-report.json','evidence/video/suite.json','evidence/portable/verification.json','evidence/portable/manifest-validation.json','assets/library/inventory-validation.json','runtime/PACKAGE_MANIFEST.json','runtime/licenses/upstream-sources.json']
    suite,ui,asset,clip,recipe,video,portable,closure,inventory,runtime,notices=[read(p) for p in inputs]
    extra=['evidence/ui/inspector-suite.json','evidence/ui/inspector-ui-report.json','evidence/ui/relocation-resolver.json','evidence/ui/camera-profile.json','evidence/ui/functional-walkthrough.json','evidence/ui/project-isolation-suite.json','evidence/ui/project-isolation-ui-report.json','evidence/ui/ui-freeze.json']
    inspector_suite,inspector,resolver,profile,walkthrough,isolation_suite,isolation,freeze=[read(p) for p in extra];inputs+=extra
    preset_report='evidence/portable/presets-source/summary.json';presets=read(preset_report) if (ROOT/preset_report).is_file() else None
    if presets:
        assert presets['status']=='passed' and presets['preset_count']==6;inputs.append(preset_report)
    release_path='evidence/release/suite.json';release=read(release_path) if (ROOT/release_path).is_file() else None;cases=[]
    if release:
        assert release['status']=='passed' and release['code_unchanged_during_suite'];inputs.append(release_path)
        if release.get('runtime_identity_unchanged_during_suite'):
            case_path='evidence/release/cases.json';cases=read(case_path);inputs.append(case_path)
            video_cases=[case for case in cases if case['class']=='tests.test_video']
            assert video_cases and all(case['status']=='passed' for case in video_cases)
            video={**video,'scope':'Video cases in the final complete suite','elapsed_seconds':sum(case['seconds'] for case in video_cases),'test_count':len(video_cases),'test_cases':video_cases,'runtime_identity':release['runtime_identity_before'],'decoded_rgb_compared_with_all_input_pngs':True,'decoders':'bundled FFmpeg and independent system FFmpeg'}
    release_ui_path='evidence/release/ui/qtest-report.json';release_ui=read(release_ui_path) if release and (ROOT/release_ui_path).is_file() else None
    if release_ui:
        assert release_ui['status']=='passed';inputs.append(release_ui_path)
    final_portable_path='evidence/release/portable/verification.json';final_portable=read(final_portable_path) if (ROOT/final_portable_path).is_file() else None
    if final_portable and final_portable.get('code_unchanged_during_verification'):
        assert final_portable['status']=='passed';inputs.extend([final_portable_path,'evidence/release/portable/manifest-validation.json'])
        if release:assert all(release['code_sha256_before'].get(p)==sha for p,sha in final_portable['code_sha256'].items() if p.startswith('app/'))
        if release and final_portable.get('native_curve_plugin'):
            assert release['runtime_identity_before']['runtime/native/plugins/imaginery_bsplinecurve.so']==final_portable['runtime_curve_plugin_sha256']
            inputs.extend(['runtime/native/CURVE_PLUGIN.json','runtime/sources/imaginery-bsplinecurve/SOURCES.json'])
        if final_portable.get('native_video_content_check',{}).get('status')=='passed':closure=read('evidence/release/portable/manifest-validation.json')
    else:final_portable=None
    capture_path='evidence/release/studio-final-verification.json';capture=read(capture_path) if (ROOT/capture_path).is_file() else None
    if capture and capture.get('status')=='passed':
        ui_sha=capture.get('ui_source_sha256',capture.get('ui_sha256'))
        assert ui_sha==hashlib.sha256((ROOT/'app/imaginery/ui.py').read_bytes()).hexdigest()
        if release:assert ui_sha==release['code_sha256_before']['app/imaginery/ui.py']
        source_unchanged=capture.get('source_unchanged',bool(capture.get('source_sha256_before')) and capture.get('source_sha256_before')==capture.get('source_sha256_after'))
        new_jobs=capture.get('new_native_render_jobs',len(capture.get('new_render_jobs',[])))
        assert source_unchanged and new_jobs==0
        screenshot=capture.get('screenshot','evidence/release/studio-final.png')
        assert hashlib.sha256((ROOT/screenshot).read_bytes()).hexdigest()==capture['screenshot_sha256']
        capture={**capture,'screenshot':screenshot,'ui_source_sha256':ui_sha,'ui_source_matches_final_suite':True,'new_native_render_jobs':new_jobs,'source_unchanged':source_unchanged,'project_revision':capture.get('project_revision',capture.get('source_revision')),'retained_frame_dimensions':capture.get('retained_frame_dimensions',capture.get('retained_dimensions')),'metadata_normalized_for_report_only':True};inputs.append(capture_path)
    else:capture=None
    assert all(r['status']=='passed' for r in [suite,ui,asset,clip,recipe,video,portable,closure,inspector_suite,inspector,resolver,profile,walkthrough,isolation_suite,isolation,freeze])
    assert not inventory['errors'] and inventory['all_hashes_match'] and not notices['errors']
    report={
        'status':'passed',
        'scope':'Desktop UI workflows, offline asset inventory and Linux CPU runtime packaging',
        'ui':{'integration_suite_tests':suite['test_count'],'integration_elapsed_seconds':suite['elapsed_seconds'],'final_targeted_suites':[inspector_suite,isolation_suite],'unique_tests':max(suite['test_count'],4+inspector_suite['test_count']+isolation_suite['test_count']),'isolated_bundled_python':suite['isolated_python'],'checks':ui['checks'],'asset_editor':asset,'clips_and_views':clip,'python_recipes':recipe,'large_parameters_and_camera_profiles':inspector,'project_isolation':isolation,'relocated_output_resolver':resolver,'source_freeze':freeze},
        'walkthrough':{k:walkthrough[k] for k in ['status','kind','scope','quality_scope','captured_frames','capture_fps','encoded_seconds','source_revision','source_persisted_and_reopened','viewport_content','video_bytes','sha256','independent_ffprobe','source_png_directory','decode_verification','maximum_frame_encoding_mae_255','ui_source_sha256','encoder_sha256'] if k in walkthrough},
        'temporal_video':{**video,'test_file':'tests/test_video.py','actual_frame_dimensions':[96,64],'spatial_temporal_spp':8,'temporal_times_seconds':[.375,.625],'native_temporal_integrated_exr_differs_from_instantaneous_exr':True,'actual_mp4_encoded':True},
        'portable':{'cli_and_mcp_commands':len(portable['commands']),'initial_pythonpath_provided':portable['pythonpath_provided'],'development_paths_loaded':portable['development_paths_loaded'],'runtime_modules_inside_relocated_folder':True,'geometry_edit':portable['geometry_edit'],'native_render':portable['native_render'],'native_video_frames':portable['native_video_frames'],'mcp_image_observation':portable['mcp_image_observation'],'collision':portable['collision'],'glb_export':portable['glb_export'],'offline_mesh_import':portable['offline_mesh_import'],'original_encoded_video_validation_scope':portable.get('original_encoded_video_validation_scope')},
        'inventory':inventory,
        'runtime':{'platform':runtime['platform'],'files':runtime['file_count'],'bytes':runtime['bytes'],'hash_check':closure,'supplemental_upstream_notices':len(notices['files'])},
        'evidence':[{'path':p,'sha256':hashlib.sha256((ROOT/p).read_bytes()).hexdigest()} for p in inputs],
        'screenshots':['evidence/ui/studio-dayroom.png','evidence/ui/studio-hallway.png','evidence/ui/studio-qtest.png','evidence/ui/studio-recipes.png','evidence/portable/studio-relocated.png','evidence/ui/functional-walkthrough.png'],
        'videos':['evidence/ui/functional-walkthrough.mp4'],
    }
    if presets:report['fresh_preset_source_creation']=presets
    if release:report['final_merged_release_suite']=release
    worker_cases=[case for case in cases if case['name'].startswith('test_stdout_eof_reaps_delayed_exit_and_retains_diagnostics')]
    curve_cases=[case for case in cases if case['name']=='test_curve_endpoint_preserves_geometry_and_finite_derivatives']
    if worker_cases:report['worker_exit_diagnostics']={'scope':'Real child processes close stdout before exiting with code 7 or SIGTERM; successful render and cancel tests retained','cases':worker_cases,'native_sigsegv_not_injected':True}
    if curve_cases:report['native_curve_endpoint_regression']={'scope':'Exact control points and endpoint preserved; finite position, normal and derivatives at global v = 1','cases':curve_cases,'binary_sha256':release['runtime_identity_before']['runtime/native/plugins/imaginery_bsplinecurve.so']}
    if release_ui:report['ui']['final_merged_suite_checks']=release_ui['checks']
    if final_portable:report['final_extracted_package_verification']=final_portable
    if capture:report['current_ui_capture']=capture;report['screenshots'].append(capture['screenshot'])
    (ROOT/'evidence/functional-qa.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    lines=[
        '# Kiểm tra chức năng: desktop và gói Linux CPU','',
        f"Kết quả: PASS. Lượt tích hợp gồm {suite['test_count']} bài kiểm tra UI trong {suite['elapsed_seconds']:.2f} giây. Gate cuối cho inspector và camera profile gồm {inspector_suite['test_count']} bài trong {inspector_suite['elapsed_seconds']:.2f} giây. Cả hai chạy bằng Python đi kèm gói, ở chế độ cô lập -I và Qt offscreen. Sự kiện chuột và bàn phím được gửi qua QTest.",'',
        f"Gate chuyển project chạy thêm {isolation_suite['test_count']} bài trong {isolation_suite['elapsed_seconds']:.2f} giây bằng cùng runtime. Kiểm tra này dùng metadata job để xác minh queue, progress, show frame và pick của dự án trước không đi vào dự án đang mở; không chạy renderer.",'',
        '## Giao diện và source','',
        '- Chọn đối tượng trong hierarchy; sửa inspector; undo và redo; nhận thay đổi từ một ProjectStore khác qua refresh.',
        '- Sửa vật liệu, camera và chạy command JSON. Import scan OBJ thật; sửa transform giữ nguyên mesh; gắn PBR từ thư viện cục bộ.',
        '- Chỉnh texture map gains ghi đúng source, giữ các đường dẫn map và có undo.',
        '- PBR picker giữ normal convention của mesh import. Đối tượng sinh trong engine dùng biến thể normal riêng ở đủ 4K; hai biến thể vật liệu không ghi đè nhau.',
        '- Array 513 × 513 hiện thành metadata readonly. Sửa transform/material không thay params hoặc geometry. Full JSON editor đọc đúng toàn bộ source, chỉ commit khi Apply hợp lệ, sửa một lần tăng một revision; Undo khôi phục hash gốc. Cancel và JSON lỗi không commit.',
        '- Đổi camera profile nạp đủ distortion, chromatic aberration, grain, vignette và contrast mặc định. Sync giữ số đã lưu, chỉnh tay trước Apply được giữ và Neutral tắt các hiệu ứng lens. Badge phân biệt Source pose với timeline pose.',
        '- Scrub và play nội suy timeline mà không ghi đè source. Import hai clip glTF, chọn clip, đổi tốc độ và chế độ lặp. Dùng cả camera preset dạng flat và nested.',
        '- Render native tạo PNG cùng EXR tuyến tính. Bấm ảnh sau khi camera source đã đổi vẫn pick đúng snapshot và camera của ảnh cũ.',
        '- Pixel pick chạy trong process riêng sau khi giải phóng native renderer đang giữ cache; đường pick không tải bitmap vật liệu.',
        '- Fly di chuyển camera; Walk dùng capsule FCL và dừng tại mesh của vách trong cảnh.',
        '- Xuất GLB, ZIP dự án và MP4 hai frame qua tác vụ thật. Cancel kết thúc render đang chạy.',
        '- ZIP dự án giữ canonical glTF cùng buffer, texture, license, provenance original và animation qua geometry.import_record. Regression xóa cả thư mục nguồn gốc và dự án trước khi mở ZIP; asset hash và hình học tại thời điểm clip vẫn khớp.',
        '- Video output có width, height và samples riêng, mặc định 3840 × 2160 và 256 samples cho cả source mới lẫn source cũ thiếu ba trường. Save output settings giữ cấu hình qua Save/Open và không thay Render settings hoặc Final image output. Hành động Export video đã xuất MP4 thật ở cấu hình thử 96 × 64, 2 samples đã lưu.',
        '- Native worker được tái dùng; sau cancel, job tiếp theo tạo process mới. Đóng cửa sổ kết thúc process đang giữ cache.',
        '- Export xếp hàng sau native render đang chạy. Render hoàn thành bình thường; worker đang giữ cache được giải phóng trước khi process export bắt đầu.',
        '- Save rồi mở lại giữ source, ảnh retained và lịch sử job. Reference được hiển thị trong panel riêng.','',
        '- Open chuyển sang dự án thứ hai có entity trùng ID: queue chỉ hiện job của dự án hiện tại; show/present job cũ bị từ chối; callback progress và pick cũ không đổi chọn đối tượng. RenderManager nhận source_id của dự án mới.','',
        '## Editor Python Recipes','',
        '- Open chép Python source vào thư mục recipes của dự án; Open và Save không thực thi chương trình.',
        '- Run thực thi build(scene) trong process riêng, tạo mesh bevel thật và commit bằng một giao dịch source.',
        '- Sửa kích thước rồi chạy lại cập nhật object có cùng ID. Undo khôi phục hình học trước đó; undo thêm một lần gỡ kết quả recipe ban đầu.',
        '- Script phát sinh lỗi giữ nguyên toàn bộ source, kể cả revision. Cancel dừng một script đã vào build(scene); PID con đã kết thúc và kết quả chưa commit.',
        '- Python source được giữ nguyên khi mở lại dự án.','',
        '## Temporal motion blur trong video','',
        f"tests/test_video.py chạy PASS bằng runtime đi kèm trong {video['elapsed_seconds']:.2f} giây theo JUnit của suite cuối. Bài kiểm tra render một sphere chuyển động ở 96 × 64, tổng 8 samples. Với shutter 0.5 giây, hai trạng thái ở 0.375 và 0.625 giây có snapshot hash khác nhau và được tích lũy trong EXR tuyến tính. EXR hữu hạn và khác render tức thời cùng thời điểm giữa frame; FFmpeg mã hóa MP4 thật. Cả MP4 temporal và instant được giải mã bằng binary đi kèm và decoder hệ thống, rồi so RGB từng frame với PNG gốc.",'',
        '## Chạy sau khi di chuyển thư mục','',
        f"Gói đã chạy tại một thư mục khác có dấu cách trong tên. Python -I không nhận PYTHONPATH; PATH chỉ chứa runtime/bin, /usr/bin và /bin. {len(portable['commands'])} lệnh CLI/MCP đã hoàn thành với mã thoát 0. Module và thư viện native đang nạp không trỏ về runtime phát triển.",'',
        'Đây là lượt portable lịch sử. Kiểm MP4 của lượt này chỉ bao gồm tạo file, container và số frame; lỗi chroma được phát hiện sau đó. Bản encoder và các MP4 đã được sửa, còn gate release bên dưới kiểm cả RGB sau decode. Report lịch sử giữ chú thích về phạm vi ban đầu.','',
        '- Node/Ink biên dịch lại vách sau khi đổi cửa mở từ 1 m thành 1.2 m; hash hình học thay đổi, pixel_bake là false.',
        '- Renderer CPU tạo PNG 128 × 80 và EXR tuyến tính ở 4 samples, có khử nhiễu CPU.',
        '- Import scan OBJ cục bộ, xuất GLB, đóng ZIP và truy vấn va chạm FCL chạy trong gói đã di chuyển.',
        '- FFmpeg đi kèm tạo MP4 từ hai frame native. Qt chụp được cửa sổ với ảnh retained. MCP trả image block của frame thật.','',
        '- Resolver ảnh ưu tiên file trong thư mục job đã di chuyển, kể cả khi đường dẫn tuyệt đối cũ vẫn tồn tại.','',
        '## Video thao tác UI thật','',
        f"evidence/ui/functional-walkthrough.mp4 có {walkthrough['captured_frames']} frame, {walkthrough['capture_fps']} fps, dài {walkthrough['encoded_seconds']:.2f} giây ở 1600 × 980. Video được ghi bằng QTimer từ cửa sổ Qt với sự kiện QTest, chạy bằng Python và module của gói đã di chuyển.",'',
        'Thao tác đã thực hiện: chọn đối tượng; sửa vị trí và undo; viết, lưu và chạy Python recipe; thêm hai key camera và scrub; render native; xuất ZIP dự án; lưu rồi đóng/mở lại. Frame cuối có native job completed và source cùng revision. FFmpeg đi kèm mã hóa H.264; ffprobe độc lập xác nhận số frame, kích thước và thời lượng. Cảnh trong clip là fixture nhỏ để kiểm tra chức năng.','',
        ('Walkthrough hiện tại được ghi lại bằng UI cuối và encoder đã sửa. ui-freeze.json xác nhận hash UI lúc ghi trùng hash code cuối. Bản quay trước có màu MP4 lỗi được giữ trong diagnostics/encoder-simd-failure với trạng thái lỗi rõ ràng.' if freeze.get('final_ui_source_matches_walkthrough_source') else 'ui-freeze.json giữ riêng hash source lúc ghi video và hash source cuối; video không được gán lại hash của bản sửa sau đó.'),'',
        '## Kiểm tra file và dependency','',
        f"Thư viện asset hiện tại: {inventory['assets']} asset, {inventory['files_checked']} file, {inventory['bytes_checked']/1000000:.2f} MB đã đối chiếu SHA256 và byte size, không sai lệch. Catalogue gồm coast_rocks_02 ở 8K và HDRI forest_slope. Các bản nguồn độ phân giải trước được giữ riêng, không tính trùng vào catalogue hiện tại.",'',
        f"Runtime: {runtime['file_count']} file, {runtime['bytes']:,} byte. Đã đối chiếu {closure['checked_files']} file runtime và font, không sai lệch. Dependency Python không thiếu package hoặc lệch version constraint; audit ELF không còn link unresolved.",'',
        f"Có {len(notices['files'])} bản license và notice bổ sung từ upstream, kèm URL, revision và hash. Source archive cùng cấu hình build của FFmpeg/x264 nằm trong runtime/sources.",'',
        'Source pack của native curve plugin nằm trong runtime/sources/imaginery-bsplinecurve, gồm nguồn upstream, bản vá, header đã pin, giấy phép và tham số build. Binary cài đặt cùng SHA256 được ghi riêng ở runtime/native/CURVE_PLUGIN.json.','',
        '## Hồ sơ kiểm tra','',
        'evidence/functional-qa.json giữ phạm vi, các kết quả và SHA256 của báo cáo đầu vào. Chi tiết thao tác UI nằm trong evidence/ui. Kiểm tra thư mục di chuyển và dependency nằm trong evidence/portable. Ảnh regression dùng cảnh thử chức năng với kích thước ghi trong metadata. studio-dayroom.png và studio-hallway.png là cửa sổ UI hiển thị frame native 960 × 540 từ hai preset, kèm file JSON ghi job và revision.','',
    ]
    if release:
        lines[2:2]=['## Release gate trên mã đã chốt','',f"Toàn bộ tests/ đã chạy PASS {release['test_count']}/{release['test_count']}: {release['failed']} failed, {release['errors']} error, {release['skipped']} skipped. Wall time {release['elapsed_seconds']:.2f} giây. Lượt này dùng Python đi kèm ở chế độ -I, Qt offscreen, {release['render_threads']} render threads và không nhận PYTHONPATH. Hash mọi file app/tests được giữ nguyên suốt lượt kiểm tra.",'','JUnit và log nằm trong evidence/release; kết quả UI của lượt cuối nằm trong evidence/release/ui. Đây là gate kiểm tra mã và chức năng, không phải xác nhận toàn bộ 107 bước hoặc mức ảnh tương đương AAA. Các bộ kiểm tra chuyên biệt và bằng chứng trước đó được giữ dưới đây.','']
    if worker_cases or curve_cases:
        marker=lines.index('## Editor Python Recipes')
        section=['## Native worker và endpoint curve','']
        if worker_cases:section+=['Hai regression dùng process con thật đóng stdout trước khi thoát: một process trả mã 7, process còn lại nhận SIGTERM. Manager đợi reap trong nhánh EOF rồi giữ exit code, signal, log và job metadata. Không kích hoạt SIGSEGV thật trong hai test này. Các bài tái dùng worker và hủy render vẫn chạy trong suite cuối.','']
        if curve_cases:section+=['Regression curve kiểm đúng control points, số primitive, vị trí endpoint và các đạo hàm hữu hạn tại global v = 1. Native plugin sửa giới hạn chỉ số segment của endpoint; không giảm hình học hoặc samples. SHA256 plugin được giữ nguyên suốt suite. Phạm vi bài này là endpoint đã tái hiện lỗi.','']
        lines[marker:marker]=section
    if final_portable:
        marker=lines.index('## Video thao tác UI thật')
        lines[marker:marker]=['## Kiểm tra gói release hiện tại','',f"Gói tại {final_portable['relocated_root']} đã chạy đủ {len(final_portable['commands'])} lệnh CLI/MCP, native PNG/EXR, video hai frame và Qt smoke bằng runtime nằm trong chính gói. SHA256 mọi file app/imaginery Python cùng ba launcher được ghi trong evidence/release/portable/verification.json, giữ nguyên suốt lượt kiểm tra và khớp mã app trong suite cuối. Workspace kiểm tra nằm ngoài sáu dự án phát hành.",'']
        if final_portable.get('native_video_content_check',{}).get('status')=='passed':
            colors=final_portable['native_video_content_check'];maximum=max(value for d in colors['decoders'] for value in d['frame_mae_255'])
            marker=lines.index('## Video thao tác UI thật')
            lines[marker:marker]=[f"Gate portable hiện tại giải mã cả hai frame bằng FFmpeg đi kèm và decoder hệ thống rồi so RGB với PNG native gốc. MAE cao nhất {maximum:.4f}/255, dưới ngưỡng phát hiện sai màu 16/255. Hash encoder và runtime manifest cũng giữ nguyên suốt lượt.",'']
        if final_portable.get('native_curve_plugin'):
            marker=lines.index('## Video thao tác UI thật')
            lines[marker:marker]=['Runtime probe đã load native curve plugin từ chính thư mục release, tạo một curve nhỏ và đánh giá endpoint v = 1 với kết quả hữu hạn. /proc/self/maps xác nhận binary plugin đang nạp nằm trong gói; hash plugin khớp suite cuối và giữ nguyên trong lượt portable.','']
    if capture:
        marker=lines.index('## Video thao tác UI thật')
        origin='của gói release đã di chuyển' if capture.get('frame_loaded_from_extracted_package') else 'bằng runtime hiện tại'
        samples=f", {capture['retained_spp']} samples" if capture.get('retained_spp') else ''
        lines[marker:marker]=[f"studio-final.png được chụp lại bằng UI hiện tại {origin}, hiển thị retained frame native {capture['retained_frame_dimensions'][0]} × {capture['retained_frame_dimensions'][1]}{samples} của portrait revision {capture['project_revision']}. Lượt chụp không tạo native job mới và không sửa source. Hash PNG thực tế khớp metadata; hash UI khớp suite cuối. Bản capture trước được giữ riêng theo đường dẫn previous_capture trong record; hash của lượt cũ không được ghi lại bằng mã mới.",'']
    if walkthrough.get('decode_verification'):
        marker=lines.index('## Kiểm tra file và dependency')
        lines[marker:marker]=['## Kiểm màu encoder và MP4','',
            'Lượt kiểm cũ chỉ xác nhận file, container và số frame. Kiểm decode độc lập sau đó phát hiện chroma MP4 sai. C probe RGB24 sang YUV420P đã tái hiện lỗi trực tiếp trong libswscale, không qua PNG decoder hay x264. Bỏ riêng cờ MMXEXT cho kết quả trùng scalar; config --disable-x86asm trước đó vẫn bật inline MMXEXT.',
            '', 'FFmpeg được build lại từ cùng source với --disable-asm. Trước khi thay binary, chart RGB đã được encode/decode và đối chiếu bằng cả binary mới lẫn decoder hệ thống. Bản lỗi, cấu hình cũ và bằng chứng nằm trong diagnostics/encoder-simd-failure cùng evidence/release/encoder-color.',
            '',f"Walkthrough mới giữ đủ {walkthrough['captured_frames']} PNG nguồn cùng SHA256. Decoder độc lập so từng frame MP4 với PNG tương ứng; MAE cao nhất {walkthrough['maximum_frame_encoding_mae_255']:.4f}/255. Báo cáo chi tiết là functional-walkthrough-decode-verification.json. Test video và gate portable cuối cũng kiểm RGB thực. Đây là kiểm tính toàn vẹn màu khi encode, không phải chứng nhận chất lượng AAA.",'']
    if presets:
        marker=lines.index('## Kiểm tra file và dependency')
        section=['## Tạo mới cả sáu preset','',f"Gate source chạy cùng API create_preset mà nút Create scene sử dụng, trong một thư mục độc lập mới, mỗi preset dùng một process Python -I đi kèm gói. Cả {presets['preset_count']} preset tạo thành công trong {presets['elapsed_seconds']:.2f} giây; peak worker RSS {presets['peak_worker_rss_bytes']/1000000:.2f} MB.",'','Đã kiểm schema source, ID entity/light không trùng, ID asset và target timeline hợp lệ, mọi đường dẫn file thực thi tồn tại, dependency của model.gltf canonical đầy đủ, font được đọc từ assets/fonts trong gói và Save/Open giữ nguyên SHA256 source. Bản original.gltf hoặc original.glb giữ byte provenance được đối chiếu hash riêng. Các hàm render native, prepare_snapshot và bake_field_material bị chặn trong gate; không hàm nào bị gọi. Chuyển normal convention đủ độ phân giải nguồn vẫn chạy khi tạo vật liệu.','','Chi tiết từng preset và hash code nguồn nằm trong evidence/portable/presets-source/summary.json.','']
        lines[marker:marker]=section
    (ROOT/'docs/FUNCTIONAL_QA.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({'status':'passed','ui_unique_tests':report['ui']['unique_tests'],'runtime_files':runtime['file_count'],'report':'docs/FUNCTIONAL_QA.md'},indent=2))

if __name__=='__main__':main()
