"""Human and agent CLI. JSON arguments can be read from a file or stdin."""
from __future__ import annotations
import argparse,json,sys,os
from pathlib import Path
from .store import ProjectStore
from .service import StudioService,serve_mcp

def main(argv=None):
    parser=argparse.ArgumentParser(prog='imaginery',description='Imaginery native CPU/GPU studio and agent interface')
    parser.add_argument('--project',default=os.environ.get('IMAGINERY_DEFAULT_PROJECT',str(Path(os.environ.get('IMAGINERY_ROOT',Path(__file__).resolve().parents[2]))/'projects'/'01_hallway')))
    sub=parser.add_subparsers(dest='action',required=True)
    create=sub.add_parser('create');create.add_argument('--name',default='New scene');create.add_argument('--preset')
    sub.add_parser('state');sub.add_parser('capabilities');sub.add_parser('serve-mcp');sub.add_parser('devices')
    command=sub.add_parser('command');command.add_argument('name');command.add_argument('--args',default='{}');command.add_argument('--file')
    render=sub.add_parser('render');render.add_argument('--width',type=int);render.add_argument('--height',type=int);render.add_argument('--spp',type=int);render.add_argument('--denoise',action=argparse.BooleanOptionalAction,default=None)
    render.add_argument('--backend',choices=['auto','mitsuba','luxcore']);render.add_argument('--device',help='auto, cpu, gpu, cuda[:index], opencl[:index]')
    pick=sub.add_parser('pick');pick.add_argument('x',type=float);pick.add_argument('y',type=float);pick.add_argument('--job-id',default='latest')
    export=sub.add_parser('export');export.add_argument('format',choices=['glb','project','video']);export.add_argument('path');export.add_argument('--settings',default='{}')
    args=parser.parse_args(argv)
    service=None
    try:
        if args.action=='devices':
            from .devices import device_report
            result=device_report(refresh=True)
        elif args.action=='create':
            if args.preset:
                from .recipes import create_preset
                store=create_preset(args.preset,args.project)
            else:store=ProjectStore.create(args.project,args.name)
            result=store.save()
        else:
            service=StudioService(ProjectStore.open(args.project))
            if args.action=='serve-mcp':serve_mcp(service);return 0
            if args.action=='state':result=service.call('scene.read')
            elif args.action=='capabilities':result=service.call('studio.capabilities')
            elif args.action=='command':
                data=json.loads(Path(args.file).read_text(encoding='utf-8') if args.file and args.file!='-' else sys.stdin.read() if args.file=='-' else args.args)
                result=service.call(args.name,data)
            elif args.action=='render':
                settings={key:getattr(args,key) for key in ('width','height','spp','denoise','backend','device') if getattr(args,key) is not None}
                result=service.call('render.start',{'wait':True,'timeout':7200,'settings':settings})
            elif args.action=='pick':result=service.call('frame.pick',{'x':args.x,'y':args.y,'job_id':args.job_id})
            elif args.action=='export':result=service.call({'glb':'export.glb','project':'project.bundle','video':'export.video'}[args.format],{'path':args.path,'settings':json.loads(args.settings),'wait':True})
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
        from .operation_status import result_exit_code,is_query
        if args.action in {'state','capabilities','devices','pick'} or args.action=='command' and is_query(args.name):return 0
        return result_exit_code(result,allow_pending=not (args.action=='command' and args.name in {'task.run','verification.run','authoring.produce','authoring.resume'}))
    except Exception as exc:
        print(json.dumps({'error':type(exc).__name__,'message':str(exc)},ensure_ascii=False),file=sys.stderr);return 1
    finally:
        try:
            if service is not None:service.manager.close()
        finally:
            from .renderer import release_native_resources
            release_native_resources()

if __name__=='__main__':raise SystemExit(main())
