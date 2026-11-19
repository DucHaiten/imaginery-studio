from pathlib import Path
from html.parser import HTMLParser
from datetime import datetime, timezone
from copy import deepcopy
import base64, hashlib, io, json, math, os, random, re, shutil, sys

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent.parent
SOURCE = WORKSPACE / 'research/workflow_canonical.json'
DESIGN = WORKSPACE / 'output/Imaginery_Studio_Photoreal_Thiet_Ke_Thu_Nghiem.html'
FLOW_HTML = WORKSPACE / 'output/Imaginery_Studio_Photoreal_Quy_Trinh_Bat_Buoc_v1.html'

def now(): return datetime.now(timezone.utc).isoformat()
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def put(path, data):
    p=ROOT/path; p.parent.mkdir(parents=True,exist_ok=True)
    if isinstance(data,(dict,list)): p.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    elif isinstance(data,bytes): p.write_bytes(data)
    else: p.write_text(data)
    return p
def ref(path):
    p=ROOT/path
    return {'path':str(path),'sha256':sha(p),'bytes':p.stat().st_size}

if (ROOT/'ledger/workflow-state.json').exists():
    raise SystemExit('Foundation ledger already exists. Do not reset executed work; validate or amend with recorded evidence.')
workflow=json.loads(SOURCE.read_text())
assert sha(DESIGN)==workflow['baseline_sha256']
steps=[s for g in workflow['groups'] for s in g['steps']]
assert len(steps)==107
completed=[]
records={s['id']:{'id':s['id'],'key':s['key'],'group':s['group'],'title':s['title'],'status':'CHUA_THUC_HIEN','depends_on':s['depends_on'],'started_at':None,'finished_at':None,'evidence':[],'checks':[],'unresolved_defects':[],'input_revision':None,'result':None} for s in steps}
for sid, record in records.items():
    for field in workflow['run_record_fields']:
        record.setdefault(field,None)
    record.update(step_id=sid,invalidated_steps=[],asset_hashes=[],outputs=[])

def begin(sid):
    r=records[sid]
    assert all(records[d]['status']=='DAT' for d in r['depends_on'])
    r['status']='DANG_THUC_HIEN';r['started_at']=now()
    r['input_revision']=sha(SOURCE)
    r.update(source_revision=sha(SOURCE),input_snapshot='baseline/workflow.json',command_or_actions=['python governance/build_foundation.py',sid+' sequential artifact generation and checks'],reviewer_or_checker='execution_foundation; machine structural checks')

def finish(sid, artifacts, checks, note):
    assert checks and all(c['passed'] is True for c in checks)
    evidence={'step_id':sid,'created_at':now(),'verdict':'DAT','scope':'governance_contract_only','checker':'execution_foundation','execution_host':'Linux; no renderer or target GPU verification claimed','workflow_sha256':sha(SOURCE),'checks':checks,'artifacts':[ref(x) for x in artifacts],'note':note}
    out=f'evidence/{sid}.checks.json';put(out,evidence)
    r=records[sid];r.update(status='DAT',finished_at=now(),evidence=[ref(out)]+evidence['artifacts'],checks=checks,result={'verdict':'DAT','scope':'governance_contract_only','note':note})
    r.update(ended_at=r['finished_at'],verdict='DAT',outputs=evidence['artifacts'])
    completed.append(sid)
    print(sid+' DAT: '+note)

def ck(name, result, detail):return {'name':name,'passed':bool(result),'detail':detail}

# S001: immutable design and full requirement mapping.
begin('S001')
put('baseline/design.html',DESIGN.read_bytes())
put('baseline/workflow.json',SOURCE.read_bytes())
put('baseline/workflow.html',FLOW_HTML.read_bytes())
section_map={
 'Q01':['decision','build','experiment','implementation'],
 'Q02':['reuse','architecture','algorithms'],
 'Q03':['visual','architecture','algorithms'],
 'Q04':['build','implementation'],
 'Q05':['visual','references'],
 'Q06':['visual','product','implementation'],
 'Q07':['visual','product','implementation'],
 'Q08':['product','implementation'],
 'Q09':['implementation','experiment'],
 'Q10':['architecture','product'],
 'Q11':['ai','architecture'],
 'Q12':['experiment'],
 'Q13':['experiment'],
 'Q14':['product','implementation'],
 'Q15':['implementation','experiment','sources']}
goal_registry={'version':1,'status':'FROZEN_CONTRACT_NOT_ACCEPTED_PRODUCT','source_workflow_sha256':sha(SOURCE),'source_design_sha256':sha(DESIGN),'requirements':[],'rules':workflow['rules']}
for q in workflow['requirements']:
    row=deepcopy(q);row['mandatory']=True;row['source_sections']=[{'path':'baseline/design.html','anchor':x} for x in section_map[q['id']]];goal_registry['requirements'].append(row)
put('targets/requirements.json',goal_registry)
put('baseline/source-lock.json',{'version':1,'created_at':now(),'sources':[ref('baseline/design.html'),ref('baseline/workflow.json'),ref('baseline/workflow.html')],'mutation_rule':'Never overwrite the frozen baseline. Record an implementation change separately; outcome changes require a new approved target version.'})
sections=set(re.findall(r'<section id="([^"]+)"',DESIGN.read_text()))
checks=[ck('exact_design_bytes',sha(ROOT/'baseline/design.html')==workflow['baseline_sha256'],'Byte-identical approved source design.'),ck('all_requirements_retained',len(goal_registry['requirements'])==15 and [q['criterion'] for q in goal_registry['requirements']]==[q['criterion'] for q in workflow['requirements']],'All Q01–Q15 criteria preserved exactly and marked mandatory.'),ck('source_anchors_exist',all(a in sections for v in section_map.values() for a in v),'Every requirement points to existing design sections.'),ck('all_steps_covered',set(s['id'] for s in steps)<={i for q in goal_registry['requirements'] for i in q['steps']},'All 107 steps are mapped to requirements.')]
finish('S001',['baseline/design.html','baseline/workflow.json','baseline/workflow.html','baseline/source-lock.json','targets/requirements.json'],checks,'Đã cố định nguyên văn thiết kế, workflow và 15 mục tiêu; chưa xác nhận sản phẩm.')

# S002: materialize exactly the 20 reviewed source images, without regeneration.
begin('S002')
class Images(HTMLParser):
    def __init__(self):super().__init__();self.current=None;self.figures=[];self.in_caption=False
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='figure' and a.get('id','').startswith('ref-'):self.current={'id':'REF-'+a['id'][-2:],'text':[]}
        if self.current and tag=='img':self.current.update(src=a['src'],alt=a.get('alt',''))
        if self.current and tag=='figcaption':self.in_caption=True
    def handle_data(self,data):
        if self.current and self.in_caption and data.strip():self.current['text'].append(data.strip())
    def handle_endtag(self,tag):
        if tag=='figcaption':self.in_caption=False
        if tag=='figure' and self.current:self.figures.append(self.current);self.current=None
parser=Images();parser.feed(DESIGN.read_text());assert len(parser.figures)==20
from PIL import Image
source_index={r['id']:r for r in workflow['visual_rubric']['reference_index']}
regions=[
 ['Khung và chân đỡ kim loại của biển chữ','Vùng trời sáng phía sau và bóng cây'],
 ['Ban công, cửa sổ và mặt đứng các khối nhà','Cây, đường và vật nhỏ theo khoảng cách'],
 ['Da, tóc và hình xăm trên nhân vật','Vải, kính và trang sức dưới cùng ánh sáng'],
 ['Các nguồn đèn màu trên đường phố','Cấu trúc của vùng tối và các lớp xa'],
 ['Mặt nước nông và đáy sát bờ','Chuyển tiếp cát, nước và các lớp cây'],
 ['Mái, cột, biển hiệu và kết cấu ghép','Vết cũ, dấu ẩm trên các vật có công năng'],
 ['Bùn bám, da và nếp vải ở tiền cảnh','Lưới kim loại, vật dụng và bóng tiếp xúc'],
 ['Biển hiệu emissive, cửa kính và đèn đường','Phản xạ vùng mặt đất ở chạng vạng'],
 ['Lớp phủ sơn xe, kính và lốp cao su','Da và chi tiết cơ khí trong cùng khung'],
 ['Vân và nếp của áo khoác da','Màu đèn xe, bảng hiệu tác động lên vật lân cận'],
 ['Đất, cành vụn và gốc cây sát camera','Vũng nước, bóng tiếp xúc và rìa ảnh bị méo'],
 ['Mặt cắt đất, cạnh rãnh và độ nhô','Vùng đáy rãnh nhận ánh sáng gián tiếp'],
 ['Silhouette cành mảnh trước nền trời','Khoảng cách thân cây và cành đổ trên nền'],
 ['Cầu thang, lan can, cửa và bề mặt bê tông','Bóng tán lá và vùng ánh sáng hắt'],
 ['Mép cắt tấm gỗ, khung, khe ghép','Hướng thớ, bề dày và cửa thông qua phòng'],
 ['Ranh giới sáng tối và bóng vật thể trong phòng','Vùng phản xạ, kính và chi tiết sàn'],
 ['Sơn bong, vệt chảy và graffiti trên tường','Gờ cửa, ván sàn và vùng tiếp xúc'],
 ['Kim loại, trang bị và nhân vật dưới đèn đỏ','Vùng ánh sáng ngoài cửa và phản xạ màu'],
 ['Lá, rễ, đá và dây leo ở tầm mắt','Ánh sáng xuyên tán, vùng râm và chiều sâu'],
 ['Các lớp tán cây, cỏ và địa hình','Mật độ biến thiên và phân bố theo cao độ']]
ref_manifest={'version':1,'created_at':now(),'purpose':'Evaluation reference only; these are not studio-generated outputs or game assets.','source_design_sha256':sha(DESIGN),'references':[]}
for i,f in enumerate(parser.figures):
    mime,encoded=f['src'].split(',',1);raw=base64.b64decode(encoded);im=Image.open(io.BytesIO(raw));size=im.size;im.verify()
    rel='references/images/'+f['id']+'.jpg';put(rel,raw)
    src=source_index[f['id']]
    ref_manifest['references'].append({'id':f['id'],'path':rel,'sha256':sha(ROOT/rel),'bytes':len(raw),'width':size[0],'height':size[1],'source_page':src['source'],'source_image_url':src['image_url'],'source_title':src['title'],'recorded_observation':' '.join(f['text']),'observation_regions':regions[i],'criterion_ids':[v['id'] for v in workflow['visual_rubric']['criteria'] if f['id'] in v['references']],'decode_verified':True})
scene_refs={
 'SC01':{'name':'Hành lang cũ','references':['REF-14','REF-15','REF-17','REF-18'],'focus':['geometry','surface','lighting','camera'],'profiles':['neutral','bodycam']},
 'SC02':{'name':'Phòng ban ngày','references':['REF-03','REF-09','REF-15','REF-16'],'focus':['geometry','material','lighting','camera'],'profiles':['neutral','cinematic']},
 'SC03':{'name':'Phố hoặc motel sau mưa','references':['REF-01','REF-04','REF-08','REF-10','REF-18'],'focus':['wetness','emission','glass','offscreen_reflection'],'profiles':['neutral','bodycam']},
 'SC04':{'name':'Rừng và mặt cắt đất','references':['REF-07','REF-11','REF-12','REF-13','REF-19','REF-20'],'focus':['terrain','foliage','displacement','scattering'],'profiles':['neutral','bodycam']},
 'SC05':{'name':'Bờ nước nhiệt đới','references':['REF-02','REF-05','REF-06','REF-19','REF-20'],'focus':['water','shore','foliage','depth'],'profiles':['neutral','cinematic']},
 'SC06':{'name':'Asset và nhân vật cận cảnh','references':['REF-01','REF-03','REF-07','REF-09','REF-10'],'focus':['coat','metal','glass','rubber','skin','hair','fabric'],'profiles':['neutral','cinematic']}}
put('references/manifest.json',ref_manifest);put('references/scene-map.json',scene_refs);put('references/visual-rubric.json',workflow['visual_rubric'])
checks=[ck('twenty_offline_images',len(ref_manifest['references'])==20 and all((ROOT/r['path']).is_file() for r in ref_manifest['references']),'All 20 source images decoded from the retained HTML, no network needed.'),ck('sources_and_hashes',all(r['source_page'] and r['sha256'] and r['observation_regions'] for r in ref_manifest['references']),'Each image has exact source, hash, dimensions and observation regions.'),ck('six_scene_reference_maps',len(scene_refs)==6 and set(r['id'] for r in ref_manifest['references'])=={r for s in scene_refs.values() for r in s['references']},'All 20 images used by the six scene profiles.'),ck('eight_visual_criteria',len(workflow['visual_rubric']['criteria'])==8,'V01–V08 frozen verbatim.')]
finish('S002',['references/manifest.json','references/scene-map.json','references/visual-rubric.json']+[r['path'] for r in ref_manifest['references']],checks,'Đã trích và giải mã đủ 20 ảnh ngoại tuyến; gắn nguồn, vùng quan sát và sáu cảnh.')

# S003 freezes requested targets, not observed device capabilities.
begin('S003')
target={'version':1,'contract_target':{'os':'Windows 10 x64','gpu':'NVIDIA GeForce RTX 4090','vram_gb':24,'graphics_api':'DirectX 12'},'actual_observation':{'status':'UNOBSERVED','driver_version':None,'os_build':None,'gpu_device_id':None,'hardware_probe_artifact':None,'required_collection_step':'S008'},'statement':'This file defines the requested target. It does not claim the target machine has been accessed or verified.'}
put('profiles/target-machine.json',target)
common={'working_color_space':'linear_rec709','scene_unit':'m','time_unit':'s','max_path_vertices':12,'max_diffuse_bounces':6,'max_specular_bounces':12,'max_transmission_bounces':12,'max_volume_bounces':12,'russian_roulette_start_vertex':3,'firefly_clamp_enabled':False,'texture_source_resolution_policy':'retain_source','texture_anisotropy':16,'texture_lod_bias':0,'frame_generation_enabled':False,'geometry_silhouette_max_error_px_exclusive':0.5,'unimplemented_setting_policy':'report_unsupported_never_silently_ignore','shader_binding_status':'UNIMPLEMENTED','preset_revision':1}
profiles={'version':1,'status':'REQUESTED_PRESET_NOT_RENDERER_VERIFIED','common':common,
 'reference':{'id':'reference_native4k_v1','output_width':3840,'output_height':2160,'internal_width':3840,'internal_height':2160,'reconstruction_enabled':False,'upscale_enabled':False,'denoise_raw':False,'raw_format':'EXR_FLOAT32','raw_pre_exposure':True,'samples_initial':256,'sample_multiplier':2,'consecutive_convergence_checks':2,'independent_rng_seeds':[174031,896503],'display_format':'PNG','display_denoise':False,'display_tone_transform':'ACES_fitted_to_sRGB','dynamic_resolution_enabled':False},
 'interactive':{'id':'interactive_native1440_v1','output_width':2560,'output_height':1440,'internal_width':2560,'internal_height':1440,'samples_per_pixel_per_frame':1,'denoiser_requested':'NRD_REBLUR','reconstruction_enabled':False,'upscale_enabled':False,'dynamic_resolution_enabled':False,'display_tone_transform':'ACES_fitted_to_sRGB','qualification_frozen':False},
 'neutral_camera':{'horizontal_fov_deg':70,'sensor_width_mm':36,'exposure_mode':'manual_per_scene','dof_enabled':False,'distortion_enabled':False,'chromatic_aberration_enabled':False,'grain_enabled':False,'vignette_enabled':False,'motion_blur_enabled':False,'camera_shake_enabled':False},
 'bodycam_camera':{'horizontal_fov_deg':90,'radial_k1':-0.15,'radial_k2':0.025,'chromatic_aberration_edge_px':0.5,'sensor_noise_rms':0.005,'shutter_seconds':1/60,'body_motion_amplitude_m':0.025,'body_motion_frequency_hz':2,'auto_exposure_enabled':False,'seed':69417},
 'cinematic_camera':{'horizontal_fov_deg':55,'distortion_enabled':False,'chromatic_aberration_enabled':False,'sensor_noise_rms':0,'shutter_seconds':1/60,'camera_shake_enabled':False,'auto_exposure_enabled':False},
 'video':{'width':3840,'height':2160,'fps':30,'duration_seconds':15,'frame_count':450,'container':'mp4','archive_image_sequence_required':True},
 'performance':{'minimum_rendered_fps':30,'maximum_p95_frame_interval_ms':33.3,'warmup_seconds':30,'measure_seconds':120,'runs_per_scene':3,'percentile_method':'nearest_rank','includes_cpu_gpu_present_stalls':True,'interpolated_frames_counted':False},
 'raw_convergence':workflow['visual_rubric']['raw4k_protocol'],
 'change_policy':'These are initial requested development settings. Every setting must be resolved and logged by the real renderer; unsupported parameters fail binding. Development revisions require renewed visual checks. Qualification freezes the complete resolved preset before performance and A/B/C runs.'}
put('profiles/render-profiles.json',profiles)
schema={'$schema':'https://json-schema.org/draft/2020-12/schema','title':'Imaginery requested render profile v1','type':'object','required':['version','status','common','reference','interactive','neutral_camera','bodycam_camera','cinematic_camera','video','performance','raw_convergence','change_policy'],'properties':{'version':{'const':1},'status':{'const':'REQUESTED_PRESET_NOT_RENDERER_VERIFIED'},'reference':{'type':'object','required':['output_width','output_height','internal_width','internal_height','reconstruction_enabled','upscale_enabled','denoise_raw','raw_format','samples_initial'],'properties':{'output_width':{'const':3840},'output_height':{'const':2160},'internal_width':{'const':3840},'internal_height':{'const':2160},'reconstruction_enabled':{'const':False},'upscale_enabled':{'const':False}}},'interactive':{'type':'object','required':['output_width','output_height','internal_width','internal_height','samples_per_pixel_per_frame','denoiser_requested','dynamic_resolution_enabled']},'performance':{'type':'object','required':['minimum_rendered_fps','maximum_p95_frame_interval_ms','warmup_seconds','measure_seconds','runs_per_scene','percentile_method']}}}
put('profiles/render-profiles.schema.json',schema)
clarification='''S003: tách hợp đồng máy đích khỏi quan sát phần cứng

Nguyên văn work yêu cầu ghi phiên bản driver thực. Nguyên văn evidence đồng thời quy định sau build phải đối chiếu profile yêu cầu với cấu hình GPU thực; S008 là bước xác minh capability trên máy GPU đích.

Ở G01 chỉ cố định hợp đồng máy đích và preset được yêu cầu. Driver thực được ghi UNOBSERVED, giá trị null, kèm required_collection_step S008. Đây không phải một phiên bản driver và không được dùng để công nhận S008. Không có số FPS, VRAM thực đo hoặc tuyên bố Windows/DX12 đã chạy.

Việc làm rõ giữ nguyên mọi mục tiêu và điều kiện GPU. S003 đạt phạm vi profile/contract theo pass của nó; S008 bắt buộc có bằng chứng máy đích thật trước khi đi tiếp. Cách diễn giải này được root xác nhận trong phiên thực hiện ngày 19/11/2026. Workflow gốc được giữ nguyên.
'''
put('profiles/design-clarification-S003.txt',clarification)
checks=[ck('native_4k_target',profiles['reference']['output_width']==profiles['reference']['internal_width']==3840 and not profiles['reference']['upscale_enabled'],'Native 4K reference and raw EXR targets are explicit.'),ck('interactive_target',profiles['interactive']['output_width']==2560 and profiles['performance']['minimum_rendered_fps']==30 and profiles['performance']['maximum_p95_frame_interval_ms']==33.3,'1440p, 30 rendered fps, p95 33.3 ms frozen.'),ck('measurement_policy',not common['frame_generation_enabled'] and profiles['performance']['runs_per_scene']==3,'Frame generation excluded; timing protocol fixed.'),ck('hardware_not_fabricated',target['actual_observation']['driver_version'] is None and target['actual_observation']['required_collection_step']=='S008','Actual target driver and hardware are explicitly unobserved and mandatory at S008.'),ck('no_unsupported_setting_silent_success',common['unimplemented_setting_policy']=='report_unsupported_never_silently_ignore','Requested settings must be bound and verified by the later renderer, never treated as implemented now.')]
finish('S003',['profiles/target-machine.json','profiles/render-profiles.json','profiles/render-profiles.schema.json','profiles/design-clarification-S003.txt'],checks,'Đã cố định target/preset; driver máy đích vẫn UNOBSERVED và bắt buộc thu ở S008.')

# S004: six executable scene briefs with fixed views and concrete edit tests.
begin('S004')
def view(n,pos,look,subject,fov=70):return {'id':f'V{n:02}','position_m':pos,'look_at_m':look,'up':[0,1,0],'horizontal_fov_deg':fov,'required_subject':subject,'profile':'neutral'}
specs=[
 {'id':'SC01','title':'Hành lang cũ','dimensions_m':[3,3,12],'exposure_ev':10,'required_content':['Shell hành lang, cửa/khung và bậc do recipe sinh','Tường sơn bong có lớp nền, bụi, vệt ẩm và graffiti','Sàn gỗ hoặc bê tông có khe và bề dày','Cửa nhận ánh sáng ban ngày ở cuối hành lang'],'materials':['paint','plaster','concrete','wood','metal','glass'],'views':[view(1,[1.5,1.65,1],[1.5,1.5,10],'toàn hành lang'),view(2,[1.5,1.65,10.8],[1.5,1.4,1],'chiều ngược và mặt sau'),view(3,[0.55,1.4,6],[0.05,1.35,6],'sơn bong và graffiti',50),view(4,[1.7,0.3,7.2],[2.5,0.25,8],'mép sàn và chân tường',50),view(5,[1.5,1.65,8.8],[1.5,1.4,11.5],'cửa, bề dày và khung'),view(6,[1.5,1.65,12.8],[1.5,1.4,9],'qua cửa từ mặt sau')],'crops':[{'view':'V03','rect_normalized':[0.2,0.15,0.6,0.65],'subject':'mép sơn bong, nền lộ và độ nhám'},{'view':'V04','rect_normalized':[0.2,0.2,0.65,0.6],'subject':'tiếp xúc sàn và chân tường'}],'edits':[{'kind':'structure','command':'Tăng chiều rộng thông thủy cửa từ 0,8 m lên 1,0 m, giữ tâm cửa','expected':'lỗ cửa/khung/shadow/collider đổi cùng source; phần tường khác giữ ID'},{'kind':'material','command':'Tăng cao độ vùng ẩm chân tường từ 0,25 m lên 0,6 m','expected':'mask, màu, roughness và coat cùng đổi vùng; graffiti và phần ngoài miền giữ nguồn'},{'kind':'light','command':'Đóng kín cánh cửa cuối hành lang rồi mở lại 90 độ','expected':'ánh sáng trực tiếp/gián tiếp và bóng đổi theo geometry, không giữ history cũ'}]},
 {'id':'SC02','title':'Phòng ban ngày','dimensions_m':[6,3,5],'exposure_ev':11,'required_content':['Shell, cửa, khung, cửa sổ và hai bậc do recipe sinh','Bàn gỗ, ghế vải, chi tiết kim loại và kính có bề dày','Vùng nắng trực tiếp và vùng râm sâu','Vật được phản xạ nằm ngoài frustum một camera'],'materials':['wood','fabric','metal','glass','paint','rubber'],'views':[view(1,[0.7,1.65,0.7],[3,1.2,2.8],'toàn phòng'),view(2,[5.3,1.65,4.2],[2.5,1.2,1.8],'góc ngược'),view(3,[3,1.1,2.3],[3.4,0.9,3],'gỗ và khe bàn',50),view(4,[1.2,1,2],[1.8,0.8,2.5],'vải và kim loại',50),view(5,[4.7,1.65,1.5],[5.8,1.5,2.5],'kính và vùng ngoài cửa'),view(6,[2,0.4,4.3],[3,0.7,2.7],'vùng râm và tiếp xúc sàn')],'crops':[{'view':'V03','rect_normalized':[0.2,0.2,0.6,0.6],'subject':'vân gỗ và mép bo'},{'view':'V04','rect_normalized':[0.15,0.15,0.7,0.7],'subject':'sợi/nếp vải và highlight kim loại'}],'edits':[{'kind':'structure','command':'Tăng chiều rộng cửa từ 0,9 m lên 1,1 m và cập nhật khung','expected':'hình học, shadow và collider theo lỗ mới'},{'kind':'material','command':'Xoay hướng thớ mặt bàn 90 độ, giữ cỡ vân 4 mm','expected':'grain/normal/anisotropy cùng quay và giữ kích thước vật lý'},{'kind':'light','command':'Đổi azimuth mặt trời 30 độ và đóng cửa','expected':'ranh nắng, bóng và ánh sáng gián tiếp thay đổi, không đổi exposure'}]},
 {'id':'SC03','title':'Motel sau mưa','dimensions_m':[20,8,16],'exposure_ev':6,'required_content':['Mặt đứng motel, cửa/khung và bậc do recipe sinh','Mặt đường có chuyển tiếp khô/ướt và vũng nông','Biển hiệu emissive, đèn khu vực và cửa kính','Vật ngoài màn hình vẫn tạo reflection'],'materials':['wet_asphalt','paint','coat','metal','glass','rubber'],'views':[view(1,[3,1.65,2],[10,3,10],'toàn motel'),view(2,[17,1.65,3],[10,2,11],'toàn cảnh ngược'),view(3,[8,0.3,6],[10,0.1,8],'đường ướt cận',50),view(4,[9,1.5,8.8],[10,1.5,10],'cửa kính và khung',50),view(5,[6,1.65,10],[14,2.5,11],'biển hiệu và ánh sáng hắt'),view(6,[11,1.2,11.5],[10,1.5,8],'mặt sau cửa và phản xạ')],'crops':[{'view':'V03','rect_normalized':[0.1,0.25,0.8,0.55],'subject':'đường ướt, đá nhỏ và reflection'},{'view':'V04','rect_normalized':[0.2,0.15,0.6,0.7],'subject':'bề dày kính và phản xạ ngoài khung'}],'edits':[{'kind':'structure','command':'Dịch cửa vào bên phải 0,5 m trên mặt đứng, giữ phần tường còn lại','expected':'lỗ, khung, bậc, collider và shadow cập nhật nhất quán'},{'kind':'material','command':'Tăng bán kính vùng ướt từ 2 m lên 3 m, giữ seed','expected':'wetness và các kênh vật liệu cùng đổi; pattern ngoài vùng giữ nguyên'},{'kind':'light','command':'Tắt biển hiệu emissive rồi bật lại với màu gốc','expected':'đóng góp trực tiếp, hắt và phản xạ biến mất/khôi phục tương ứng'}]},
 {'id':'SC04','title':'Rừng và mặt cắt đất','dimensions_m':[20,12,20],'exposure_ev':10,'required_content':['Terrain và thành đất có mặt cắt sâu 1,5 m do recipe sinh','Cây nhiều lớp, lá/cành mảnh, rễ, đá và debris','Bóng xuyên tán và đất có chi tiết gần','Placement theo miền đất/độ dốc/support có seed'],'materials':['soil','rock','bark','leaf','wood','water'],'views':[view(1,[2,1.65,2],[10,2,12],'toàn rừng'),view(2,[17,1.65,15],[8,2,8],'góc ngược'),view(3,[8,0.5,9],[10,0.3,10],'đất/rễ cận',50),view(4,[10,-0.8,10],[10.8,0,10.5],'mặt cắt đất',50),view(5,[7,1.65,8],[9,4,10],'lá trước trời sáng'),view(6,[12,1.65,12],[8,2,10],'lá trước nền tối')],'crops':[{'view':'V03','rect_normalized':[0.15,0.2,0.7,0.65],'subject':'rễ, đất và tiếp xúc đá'},{'view':'V04','rect_normalized':[0.2,0.1,0.65,0.75],'subject':'mặt cắt có lớp và bóng chi tiết'}],'edits':[{'kind':'structure','command':'Nới rãnh đất thêm 0,5 m và regenerate vùng rễ/đá bị tác động','expected':'terrain/collider/support đổi cục bộ; instance ngoài vùng giữ ID và vị trí'},{'kind':'material','command':'Tăng độ ẩm đáy rãnh, giữ sườn trên khô','expected':'field ẩm và kênh bề mặt đúng miền/cao độ'},{'kind':'light','command':'Đổi azimuth mặt trời 45 độ, giữ elevation và exposure','expected':'bóng tán, transmission lá và ánh sáng râm đổi theo nguồn'}]},
 {'id':'SC05','title':'Bờ nước nhiệt đới','dimensions_m':[30,12,24],'exposure_ev':12,'required_content':['Bờ và đáy nước có geometry do recipe sinh','Mặt sóng có hướng, medium hấp thụ và ba vùng sâu 0,2/0,8/2 m','Vùng cát ướt gắn mực nước','Đá, thực vật và công trình nhỏ có quan hệ support'],'materials':['sand','water','rock','leaf','wood','metal'],'views':[view(1,[3,2,3],[15,0,12],'toàn bờ'),view(2,[20,5,5],[12,0,12],'nhìn đáy từ cao'),view(3,[12,0.3,9],[15,0,12],'sát mặt nước',50),view(4,[10,0.4,8],[12,0.1,9],'chuyển tiếp cát ướt',50),view(5,[25,1.65,17],[10,1,9],'góc ngược bờ'),view(6,[13,1.65,11],[16,0,13],'đáy và sóng')],'crops':[{'view':'V03','rect_normalized':[0.15,0.3,0.7,0.55],'subject':'mặt sóng, phản xạ và khúc xạ'},{'view':'V04','rect_normalized':[0.2,0.2,0.6,0.65],'subject':'hạt cát, bờ và vùng ướt'}],'edits':[{'kind':'structure','command':'Hạ một đoạn bờ dài 3 m xuống 0,2 m','expected':'đường nước/đáy/support/collider cập nhật theo geometry mới'},{'kind':'material','command':'Nâng mực nước 0,15 m với cùng medium','expected':'vùng ướt theo mực nước/rule lưu ẩm; hấp thụ đổi theo độ sâu mới'},{'kind':'light','command':'Đổi azimuth mặt trời 35 độ, giữ elevation','expected':'specular, shadow và phản xạ môi trường đổi cùng nguồn'}]},
 {'id':'SC06','title':'Asset cơ khí và nhân vật cận cảnh','dimensions_m':[8,4,6],'exposure_ev':10,'required_content':['Xe hoặc đạo cụ có coat, kim loại có hướng, cao su và kính dày','Bust/nhân vật có mesh khuôn mặt, da, vùng mỏng, tóc và vải','Ánh sáng trước, bên và sau có tham số','Nguồn nhập giữ topology/skin/material và nhận phép sửa thật'],'materials':['coat','anisotropic_metal','rubber','glass','skin','hair','fabric'],'views':[view(1,[1.2,1.5,1.2],[3,1.2,3],'asset cơ khí tổng'),view(2,[5.8,1.5,4.8],[3,1.2,3],'asset cơ khí mặt sau'),view(3,[2.5,1.25,2],[3,1.1,2.8],'coat/kim loại/kính',45),view(4,[6,1.6,3.8],[6,1.6,4.5],'mặt/da/tóc cận',40),view(5,[6.6,1.6,4.2],[6,1.6,4.5],'tai, đường tóc và hình nghiêng',40),view(6,[5.5,1.2,4],[6,1.2,4.5],'vải và vùng da phía cổ',45)],'crops':[{'view':'V03','rect_normalized':[0.1,0.1,0.8,0.8],'subject':'lớp phủ, anisotropy và mép kính'},{'view':'V04','rect_normalized':[0.1,0.1,0.8,0.8],'subject':'da, lỗ/rãnh, specular và tóc'},{'view':'V05','rect_normalized':[0.15,0.15,0.7,0.7],'subject':'miền da mỏng, tóc và alpha'},{'view':'V06','rect_normalized':[0.15,0.15,0.7,0.7],'subject':'vải, fuzz và nếp'}],'edits':[{'kind':'structure','command':'Sửa độ dày kính đạo cụ từ 4 mm lên 8 mm, giữ mặt ngoài','expected':'hình học/medium/khúc xạ và ID cùng cập nhật; không biến thành alpha giả'},{'kind':'material','command':'Đổi roughness coat từ 0,12 sang 0,25 rồi phục hồi; giữ dữ liệu nền','expected':'coat đổi đúng transport, nền không bị ghi đè; da/tóc/vải khác giữ nguyên'},{'kind':'light','command':'Quay key light từ trước sang cạnh và sau nhân vật','expected':'specular, SSS ở vùng mỏng, shading tóc và fuzz vải có đáp ứng riêng'}]}
]

brief_index=[];qual_index=[]
for i,s in enumerate(specs):
    s.update(version=1,coordinate_convention='right-handed, Y up; metres; camera looks at target',scene_origin_m=[0,0,0],source_requirements={'editable':True,'stable_part_ids':True,'seed_retained':True,'procedural_and_imported_provenance_separated':True},references=scene_refs[s['id']]['references'],camera_profiles=scene_refs[s['id']]['profiles'],acceptance_criteria=['V01','V02','V03','V04','V05','V06','V07','V08'],criterion_applicability='Every applicable criterion must pass. Skin/hair criteria are mandatory in SC06, foliage in SC04/SC05; no class is waived globally.',video={'seconds':15,'fps':30,'frames':450,'path_type':'continuous_cubic_with_registered_control_points','control_points':[{'time_s':0,'view':'V01'},{'time_s':5,'view':'V03'},{'time_s':10,'view':'V05'},{'time_s':15,'view':'V02'}],'per_frame_metadata_required':True},common_outputs=['source_snapshot','provenance_manifest','six_native4k_EXR_PNG_views','close_crops','450_frame_video','before_after_edits','collider_checks','render_profile','revision_metadata'])
    s['purpose']='development';s['scene_seed']=41001+i*17
    path=f'briefs/development/{s["id"]}.json';put(path,s);brief_index.append(ref(path))
    q=deepcopy(s);q['purpose']='qualification_round_01';q.pop('scene_seed')
    q['scene_seeds']=[730001+i*101,980003+i*101]
    q['qualification_variation']={'layout_mirror_x':i%2==0,'key_light_azimuth_offset_deg':15,'procedural_damage_seed_offset':104729,'rule':'Apply scene-wide mirror consistently to cameras, support and authored data when enabled; keep dimensions, material classes, edit difficulty and quality thresholds unchanged.'}
    qpath=f'briefs/qualification/round-01/{s["id"]}.json';put(qpath,q);qual_index.append(ref(qpath))
put('briefs/index.json',{'version':1,'development':brief_index,'qualification':qual_index,'qualification_visibility':'Withhold qualification files from benchmark agent workspaces until executable/tool/preset freeze. Once used to repair implementation, retain the round and create a fresh equivalent round before confirmation.','camera_collision_policy':'A registered camera or path that intersects geometry indicates a scene/build problem; fix scene/placement according to the brief and log the fix. Do not silently choose a more flattering view.'})
checks=[ck('six_complete_briefs',len(specs)==6 and all(len(s['views'])==6 and len(s['crops'])>=2 and len(s['edits'])==3 for s in specs),'Each scene has six views, close crops, three concrete edits and a timed camera path.'),ck('full_material_scope',{'skin','hair','fabric','glass','water','coat'}<={m for s in specs for m in s['materials']},'Required difficult material classes preserved.'),ck('procedural_architecture',all('recipe' in ' '.join(s['required_content']) for s in specs[:3]),'Architecture shell/openings generated by editable recipes.'),ck('development_qualification_separated',len(qual_index)==6 and {s['scene_seed'] for s in specs}.isdisjoint({n for q in qual_index for n in json.loads((ROOT/q['path']).read_text())['scene_seeds']}),'Different retained source files and scene seeds for qualification.'),ck('numeric_camera_contracts',all(len(v['position_m'])==3 and len(v['look_at_m'])==3 and v['horizontal_fov_deg']>0 for s in specs for v in s['views']),'View positions, targets, FOV and crop rectangles fixed in units.')]
finish('S004',['briefs/index.json']+[x['path'] for x in brief_index+qual_index],checks,'Đã viết sáu brief có camera/crop/clip/phép sửa cụ thể; tách development và qualification.')

# S005: freeze fairness, actual-usage requirements, run schedule and outcome rules.
begin('S005')
protocol=deepcopy(workflow['ab_protocol']);protocol.update(version=1,status='FROZEN_PROTOCOL_NOT_RUN',reviewer={'mode':'single_primary','primary':'project_owner','human_review_required':True},budget_semantics={'wall_seconds':5400,'token_total_limit':200000,'cached_input_counts':True,'reasoning_double_counted':False,'clock':'monotonic','post_run_capture':'fixed_script_reads_locked_snapshot_only','post_run_gpu_time_logged_separately':True},usage_source={'required':'provider/host actual usage records with request IDs','missing_or_unverifiable_usage':'run_not_complete; retain artifact and record unknown cost','reasoning_rule':'count once if included in output tokens','money':'actual dated provider prices multiplied by actual metered usage; never assume free when unknown'},completion={'required':['functional_brief','editable_source','all_brief_edits_performed_by_agent_in_budget','absolute_V01_V08_applicable_quality','verifiable_usage_and_time'],'minimum_C_completed':10,'out_of':12,'manual_content_completion_allowed':False},pairwise={'C_incomplete_can_win':False,'minimum_wins_against_each_baseline':8,'ties_count_as_wins':False,'baseline_incomplete_win_reported_separately':True,'human_decision_requires':['criterion','view_or_frame','ROI','reason'],'three_rater_if_predeclared':'at least two C votes; one C, one baseline, one tie is a tie'},freeze_required_before_qualification=['executable_hash','shader_hashes','tool_api_hash','asset_manifest_hash','material_manifest_hash','resolved_preset_hash','provider','actual_model_id','actual_model_version_if_exposed','usage_meter_adapter','price_record','renderer_and_hardware_record','run_order_seed','reviewer_roster'],round_policy='Keep every run including timeout/failure. A qualification round used to improve implementation becomes development evidence; confirmation requires a fresh equivalent sealed round. Never pool wins from separate rounds.',same_across_arms=['model','prompt_with_same_scene_seed','renderer','material_library','asset_library','hardware','budget','reference_access','render_and_iterate_permission'],qualification_inputs=qual_index)
put('protocol/ab.json',protocol)
run_schema={'$schema':'https://json-schema.org/draft/2020-12/schema','title':'Imaginery A/B/C run record v1','type':'object','required':['run_id','round_id','arm','brief_id','scene_seed','prompt_sha256','provider','actual_model_id','model_version_observation','build_sha256','tool_api_sha256','preset_sha256','asset_manifest_sha256','hardware_probe_sha256','usage','timing','manual_interventions','transcript','final_snapshot','outcome'], 'properties':{'arm':{'enum':['A','B','C']},'usage':{'type':'object','required':['request_records','input_tokens','output_tokens','reasoning_tokens_included_in_output','cached_input_tokens','total_counted_tokens','cost','price_record','observation_status']},'timing':{'type':'object','required':['started_at','ended_at','wall_seconds','post_run_capture_gpu_seconds']},'outcome':{'enum':['COMPLETE','INCOMPLETE','TIMEOUT','ERROR','UNVERIFIABLE_USAGE']}}}
put('protocol/run-manifest.schema.json',run_schema)
schedule=[]
for qinfo in qual_index:
    q=json.loads((ROOT/qinfo['path']).read_text())
    for seed in q['scene_seeds']:
        for arm in ['A','B','C']:
            schedule.append({'run_id':f'R01-{q["id"]}-{seed}-{arm}','round_id':'R01','arm':arm,'brief_id':q['id'],'scene_seed':seed,'brief_sha256':qinfo['sha256'],'status':'CHUA_THUC_HIEN'})
random.Random(19112026).shuffle(schedule)
put('protocol/round-01-schedule.json',{'version':1,'randomization_seed':19112026,'qualification_opened':False,'runtime_freeze_record':None,'runs':schedule})
put('protocol/runtime-freeze.required.json',{'status':'REQUIRED_BEFORE_S099_NOT_YET_OBSERVED','values':{k:None for k in protocol['freeze_required_before_qualification']},'gate_rule':'Do not open qualification or count a run complete until actual runtime fields are filled with retained evidence. This is a required later observation, not a simulated current model or device.'})
checks=[ck('36_runs',len(schedule)==36 and all(sum(r['arm']==a for r in schedule)==12 for a in ['A','B','C']),'Six briefs, two seeds and three arms; all runs retained.'),ck('fixed_budgets',protocol['budget_semantics']['wall_seconds']==5400 and protocol['budget_semantics']['token_total_limit']==200000,'Same fixed budget for every arm.'),ck('absolute_and_relative_outcomes',protocol['completion']['minimum_C_completed']==10 and protocol['pairwise']['minimum_wins_against_each_baseline']==8 and 'absolute_V01_V08_applicable_quality' in protocol['completion']['required'],'C requires absolute quality and paired outcome thresholds.'),ck('actual_usage_required',bool(protocol['usage_source']['required']) and len(run_schema['required'])>=18,'Provider usage, time, price and manual intervention records mandatory; no fabricated zero cost.'),ck('runtime_not_fabricated',all(v is None for v in json.loads((ROOT/'protocol/runtime-freeze.required.json').read_text())['values'].values()),'Actual model/build/GPU values will be captured before qualification, as S005 specifies.')]
finish('S005',['protocol/ab.json','protocol/run-manifest.schema.json','protocol/round-01-schedule.json','protocol/runtime-freeze.required.json'],checks,'Đã cố định protocol 36 lượt và budget; chưa chạy model hoặc mở qualification.')

# S006: ledger and an evidence/dependency validator. This cannot replace real GPU or human tests.
begin('S006')
GATE_SOURCE = '''from pathlib import Path
import argparse, hashlib, json, sys

VALID_STATUS = {"CHUA_THUC_HIEN", "DANG_THUC_HIEN", "CHUA_DAT", "DAT"}
def digest(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def validate(root, state):
    root=Path(root).resolve(); errors=[]
    canonical=json.loads((root/"baseline/workflow.json").read_text())
    order=[s for g in canonical["groups"] for s in g["steps"]]
    actual=state.get("steps",{}); expected={s["id"] for s in order}
    if set(actual)!=expected:errors.append("ledger must preserve all 107 exact step IDs")
    if state.get("workflow_sha256")!=digest(root/"baseline/workflow.json"):errors.append("frozen workflow hash changed")
    for source in order:
        sid=source["id"]; record=actual.get(sid,{})
        if record.get("status") not in VALID_STATUS:errors.append(sid+": invalid status")
        if record.get("depends_on")!=source["depends_on"]:errors.append(sid+": dependencies were changed")
        if record.get("status") in {"DANG_THUC_HIEN", "CHUA_DAT", "DAT"} or record.get("started_at"):
            if any(actual.get(dep,{}).get("status")!="DAT" for dep in source["depends_on"]):errors.append(sid+": prerequisite not passed before step started")
        if record.get("status")!="DAT":continue
        checks=record.get("checks",[])
        if not checks or not all(x.get("passed") is True for x in checks):errors.append(sid+": missing or failed check verdict")
        if record.get("unresolved_defects"):errors.append(sid+": unresolved defects")
        if not record.get("started_at") or not record.get("finished_at"):errors.append(sid+": execution timestamps missing")
        if record.get("result",{}).get("verdict")!="DAT":errors.append(sid+": missing result verdict")
        evidence=record.get("evidence",[])
        if not evidence:errors.append(sid+": no evidence")
        for item in evidence:
            rel=item.get("path",""); p=(root/rel).resolve()
            if not rel or not p.is_relative_to(root):errors.append(sid+": evidence path escapes project");continue
            if not p.is_file():errors.append(sid+": missing evidence "+rel);continue
            if digest(p)!=item.get("sha256"):errors.append(sid+": evidence hash changed "+rel)
    calculated={g["gate_id"]:("DAT" if all(actual.get(s["id"],{}).get("status")=="DAT" for s in g["steps"]) else "CHUA_THUC_HIEN") for g in canonical["groups"]}
    for key,val in state.get("gates",{}).items():
        if val=="DAT" and calculated.get(key)!="DAT":errors.append(key+": gate marked passed with incomplete steps")
    return {"valid":not errors,"errors":errors,"calculated_gates":calculated,"passed_steps":sum(x.get("status")=="DAT" for x in actual.values()),"total_steps":len(order),"next_step":next((s["id"] for s in order if actual.get(s["id"],{}).get("status")!="DAT"),None),"scope":"structural evidence validation; not a substitute for renderer, GPU or human quality tests"}

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument("--state",type=Path);a=p.parse_args()
    s=a.state or a.root/"ledger/workflow-state.json"; report=validate(a.root,json.loads(s.read_text()));print(json.dumps(report,ensure_ascii=False,indent=2));return 0 if report["valid"] else 1
if __name__=="__main__":sys.exit(main())
'''
put('tools/gate.py',GATE_SOURCE)
state={'schema_version':1,'workflow_sha256':sha(SOURCE),'baseline_sha256':sha(DESIGN),'created_at':now(),'updated_at':now(),'execution_scope':'G01 contract creation only; no native build or GPU test claimed','current_step':'S006','steps':records,'gates':{g['gate_id']:'CHUA_THUC_HIEN' for g in workflow['groups']},'requirements':{q['id']:'CHUA_THUC_HIEN' for q in workflow['requirements']},'resume':{'next_step':'S006','last_completed_step':'S005','blockers':[],'qualification_runs_executed':0,'native_renderer_built':False,'target_gpu_verified':False}}
put('ledger/workflow-state.json',state)
import importlib.util
spec=importlib.util.spec_from_file_location('gate',ROOT/'tools/gate.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
positive=module.validate(ROOT,state)
missing=deepcopy(state);missing['steps']['S005']['evidence']=[];negative=module.validate(ROOT,missing)
skipped=deepcopy(state);skipped['steps']['S004']['status']='CHUA_THUC_HIEN';dependency=module.validate(ROOT,skipped)
fakegate=deepcopy(state);fakegate['gates']['K02']='DAT';gatecheck=module.validate(ROOT,fakegate)
test_report={'performed_at':now(),'cases':[{'case':'valid_completed_prefix','passed':positive['valid'],'result':positive},{'case':'passed_step_without_evidence_must_fail','passed':not negative['valid'] and any('no evidence' in e for e in negative['errors']),'result':negative},{'case':'missing_prerequisite_must_fail','passed':not dependency['valid'] and any('prerequisite' in e for e in dependency['errors']),'result':dependency},{'case':'future_gate_cannot_pass','passed':not gatecheck['valid'] and any('gate marked passed' in e for e in gatecheck['errors']),'result':gatecheck}]}
future_started=deepcopy(state);future_started['steps']['S009']['status']='DANG_THUC_HIEN';future_started['steps']['S009']['started_at']=now();future_started_report=module.validate(ROOT,future_started)
future_failed=deepcopy(state);future_failed['steps']['S009']['status']='CHUA_DAT';future_failed['steps']['S009']['started_at']=now();future_failed_report=module.validate(ROOT,future_failed)
test_report['cases'].extend([{'case':'future_started_step_must_fail','passed':not future_started_report['valid'] and any('S009: prerequisite' in e for e in future_started_report['errors']),'result':future_started_report},{'case':'future_failed_step_must_fail','passed':not future_failed_report['valid'] and any('S009: prerequisite' in e for e in future_failed_report['errors']),'result':future_failed_report}])
put('evidence/gate-validator-tests.json',test_report)
put('ledger/initial-all-unexecuted.json',{'workflow_sha256':sha(SOURCE),'steps':{s['id']:'CHUA_THUC_HIEN' for s in steps},'gates':{g['gate_id']:'CHUA_THUC_HIEN' for g in workflow['groups']},'note':'Initial execution state before S001. Retained beside the current ledger; not a claim that G01 artifacts were missing after execution.'})
put('ledger/record-fields.json',{'required_fields':workflow['run_record_fields'],'status_values':['CHUA_THUC_HIEN','DANG_THUC_HIEN','CHUA_DAT','DAT'],'invalidation':'When code, assets, presets or dependencies change, set all affected downstream results to CHUA_DAT and attach cause; do not reuse their previous evidence as current.','resume':'Read ledger, validate evidence hashes and compare live repo/artifact state before resuming the next step.'})
checks=[ck('all_107_records',len(records)==107,'All workflow records and dependencies retained.'),ck('missing_evidence_rejected',test_report['cases'][1]['passed'],'A step marked DAT without evidence is rejected by the executed validator.'),ck('dependency_and_gate_rejected',test_report['cases'][2]['passed'] and test_report['cases'][3]['passed'],'Skipping a prerequisite or a future gate cannot pass validation.'),ck('real_valid_prefix_accepted',test_report['cases'][0]['passed'],'Actual S001–S005 artifacts and hashes validate before closing S006.')]
checks.append(ck('all_started_states_require_prerequisites',all(c['passed'] for c in test_report['cases'][4:]),'Future DANG_THUC_HIEN and CHUA_DAT states are rejected until prerequisites pass.'))
finish('S006',['tools/gate.py','evidence/gate-validator-tests.json','ledger/initial-all-unexecuted.json','ledger/record-fields.json'],checks,'Đã có ledger và validator chạy thật, từ chối bằng chứng thiếu hoặc dependency chưa đạt.')
state.update(updated_at=now(),current_step='S007')
state['gates']['K01']='DAT';state['resume'].update(next_step='S007',last_completed_step='S006')
put('ledger/workflow-state.json',state)
final=module.validate(ROOT,state);assert final['valid'],final
put('evidence/G01-final-validation.json',{'created_at':now(),'validation':final,'ledger_sha256':sha(ROOT/'ledger/workflow-state.json'),'target_hardware_status':'UNOBSERVED; S008 still mandatory','model_execution_status':'NOT_RUN; before-qualification freeze fields still mandatory'})
put('HANDOFF.txt','''G01 đã thực hiện: S001 đến S006 đạt trong phạm vi hợp đồng, hồ sơ và validator.

Không có studio native đã build, không có frame GPU đã render, không có FPS/VRAM đo, không có model benchmark đã chạy. Mọi bước S007 đến S107 và Q01 đến Q15 vẫn chưa thực hiện.

Bước tiếp theo: S007, cố định source/dependency. S008 phải có máy Windows/DX12/RTX4090 thực và driver/capability evidence. Profile S003 chỉ là contract; actual_driver vẫn null/UNOBSERVED, không được dùng thay bằng chứng máy đích.

Nguồn workflow gốc giữ nguyên trong baseline/workflow.json. Sổ hiện hành: ledger/workflow-state.json. Kiểm bằng tools/gate.py. Báo cáo lần kiểm cuối: evidence/G01-final-validation.json.

Qualification đã có manifest và brief/seed riêng nhưng chưa mở cho agent. Actual model identifier, provider version, prices, executable/preset/asset/hardware hashes bắt buộc điền trước S099; không giả định chúng đã biết tại G01.

Không dùng validation của hồ sơ làm bằng chứng chất lượng hình ảnh hoặc khả năng GPU. Các phép kiểm đó thuộc những bước triển khai và nghiệm thu còn lại.
''')
print(json.dumps(final,ensure_ascii=False))
