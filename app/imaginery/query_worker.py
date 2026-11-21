"""Memory-isolated native geometry queries for retained rendered frames."""
from __future__ import annotations
import argparse,contextlib,json,os,subprocess,sys,time,uuid
from pathlib import Path
from .store import atomic_json
from .process_utils import process_group_options, terminate_process_tree


def run_native_query(request, project_dir, manager=None, timeout=180, cancel_event=None):
    project_dir=Path(project_dir).resolve()
    folder=project_dir/'query-jobs'/('query_'+uuid.uuid4().hex[:12]);folder.mkdir(parents=True)
    request=dict(request,project_dir=str(project_dir));atomic_json(folder/'request.json',request)
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(dict.fromkeys([str(Path(__file__).resolve().parents[1])]+[str(p) for p in sys.path if p]))
    context=manager.external_job() if manager is not None else contextlib.nullcontext()
    with context:
        if cancel_event is not None and cancel_event.is_set():raise RuntimeError('Native query cancelled')
        with (folder/'worker.log').open('w') as log:
            process=subprocess.Popen([sys.executable,'-m','imaginery.query_worker','--request',str(folder/'request.json'),'--result',str(folder/'result.json')],stdout=log,stderr=subprocess.STDOUT,env=env,**process_group_options())
            started=time.monotonic()
            try:
                while True:
                    if cancel_event is not None and cancel_event.is_set():raise RuntimeError('Native query cancelled')
                    if time.monotonic()-started>=timeout:raise TimeoutError('Native query exceeded '+str(timeout)+' seconds')
                    try:code=process.wait(timeout=.1);break
                    except subprocess.TimeoutExpired:pass
            except BaseException:
                if process.poll() is None:terminate_process_tree(process)
                raise
    if not (folder/'result.json').is_file():raise RuntimeError('Native query exited '+str(code)+': '+(folder/'worker.log').read_text()[-3000:])
    result=json.loads((folder/'result.json').read_text())
    if code!=0:raise RuntimeError('Native query exited '+str(code)+': '+result.get('error',(folder/'worker.log').read_text()[-3000:]))
    if not result.get('ok'):raise RuntimeError(result.get('error','Native query failed'))
    return result['result']


def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--request',required=True);parser.add_argument('--result',required=True);args=parser.parse_args(argv)
    try:
        request=json.loads(Path(args.request).read_text());snapshot=request.get('snapshot')
        if isinstance(snapshot,str):snapshot=json.loads(Path(snapshot).read_text())
        if request['operation']=='pick':
            from .renderer import pick
            result=pick(snapshot,request['project_dir'],request['x'],request['y'],request['width'],request['height'])
        else:raise ValueError('Unsupported native query '+str(request['operation']))
        atomic_json(args.result,{'ok':True,'result':result});return 0
    except Exception as exc:
        atomic_json(args.result,{'ok':False,'error':type(exc).__name__+': '+str(exc)});return 1
    finally:
        from .renderer import release_native_resources
        release_native_resources()

if __name__=='__main__':raise SystemExit(main())
