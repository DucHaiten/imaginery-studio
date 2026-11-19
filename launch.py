#!/usr/bin/env python3
"""Native studio launcher. Application dependencies resolve inside this folder."""
import os,sys
from pathlib import Path
root=Path(__file__).resolve().parent
native=root/'runtime/lib'
# ELF dependency search paths are read when the process starts. Re-exec once
# when this script is invoked directly instead of through run-studio.sh.
if __name__=='__main__' and native.is_dir() and str(native) not in os.environ.get('LD_LIBRARY_PATH','').split(os.pathsep):
    env=dict(os.environ);env['LD_LIBRARY_PATH']=str(native)+(os.pathsep+env['LD_LIBRARY_PATH'] if env.get('LD_LIBRARY_PATH') else '')
    os.execve(sys.executable,[sys.executable]+sys.orig_argv[1:],env)
sys.path.insert(0,str(root/'runtime/python'))
sys.path.insert(0,str(root/'app'))
os.environ['IMAGINERY_ROOT']=str(root)
os.environ['IMAGINERY_NODE']=str(root/'runtime/bin/node')
os.environ['DRJIT_LIBLLVM_PATH']=str(native/'libLLVM.so.19.1')
os.environ['QT_PLUGIN_PATH']=str(root/'runtime/python/PySide6/Qt/plugins')
os.environ['QT_QPA_PLATFORM_PLUGIN_PATH']=str(root/'runtime/python/PySide6/Qt/plugins/platforms')
os.environ['QT_QPA_FONTDIR']=str(root/'assets/fonts')
os.environ['PYTHONNOUSERSITE']='1'
if not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'):
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--cli':
        sys.argv.pop(1)
        from imaginery.cli import main
    else:
        from imaginery.ui import main
    raise SystemExit(main())
