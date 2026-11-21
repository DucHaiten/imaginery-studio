"""Shared v0.5 service operations; UI, CLI and MCP use the same producers."""
from __future__ import annotations
import copy
import os
from pathlib import Path

TOOLS={
 'runtime.resources':'Read cross-process CPU/RAM/VRAM reservations, queued admission and measured resident ownership',
 'gpu.devices':'Read actual Direct3D12 adapters and distinguish physical devices from software adapters',
 'gpu.deform':'Execute all-influence morph and skin deformation, seam-aware normal gather and fenced readback on an explicit Direct3D12 substrate',
 'gpu.raster':'Render owned indexed triangles, typed materials and complete bounded transparency on an explicitly selected Direct3D12 substrate',
 'cps.status':'Read the persisted CPS semantic state, records, gates and current assurance',
 'cps.specs':'Read the exact canonical CPS gate specifications enforced by the kernel',
 'capability.list':'Enumerate installed implementation bodies, domains and actual reuse states',
 'capability.resolve':'Resolve a typed need against compatibility and implementation evidence',
 'capability.plan':'Compose admitted providers from typed facts and goals; compile missing structured needs into finite tool specifications, synthesize and independently qualify actual bodies',
 'capability.revalidate':'Recheck exact provider bytes, owned facts and positive or empty lookup membership before dispatch',
 'factory.build':'Build and execute a reusable Python tool against distinct measured qualification inputs',
 'factory.invoke':'Execute a qualified tool through the ordinary route and record independent reuse',
 'factory.synthesize':'Enumerate typed finite program bodies from public examples and seal the candidate before independent validation',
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
 'proof.assess':'Recheck exact immutable execution occurrences and their consumed support against current requirements',
 'proof.revoke':'Revoke an identified execution occurrence and report the exact transitive consumed-support closure',
 'diagnosis.create':'Bind exact retained source, ambiguous contributors and the complete original observation contract',
 'diagnosis.plan':'Choose a finite affordable intervention by uncertainty-enclosed minimax discrimination',
 'diagnosis.execute':'Run the chosen private source intervention in an independent native process and retain remaining hypotheses',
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
 'actor.rig':'Generate a skeleton from mesh geometry and declared anatomical/generic requirements',
 'actor.skin':'Compute and normalize skinning weights for an actual mesh and skeleton',
 'actor.pose':'Evaluate forward kinematics and deform mesh in the declared rest frame',
 'actor.ik':'Solve inverse kinematics and independently measure achieved targets and joint limits',
 'actor.retarget':'Retarget source joint motion into an independently defined target skeleton',
 'actor.gait':'Generate contact-aware motion from an actual path and support geometry',
 'actor.gait_from_world':'Drive articulated gait from signed accepted native root motion and moving-support readback',
 'actor.motion_from_video':'Recover a target rig motion clip from actual video pixels and source PTS',
 'face.build_rig':'Bind target facial landmarks and protected neck/clothing to a reusable deformation rig',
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
    store=service.store
    if name in {'proof.assess','proof.revoke'}:
        from .proof_closure import ProofClosure
        collector=ProofClosure(store)
        return collector.assess(args) if name=='proof.assess' else collector.revoke(args)
    if name.startswith('diagnosis.'):
        from .diagnosis import Diagnosis
        driver=Diagnosis(service)
        return {'diagnosis.create':driver.create,'diagnosis.plan':driver.plan,
                'diagnosis.execute':driver.execute,'diagnosis.repair':driver.repair}[name](args)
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
        if name in {'task.view','task.view_record','task.events','task.configure_host','task.continue','task.continuation_status'}:
            from .task_continuation import TaskContinuation
            continuation=TaskContinuation(service)
            return {'task.view':continuation.view,'task.view_record':continuation.view_record,
                    'task.events':continuation.events,'task.configure_host':continuation.configure,
                    'task.continue':continuation.run,'task.continuation_status':continuation.status}[name](args)
        if name in {'capability.plan','capability.revalidate','task.discover','task.assess_goal'}:
            from .capability_planner import CapabilityPlanner,GoalPlanner
            if name=='capability.plan':return CapabilityPlanner(store).plan(args)
            if name=='capability.revalidate':return CapabilityPlanner(store).revalidate(args['plan'],args.get('facts'))
            if name=='task.discover':return GoalPlanner(store).discover(args)
            return GoalPlanner(store).assess(args['discovery'])
        if name=='capability.list':return CapabilityRegistry(store).list()
        if name=='capability.resolve':return CapabilityRegistry(store).resolve(args.get('need',args))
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
        if name=='task.run':return d.run(args)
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
