"""Shared v0.5 service operations; UI, CLI and MCP use the same producers."""
from __future__ import annotations
import copy
import os
from pathlib import Path

TOOLS={
 'ink.observe':'Observe one current rigid authored mesh through pinned Ink splats, retaining source and consumer identities and measured preview limits',
 'authoring.create':'Create an owned editable production session with retained stage checkpoints',
 'authoring.read':'Read the current editable checkpoint, native observation handles and bounded geometry pages',
 'authoring.inspect':'Measure producer completion, current source identity and declared spatial relations without accepting final visual quality',
 'authoring.edit':'Apply a revision-bound mesh, UV, metric surface-domain, independent material-coordinate, persistent surface-stroke or source edit while retaining protected scene fields',
 'authoring.step':'Edit the same scene, check retained spatial relations, and return its native image for host review',
 'authoring.observe':'Render and retain a native image of the current intermediate scene for host inspection',
 'authoring.read_image':'Read exact bounded image bytes from an owned intermediate observation',
 'authoring.review':'Record the host observation and authorize one subsequent production stage or request revision',
 'authoring.advance':'Run the next actual producer stage from the current observed and reviewed geometry',
 'authoring.pause':'Pause an owned producer at a committed checkpoint without discarding source edits',
 'authoring.continue':'Continue a paused authoring session without fabricating review or advancing a chunk',
 'authoring.produce':'Start or resume image reconstruction or a registered procedural recipe through the same editable production session',
 'authoring.resume':'Resume the owned production checkpoint after its host observation and decision',
 'production.review_context':'Read the current immutable visual-review manifest and exact verified image handles for the configured host',
 'production.review_image':'Read a bounded base64 page of exact original image bytes from the current visual-review manifest',
 'verification.repair_from_diagnosis':'Remeasure a retained diagnosis intervention and map one source field into an existing causal work item while preserving every original check',
 'verification.bind_scope':'Bind explicit producers and checks to every retained original upgrade obligation, save the complete plan and create its execution loop only when all bindings are admitted',
 'verification.create':'Retain the original requirements and sequential production gates with immutable checks and a final consumer contract',
 'verification.run':'Execute one owned gate at a time, verify actual outputs twice and trace final failures to earlier causes',
 'verification.status':'Reassess current gate evidence, changed dependencies, unresolved findings and CPS/NCL replay',
 'verification.repair':'Apply a causal work-plan repair without weakening original requirements or checks; reopen affected consumers',
 'verification.history':'Read the complete ordered verification and causal repair event history with exact pagination',
 'verification.result':'Read an exact retained invocation result by owned receipt, selector and byte page without omitting oversized evidence',
 'verification.read':'Read an exact immutable loop snapshot, contract or effective work by sequence, selector and bounded byte page',
 'verification.cancel':'Request cancellation at the next safe operation boundary while preserving unfinished obligations',
 'verification.context':'Replay accepted CPS/NCL verification context without a model call',
 'production.export_candidate':'Produce and seal an actual GLB or portable project candidate without publishing it as final',
 'production.inspect_project':'Measure actual editable meshes, attached detail and material dependencies against the production profile',
 'production.inspect_export':'Read a GLB through an independent consumer and compare its geometry and material channels to the source',
 'production.inspect_portable':'Relocate a real project archive and open its actual source and asset closure',
 'production.inspect_views':'Read retained native frames and measure required view coverage and image integrity',
 'production.review_request':'Read the exact native views, reference pixels and required visual questions for the connected host',
 'production.record_review':'Retain a host visual observation with exact image hashes; preserve defects and uncertainty separately',
 'production.inspect_review':'Verify two current host visual reviews cover every required view with no unresolved recorded defect',
 'runtime.resources':'Read cross-process CPU/RAM/VRAM reservations, queued admission and measured resident ownership',
 'gpu.devices':'Read actual Direct3D12 adapters and distinguish physical devices from software adapters',
 'gpu.deform':'Execute all-influence morph and skin deformation, seam-aware normal gather and fenced readback on an explicit Direct3D12 substrate',
 'gpu.raster':'Render owned indexed triangles, typed materials and complete bounded transparency on an explicitly selected Direct3D12 substrate',
 'gpu.preview':'Compile a current scene snapshot into the supported native raster profile and render a fenced preview on the selected Direct3D12 device',
 'gpu.queue':'Compact typed u32 work items with stable source identities and execute the declared integer continuation on a Direct3D12 queue',
 'actor.deformation':'Select the actor deformation backend and explicit normal policy while preserving its rest mesh, skeleton and ownership',
 'actor.bake_normal_correction':'Bake an owned normal-only correction from posed geometry while retaining actor positions, skin, facial controls and animated GLB correspondence',
 'depth.reconstruct':'Estimate depth and transfer its calibrated metric or explicitly assumed scale into an editable native surface in one source transaction',
 'media.speech_to_face':'Synthesize real audio, align its sample clock and author the corresponding target-bound facial performance',
 'face.compose_body':'Bind facial deltas to a compatible actor rest mesh and compose them before the actor-owned skin deformation',
 'space.create_world':'Load a committed authored layout into a separately owned physical world with retained source identity',
 'cps.status':'Read the persisted CPS semantic state, records, gates and current assurance',
 'cps.specs':'Read the exact canonical CPS gate specifications enforced by the kernel',
 'capability.list':'Enumerate installed implementation bodies, domains and actual reuse states',
 'capability.resolve':'Resolve a typed need against compatibility and implementation evidence',
 'capability.plan':'Compose admitted providers from typed facts and goals; compile missing structured needs into finite tool specifications, synthesize and independently qualify actual bodies',
 'capability.revalidate':'Recheck exact provider bytes, owned facts and positive or empty lookup membership before dispatch',
 'factory.build':'Build and execute a reusable Python tool against distinct measured qualification inputs',
 'factory.invoke':'Execute a qualified tool through the ordinary route and record independent reuse',
 'factory.synthesize':'Enumerate typed finite program bodies from public examples and seal the candidate before independent validation',
 'factory.configure_proposer':'Bind and probe an explicitly configured local finite-AST proposal process with declared dependencies and resource limits',
 'factory.propose':'Obtain a finite program proposal from an actual configured process, compile it in an admitted worker and seal its private candidate before withheld qualification',
 'factory.proposal_status':'Read an owned proposal attempt and recheck its retained candidate and actual compiler provenance',
 'factory.synthesis_qualify':'Check a sealed synthesized body against its precommitted independent validation split',
 'factory.synthesis_invoke':'Invoke an independently qualified synthesized body through the ordinary reusable provider',
 'task.create':'Expand an original goal into an executable dependency plan before provider lookup',
 'task.run':'Execute ready plan steps with durable input/output receipts and oldest-feasible scheduling',
 'task.status':'Read a durable task, required frontier and per-step actual execution evidence',
 'task.cancel':'Cancel a durable task before its next operation',
 'task.retry':'Reopen a failed producer and affected dependent consumers while preserving completed work',
 'task.discover':'Expand a supported structured owner goal into required work before provider lookup',
 'task.assess_goal':'Rebuild the original required universe and measure the current produced spatial result',
 'task.view':'Read an immutable bounded task view with exact membership, omission counts and a continuation cursor',
 'task.view_record':'Read exact byte ranges of a retained task record without dropping oversized required content',
 'task.events':'Read ordered retained task observations and detect gaps requiring authoritative resynchronization',
 'task.configure_host':'Bind and probe an explicitly configured local continuation process with declared dependencies and resource limits',
 'task.continue':'Continue the original task through an actual configured process within its persistent granted budget',
 'task.continuation_status':'Read retained continuation receipts and reassess their current task basis',
 'task.reconcile_continuation':'Acknowledge an exactly evidenced precommit authoring rejection without replaying the submitted action',
 'proof.assess':'Recheck exact immutable execution occurrences and their consumed support against current requirements',
 'proof.revoke':'Revoke an identified execution occurrence and report the exact transitive consumed-support closure',
 'diagnosis.create':'Bind exact retained source, ambiguous contributors and the complete original observation contract',
 'diagnosis.plan':'Choose a finite affordable intervention by uncertainty-enclosed minimax discrimination',
 'diagnosis.execute':'Run the chosen private source intervention in an independent native process and retain remaining hypotheses',
 'diagnosis.probe':'Measure one private source intervention through its native consumer while retaining unresolved hypotheses',
 'diagnosis.repair':'Re-execute a demonstrated intervention and check every original observation before applying a current-source repair',
 'reference.configure':'Bind calibrated reference views, target geometry, masks, depth and held-out observations',
 'reference.calibrate':'Fit camera parameters to measured 3D/2D correspondences',
 'reference.fit':'Optimize target geometry jointly against all fit views and retain protected geometry',
 'reference.evaluate':'Measure projected landmarks, silhouette, depth and visible surface coverage',
 'reference.segment':'Produce foreground masks from actual input pixels',
 'reference.match':'Compute feature correspondences from actual input images',
 'depth.import':'Unproject calibrated depth into native editable metric geometry',
 'depth.estimate':'Run real image depth estimation with model/scale provenance',
 'reconstruction.triangulate':'Triangulate multi-camera observations and reject degenerate parallax',
 'reconstruction.visual_hull':'Fuse calibrated silhouettes into independent editable geometry',
 'reconstruction.from_images':'Create editable geometry from raw image observations through the reference pipeline',
 'reconstruction.from_video':'Extract calibrated multi-view observations from actual video frames and reconstruct editable geometry',
 'reconstruction.portrait':'Fit an anatomy template jointly to detected facial views and retain editable head, neck, hair and clothing',
 'geometry.contact':'Measure actual surface contact and gaps',
 'geometry.clearance':'Solve a bounded translation to achieve measured collider clearance',
 'geometry.simplify':'Simplify mesh subject to declared topology and geometric error constraints',
 'geometry.repair':'Repair concrete mesh defects and report actual changes',
 'geometry.uv':'Generate seam-aware UV charts and measure distortion',
 'geometry.intersections':'Measure surface intersections on actual mesh triangles',
 'geometry.field':'Displace geometry with the same material field producer',
 'geometry.refine':'Refine undersampled procedural geometry',
 'convergence.run':'Render independent native seeds at increasing sample budgets and measure raw radiance convergence',
 'convergence.status':'Read current native convergence checkpoints and input identity',
 'convergence.cancel':'Cancel a live convergence owner and its current native render',
 'convergence.resume':'Resume compatible convergence samples and checkpoints',
 'recording.start':'Capture the actual task session from the requested current boundary',
 'recording.stop':'Finalize actual session captures and independently decode the video',
 'recording.status':'Read active or retained recording state and captured coverage',
 'recording.verify':'Verify recording bytes, events, clock coverage and provider scope',
 'ncl.project_outcome':'Project a verified accepted EngineHost outcome into canon with idempotent outbox delivery',
 'world.snapshot':'Read an editable observation of current Play poses without changing authored source',
 'world.close':'Close the native world owner after retaining its accepted events',
 'world.create':'Create an isolated native physics/game runtime from the actual authored scene',
 'world.step':'Advance the owned physical world and emit only accepted-step outcomes',
 'world.state':'Read actual simulation state without changing authored source',
 'world.save':'Persist complete world state, event sequence and deterministic replay basis',
 'world.load':'Restore a world checkpoint and validate implementation/source identity',
 'world.action':'Apply a typed actor action to the owned world once',
 'world.navigate':'Plan and traverse collision-checked routes in the current world',
 'world.interact':'Execute a declared reachable game interaction with inventory and physical door effects',
 'world.connect':'Bind an authenticated TCP peer to one world actor with ordered authoritative input',
 'actor.smooth_surface':'Smooth one explicitly owned attached quad cage with retained source and UV correspondence, preserving live parent control',
 'actor.attach_surface':'Bind editable surface cards to explicit live parent vertex skin, facial controls and joint clocks, retaining the separate parent source',
 'actor.extend_region':'Continue a cropped animated actor with exact retained source triangles, owned seam controls and posed seam normals in one reversible revision',
 'actor.rig':'Generate a skeleton from mesh geometry and declared anatomical/generic requirements',
 'actor.skin':'Compute and normalize skinning weights for an actual mesh and skeleton',
 'actor.pose':'Evaluate forward kinematics and deform mesh in the declared rest frame',
 'actor.ik':'Solve inverse kinematics and independently measure achieved targets and joint limits',
 'actor.retarget':'Retarget source joint motion into an independently defined target skeleton',
 'actor.gait':'Generate contact-aware motion from an actual path and support geometry',
 'actor.gait_from_world':'Drive articulated gait from signed accepted native root motion and moving-support readback',
 'actor.motion_from_video':'Recover a target rig motion clip from actual video pixels and source PTS',
 'face.build_rig':'Bind target facial landmarks and protected neck/clothing to a reusable deformation rig',
 'face.bind_oral_region':'Bind retained lip rims, actual oral components and a native jaw while preserving the actor and its surface strokes',
 'face.bind_ocular_region':'Bind source-owned eyelid sleeves, visible iris/pupil and native gaze joints with an explicit retained actor rebind',
 'face.animate_ocular':'Compose editable blink and look controls with retained speech and body motion on one clock',
 'face.from_video':'Recover facial expression from decoded video and author a target-bound native morph clip',
 'face.from_audio':'Generate native viseme deformation from real sample-aligned speech phonemes',
 'face.evaluate':'Measure native facial replay and protected-region preservation at independent times',
 'media.vector':'Produce or read editable vector geometry and a raster observation',
 'media.atlas':'Pack real sprite frames preserving alpha, anchors and sample durations',
 'media.particles':'Simulate particles with deterministic checkpoints and seek replay',
 'media.audio':'Process and mix actual PCM using an explicit sample clock',
 'media.speech':'Synthesize real speech using an installed voice provider',
 'media.align':'Align actual speech/audio samples with actor performance timing',
 'media.features':'Measure spectral flux, RMS, onsets and tempo estimates directly from PCM without loading a model',
 'media.transcribe':'Recognize actual raw speech with an identified local Whisper model and word timestamps',
 'media.forced_align':'Align a supplied transcript against actual audio using acoustic cross-attention and dynamic time warping',
 'media.project_3d':'Render authored scene views into alpha-preserving timed sprites, retain native source identity and register the generated asset closure',
 'media.normalize_frames':'Normalize real 2D frame canvases and anchors while preserving exact pixels, rational sample clocks and editable asset dependencies',
 'media.vector_clip':'Render and register an editable timed vector clip with explicit layer identities, rational clocks and verified atlas pixels',
 'material.fit':'Optimize bounded material/light parameters with native rendering and independent heldout views',
 'material.fit_status':'Read retained inverse-render measurements and parameter identifiability',
 'material.fit_cancel':'Cancel the current native inverse-render owner',
 'material.fit_resume':'Resume inverse rendering from its exact retained checkpoint',
 'material.fit_apply':'Apply an independently verified fitted parameter proposal as one scene transaction',
 'material.fit_verify':'Recompute material-fit evidence from retained native pixels and Jacobian',
 'library.capture':'Retain an immutable editable asset and its semantic roles, constraints and exact dependencies',
 'library.query':'Resolve typed asset applicability before ranking with complete positive/negative lookup identity',
 'library.list':'Read semantic asset records and actual reuse instances',
 'library.instantiate':'Create an independently editable asset instance with copied dependencies and provenance',
 'library.verify':'Verify immutable semantic asset metadata and retained dependency bytes',
 'library.resolve':'Resolve a typed reusable asset and measure any required supported adaptation before instantiation',
 'library.adapt':'Create an immutable asset successor using an independently qualified typed adaptation',
 'library.migrate':'Migrate an editable instance to an identified asset successor with revision and private-edit checks',
 'library.dependencies':'Read exact asset versions and the instances that depend on them',
 'session.mode':'Select authored editing, observer-only camera, or isolated ManualPlay input ownership',
 'session.input':'Apply actual observer or collision-checked player input without changing authored source',
 'session.state':'Read current view/Play owner and camera state',
 'session.snapshot':'Capture current owned observer/Play scene for native rendering',
 'space.generate':'Solve room geometry, adjacencies and functional portal openings from layout requirements',
 'space.from_floorplan':'Extract editable room/wall/opening structure from actual floorplan pixels and metric scale',
 'space.edit':'Apply a bounded relational layout edit and recompute affected geometry and connectivity',
 'space.validate':'Measure room/portal connectivity with actual collision geometry',
}

def dispatch(service,name,args):
    if name=='actor.extend_region':
        from .actor_region_extension import dispatch_extension
        return dispatch_extension(service,args)
    if name=='ink.observe':
        from .ink_observation import observe
        return observe(service,args)
    if name=='actor.smooth_surface':
        from .appearance_smoothing import dispatch_smoothing
        return dispatch_smoothing(service,args)
    if name=='actor.attach_surface':
        from .appearance_hair import dispatch_attachment
        return dispatch_attachment(service,args)
    if name in {'authoring.produce','authoring.resume'}:
        from .authoring_production import dispatch_production
        return dispatch_production(service,name,args)
    if name.startswith('authoring.'):
        from .authoring_session import dispatch_authoring
        return dispatch_authoring(service,name,args)
    if name in {'production.review_context','production.review_image','verification.repair_from_diagnosis'}:
        from .control_wiring import review_context,review_image,repair_from_diagnosis
        return {'production.review_context':review_context,'production.review_image':review_image,
                'verification.repair_from_diagnosis':repair_from_diagnosis}[name](service,args)
    if name=='verification.bind_scope':
        from .scope_wiring import dispatch_bind_scope
        return dispatch_bind_scope(service,args)
    if name in {'depth.reconstruct','media.speech_to_face','face.compose_body','space.create_world'}:
        from .producer_wiring import dispatch_producer_wiring
        return dispatch_producer_wiring(service,name,args)
    if name=='gpu.preview':
        from .gpu_preview import dispatch_preview
        return dispatch_preview(service,args)
    if name=='gpu.queue':
        from .gpu_queue import dispatch_queue
        return dispatch_queue(service,args)
    if name in {'media.project_3d','media.normalize_frames','media.vector_clip'}:
        from .media_projection import dispatch_projection
        return dispatch_projection(service,name,args)
    if name.startswith('production.'):
        if name in {'production.review_request','production.record_review','production.inspect_review'}:
            from .production_review import review_request,record_review,inspect_review
            return {'production.review_request':review_request,'production.record_review':record_review,
                    'production.inspect_review':inspect_review}[name](service.store,args)
        if name=='production.export_candidate':
            from .provenance import file_sha256
            from .store import digest
            kind=args.get('kind','glb')
            if kind not in {'glb','project'}:raise ValueError('Candidate kind must be glb or project')
            request={key:value for key,value in args.items() if key not in {'kind','path'}}
            suffix='.glb' if kind=='glb' else '.imaginery.zip'
            # Work products stay in owned history until the exact consumer-
            # checked bytes are published by workflow.publish.
            request['path']=str(service.store.project_dir/'history'/'production_candidates'/('candidate-'+digest(args)[:16]+suffix))
            request['candidate_only']=True
            result=service.call('export.glb' if kind=='glb' else 'project.bundle',request)
            path=Path(result['path']);receipt_path=str(path)+'.receipt.json'
            receipt=service.workflow._read_sealed(receipt_path)
            if file_sha256(path)!=receipt['sha256']:raise ValueError('Candidate differs from its native validation receipt')
            return {'status':'produced','delivery_state':'candidate','kind':kind,'path':str(path),
                'receipt_path':receipt_path,'sha256':receipt['sha256'],'bytes':receipt['bytes'],
                'scope':'Native validated working artifact; final goal acceptance and publication are still required'}
        from .production_check import inspect_project,inspect_export,inspect_portable,inspect_views
        function={'production.inspect_project':inspect_project,'production.inspect_export':inspect_export,
                  'production.inspect_portable':inspect_portable,'production.inspect_views':inspect_views}.get(name)
        if function is None:raise KeyError(name)
        return function(service.store,args)
    if name.startswith('verification.'):
        from .verification_loop import VerificationLoop
        controller=VerificationLoop(service)
        if name=='verification.create':
            goal=service.store.source.get('workflow',{}).get('goal',{})
            if goal.get('verification_loop'):
                raise ValueError('The active goal already owns a verification loop; resume or repair it')
            if goal.get('intent') and goal['intent']!=args['intent']:
                raise ValueError('Verification must retain the active original goal intent')
            state=controller.create(args)
            binding={'loop_id':state['loop_id'],'contract_hash':state['contract_hash']}
            service.call('workflow.configure',{'goal':{'intent':args['intent'],'verification_loop':binding}})
            return controller.status({'loop_id':state['loop_id']})
        if name=='verification.context':
            from .verification_context import replay_context
            state=controller.status(args)
            return replay_context(state['history_dir'])
        return {'verification.run':controller.run,
                'verification.status':controller.status,'verification.repair':controller.repair,
                'verification.history':controller.history,'verification.result':controller.result,
                'verification.read':controller.read,'verification.cancel':controller.cancel}[name](args)
    store=service.store
    if name in {'proof.assess','proof.revoke'}:
        from .proof_closure import ProofClosure
        collector=ProofClosure(store)
        return collector.assess(args) if name=='proof.assess' else collector.revoke(args)
    if name.startswith('diagnosis.'):
        from .diagnosis import Diagnosis
        driver=Diagnosis(service)
        return {'diagnosis.create':driver.create,'diagnosis.plan':driver.plan,
                'diagnosis.execute':driver.execute,'diagnosis.probe':driver.probe,
                'diagnosis.repair':driver.repair}[name](args)
    if name.startswith('gpu.'):
        from .gpu_deform import execute,probe
        root=Path(os.environ.get('IMAGINERY_ROOT',Path(__file__).resolve().parents[2]))
        if name=='gpu.raster':
            import uuid
            from .gpu_raster import execute as raster
            return raster(args,root,output_dir=store.project_dir/'history'/'gpu-raster'/uuid.uuid4().hex)
        if name=='gpu.devices':return probe(root)
        if name=='gpu.deform':
            import uuid
            return execute(args,root,output_dir=store.project_dir/'history'/'gpu-deformation'/uuid.uuid4().hex)
    if name=='runtime.resources':
        from .resource_pool import ResourcePool
        return ResourcePool().status()
    if name.startswith('session.'):
        return {'session.mode':service.session.set_mode,'session.input':service.session.input,'session.state':lambda a:service.session.state(),'session.snapshot':service.session.snapshot}[name](args)
    if name.startswith('space.'):
        from .space_tools import dispatch_space
        return dispatch_space(service,name,args)
    if name=='cps.status':return copy.deepcopy(store.source.get('workflow',{}).get('cps',{}))
    if name=='cps.specs':
        from .cps import gates
        return gates()
    if name.startswith(('capability.','factory.','task.')):
        from .capabilities import CapabilityRegistry,ToolFactory,TaskDriver
        if name in {'task.view','task.view_record','task.events','task.configure_host','task.continue','task.continuation_status','task.reconcile_continuation'}:
            from .task_continuation import TaskContinuation
            continuation=TaskContinuation(service)
            return {'task.view':continuation.view,'task.view_record':continuation.view_record,
                    'task.events':continuation.events,'task.configure_host':continuation.configure,
                    'task.continue':continuation.run,'task.continuation_status':continuation.status,
                    'task.reconcile_continuation':continuation.reconcile}[name](args)
        if name in {'capability.plan','capability.revalidate','task.discover','task.assess_goal'}:
            from .capability_planner import CapabilityPlanner,GoalPlanner
            if name=='capability.plan':return CapabilityPlanner(store).plan(args)
            if name=='capability.revalidate':return CapabilityPlanner(store).revalidate(args['plan'],args.get('facts'))
            if name=='task.discover':return GoalPlanner(store).discover(args)
            return GoalPlanner(store).assess(args['discovery'])
        if name=='capability.list':return CapabilityRegistry(store).list()
        if name=='capability.resolve':return CapabilityRegistry(store).resolve(args.get('need',args))
        if name in {'factory.configure_proposer','factory.propose','factory.proposal_status'}:
            from .tool_proposal import ToolProposal
            proposal=ToolProposal(service)
            return {'factory.configure_proposer':proposal.configure,'factory.propose':proposal.propose,
                    'factory.proposal_status':proposal.status}[name](args)
        if name in {'factory.synthesize','factory.synthesis_qualify','factory.synthesis_invoke'}:
            from .synthesis import SynthesisFactory
            factory=SynthesisFactory(store)
            return {'factory.synthesize':factory.synthesize,'factory.synthesis_qualify':factory.qualify,'factory.synthesis_invoke':factory.invoke}[name](args)
        if name=='factory.build':return ToolFactory(store).build(args)
        if name=='factory.invoke':
            r=CapabilityRegistry(store).resolve({'operation':args['provider_id']})
            if not r['provider'] or r['provider'].get('kind')!='factory':raise ValueError('Factory provider is not qualified')
            return ToolFactory(store).invoke(r['provider'],args['input'])
        d=TaskDriver(service)
        if name=='task.create':return d.create(args)
        if name=='task.run':
            from .control_wiring import run_task
            return run_task(service,args)
        if name=='task.status':return d.read(args['task_id'])
        if name=='task.cancel':return d.cancel(args['task_id'])
        if name=='task.retry':return d.retry(args)
    if name.startswith(('reference.','depth.','reconstruction.')):
        from .reference import dispatch_reference
        source=store.snapshot();result=dispatch_reference(name,args,source,store.project_dir)
        if result.get('source') is not None:
            commit=store.execute('source.replace',{'source':result['source'],'script':'native:'+name},source['revision'])
            return {**result.get('result',{}),'revision':commit['revision'],'effects':commit['effects']}
        return result.get('result',result)
    if name.startswith('convergence.'):
        from .convergence import ConvergenceRunner
        r=ConvergenceRunner(store,service.manager)
        if name=='convergence.run':return r.start(args,wait=args.get('wait',True))
        if name=='convergence.status':return r.status(args['run_id'])
        if name=='convergence.cancel':return r.cancel(args['run_id'])
        if name=='convergence.resume':return r.resume(args['run_id'],wait=args.get('wait',True),max_spp=args.get('max_spp'),max_seconds=args.get('max_seconds'))
    if name.startswith('recording.'):
        r=service.recording
        if name=='recording.start':return r.start(args)
        if name=='recording.stop':return r.stop(args.get('session_id'))
        if name=='recording.status':return r.status(args.get('session_id'))
        if name=='recording.verify':return r.verify(args['session_id'],required_provider=args.get('required_provider'),required_source_id=store.source['id'],minimum_revision=args.get('minimum_revision'))
    if name=='ncl.project_outcome':
        from .enginehost import EngineHost
        return EngineHost(store).project_outcome(args)
    if name.startswith('world.'):
        from .enginehost import EngineHost
        return EngineHost(store).dispatch(name,args)
    if name.startswith('actor.'):
        from .actors import dispatch_actor
        return dispatch_actor(service,name,args)
    if name.startswith('face.'):
        from .face_performance import dispatch_face_performance
        source=store.snapshot();result=dispatch_face_performance(name,args,source,store.project_dir)
        if result.get('source') is not None:
            commit=store.execute('source.replace',{'source':result['source'],'script':'native:'+name},source['revision'])
            return {**result.get('result',{}),'revision':commit['revision'],'effects':commit['effects']}
        return result.get('result',result)
    if name.startswith('media.'):
        if name in {'media.features','media.transcribe','media.forced_align'}:
            from .audio_analysis import dispatch_audio_analysis
            return dispatch_audio_analysis(service,name,args)
        from .media_tools import dispatch_media
        return dispatch_media(service,name,args)
    if name.startswith('library.'):
        from .semantic_assets import dispatch_library
        return dispatch_library(service,name,args)
    if name.startswith('material.fit'):
        from .inverse_material import MaterialFitter
        r=MaterialFitter(store,service.manager)
        if name=='material.fit':
            result=r.start(args,wait=args.get('wait',True))
            if args.get('wait',True) and args.get('apply',True) and result.get('status')=='converged':
                verified=r.verify(result['id'])
                if verified.get('passed'):
                    source=store.snapshot();proposal=r.proposal(result['id']);proposal['workflow']=copy.deepcopy(source.get('workflow',{}))
                    result['commit']=store.execute('source.replace',{'source':proposal,'script':'native:material.fit'},source['revision'])
                    result['evidence']=r.verify(result['id'])
            return result
        if name=='material.fit_status':return r.status(args['run_id'])
        if name=='material.fit_cancel':return r.cancel(args['run_id'])
        if name=='material.fit_resume':return r.resume(args['run_id'],wait=args.get('wait',True),max_evaluations=args.get('max_evaluations'),max_renders=args.get('max_renders'),max_seconds=args.get('max_seconds'))
        if name=='material.fit_verify':return r.verify(args['run_id'])
        if name=='material.fit_apply':
            evidence=r.verify(args['run_id'])
            if not evidence.get('passed'):raise ValueError('Fitted proposal does not satisfy measured acceptance')
            source=store.snapshot();proposal=r.proposal(args['run_id']);proposal['workflow']=copy.deepcopy(source.get('workflow',{}))
            commit=store.execute('source.replace',{'source':proposal,'script':'native:material.fit'},source['revision'])
            return {'commit':commit,'evidence':r.verify(args['run_id'])}
    if name.startswith('geometry.'):
        from .geometry_v050 import dispatch_geometry
        return dispatch_geometry(service,name,args)
    raise KeyError(name)
