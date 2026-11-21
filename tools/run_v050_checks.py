#!/usr/bin/env python3
"""Run real native/model/media operations and tests using only a packaged runtime."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


def main():
    # Bind sibling verification helpers explicitly even when the bundled
    # interpreter is launched with -I and omits the script directory.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--source-commit')
    parser.add_argument('--source-overlays',type=Path,
                        help='Explicit input deltas from a base commit; such a run cannot qualify a release')
    args=parser.parse_args();root=args.root.resolve();out=args.output.resolve()
    if out.exists():raise FileExistsError('Use a new validation directory')
    out.mkdir(parents=True)
    python=root/('runtime/cpython/python.exe' if sys.platform=='win32' else 'runtime/cpython/bin/python3.12')
    env=dict(os.environ,IMAGINERY_ROOT=str(root),PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',
             QT_QPA_PLATFORM='offscreen',IMAGINERY_RENDER_THREADS='2',HF_HUB_OFFLINE='1',
             TRANSFORMERS_OFFLINE='1',HF_DATASETS_OFFLINE='1',PYTHONUNBUFFERED='1',
             ORT_DISABLE_TELEMETRY='1',
             IMAGINERY_UI_EVIDENCE=str(out/'ui'))
    for name in ('PYTHONPATH','PYTHONHOME','VIRTUAL_ENV'):env.pop(name,None)
    if sys.platform.startswith('linux'):
        env['LD_LIBRARY_PATH']=str(root/'runtime/lib')+os.pathsep+str(root/'runtime/cpython/lib')
    report={'status':'running','version':'0.5.0','started_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'checks':[],'gpu_hardware_revalidated':False,'source_commit':args.source_commit}
    started=time.monotonic()
    def execute(command,label,extra=None,timeout=2400):
        current=dict(env,**(extra or {}))
        print(json.dumps({'name':label,'status':'running'}),flush=True)
        stdout_path=out/(label+'.stdout.txt');stop=threading.Event()
        def relay():
            with stdout_path.open(encoding='utf-8',errors='replace') as stream:
                while True:
                    line=stream.readline()
                    if line:print('['+label+'] '+line,end='',flush=True)
                    elif stop.is_set():break
                    else:stop.wait(.25)
        with stdout_path.open('w',encoding='utf-8') as stdout,(out/(label+'.stderr.txt')).open('w',encoding='utf-8') as stderr:
            reporter=threading.Thread(target=relay,daemon=True);reporter.start()
            try:
                process=subprocess.run(list(map(str,command)),cwd=root,env=current,stdout=stdout,stderr=stderr,timeout=timeout)
            finally:
                stop.set();reporter.join(timeout=5)
        record={'name':label,'exit_code':process.returncode,'status':'passed' if process.returncode==0 else 'failed'}
        report['checks'].append(record);print(json.dumps(record),flush=True)
        if process.returncode:
            print((out/(label+'.stdout.txt')).read_text(encoding='utf-8',errors='replace')[-20000:],flush=True)
            print((out/(label+'.stderr.txt')).read_text(encoding='utf-8',errors='replace')[-20000:],flush=True)
            raise RuntimeError(label+' failed with exit code '+str(process.returncode))
    bootstrap=('import sys,os;from pathlib import Path;root=Path(sys.argv[1]);'
               'sys.path[:0]=[str(root/"app"),str(root/"runtime/python")];'
               'from imaginery.runtime_paths import configure_runtime;configure_runtime(root);'
               'import pytest\n'
               'try:\n    result=pytest.main(sys.argv[2:])\n'
               'finally:\n    from imaginery.renderer import release_native_resources\n    release_native_resources()\n'
               'raise SystemExit(result)')
    try:
        from package_v050 import verify_runtime, qualification_identity
        from verify_owned_native import verify_owned_native
        if args.source_overlays:
            overlay=json.loads(args.source_overlays.read_text(encoding='utf-8'))
            if overlay.get('base_commit')!=args.source_commit:
                raise RuntimeError('Source overlay base differs from the declared source commit')
            for entry in overlay['files']:
                path=(root/entry['path']).resolve()
                if (not path.is_relative_to(root) or not path.is_file()
                        or hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']):
                    raise RuntimeError('Source overlay bytes differ from their declared identity: '+entry['path'])
            report['source_overlays']=overlay
            report['source_commit_role']='base_with_declared_overlays'
        else:
            report['source_commit_role']='exact_source'
        # A tracked receipt without its compiled library is not a native
        # stage. Fail before expensive model/render work, without rebuilding
        # or mutating any payload while its qualification is in progress.
        report['owned_native_before']=verify_owned_native(root)
        report['runtime_before']=verify_runtime(root)
        report['identity_before']=qualification_identity(root)
        execute([python,'-I','-B','-X','utf8',root/'tools/verify_runtime_v050.py','--root',root,'--output',out/'native-model-media'],
                'native-model-media',timeout=600)
        targeted=['test_temporal.py','test_motion_guides.py','test_video_r2.py','test_opaque_directional.py']
        for index in range(5):
            label='native-lifecycle-'+str(index+1)
            # Cold, warm, warm, cold, cold retain the existing Windows release gate.
            cache=out/('kernel-cache-shared' if index<3 else label+'-kernel-cache')
            execute([python,'-I','-B','-X','utf8','-c',bootstrap,root,
                     *[str(root/'tests'/name) for name in targeted],'-vv','--junitxml='+str(out/(label+'.xml'))],
                    label,{'DRJIT_CACHE_DIR':str(cache)})
        execute([python,'-I','-B','-X','utf8','-c',bootstrap,root,root/'tests','-q',
                 '--junitxml='+str(out/'all-tests.xml')],'all-tests',{'DRJIT_CACHE_DIR':str(out/'all-tests-kernel-cache')},timeout=3600)
        report['runtime_after']=verify_runtime(root)
        report['owned_native_after']=verify_owned_native(root)
        report['identity_after']=qualification_identity(root)
        if report['identity_after'] != report['identity_before']:
            raise RuntimeError('Application inputs changed while qualification was running')
        report['status']='passed'
    except Exception as error:
        report['status']='failed';report['error']=str(error);raise
    finally:
        report['elapsed_seconds']=time.monotonic()-started
        (out/'VALIDATION.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':main()
