"""Discoverable ordinary-route contracts for v0.5 tool producers."""
from __future__ import annotations

def schemas():
    text={'type':'string','minLength':1};obj={'type':'object','additionalProperties':True};array={'type':'array'}
    objects={'type':'array','items':obj};strings={'type':'array','items':text};num={'type':'number'};integer={'type':'integer','minimum':0};positive={'type':'number','exclusiveMinimum':0};boolean={'type':'boolean'}
    vec={'type':'array','items':num,'minItems':3,'maxItems':3};points={'type':'array','items':vec};result={}
    def add(name,properties=None,required=()):result[name]=(properties or {},list(required))
    # These producers already implement their own input checks. Expose the same
    # clock and asset contract through CLI/MCP rather than a separate wrapper.
    rational={'oneOf':[num,{'type':'string','minLength':1}]}
    pair={'type':'array','items':num,'minItems':2,'maxItems':2}
    media_clock={'fps':rational,'frame_count':{'type':'integer','minimum':1,'maximum':512},
        'start':rational,'times':{'type':'array','items':rational,'minItems':1,'maxItems':512},
        'pts':{'type':'array','items':{'type':'integer'},'minItems':1,'maxItems':512},'time_base':rational,
        'duration_ticks':{'type':'array','items':{'type':'integer','minimum':1}},
        'durations':{'type':'array','items':rational},'last_duration':rational}
    media_common={**media_clock,'id':text,'atlas':{'oneOf':[boolean,obj]},'film':boolean,
        'expected_revision':integer,'expected_basis':text}
    add('media.project_3d',{**media_common,'width':{'type':'integer','minimum':2,'maximum':4096},
        'height':{'type':'integer','minimum':2,'maximum':4096},'views':objects,'pivot_world':vec,
        'entity_ids':strings,'actor_motions':obj,'auto_frame':boolean,'margin':num,'trim':boolean,
        'vector_profile':{'enum':['raster_cells',None]},'settings':obj,'spp':{'type':'integer','minimum':1},
        'timeout_seconds':positive})
    add('media.normalize_frames',{**media_common,'frames':{'type':'array','minItems':1,'maxItems':512,
        'items':{'type':'object','properties':{'id':text,'path':text,'anchor':pair,'time_seconds':rational,'duration':rational},'required':['path']}},
        'dimensionality':{'enum':['2D']},'trim':boolean,'track_translation':boolean,
        'minimum_tracking_confidence':num,'canvas_size':{'type':'array','items':{'type':'integer','minimum':1,'maximum':16384},'minItems':2,'maxItems':2}},['frames'])
    add('media.vector_clip',{**media_common,'clip':obj,'path':text,'asset_id':text,'anchor':pair,'edits':objects})
    add('depth.reconstruct',{'estimate':obj,'camera':obj,'scale_policy':{'enum':['metric','allow_assumed']},
        'surface':obj,'mask':text,'entity_id':text,'material':text,'replace':boolean,'expected_revision':integer},['estimate'])
    add('media.speech_to_face',{'speech':obj,'align':obj,'face':obj,'expected_revision':integer},['speech','face'])
    add('face.compose_body',{'actor_id':text,'performance_id':text,'body_motion_id':text,'start_seconds':num,
        'loop':boolean,'expected_revision':integer},['actor_id','performance_id'])
    add('space.create_world',{'layout_id':text,'operation':{'enum':['space.generate','space.from_floorplan','space.edit']},
        'space_args':obj,'world':obj,'extra_bodies':objects,'expected_revision':integer},['layout_id'])
    gpu_backend={'enum':['d3d12','d3d12_warp']}
    add('actor.deformation',{'actor_id':text,'backend':{'enum':['cpu','d3d12','d3d12_warp']},
        'normal_policy':{'enum':['skin','geometry']},'expected_revision':integer},['actor_id','backend'])
    add('gpu.preview',{'width':integer,'height':integer,'backend':gpu_backend,'time':num,'ambient':num,
        'prepare_only':boolean,'fragment_capacity':integer,'max_layers_per_pixel':integer,
        'timeout_seconds':positive,'expected_revision':integer})
    uint32={'type':'integer','minimum':0,'maximum':4294967295}
    add('gpu.queue',{'profile':{'const':'u32_work_items_v1'},'items':{'type':'array','items':{
        'type':'object','properties':{'id':text,'value_u32':uint32,'active':boolean},'required':['id','value_u32','active']}},
        'queue_generation':uint32,'expected_queue_generation':uint32,'operation':{'enum':['copy','add_u32','xor_u32']},
        'operand':uint32,'capacity':integer,'backend':gpu_backend,'timeout_seconds':positive,'prepare_only':boolean},
        ['profile','items','queue_generation','expected_queue_generation'])
    add('production.review_context',{'request_id':{'type':'string','pattern':'^[a-f0-9]{64}$'},
        'offset':integer,'limit':{'type':'integer','minimum':1,'maximum':32}})
    add('production.review_image',{'request_id':{'type':'string','pattern':'^[a-f0-9]{64}$'},
        'image_id':text,'offset':integer,'max_bytes':{'type':'integer','minimum':1,'maximum':12000}},['request_id','image_id'])
    add('verification.repair_from_diagnosis',{'loop_id':text,'failure_ids':{'type':'array','items':text,'minItems':1},
        'cause_gate_id':text,'diagnosis_id':text,'trial_id':text,'work_index':integer,'rationale':text},
        ['loop_id','failure_ids','cause_gate_id','diagnosis_id','trial_id'])
    add('verification.bind_scope',{'bindings':objects,'external_bindings':objects,
        'plan_id':{'type':'string','pattern':'^[a-f0-9]{64}$'},'include_plan':boolean,'create_loop':boolean,
        'expected_revision':integer,'expected_basis':text})
    add('verification.create',{'intent':text,'source_goal_ref':text,'requirements':objects,'gates':objects,
        'final_checks':objects,'upgrade_contract_ref':text,'contract_sha256':text,
        'requirement_bindings':objects,'external_prerequisites':objects},['intent','requirements','gates','final_checks'])
    add('verification.run',{'loop_id':text,'max_steps':{'type':'integer','minimum':1},'resume':boolean},['loop_id'])
    for name in ('verification.status','verification.cancel','verification.context'):
        add(name,{'loop_id':text},['loop_id'])
    add('verification.history',{'loop_id':text,'after_sequence':integer,'limit':integer},['loop_id'])
    add('verification.result',{'loop_id':text,'receipt_id':text,'selector':{'type':'string'},'offset':integer,
        'max_bytes':{'type':'integer','minimum':256,'maximum':64000}},['loop_id','receipt_id'])
    add('verification.read',{'loop_id':text,'sequence':{'type':'integer','minimum':1},'event_hash':text,
        'selector':{'type':'string'},'offset':integer,
        'max_bytes':{'type':'integer','minimum':256,'maximum':64000}},['loop_id'])
    add('verification.repair',{'loop_id':text,'failure_ids':strings,'cause_gate_ids':strings,
        'work_updates':obj,'changed_dependencies':array,'rationale':text,
        'expected_event_hash':{'type':'string','pattern':'^[a-f0-9]{64}$'}},['loop_id','failure_ids','cause_gate_ids'])
    add('production.export_candidate',{'kind':{'enum':['glb','project']},'require_material_fidelity':boolean,
        'export_mode':{'enum':['source','animated','static_snapshot']},'time':num})
    add('production.inspect_project',{'entity_id':text,'profile':{'enum':['portrait','reference']}})
    for name in ('production.inspect_export','production.inspect_portable'):
        add(name,{'path':text,'receipt_path':text,'require_material_fidelity':boolean},['path'])
    add('production.inspect_views',{'minimum_views':{'type':'integer','minimum':1}})
    for name in ('production.review_request','production.inspect_review'):add(name,{'entity_id':text})
    add('production.record_review',{'request_id':text,'reviewer':text,'observations':objects},['request_id','reviewer','observations'])
    add('gpu.devices')
    add('gpu.raster',{'width':integer,'height':integer,'meshes':objects,'materials':objects,'textures':objects,'camera':obj,'lighting':obj,'background':array,'required_transport':strings,'fragment_capacity':integer,'max_layers_per_pixel':integer,'scene_generation':integer,'expected_scene_generation':integer,'materials_generation':integer,'expected_materials_generation':integer,'backend':{'enum':['d3d12','d3d12_warp']},'timeout_seconds':positive},['meshes','materials','scene_generation','expected_scene_generation','materials_generation','expected_materials_generation'])
    add('gpu.deform',{'rest_positions':points,'faces':array,'uv':array,'bone_rest_world':array,'bone_pose_world':array,'mesh_rest_world':array,'mesh_pose_world':array,'influences':obj,'morphs':objects,'mesh_generation':integer,'expected_mesh_generation':integer,'palette_generation':integer,'expected_palette_generation':integer,'require_tangents':boolean,'backend':{'enum':['d3d12','d3d12_warp']},'timeout_seconds':positive},['rest_positions','faces','bone_rest_world','bone_pose_world','influences','mesh_generation','expected_mesh_generation','palette_generation','expected_palette_generation'])
    add('cps.apply',{'action':{'enum':['start','record','advance','gate','skip_optional','lock_core','change_core','escalate','feedback','purge']},'expected_version':integer,'role':text,'utterance':text,'explicit':boolean,'features':obj,'profile':{'enum':['LITE','FULL']},'type':text,'payload':{},'gate_id':text,'proposal':obj,'text':text,'state':text,'reason':text},['action'])
    for name in ('cps.status','cps.specs','capability.list','library.list','session.state','runtime.resources'):add(name)
    add('capability.resolve',{'need':obj,'operation':text,'units':text,'frame':text,'input_type':text,'output_type':text})
    add('capability.plan',{'goals':objects,'facts':objects,'allowed_effects':strings,'limits':obj,'synthesis_needs':objects},['goals','facts'])
    add('capability.revalidate',{'plan':obj,'facts':objects},['plan'])
    add('task.discover',{'owner_text':text,'goal':obj},['owner_text','goal'])
    add('task.assess_goal',{'discovery':obj},['discovery'])
    add('task.view',{'task_id':text,'cursor':obj,'section':{'enum':['steps','requirements']},'limit':integer,'max_bytes':integer})
    add('task.view_record',{'record_handle':obj,'offset':integer,'max_bytes':integer},['record_handle'])
    add('task.events',{'task_id':text,'after_sequence':integer,'limit':integer},['task_id'])
    add('task.configure_host',{'profile':{'enum':['owner_configured_local_process']},'argv':strings,'adapter_id':text,
        'dependency_paths':strings,'timeout_seconds':integer,'max_context_bytes':integer,'max_output_bytes':integer,'resources':obj,
        'auto_continue':{'type':'boolean','default':True},'continuation_budget':{'type':'object','properties':{
            'max_turns':{'type':'integer','minimum':1,'maximum':128,'default':16},
            'max_elapsed_seconds':{'type':'integer','minimum':1,'maximum':3600,'default':300}},'additionalProperties':False}},['profile','argv'])
    add('task.continue',{'task_id':text,'run_id':text,'new_budget':boolean,'max_turns':integer,'max_elapsed_seconds':integer},['task_id'])
    add('task.continuation_status',{'run_id':text},['run_id'])
    add('proof.assess',{'task_id':text,'occurrence_id':text})
    add('proof.revoke',{'occurrence_id':text,'reason':text},['occurrence_id','reason'])
    add('diagnosis.create',{'context':obj,'observations':objects},['observations'])
    add('diagnosis.plan',{'diagnosis_id':text,'interventions':objects,'max_cost':num},['diagnosis_id','interventions'])
    add('diagnosis.execute',{'diagnosis_id':text,'plan_id':text},['diagnosis_id','plan_id'])
    add('diagnosis.repair',{'diagnosis_id':text,'trial_id':text,'apply':boolean},['diagnosis_id','trial_id'])
    add('factory.build',{'spec':obj,'code':text,'qualification_cases':objects,'expected_hash':text,'timeout':positive},['spec','code','qualification_cases'])
    add('factory.invoke',{'provider_id':text,'input':{}},['provider_id','input'])
    add('factory.synthesize',{'spec':obj,'training_cases':objects,'validation_commitment':{'type':'string','pattern':'^[0-9a-f]{64}$'}},['spec','training_cases','validation_commitment'])
    add('factory.configure_proposer',{'profile':{'enum':['owner_configured_local_process']},'argv':strings,'provider_id':text,'dependency_paths':strings,
        'timeout_seconds':{'type':'integer','minimum':1,'maximum':60},'max_context_bytes':{'type':'integer','minimum':4096,'maximum':1000000},
        'max_output_bytes':{'type':'integer','minimum':4096,'maximum':4000000},'resources':obj},['profile','argv'])
    add('factory.propose',{'spec':obj,'training_cases':objects,'validation_commitment':{'type':'string','pattern':'^[0-9a-f]{64}$'},
        'context':obj,'proposal_id':{'type':'string','pattern':'^[0-9a-f]{32}$'},'cancel_path':text},['spec','training_cases','validation_commitment'])
    add('factory.proposal_status',{'proposal_id':{'type':'string','pattern':'^[0-9a-f]{32}$'}},['proposal_id'])
    add('factory.synthesis_qualify',{'candidate_id':text,'validation_cases':objects,'expected_hash':text},['candidate_id','validation_cases'])
    add('factory.synthesis_invoke',{'candidate_id':text,'input':obj},['candidate_id','input'])
    add('task.create',{'intent':text,'steps':objects,'verification_plan':obj,'semantic_plan':obj,'discovery':obj,'profile':text,'images':array,'target_id':text,'operation':text,'args':obj,'goal':obj,'criteria':objects,'host_mode':{'enum':['INTERACTIVE_PULL_ONLY','CONTINUOUS_OWNED_HOST']}},['intent'])
    add('task.run',{'task_id':text,'resume':boolean,'max_steps':integer,'workers':integer},['task_id'])
    for name in ('task.status','task.cancel'):add(name,{'task_id':text},['task_id'])
    add('task.retry',{'task_id':text,'step_id':text,'args':obj},['task_id','step_id'])
    add('reference.configure',{'targets':strings,'views':objects,'criteria':obj,'fit_options':obj,'assumptions':array},['targets','views'])
    add('reference.evaluate',{'criterion':obj})
    add('reference.fit',{'entity_id':text,'options':obj,'iterations':integer,'protected_vertices':array})
    add('reference.calibrate',{'world_points':points,'image_points':array,'camera':obj,'view_id':text},['world_points','image_points','camera'])
    add('reference.segment',{'image':{},'portrait_package':text,'face_index':integer},['image'])
    add('reference.match',{'images':array,'left':{},'right':{},'ratio':num,'max_features':integer,'epipolar_threshold_px':positive})
    add('depth.estimate',{'method':{'enum':['monocular','stereo']},'image':{},'left':{},'right':{},'left_camera':obj,'right_camera':obj,'model_package':text,'input_size':integer,'provider':text,'threads':integer,'anchors':array,'assumed_depth_range_m':array,'near_m':positive,'far_m':positive,'planes':integer,'window':integer,'uniqueness':num})
    add('depth.import',{'depth':{},'camera':obj,'mask':{},'entity_id':text,'depth_scale':positive,'depth_offset':num,'stride':integer,'max_depth_jump_m':positive,'backing_thickness_m':positive},['depth','camera'])
    add('reconstruction.triangulate',{'cameras':obj,'tracks':array,'minimum_parallax_degrees':positive,'max_error_px':positive},['cameras','tracks'])
    add('reconstruction.visual_hull',{'views':objects,'bounds':array,'resolution':{},'entity_id':text},['views','bounds'])
    for name in ('reconstruction.from_images','reconstruction.portrait'):
        add(name,{'images':array,'entity_id':text,'provider':{'enum':['auto','object','portrait']},'criteria':obj,'scale':positive,'assumed_face_height_m':positive,'working_image_size':integer,'envelope_fit_iterations':integer,'envelope_rigidity':positive,'detail_options':obj,'replace':boolean},['images'])
    add('reconstruction.from_video',{'video':text,'entity_id':text,'frame_indices':array,'frame_count':integer,'provider':text,'criteria':obj},['video'])
    geometry={'entity_id':text,'vertices':points,'faces':array,'normals':points,'uv':array,'expected_revision':integer}
    for operation,fields in {'simplify':{'target_triangles':integer,'max_error_m':num,'preserve_boundary':boolean,'preserve_seams':boolean,'preserve_normals':boolean,'max_pairs':integer,'face_groups':array},'repair':{'weld_tolerance_m':num,'fill_holes':boolean,'remove_duplicates':boolean,'remove_degenerate':boolean,'orient':boolean,'cap_tolerance_m':positive},'uv':{'padding':num},'intersections':{'max_pairs':integer,'tolerance_m':positive},'field':{'fields':obj,'scale':num,'seed':integer,'chart':{'enum':['xy','xz','yz','uv']},'size_m':array,'origin':array},'refine':{'samples_per_wavelength':positive,'max_resolution':integer}}.items():add('geometry.'+operation,{**geometry,**fields})
    add('geometry.contact',{'a':text,'b':text},['a','b'])
    add('geometry.clearance',{'a':text,'b':text,'direction':vec,'gap_m':num,'max_translation_m':positive,'tolerance_m':positive},['a','b','direction','max_translation_m'])
    add('convergence.run',{'settings':obj,'wait':boolean,'initial_spp':integer,'max_spp':integer,'growth':positive,'seeds':array,'regions':objects,'thresholds':obj,'max_seconds':positive,'max_pixel_samples':integer,'consecutive_levels':integer})
    for name in ('convergence.status','convergence.cancel'):add(name,{'run_id':text},['run_id'])
    add('convergence.resume',{'run_id':text,'wait':boolean,'max_spp':integer,'max_seconds':positive},['run_id'])
    add('recording.start',{'provider':{'enum':['service','qt_widget','service_timeline','qt_window']},'fps':positive,'width':integer,'height':integer})
    for name in ('recording.stop','recording.status'):add(name,{'session_id':text})
    add('recording.verify',{'session_id':text,'required_provider':text,'minimum_revision':integer},['session_id'])
    add('world.create',{'gravity':vec,'bodies':objects,'deformables':objects,'fluids':objects,'game':obj,'solver_iterations':integer})
    for name in ('world.state','world.close','world.snapshot'):add(name,{'world_id':text,'fluid_surface_spacing_m':positive},['world_id'])
    add('world.step',{'world_id':text,'seconds':positive,'event_id':text,'expected_sequence':integer,'max_substeps':integer},['world_id'])
    for name in ('world.save','world.load'):add(name,{'world_id':text,'path':text},['world_id']+(['path'] if name=='world.load' else []))
    add('world.action',{'world_id':text,'entity_id':text,'action':{'enum':['velocity','impulse','transform']},'event_id':text,'expected_sequence':integer,'linear':vec,'angular':vec,'impulse_ns':vec,'position':vec,'orientation_xyzw':array},['world_id','entity_id','action'])
    add('world.navigate',{'world_id':text,'entity_id':text,'target':vec,'event_id':text,'cell_m':positive,'margin_m':num,'expected_sequence':integer},['world_id','entity_id','target'])
    add('world.interact',{'world_id':text,'entity_id':text,'target_id':text,'action':{'enum':['pickup','drop','toggle','use']},'event_id':text,'expected_sequence':integer},['world_id','entity_id','target_id','action'])
    add('world.connect',{'world_id':text,'entity_id':text},['world_id','entity_id'])
    add('ncl.project_outcome',{'world_id':text,'event_id':text},['world_id','event_id'])
    add('actor.rig',{'entity_id':text,'actor_id':text,'body_plan':text,'joint_count':integer,'height_m':positive,'radius_m':positive,'proportions':obj,'limits':obj,'skin_method':text})
    add('actor.skin',{'actor_id':text,'influences':integer,'method':text,'smoothing':num,'rebind_current':boolean},['actor_id'])
    add('actor.pose',{'actor_id':text,'pose':obj,'root_translation':vec,'motion_id':text,'time':num,'loop':boolean},['actor_id'])
    add('actor.ik',{'actor_id':text,'targets':objects,'initial_pose':obj,'root_translation':vec,'tolerance_m':positive,'max_evaluations':integer,'movable_joints':strings,'accept_best':boolean},['actor_id','targets'])
    add('actor.retarget',{'actor_id':text,'source_actor_id':text,'source_rig':obj,'frames':objects,'mapping':obj,'root_scale':positive,'motion_id':text},['actor_id','frames'])
    add('actor.gait',{'actor_id':text,'path':array,'support':obj,'support_entity_id':text,'foot_joints':strings,'stride_m':positive,'lift_m':num,'stance_fraction':num,'tolerance_m':positive,'motion_id':text},['actor_id','path'])
    add('actor.motion_from_video',{'actor_id':text,'video':text,'frame_indices':array,'frame_count':integer,'package':text,'intrinsics':obj,'body_scale':positive,'camera_world':obj,'support':obj,'motion_id':text},['actor_id','video'])
    add('actor.gait_from_world',{'actor_id':text,'world_id':text,'root_entity_id':text,'commands':objects,'event_ids':strings,'support_entity_id':text,'support':obj,'run_id':text,'sample_seconds':positive,'foot_joints':strings,'stride_m':positive,'lift_m':num,'stance_fraction':num,'tolerance_m':positive,'motion_id':text},['actor_id','world_id'])
    face={'entity_id':text,'landmark_vertices':obj,'part_ids':strings,'protected_vertices':array,'clip_name':text,'loop':boolean,'start_seconds':num}
    add('face.build_rig',face)
    add('face.from_video',{**face,'video':text,'frames':array,'frame_count':integer,'max_frames':integer,'portrait_package':text,'face_index':integer,'allow_missing_observations':boolean,'max_expression_m':positive,'temporal_smoothing_seconds':num,'max_targets':integer,'max_vertex_error_m':positive},['video'])
    add('face.from_audio',{**face,'audio':text,'path':text,'audio_id':text,'alignment':{},'sample_rate':integer})
    add('face.evaluate',{'performance_id':text,'sample_fractions':array,'max_roundtrip_error_m':positive})
    add('media.vector',{'width':integer,'height':integer,'shapes':objects,'path':text})
    add('media.atlas',{'frames':objects,'padding':integer,'max_size':integer,'width':integer,'duration':positive},['frames'])
    add('media.particles',{'seed':integer,'count':integer,'fps':integer,'seconds':num,'origin':vec,'velocity':vec,'spread':num,'lifetime':array,'gravity':vec,'drag':num,'restitution':num,'ground_z':num,'checkpoint':text,'checkpoint_sha256':text})
    add('media.audio',{'path':text,'tracks':objects,'sample_rate':integer,'channels':integer,'effects':objects,'normalize_peak':positive})
    add('media.speech',{'text':text,'model':text,'length_scale':positive,'speaker_id':integer,'noise_scale':num,'noise_w_scale':num},['text'])
    add('media.align',{'path':text,'alignment':text,'hop_samples':integer,'threshold_db':num},['path'])
    add('media.features',{'path':text,'hop_samples':integer,'window_samples':integer,'onset_threshold':num,'minimum_bpm':positive,'maximum_bpm':positive},['path'])
    add('media.transcribe',{'path':text,'model':text,'language':text,'threads':integer,'beam_size':integer,'vad':boolean},['path'])
    add('media.forced_align',{'path':text,'text':text,'model':text,'language':text,'segments':objects,'minimum_probability':num},['path','text'])
    add('material.fit',{'parameters':objects,'views':objects,'settings':obj,'wait':boolean,'apply':boolean,'max_evaluations':integer,'max_renders':integer,'max_seconds':positive,'thresholds':obj},['parameters'])
    for name in ('material.fit_status','material.fit_cancel','material.fit_apply','material.fit_verify'):add(name,{'run_id':text},['run_id'])
    add('material.fit_resume',{'run_id':text,'wait':boolean,'max_evaluations':integer,'max_renders':integer,'max_seconds':positive},['run_id'])
    add('library.capture',{'id':text,'entity_ids':strings,'light_ids':strings,'semantics':obj,'constraints':obj,'provenance':obj,'predecessor':text},['semantics'])
    add('library.query',{'need':obj},['need'])
    add('library.instantiate',{'id':text,'prefix':text,'offset':vec,'need':obj,'query_basis':text,'source_project':text},['id'])
    add('library.verify',{'id':text},['id'])
    add('library.resolve',{'need':obj,'source_project':text,'prefix':text,'offset':vec,'allow_adaptation':boolean},['need'])
    add('library.adapt',{'id':text,'need':obj,'successor_id':text,'promote_revision':boolean,'source_project':text},['id','need'])
    add('library.migrate',{'instance_id':text,'to_id':text,'source_project':text,'expected_revision':integer,'expected_instance_hash':text},['instance_id'])
    add('library.dependencies',{'id':text,'source_project':text})
    add('session.mode',{'mode':{'enum':['authoring','observer','play']},'actor_id':text,'world':obj},['mode'])
    add('session.input',{'kind':{'enum':['move','orbit','dolly','pan','rise','interact']},'x':num,'y':num,'distance_m':positive,'target_id':text,'action':text,'event_id':text},['kind'])
    add('session.snapshot',{'fluid_surface_spacing_m':positive})
    add('space.generate',{'programme':objects,'buildings':objects,'bounds':array,'site_bounds':array,'layout_id':text,'adjacency':array,'door_width_m':positive,'door_height_m':positive,'wall_height_m':positive,'wall_thickness_m':positive,'floor_z':num,'actor_radius_m':positive,'actor_height_m':positive,'entrances':objects})
    add('space.from_floorplan',{'image':text,'meters_per_pixel':positive,'calibration':obj,'layout_id':text,'wall_threshold':integer,'max_door_gap_px':integer},['image'])
    add('space.edit',{'layout_id':text,'rooms':obj,'portals':obj},['layout_id'])
    add('space.validate',{'layout_id':text},['layout_id'])
    return result
