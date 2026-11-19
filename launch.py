#!/usr/bin/env python3
"""Launch the native studio from either a Linux or Windows portable bundle."""
from __future__ import annotations
import os,sys
from pathlib import Path
root=Path(__file__).resolve().parent
native=root/'runtime/lib'
# ELF dependency search paths are read when the process starts. Re-exec once
# when this script is invoked directly instead of through run-studio.sh.
if __name__=='__main__' and sys.platform.startswith('linux') and native.is_dir() and str(native) not in os.environ.get('LD_LIBRARY_PATH','').split(os.pathsep):
    env=dict(os.environ);env['LD_LIBRARY_PATH']=str(native)+(os.pathsep+env['LD_LIBRARY_PATH'] if env.get('LD_LIBRARY_PATH') else '')
    os.execve(sys.executable,[sys.executable]+sys.orig_argv[1:],env)
sys.path.insert(0,str(root/'runtime/python'))
sys.path.insert(0,str(root/'app'))
os.environ['IMAGINERY_ROOT']=str(root)
from imaginery.runtime_paths import configure_runtime
configure_runtime(root)
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--cli':
        sys.argv.pop(1)
        from imaginery.cli import main
    else:
        from imaginery.ui import main
    try:
        raise SystemExit(main())
    finally:
        from imaginery.renderer import release_native_resources
        release_native_resources()
