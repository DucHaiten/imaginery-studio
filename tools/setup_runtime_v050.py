#!/usr/bin/env python3
"""Rebuild the v0.5 Linux runtime from exact pins and retained native sources."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import venv

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--environment',type=Path,default=ROOT.parent/'imaginery_build_env_v050')
    parser.add_argument('--wheelhouse',type=Path);parser.add_argument('--skip-existing-native-build',action='store_true')
    parser.add_argument('--asset-archive',type=Path,help='Verified v0.2 full ZIP or split ZIP base path for exact offline source recovery')
    args=parser.parse_args()
    if sys.platform!='linux' or sys.version_info[:2]!=(3,12):raise RuntimeError('Use a 64-bit Linux CPython3.12 to build this Linux runtime')
    environment=args.environment.resolve()
    if not (environment/'bin/python').is_file():venv.EnvBuilder(with_pip=True,system_site_packages=False,symlinks=False).create(environment)
    python=environment/'bin/python';env={**os.environ,'CC':'gcc','CXX':'g++','CMAKE_BUILD_PARALLEL_LEVEL':'2'}
    env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
    pins=[line for line in (ROOT/'requirements-runtime-v050.lock').read_text().splitlines() if line and not line.startswith('#')]
    source_names={'pybullet','pyworld'}
    binary=[line for line in pins if line.split('==')[0].lower() not in source_names]
    source=[line for line in pins if line.split('==')[0].lower() in source_names]
    options=['--no-index','--find-links',str(args.wheelhouse.resolve())] if args.wheelhouse else []
    log=ROOT/'evidence/runtime_v050/bootstrap.log';log.parent.mkdir(parents=True,exist_ok=True)
    commands=[]
    def run(argv):
        commands.append([str(value) for value in argv]);print('Running '+str(argv[2] if len(argv)>2 else argv[0]),flush=True)
        with log.open('a') as stream:subprocess.run(argv,check=True,env=env,stdout=stream,stderr=subprocess.STDOUT)
    with tempfile.TemporaryDirectory(prefix='imaginery-runtime-pins-') as directory:
        requirements=Path(directory)/'binary.lock';requirements.write_text('\n'.join(binary)+'\n')
        run([str(python),'-m','pip','install','--only-binary=:all:','--no-deps',*options,'-r',str(requirements)])
        # Both source builds were exercised with gcc/g++ and two build workers.
        run([str(python),'-m','pip','install','--no-deps',*options,*source])
    run([str(python),str(ROOT/'tools/fetch_models_v050.py')])
    if args.asset_archive:
        run([str(python),str(ROOT/'tools/prepare_windows_update_base.py'),'--library-only',
             '--archive',str(args.asset_archive.resolve()),'--destination',str(ROOT)])
    run([str(python),str(ROOT/'tools/fetch_asset_library.py'),'--root',str(ROOT),
         '--report',str(log.parent/'bootstrap-assets.json')])
    run([str(python),str(ROOT/'tools/build_runtime_v050.py')])
    if not args.skip_existing_native_build:
        run([str(python),str(ROOT/'tools/build_native_curve_portable.py'),'--package-root',str(ROOT),
             '--build-dir',str(environment/'native-curve-build')])
        run([str(python),str(ROOT/'tools/build_r2_filter.py')])
    run([str(python),str(ROOT/'tools/build_runtime_v050.py'),'--refresh-manifest'])
    (log.parent/'bootstrap.json').write_text(json.dumps({'status':'built','commands':commands,'compiler':{'CC':'gcc','CXX':'g++','CMAKE_BUILD_PARALLEL_LEVEL':'2'},
        'requirements':'requirements-runtime-v050.lock','models_verified':True,'offline_assets_verified':True,
        'native_payloads_built':not args.skip_existing_native_build},indent=2))


if __name__=='__main__':main()
