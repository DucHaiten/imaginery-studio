#!/usr/bin/env python3
"""Assemble the verified Linux CPU runtime from actual installed dependencies.

This is a packaging script, not an installer that modifies the host. All native
dependencies are copied into this project. Source archives and exact build
arguments for the small FFmpeg/x264 executable accompany its binary.
"""
from __future__ import annotations
import argparse
import concurrent.futures
import email.parser
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import sysconfig
import tarfile
import time
import zlib

ROOT=Path(__file__).resolve().parents[1]
SKIP={'__pycache__','test','tests','site-packages'}
SYSTEM_ABI={'libc.so.6','libm.so.6','libpthread.so.0','libdl.so.2','librt.so.1','libutil.so.1','libresolv.so.2','ld-linux-x86-64.so.2'}

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while b:=stream.read(4*1024*1024):h.update(b)
    return h.hexdigest()

def copy_file(source,target):
    source=Path(source);target=Path(target);target.parent.mkdir(parents=True,exist_ok=True)
    if source.resolve()==target.resolve():return
    if target.is_file() and source.stat().st_size==target.stat().st_size and sha(source)==sha(target):return
    tmp=target.with_name(target.name+'.copying');shutil.copy2(source,tmp);os.replace(tmp,target)

def copy_tree(source,target,skip=()):
    source=Path(source);target=Path(target)
    for base,dirs,files in os.walk(source):
        dirs[:]=[d for d in dirs if d not in skip and d!='__pycache__']
        rel=Path(base).relative_to(source);(target/rel).mkdir(parents=True,exist_ok=True)
        for name in files:
            if name.endswith(('.pyc','.pyo')):continue
            copy_file(Path(base)/name,target/rel/name)

def file_record(path,root=ROOT):
    path=Path(path);return {'path':str(path.relative_to(root)),'bytes':path.stat().st_size,'sha256':sha(path)}

def ldd(path):
    p=subprocess.run(['ldd',str(path)],capture_output=True,text=True)
    found={};missing=[]
    for line in (p.stdout+p.stderr).splitlines():
        match=re.match(r'\s*(\S+)\s+=>\s+(/\S+)',line)
        if match:found[match.group(1)]=Path(match.group(2))
        elif '=> not found' in line:missing.append(line.strip().split()[0])
    return found,missing

def is_elf(path):
    try:
        with Path(path).open('rb') as f:return f.read(4)==b'\x7fELF'
    except OSError:return False

def collect_native(runtime,llvm_source):
    native=runtime/'lib';native.mkdir(parents=True,exist_ok=True)
    copy_file(llvm_source,native/Path(llvm_source).name)
    candidates=[p for folder in [runtime/'python',runtime/'cpython',runtime/'bin',runtime/'native',native] for p in folder.rglob('*') if p.is_file() and is_elf(p)]
    local_names={p.name for p in candidates if not p.is_relative_to(native)};externals={};unresolved={}
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for p,(found,missing) in zip(candidates,pool.map(ldd,candidates)):
            for name,source in found.items():
                if name in SYSTEM_ABI or source.resolve().is_relative_to(ROOT):continue
                if name in local_names:continue
                externals[name]=source
            if missing:unresolved[str(p.relative_to(ROOT))]=missing
    # ldd includes the transitive dependency closure for ordinary ELF links.
    records=[]
    for name,source in sorted(externals.items()):
        copy_file(source,native/name);records.append({**file_record(native/name),'source_host_path':str(source),'soname':name})
    unresolved={p:[name for name in names if name not in local_names and name not in externals] for p,names in unresolved.items()}
    unresolved={p:names for p,names in unresolved.items() if names}
    return {'bundled_system_libraries':records,'external_baseline_abi':sorted(SYSTEM_ABI),'unresolved_elf_links':unresolved,'scanned_elf_files':len(candidates)}

def omit_unused_plugins(runtime):
    """Exclude optional GPU/database/QML plugins absent from the CPU Widgets app."""
    patterns=[
        'python/pyoidn/oidn/lib/libOpenImageDenoise_device_cuda*',
        'python/pyoidn/oidn/lib/libOpenImageDenoise_device_hip*',
        'python/pyoidn/oidn/lib/libOpenImageDenoise_device_sycl*',
        'python/PySide6/Qt/qml',
        'python/PySide6/Qt/plugins/sqldrivers',
        'python/PySide6/Qt/plugins/designer',
        'python/PySide6/Qt/plugins/qmltooling',
        'python/PySide6/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so',
        'python/PySide6/Qt/plugins/imageformats/libqtiff.so',
        'python/PySide6/Qt/plugins/imageformats/libqpdf.so',
    ]
    omitted=[]
    for pattern in patterns:
        for p in runtime.glob(pattern):
            omitted.append(str(p.relative_to(ROOT)))
            if p.is_dir():shutil.rmtree(p)
            else:p.unlink()
    return omitted

def system_licenses(runtime,native_report):
    out=runtime/'licenses/system';out.mkdir(parents=True,exist_ok=True)
    stems={'libllvm','libz3','libedit','libffi','libxml2','libzstd','zlib','libtinfo','libbsd','libmd','liblzma','libstdc++','libgcc'}
    for record in native_report['bundled_system_libraries']:
        stem=record['soname'].split('.so')[0].lower();stems.add(stem)
    copied=[]
    for folder in Path('/usr/share/doc').iterdir():
        if any(folder.name.lower().startswith(stem) for stem in stems):
            for name in ['copyright','LICENSE','LICENSE.txt','NOTICE','NOTICE.txt']:
                p=folder/name
                if p.is_file():copy_file(p,out/(folder.name+'-'+name));copied.append(str((out/(folder.name+'-'+name)).relative_to(ROOT)))
    for name in ['Apache-2.0','GPL-2','GPL-3','LGPL-2.1','LGPL-3']:
        source=Path('/usr/share/common-licenses')/name
        if source.is_file():copy_file(source,runtime/'licenses'/name)
    return copied

def extract(archive,destination):
    destination.mkdir(parents=True,exist_ok=True)
    with tarfile.open(archive) as tar:tar.extractall(destination,filter='data')

def verify_encoder_color(binary,workdir):
    """Check actual decoded RGB before replacing the portable encoder."""
    folder=workdir/'encoder-color-check';folder.mkdir(parents=True,exist_ok=True)
    width,height=128,64
    colors=[(255,0,0),(0,255,0),(0,0,255),(255,255,0),(0,255,255),(255,0,255),(255,255,255),(0,0,0)]
    source=bytes(v for y in range(height) for x in range(width) for v in colors[x//16])
    def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    image=folder/'color-chart.png';image.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(b'\0'+source[y*width*3:(y+1)*width*3] for y in range(height))))+chunk(b'IEND',b''))
    video=folder/'color-chart.mp4'
    encode=[str(binary),'-hide_banner','-loglevel','error','-y','-i',str(image),'-frames:v','1','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-threads','2','-movflags','+faststart',str(video)]
    encoded=subprocess.run(encode,capture_output=True);assert encoded.returncode==0,encoded.stderr.decode(errors='replace')
    decoders=[binary]
    if Path('/usr/bin/ffmpeg').is_file():decoders.append(Path('/usr/bin/ffmpeg'))
    records=[]
    for decoder in decoders:
        command=[str(decoder),'-hide_banner','-loglevel','error','-i',str(video),'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','pipe:1']
        decoded=subprocess.run(command,capture_output=True);assert decoded.returncode==0,decoded.stderr.decode(errors='replace')
        actual=decoded.stdout;assert len(actual)==len(source),(len(actual),len(source))
        mae=sum(abs(a-b) for a,b in zip(actual,source))/len(source)
        bias=[sum(actual[channel::3])/float(width*height)-sum(source[channel::3])/float(width*height) for channel in range(3)]
        record={'decoder':str(decoder),'decoder_sha256':sha(decoder),'mae_255':mae,'channel_mean_bias_255':bias,'command':command};records.append(record)
        assert mae<=8 and max(abs(v) for v in bias)<=4,record
    report={'status':'passed','scope':'One-frame H.264 round trip of eight RGB bars; tests decoded image colors, not only container metadata','dimensions':[width,height],'threshold_mae_255':8,'threshold_channel_bias_255':4,'encode_command':encode,'encoder_sha256':sha(binary),'source_png_sha256':sha(image),'mp4_sha256':sha(video),'decoders':records}
    (folder/'verification.json').write_text(json.dumps(report,indent=2));return report

def build_ffmpeg(runtime,workdir,jobs):
    sources=runtime/'sources';archives=list(sources.glob('x264-*.tar.gz'))
    if not archives or not (sources/'ffmpeg-7.0.2.tar.xz').is_file():raise FileNotFoundError('FFmpeg and x264 source archives are required in runtime/sources')
    xarchive=archives[0];prefix=workdir/'encoder-prefix';prefix.mkdir(parents=True,exist_ok=True)
    if not (workdir/'ffmpeg-7.0.2').is_dir():extract(sources/'ffmpeg-7.0.2.tar.xz',workdir)
    xdir=workdir/xarchive.name.removesuffix('.tar.gz')
    if not xdir.is_dir():extract(xarchive,workdir)
    fdir=workdir/'ffmpeg-7.0.2';commands=[];logfile=sources/'FFmpeg-build.log'
    def run(command,cwd,env=None):
        commands.append({'cwd':str(cwd.relative_to(workdir)),'argv':command});print('BUILD',command[0],str(cwd.name),flush=True)
        with logfile.open('a') as log:
            log.write('\n'+json.dumps(commands[-1])+'\n');log.flush()
            completed=subprocess.run(command,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT)
        if completed.returncode:raise RuntimeError('Encoder build failed; see '+str(logfile))
    if not (prefix/'lib/libx264.a').is_file():
        run(['./configure','--prefix='+str(prefix),'--enable-static','--enable-pic','--disable-cli','--disable-opencl','--disable-asm'],xdir)
        run(['make','-j'+str(jobs)],xdir);run(['make','install-lib-static'],xdir)
    env=dict(os.environ);env['PKG_CONFIG_PATH']=str(prefix/'lib/pkgconfig')
    configuration=['./configure','--prefix='+str(prefix),'--disable-everything','--disable-autodetect','--disable-network','--disable-doc','--disable-debug','--disable-ffplay','--disable-ffprobe','--disable-asm','--enable-ffmpeg','--enable-gpl','--enable-libx264','--enable-zlib','--enable-pthreads','--enable-static','--disable-shared','--pkg-config-flags=--static','--extra-cflags=-I'+str(prefix/'include'),'--extra-ldflags=-L'+str(prefix/'lib'),'--enable-avcodec','--enable-avformat','--enable-avfilter','--enable-swscale','--enable-protocol=file,pipe','--enable-demuxer=image2,image2pipe,mov','--enable-decoder=png,h264','--enable-encoder=libx264,rawvideo','--enable-muxer=mp4,mov,rawvideo,framemd5','--enable-parser=h264,png','--enable-filter=buffer,buffersink,scale,format,fps,null']
    cache=fdir/'imaginery-build-options.json'
    if not (fdir/'ffmpeg').is_file() or not cache.is_file() or json.loads(cache.read_text())!=configuration:
        if (fdir/'ffbuild/config.mak').is_file():run(['make','distclean'],fdir)
        run(configuration,fdir,env);run(['make','-j'+str(jobs)],fdir,env)
        cache.write_text(json.dumps(configuration,indent=2))
    color_check=verify_encoder_color(fdir/'ffmpeg',workdir)
    (sources/'FFmpeg-color-verification.json').write_text(json.dumps(color_check,indent=2))
    copy_file(workdir/'encoder-color-check/color-chart.png',sources/'encoder-color-chart.png')
    target=runtime/'bin/ffmpeg';copy_file(fdir/'ffmpeg',target);target.chmod(0o755)
    copy_file(xdir/'COPYING',runtime/'licenses/x264-COPYING.txt')
    for p in fdir.glob('COPYING*'):copy_file(p,runtime/'licenses'/('FFmpeg-'+p.name))
    for name in ['config.h','config.asm','config.mak']:
        for folder,label in [(xdir,'x264'),(fdir/'ffbuild','ffmpeg'),(fdir,'ffmpeg')]:
            p=folder/name
            if p.is_file():copy_file(p,sources/(label+'-'+name))
    report={'method':'Build from included unmodified FFmpeg/x264 source archives; no downloaded codec binary is redistributed.','ffmpeg_source_url':'https://ffmpeg.org/releases/ffmpeg-7.0.2.tar.xz','x264_source_url':'https://github.com/mirror/x264/tree/'+xarchive.name.removeprefix('x264-').removesuffix('.tar.gz'),'ffmpeg_license':'GPL-2.0-or-later with libx264','quality':'libx264 CRF18 and yuv420p are selected by video.py. All inline and external assembly is disabled; decoded RGB colors are verified before the binary is replaced.','configuration':configuration,'commands':commands,'color_verification':color_check,'archives':[file_record(sources/'ffmpeg-7.0.2.tar.xz'),file_record(xarchive)],'binary':file_record(target),'version':subprocess.check_output([str(target),'-version'],text=True),'license_output':subprocess.check_output([str(target),'-L'],text=True,stderr=subprocess.DEVNULL)}
    (sources/'FFmpeg-build.json').write_text(json.dumps(report,indent=2));return report

def make_manifest(runtime,components,native_report):
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    packages=[]
    for metadata in sorted((runtime/'python').glob('*.dist-info/METADATA')):
        text=metadata.read_text(errors='replace');data=email.parser.Parser().parsestr(text)
        package={'name':data.get('Name'),'version':data.get('Version'),'source_url':f'https://pypi.org/project/{data.get("Name")}/{data.get("Version")}/','project_urls':data.get_all('Project-URL',[]),'license':data.get('License-Expression') or data.get('License'),'metadata':str(metadata.relative_to(ROOT)),'license_files':[str(p.relative_to(ROOT)) for p in metadata.parent.rglob('*') if p.is_file() and any(t in p.name.lower() for t in ['license','copying','copyright','notice'])]}
        supplemental={'cython':['cython'],'pyside6-essentials':['pyside','qtbase'],'shiboken6':['pyside'],'pyoidn':['oidn'],'mitsuba':['embree','libjpeg-turbo','libpng','nanobind','nanogui','openexr','pugixml','rgb2spec','struct-jit','tinyformat','zlib','fastfloat','ittnotify'],'drjit':['drjit-core','nanobind']}
        for folder in supplemental.get(canonicalize_name(package['name']),[]):
            package['license_files'].extend(str(p.relative_to(ROOT)) for p in sorted((runtime/'licenses/upstream'/folder).rglob('*')) if p.is_file())
        packages.append(package)
    installed={canonicalize_name(p['name']):p['version'] for p in packages};missing=[];conflicts=[]
    for metadata in sorted((runtime/'python').glob('*.dist-info/METADATA')):
        data=email.parser.Parser().parsestr(metadata.read_text(errors='replace'))
        for requirement in data.get_all('Requires-Dist',[]):
            req=Requirement(requirement)
            if req.marker and not req.marker.evaluate({'extra':''}):continue
            name=canonicalize_name(req.name)
            if name not in installed:missing.append({'package':data['Name'],'requires':str(req)})
            elif req.specifier and installed[name] not in req.specifier:conflicts.append({'package':data['Name'],'requires':str(req),'installed':installed[name]})
    if missing or conflicts:raise RuntimeError('Python dependency closure failed: '+json.dumps({'missing':missing,'conflicts':conflicts}))
    notices=['IMAGINERY THIRD PARTY RUNTIME NOTICES','',
        'The studio integrates existing native software. The package does not claim authorship of CPython, Node.js, Mitsuba, Dr.Jit, Embree, Open Image Denoise, Qt, FCL, LLVM or FFmpeg.',
        'Their original licenses remain in the package. App source is included separately.','',
        'CPython: https://www.python.org/downloads/source/ ; runtime/cpython/lib/python3.12/LICENSE.txt.',
        'Node.js: https://github.com/nodejs/node ; runtime/licenses/Node-v24.22.3-LICENSE.txt.',
        'LLVM: https://github.com/llvm/llvm-project ; runtime/licenses/system/libllvm19-copyright.',
        'Qt/PySide source: https://code.qt.io/cgit/pyside/pyside-setup.git/ and https://download.qt.io/archive/qt/6.10/6.10.1/single/. Qt libraries are shipped dynamically and are replaceable.',
        'FFmpeg and x264: exact compressed sources, build arguments and licenses accompany the compiled encoder in runtime/sources and runtime/licenses.','',
        'Imaginery B-spline endpoint patch: a separate Mitsuba 3.9.1 native plugin. The upstream files, exact patch, pinned headers, source licenses and build tool are included in runtime/sources/imaginery-bsplinecurve. Binary identity is recorded in runtime/native/CURVE_PLUGIN.json. The upstream Mitsuba binary is retained unchanged.','',
        'Supplemental original Qt/PySide, Cython, OIDN and renderer dependency notices: runtime/licenses/upstream. Exact source URLs, revisions and hashes: runtime/licenses/upstream-sources.json.','',
        'Python packages:']
    for p in packages:notices.append(f'{p["name"]} {p["version"]}: {p["source_url"]}; license metadata: {p["metadata"]}')
    notices+=['','Additional native dependency notices are in runtime/licenses/system.','Linux glibc and the ELF loader remain operating-system ABI requirements. See the dependency audit in PACKAGE_MANIFEST.json.','Asset authorship and licenses are separate, in assets/library/NOTICES.txt.']
    (runtime/'THIRD_PARTY_NOTICES.txt').write_text('\n'.join(notices)+'\n')
    # Hash generated notices only after their final contents have been written.
    files=[]
    for p in sorted(runtime.rglob('*')):
        if not p.is_file() or p.name=='PACKAGE_MANIFEST.json' or '__pycache__' in p.parts or p.suffix in ['.pyc','.pyo']:continue
        files.append(file_record(p))
    result={'schema_version':1,'platform':{'os':'Linux','architecture':platform.machine(),'tested_glibc':platform.libc_ver(),'python':platform.python_version(),'device':'CPU','gpu_required':False},'components':components,'python_distributions':packages,'python_dependency_audit':{'missing':missing,'version_conflicts':conflicts},'native_dependency_audit':native_report,'runtime_network_required':False,'original_development_runtime_required':False,'fonts':[file_record(p) for p in sorted((ROOT/'assets/fonts').glob('*')) if p.is_file()],'file_count':len(files),'bytes':sum(f['bytes'] for f in files),'files':files}
    (runtime/'PACKAGE_MANIFEST.json').write_text(json.dumps(result,indent=2));return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--jobs',type=int,default=3);parser.add_argument('--skip-ffmpeg',action='store_true');parser.add_argument('--manifest-only',action='store_true');parser.add_argument('--build-dir',type=Path,default=ROOT.parent/'vm-ui-probe/portable-build');args=parser.parse_args()
    runtime=ROOT/'runtime';runtime.mkdir(exist_ok=True);(runtime/'licenses').mkdir(exist_ok=True);(runtime/'bin').mkdir(exist_ok=True)
    components=[]
    if not args.manifest_only:
        std=Path(sysconfig.get_path('stdlib'));cpy=runtime/'cpython';print('COPY CPython',flush=True)
        copy_file(Path(sys.executable).resolve(),cpy/'bin/python3.12');(cpy/'bin/python3.12').chmod(0o755)
        copy_tree(std,cpy/'lib/python3.12',skip=SKIP)
        for p in (Path(sys.base_prefix)/'lib').iterdir():
            if p.name=='python3.12' or p.name=='pkgconfig':continue
            if p.is_dir():copy_tree(p,cpy/'lib'/p.name,skip={'__pycache__','test','tests'})
            elif p.is_file() and '.so' in p.name:copy_file(p,cpy/'lib'/p.name)
        for name,source in [('Mitsuba/Dr.Jit/OIDN',ROOT.parent/'vm-probe/python'),('PySide6 Essentials',ROOT.parent/'vm-ui-probe/deps')]:
            print('MERGE',name,flush=True);copy_tree(source,runtime/'python',skip={'__pycache__','test','tests'})
        omitted=omit_unused_plugins(runtime)
        node=Path(shutil.which('node')).resolve();copy_file(node,runtime/'bin/node');(runtime/'bin/node').chmod(0o755)
        fonts=ROOT/'assets/fonts';fonts.mkdir(parents=True,exist_ok=True)
        for p in Path('/usr/share/fonts/truetype/dejavu').glob('DejaVuSans*.ttf'):copy_file(p,fonts/p.name)
        copy_file('/usr/share/doc/fonts-dejavu/copyright',fonts/'DejaVu-LICENSE.txt')
        print('COLLECT native dependency closure',flush=True);native_report=collect_native(runtime,Path('/usr/lib/x86_64-linux-gnu/libLLVM.so.19.1'))
        native_report['omitted_optional_plugins']=omitted;native_report['license_files']=system_licenses(runtime,native_report);(runtime/'native_dependencies.json').write_text(json.dumps(native_report,indent=2))
        if not args.skip_ffmpeg:build_ffmpeg(runtime,args.build_dir,args.jobs)
    else:
        previous=json.loads((runtime/'native_dependencies.json').read_text());native_report=collect_native(runtime,runtime/'lib/libLLVM.so.19.1');native_report['omitted_optional_plugins']=previous.get('omitted_optional_plugins',[]);native_report['license_files']=system_licenses(runtime,native_report);(runtime/'native_dependencies.json').write_text(json.dumps(native_report,indent=2))
    components=[{'name':'CPython','version':subprocess.check_output([str(runtime/'cpython/bin/python3.12'),'--version'],text=True).strip(),'binary':file_record(runtime/'cpython/bin/python3.12')},{'name':'Node.js','version':subprocess.check_output([str(runtime/'bin/node'),'--version'],text=True).strip(),'binary':file_record(runtime/'bin/node')},{'name':'LLVM','version':'19.1','binary':file_record(runtime/'lib/libLLVM.so.19.1')}]
    if (runtime/'sources/FFmpeg-build.json').is_file():components.append({'name':'FFmpeg','build':json.loads((runtime/'sources/FFmpeg-build.json').read_text())})
    if (runtime/'native/CURVE_PLUGIN.json').is_file():components.append({'name':'Imaginery B-spline endpoint fix','build':json.loads((runtime/'native/CURVE_PLUGIN.json').read_text())})
    report=make_manifest(runtime,components,native_report);print('PACKAGED',json.dumps({'files':report['file_count'],'bytes':report['bytes'],'unresolved':native_report['unresolved_elf_links']}),flush=True)

if __name__=='__main__':main()
