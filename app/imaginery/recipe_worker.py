"""Execute an explicitly requested Python recipe, then atomically commit source.

Recipes are local user-authored Python programs, not a restricted language or
a security sandbox. They run only on an explicit Run action, never on import.
"""
from __future__ import annotations
import argparse,contextlib,copy,hashlib,json,sys,time
from pathlib import Path
from .store import ProjectStore,atomic_json
from .scene_builder import Builder

def execute_recipe(project_dir,script,expected_revision=None,cancel_path=None):
    started=time.perf_counter();store=ProjectStore.open(project_dir);script=Path(script)
    if not script.is_absolute():script=store.project_dir/script
    script=script.resolve()
    if not script.is_file() or script.suffix.lower()!='.py':raise ValueError('Recipe must be an existing Python file')
    if cancel_path and Path(cancel_path).exists():return {'ok':False,'status':'cancelled','revision':store.source['revision']}
    before=store.snapshot();expected=before['revision'] if expected_revision is None else expected_revision
    recipe_id=script.stem;previous=next((r for r in before.get('recipes',[]) if r['id']==recipe_id),{})
    owned=set(previous.get('output_entity_ids',[]));owned_lights=set(previous.get('output_light_ids',[]));manual={}
    original_generated=previous.get('generated_entity_state',{})
    for entity in before['entities']:
        if entity['id'] in original_generated:
            generated=original_generated[entity['id']];patch={k:copy.deepcopy(entity.get(k)) for k in ['position','rotation','scale','material','visible','parent'] if entity.get(k)!=generated.get(k)}
            if patch:manual[entity['id']]=patch
    contents=script.read_bytes();sha=hashlib.sha256(contents).hexdigest();archive=store.project_dir/'recipes/history'/(sha+'.py');archive.parent.mkdir(parents=True,exist_ok=True)
    if not archive.exists():archive.write_bytes(contents)
    context=Builder(before['name'],store.project_dir,before['seed']);context.source=copy.deepcopy(before)
    context.source['entities']=[e for e in context.source['entities'] if e['id'] not in owned]
    context.source['lights']=[l for l in context.source['lights'] if l['id'] not in owned_lights]
    existing_entities={e['id'] for e in context.source['entities']};existing_lights={l['id'] for l in context.source['lights']}
    def finish_disabled():raise RuntimeError('A recipe returns after build(scene); the studio commits it atomically. Do not call finish().')
    context.finish=finish_disabled
    with contextlib.redirect_stdout(sys.stderr):
        namespace={'__file__':str(script),'__name__':'imaginery_user_recipe'}
        exec(compile(contents,str(script),'exec'),namespace)
        build=namespace.get('build')
        if not callable(build):raise ValueError('Recipe must define build(scene)')
        build(context)
    if cancel_path and Path(cancel_path).exists():return {'ok':False,'status':'cancelled','revision':before['revision'],'elapsed_seconds':time.perf_counter()-started}
    outputs=[e['id'] for e in context.source['entities'] if e['id'] not in existing_entities];light_outputs=[l['id'] for l in context.source['lights'] if l['id'] not in existing_lights]
    generated={e['id']:{k:copy.deepcopy(e.get(k)) for k in ['position','rotation','scale','material','visible','parent']} for e in context.source['entities'] if e['id'] in outputs}
    for entity in context.source['entities']:
        if entity['id'] in manual:entity.update(manual[entity['id']])
    record={'id':recipe_id,'name':script.name,'path':str(archive.relative_to(store.project_dir)),'working_path':str(script.relative_to(store.project_dir)) if script.is_relative_to(store.project_dir) else script.name,'sha256':sha,'language':'python','entrypoint':'build(scene)','output_entity_ids':outputs,'output_light_ids':light_outputs,'generated_entity_state':generated,'preserved_manual_overrides':manual}
    context.source.setdefault('recipes',[]);context.source['recipes']=[r for r in context.source['recipes'] if r['id']!=record['id']]+[record]
    result=store.execute('source.replace',{'source':context.source,'script':record['path']},expected_revision=expected)
    result.update(path=record['path'],elapsed_seconds=time.perf_counter()-started,status='completed');return result

def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--project',required=True);parser.add_argument('--script',required=True);parser.add_argument('--expected-revision',type=int);parser.add_argument('--cancel-path');args=parser.parse_args(argv)
    try:
        result=execute_recipe(args.project,args.script,args.expected_revision,args.cancel_path);print(json.dumps(result,ensure_ascii=False));return 2 if result.get('status')=='cancelled' else 0
    except Exception as exc:print(json.dumps({'ok':False,'status':'failed','error':type(exc).__name__,'message':str(exc)},ensure_ascii=False));return 1
    finally:
        from .renderer import release_native_resources
        release_native_resources()

if __name__=='__main__':raise SystemExit(main())
