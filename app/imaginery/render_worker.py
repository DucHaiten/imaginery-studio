"""Isolated native renderer worker. Events are newline-delimited JSON."""
from __future__ import annotations

import argparse
import faulthandler
import json
import sys
import traceback
import os
from pathlib import Path

faulthandler.enable(file=sys.stderr,all_threads=True)

from .renderer import render_snapshot, set_progress_callback, release_native_resources


def emit(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


def render_request(request):
    try:
        snapshot=json.loads(Path(request['snapshot']).read_text(encoding='utf-8'))
        settings=json.loads(Path(request['settings']).read_text(encoding='utf-8')) if request.get('settings') else None
        result=render_snapshot(snapshot,request['project_dir'],request['output_dir'],settings,request.get('cancel_path'))
        return result
    except Exception as exc:
        emit({'event':'error','error':type(exc).__name__,'message':str(exc)})
        traceback.print_exc(file=sys.stderr)
        return {'status':'failed','error':str(exc),'error_type':type(exc).__name__}

def _run(argv=None):
    parser = argparse.ArgumentParser(description="Imaginery native CPU/GPU render worker")
    parser.add_argument("--serve", action='store_true')
    parser.add_argument("--snapshot")
    parser.add_argument("--project-dir")
    parser.add_argument("--output-dir")
    parser.add_argument("--settings")
    parser.add_argument("--cancel-path")
    args = parser.parse_args(argv)
    set_progress_callback(emit)
    if args.serve:
        for line in sys.stdin:
            try:request=json.loads(line)
            except ValueError as exc:emit({'event':'result','result':{'status':'failed','error':str(exc)}});continue
            result=render_request(request)
            emit({'event':'result','job_id':request.get('job_id'),'worker_pid':os.getpid(),'result':result})
        return 0
    if not all([args.snapshot,args.project_dir,args.output_dir]):parser.error('--snapshot, --project-dir and --output-dir are required without --serve')
    result=render_request(vars(args));emit({'event':'result','result':result})
    return 2 if result['status']=='cancelled' else 1 if result['status']=='failed' else 0


def main(argv=None):
    try:
        return _run(argv)
    finally:
        set_progress_callback(None)
        release_native_resources()


if __name__ == "__main__":
    raise SystemExit(main())
