#!/usr/bin/env python3
"""Run real desktop or temporal-video checks with only the bundled runtime."""
from pathlib import Path
import argparse,json,os,subprocess,time

ROOT=Path(__file__).resolve().parents[1]

def main():
    parser=argparse.ArgumentParser();parser.add_argument('group',choices=['ui','ui-inspector','ui-isolation','video']);args=parser.parse_args()
    env={k:v for k,v in os.environ.items() if not k.startswith(('PYTHON','IMAGINERY','QT_','DRJIT_')) and k!='LD_LIBRARY_PATH'}
    env.update(LD_LIBRARY_PATH=str(ROOT/'runtime/lib'),QT_QPA_PLATFORM='offscreen',IMAGINERY_RENDER_THREADS='2',PATH=str(ROOT/'runtime/bin')+':/usr/bin:/bin')
    bootstrap="import runpy,sys;runpy.run_path('launch.py',run_name='runtime_bootstrap');sys.path.insert(0,'tests');"
    if args.group=='ui':
        code=bootstrap+"import unittest;unittest.main(module='test_ui',argv=['test_ui'],verbosity=2)"
        details={'test_module':'test_ui','test_count':6,'reports':['qtest-report.json','asset-ui-report.json','clip-ui-report.json','recipe-ui-report.json','inspector-ui-report.json','project-isolation-ui-report.json'],'persistent_worker':True,'exports_reserve_native_memory_slot':True}
    elif args.group=='ui-inspector':
        code=bootstrap+"import unittest;unittest.main(module='test_ui',argv=['test_ui','NativeStudioUITests.test_large_parameter_preview_and_camera_profile_defaults'],verbosity=2)"
        details={'test_module':'test_ui','test_count':1,'reports':['inspector-ui-report.json'],'scope':'Large parameter editor and camera profile selection; no native render'}
    elif args.group=='ui-isolation':
        code=bootstrap+"import unittest;unittest.main(module='test_ui',argv=['test_ui','NativeStudioUITests.test_project_switch_isolates_jobs_and_retained_pick'],verbosity=2)"
        details={'test_module':'test_ui','test_count':1,'reports':['project-isolation-ui-report.json'],'scope':'QTest project switching, job list and pixel-pick isolation; no native render'}
    else:
        code=bootstrap+"import pytest;raise SystemExit(pytest.main(['tests/test_video.py','-q','--basetemp','evidence/video/runtime-pytest']))"
        details={'test_module':'test_video','test_count':1,'retained_test_outputs':'evidence/video/runtime-pytest'}
    out=ROOT/'evidence'/('ui' if args.group.startswith('ui-') else args.group);out.mkdir(parents=True,exist_ok=True);prefix={'ui-inspector':'inspector-suite','ui-isolation':'project-isolation-suite'}.get(args.group,'suite')
    start=time.monotonic();process=subprocess.run([str(ROOT/'runtime/cpython/bin/python3.12'),'-I','-c',code],env=env,cwd=ROOT,text=True,capture_output=True)
    (out/(prefix+'.stdout.txt')).write_text(process.stdout);(out/(prefix+'.stderr.txt')).write_text(process.stderr)
    report={'status':'passed' if process.returncode==0 else 'failed','exit_code':process.returncode,'elapsed_seconds':time.monotonic()-start,'python':str(ROOT/'runtime/cpython/bin/python3.12'),'isolated_python':True,'initial_pythonpath':None,'qt_platform':'offscreen',**details}
    (out/(prefix+'.json')).write_text(json.dumps(report,indent=2));print(process.stdout);print(process.stderr);print(json.dumps(report,indent=2));raise SystemExit(process.returncode)

if __name__=='__main__':main()
