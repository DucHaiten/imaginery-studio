#!/usr/bin/env python3
"""Reproducible native film export through the installed Imaginery application."""
from __future__ import annotations
import argparse
import faulthandler
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--source', type=Path, help='Exact archived project snapshot, with assets resolved against --project.')
    parser.add_argument('--runtime-root', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--fps', type=float, required=True)
    parser.add_argument('--duration', type=lambda v: float(Fraction(v)), required=True)
    parser.add_argument('--start', type=lambda v: float(Fraction(v)), default=0)
    parser.add_argument('--spp', type=int, required=True)
    parser.add_argument('--shutter', type=lambda v: float(Fraction(v)))
    parser.add_argument('--temporal-samples', type=int, default=4)
    parser.add_argument('--warmup-frames', type=int, default=4)
    parser.add_argument('--threads', type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument('--tile-size', type=int, default=180)
    parser.add_argument('--batch-spp', type=int, default=32)
    parser.add_argument('--backend', default='mitsuba', choices=['mitsuba','luxcore'])
    parser.add_argument('--device', default='cpu')
    parser.add_argument('--reconstruction', default='r2', choices=['r2','oidn','off'])
    parser.add_argument('--r2-settings', type=Path)
    parser.add_argument('--retain-frames', default='0', help='Comma-separated encoded frame indices with raw radiance and geometry evidence.')
    parser.add_argument('--comparison-frames', default='', help='Comma-separated frame indices with same-sample raw and OIDN display controls.')
    parser.add_argument('--keep-comparison', action='store_true')
    parser.add_argument('--keep-linear', action='store_true')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--review-after', type=int, default=0,
                        help='Pause after this many completed frames until the .review-pause file is removed.')
    parser.add_argument('--render', action='store_true', help='Without this flag, print the plan only.')
    return parser.parse_args()


def bootstrap(args):
    app = Path(__file__).resolve().parents[1]
    runtime = (args.runtime_root or app).resolve()
    native = runtime/'runtime/lib'
    env = dict(os.environ)
    env.update(IMAGINERY_ROOT=str(runtime), IMAGINERY_RENDER_THREADS=str(args.threads),
               PYTHONNOUSERSITE='1', PYTHONUTF8='1')
    if sys.platform.startswith('linux') and str(native) not in env.get('LD_LIBRARY_PATH','').split(os.pathsep):
        env['LD_LIBRARY_PATH'] = str(native)
        os.execve(sys.executable, [sys.executable,'-I','-u',str(Path(__file__).resolve()),*sys.argv[1:]], env)
    os.environ.update(env)
    sys.path[:0] = [str(app/'app'),str(runtime/'runtime/python')]
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(runtime)
    return app, runtime


def main():
    args = arguments()
    app, runtime = bootstrap(args)
    from imaginery import __version__
    from imaginery.store import ProjectStore, atomic_json, digest
    from imaginery.video import export_video, _implementation_basis
    from imaginery.renderer import set_progress_callback, release_native_resources
    project = args.project.resolve()
    source_file = (args.source or project/'project.json').resolve()
    source = (json.loads(source_file.read_text(encoding='utf-8')) if args.source
              else ProjectStore.open(project).snapshot())
    output = args.output.resolve()
    frame_dir = output.parent/(output.stem+'-frames')
    source_hash = hashlib.sha256(source_file.read_bytes()).hexdigest()
    settings = dict(width=args.width,height=args.height,fps=args.fps,duration=args.duration,
                    start=args.start,spp=args.spp,temporal_samples=args.temporal_samples,
                    warmup_frames=args.warmup_frames,tile_size=args.tile_size,batch_spp=args.batch_spp,
                    backend=args.backend,device=args.device,reconstruction=args.reconstruction,
                    keep_comparison=args.keep_comparison,keep_linear=args.keep_linear,resume=args.resume,
                    retain_frames=[int(x) for x in args.retain_frames.split(',') if x.strip()],
                    comparison_frames=[int(x) for x in args.comparison_frames.split(',') if x.strip()],encoder_crf=16)
    if args.shutter is not None: settings['shutter'] = args.shutter
    if args.r2_settings: settings['r2'] = json.loads(args.r2_settings.read_text(encoding='utf-8'))
    state = dict(status='planned',application_version=__version__,app=str(app),runtime=str(runtime),
                 project=str(project),source=str(source_file),source_revision=source['revision'],
                 source_hash=digest(source),source_file_sha256=source_hash,settings=settings,
                 implementation=_implementation_basis(),output=str(output),threads=args.threads,
                 frame_count=round(args.fps*args.duration),completed_frames=0)
    if not args.render:
        print(json.dumps(state,indent=2,ensure_ascii=False));return 0
    if (output.exists() or frame_dir.exists()) and not args.resume:
        raise FileExistsError('Use a new output path or explicitly --resume the matching export.')
    output.parent.mkdir(parents=True,exist_ok=True)
    cancel = output.with_suffix('.cancel')
    if args.resume: cancel.unlink(missing_ok=True)
    state_path = output.with_suffix('.production.json')
    atomic_json(output.with_suffix('.source.json'),source)
    started = time.monotonic()
    state.update(status='rendering',pid=os.getpid(),started_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
    atomic_json(state_path,state)
    with output.with_suffix('.events.jsonl').open('a',encoding='utf-8',buffering=1) as events, \
         output.with_suffix('.native-fault.log').open('a',encoding='utf-8') as faults:
        faulthandler.enable(file=faults,all_threads=True)
        last_native = [0.0]
        def emit(kind, **values):
            text = json.dumps(dict(event=kind,elapsed_seconds=round(time.monotonic()-started,3),**values),ensure_ascii=False,allow_nan=False)
            events.write(text+'\n');print(text,flush=True)
        def native(event):
            now = time.monotonic()
            if now-last_native[0]>=15 or event.get('event')=='render_completed':
                last_native[0]=now
                emit('native',native_event=event.get('event'),
                     **{k:event[k] for k in ('fraction','render_seconds','peak_rss_bytes') if k in event})
        def progress(event):
            phase=event['phase']
            if phase=='video':state['completed_frames']=event['completed']
            state.update(elapsed_seconds=time.monotonic()-started,phase=phase)
            atomic_json(state_path,state)
            emit('progress',**event)
            if phase=='video' and event['completed']==args.review_after:
                pause=output.with_suffix('.review-pause')
                pause.write_text('Native frames and matching R2 checkpoint are ready for review.\n',encoding='utf-8')
                state['status']='awaiting_review';atomic_json(state_path,state)
                emit('review_pause',completed=event['completed'],path=str(pause))
                while pause.exists() and not cancel.exists():time.sleep(.5)
                state['status']='rendering';atomic_json(state_path,state)
                emit('review_finished',cancelled=cancel.exists())
        def stop(signum, frame):
            cancel.touch(exist_ok=True);emit('cancel_requested',signal=signum)
        signal.signal(signal.SIGINT,stop)
        signal.signal(signal.SIGTERM,stop)
        set_progress_callback(native)
        try:
            emit('export_started',source_hash=state['source_hash'],settings=settings)
            result=export_video(source,project,output,settings,cancel_path=cancel,progress=progress)
            state.update(status=result['status'],completed_frames=result['completed_frames'],
                         elapsed_seconds=time.monotonic()-started,sha256=result.get('sha256'),
                         source_unchanged=hashlib.sha256(source_file.read_bytes()).hexdigest()==source_hash)
            atomic_json(state_path,state)
            emit('export_finished',status=result['status'],completed_frames=result['completed_frames'],sha256=result.get('sha256'))
            return 0 if result['status']=='completed' else 2
        except Exception as exc:
            state.update(status='failed',error=repr(exc),elapsed_seconds=time.monotonic()-started)
            atomic_json(state_path,state);emit('export_failed',error=repr(exc));raise
        finally:
            set_progress_callback(None)
            try:release_native_resources()
            finally:faulthandler.disable()


if __name__=='__main__':raise SystemExit(main())
