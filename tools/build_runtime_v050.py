#!/usr/bin/env python3
"""Materialize the installed v0.5 runtime into a relocatable Linux package.

Run with the environment whose exact distributions are to be shipped. The
result includes CPython, package files, native libraries, model bytes and their
licenses. A venv, .pth file or symlink to a development environment is never a
runtime dependency. OS glibc/loader and hardware drivers remain platform ABI.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import hashlib
import importlib.metadata as metadata
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PRIMARY = ['mitsuba','drjit','numpy','pillow','PySide6-Essentials','shiboken6','python-fcl',
           'trimesh','scipy','pygltflib','pyoidn','pyluxcore','mediapipe','pybullet','pyworld',
           'piper-tts','onnxruntime','opencv-contrib-python','scikit-image','cairosvg','soundfile',
           'networkx','pytest','faster-whisper','setuptools','onnx']
SYSTEM_ABI = {'libc.so.6','libm.so.6','libpthread.so.0','libdl.so.2','librt.so.1','libutil.so.1',
              'libresolv.so.2','ld-linux-x86-64.so.2','linux-vdso.so.1'}
HARDWARE_ABI = {'libcuda.so.1','libnvidia-ml.so.1','libamdhip64.so.7'}


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def copy_file(source, target):
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_symlink() and target.is_file() and source.resolve() == target.resolve():
        return
    temporary = target.with_name(target.name+'.package-tmp')
    shutil.copy2(source.resolve(), temporary)
    os.replace(temporary, target)


def copy_tree(source, target, skip=()):
    source, target = Path(source), Path(target)
    if source.resolve() == target.resolve() and not target.is_symlink():
        return
    for base, dirs, files in os.walk(source, followlinks=True):
        dirs[:] = [name for name in dirs if name not in set(skip)|{'__pycache__'}]
        for name in files:
            if name.endswith(('.pyc','.pyo')):
                continue
            copy_file(Path(base)/name, target/Path(base).relative_to(source)/name)


def distributions():
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    pending = [(name,set()) for name in PRIMARY]; chosen, extras, requirements = {}, {}, []
    while pending:
        name, requested_extras = pending.pop()
        key = canonicalize_name(name)
        if key in chosen and requested_extras <= extras[key]:
            continue
        dist = metadata.distribution(name)
        chosen[key] = dist; extras.setdefault(key,set()).update(requested_extras)
        for text in dist.requires or []:
            requirement = Requirement(text)
            if requirement.marker and not any(requirement.marker.evaluate({'extra':extra}) for extra in extras[key]|{''}):
                continue
            child = metadata.distribution(requirement.name)
            if requirement.specifier and child.version not in requirement.specifier:
                raise RuntimeError(f'Dependency conflict: {dist.metadata["Name"]} requires {requirement}, installed {child.version}')
            requirements.append({'package':dist.metadata['Name'],'requires':str(requirement),'resolved_version':child.version})
            pending.append((requirement.name,set(requirement.extras)))
    return sorted(chosen.values(),key=lambda d:d.metadata['Name'].lower()), requirements


def copy_distribution(dist, folder):
    source = Path(dist.locate_file('')).resolve(); count = 0
    for item in dist.files or []:
        relative = Path(str(item))
        if relative.is_absolute() or '..' in relative.parts or '__pycache__' in relative.parts or relative.suffix in {'.pyc','.pyo','.pth'}:
            continue
        path = source/relative
        if path.is_file():
            if item.hash is not None and item.hash.mode == 'sha256':
                actual = base64.urlsafe_b64encode(bytes.fromhex(sha(path))).decode().rstrip('=')
                if actual != item.hash.value:
                    raise RuntimeError('Installed distribution differs from its wheel record: '+str(path))
            copy_file(path, folder/relative); count += 1
    if not count:
        raise RuntimeError('Distribution has no retained files: '+dist.metadata['Name'])
    info = next((Path(str(path)).parts[0] for path in dist.files or [] if '.dist-info/' in str(path) and str(path).endswith('/METADATA')), None)
    licenses = [str(path.relative_to(folder)) for path in (folder/info).rglob('*') if path.is_file() and
                any(word in path.name.lower() for word in ('license','copying','copyright','notice'))] if info else []
    return {'name':dist.metadata['Name'],'version':dist.version,'file_count':count,'metadata':str(Path(info)/'METADATA') if info else None,
            'license':dist.metadata.get('License-Expression') or dist.metadata.get('License'),
            'license_files':licenses,'project_urls':dist.metadata.get_all('Project-URL',[]),
            'source_url':'https://pypi.org/project/'+dist.metadata['Name']+'/'+dist.version+'/'}


def is_elf(path):
    try:
        with path.open('rb') as stream:
            return stream.read(4)==b'\x7fELF'
    except OSError:
        return False


def dynamic_links(path, search):
    env={**os.environ,'LD_LIBRARY_PATH':os.pathsep.join(str(p) for p in search)}
    result=subprocess.run(['ldd',str(path)],text=True,capture_output=True,env=env)
    found, missing={},[]
    for line in (result.stdout+result.stderr).splitlines():
        match=re.match(r'\s*(\S+)\s+=>\s+(/\S+)',line)
        if match and '/' not in match[1]:
            # Some executable shared objects print their own pathname mapped
            # to the ELF loader. That is an interpreter record, not a SONAME.
            # It must never become an absolute destination during collection.
            found[match[1]]=Path(match[2])
        elif '=> not found' in line:
            missing.append(line.strip().split()[0])
    return found,missing


def native_closure(runtime):
    native=runtime/'lib';native.mkdir(parents=True,exist_ok=True)
    elf=[path for directory in ('python','cpython','bin','native','lib') for path in (runtime/directory).rglob('*') if path.is_file() and is_elf(path)]
    local={path.name:path for path in elf}
    search=[native,runtime/'cpython/lib',runtime/'python/mitsuba',runtime/'python/drjit']
    external={};missing={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        outputs=list(pool.map(lambda path:dynamic_links(path,search),elf))
    for path,(found,unresolved) in zip(elf,outputs):
        for name,origin in found.items():
            if name in SYSTEM_ABI or origin.resolve().is_relative_to(runtime):
                continue
            # Preserve wheel-owned library locations instead of introducing a
            # competing copy with a different version under LD_LIBRARY_PATH.
            if name in local:
                continue
            if name in external and sha(external[name])!=sha(origin):
                raise RuntimeError('Conflicting shared libraries named '+name)
            external[name]=origin
        bad=[name for name in unresolved if name not in local and name not in HARDWARE_ABI]
        if bad:missing[str(path.relative_to(runtime))]=bad
    for name,origin in external.items():
        copy_file(origin,native/name)
    unresolved={path:[name for name in names if name not in external] for path,names in missing.items()}
    unresolved={path:names for path,names in unresolved.items() if names}
    if unresolved:
        raise RuntimeError('Unresolved native dependency closure: '+json.dumps(unresolved))
    return {'scanned_elf_files':len(elf),'bundled_libraries':[{'soname':name,'sha256':sha(native/name),
        'original_path':str(origin)} for name,origin in sorted(external.items())],
        'required_system_abi':sorted(SYSTEM_ABI),'optional_hardware_abi':sorted(HARDWARE_ABI),'unresolved':unresolved}


def system_notices(runtime, records):
    out=runtime/'licenses/system';out.mkdir(parents=True,exist_ok=True)
    sources=[]
    for item in records:
        source=Path(item['original_path']).resolve()
        answer=subprocess.run(['dpkg-query','-S',str(source)],text=True,capture_output=True)
        if answer.returncode and str(source).startswith('/usr/lib/'):
            answer=subprocess.run(['dpkg-query','-S',str(source).removeprefix('/usr')],text=True,capture_output=True)
        names={line.rsplit(': ',1)[0] for line in answer.stdout.splitlines() if ': ' in line}
        for name in sorted(names):
            short=name.split(':')[0]
            copyright_file=Path('/usr/share/doc')/short/'copyright'
            if copyright_file.is_file():copy_file(copyright_file,out/(short+'-copyright'))
            query=subprocess.run(['dpkg-query','-W','-f=${source:Package}\t${source:Version}\t${Version}',name],capture_output=True,text=True)
            fields=query.stdout.split('\t')
            if len(fields)==3:
                sources.append({'binary_package':name,'binary_version':fields[2],'source_package':fields[0],'source_version':fields[1],
                    'source_url':'https://snapshot.debian.org/package/'+fields[0]+'/'+fields[1]+'/',
                    'copyright':'licenses/system/'+short+'-copyright' if copyright_file.is_file() else None,'soname':item['soname']})
        if not names:
            stem=item['soname'].split('.so')[0].lower()
            aliases={'libllvm':['libllvm'],'libz':['zlib'],'libgcc_s':['libgcc'],'libstdc++':['libstdc++'],
                     'libglesv2':['libgles'],'libegl':['libegl'],'libgl':['libgl1'],'libglx':['libglx'],
                     'libopencl':['ocl-icd'],'libopenh264':['libopenh264']}.get(stem,[stem])
            matching=[]
            for docroot in [Path('/usr/share/doc'),ROOT.parent/'native_system/usr/share/doc']:
                if not docroot.is_dir():continue
                for folder in docroot.iterdir():
                    notice=folder/'copyright'
                    if notice.is_file() and any(folder.name.lower().startswith(alias) for alias in aliases):
                        target=out/(folder.name+'-copyright');copy_file(notice,target)
                        matching.append(str(target.relative_to(runtime)))
            sources.append({'soname':item['soname'],'binary_sha256':sha(source),'original_path':str(source),
                            'package_database_available':False,'copyright_files':matching})
    for path in Path('/usr/share/common-licenses').iterdir():
        if path.is_file():copy_file(path,runtime/'licenses/common'/path.name)
    return sources


def model_inventory(runtime):
    files=[]
    for path in sorted((runtime/'models').rglob('*')):
        if path.is_file():files.append({'path':str(path.relative_to(runtime)),'sha256':sha(path),'bytes':path.stat().st_size})
    for manifest in (runtime/'models').rglob('manifest.json'):
        data=json.loads(manifest.read_text()); records=data.get('files',[])
        records=[{'path':path,**value} for path,value in records.items()] if isinstance(records,dict) else records
        for entry in records:
            path=manifest.parent/entry['path']
            if not path.is_file() or sha(path)!=entry['sha256'] or path.stat().st_size!=entry['bytes']:
                raise RuntimeError('Model manifest does not match packaged bytes: '+str(path))
    for manifest in (runtime/'models').rglob('provenance.json'):
        for entry in json.loads(manifest.read_text()).get('files',[]):
            path=manifest.parent/entry.get('file',entry.get('path'))
            if not path.is_file() or sha(path)!=entry['sha256'] or path.stat().st_size!=entry['bytes']:
                raise RuntimeError('Voice model provenance does not match packaged bytes: '+str(path))
    return files


def omit_unconsumed_qt_plugins(runtime):
    # The application uses Qt Widgets, its native event loop and OpenGL widget.
    # Qt's wheel also contains plugins for products it does not ship (Oracle,
    # Firebird, QML virtual keyboards, Qt Designer, WebEngine and QtQuick3D).
    paths=['python/PySide6/Qt/qml','python/PySide6/Qt/plugins/sqldrivers',
           'python/PySide6/Qt/plugins/designer','python/PySide6/Qt/plugins/qmltooling',
           'python/PySide6/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so',
           'python/PySide6/Qt/plugins/imageformats/libqtiff.so','python/PySide6/Qt/plugins/imageformats/libqpdf.so']
    removed=[]
    for relative in paths:
        path=runtime/relative
        if path.exists():
            removed.append(relative)
            if path.is_dir():shutil.rmtree(path)
            else:path.unlink()
    return removed


def pinned_archive(specification, cache=None):
    """Reuse a verified immutable download, and never accept a partial cache file."""
    cache=Path(cache or ROOT/'build/runtime-downloads');cache.mkdir(parents=True,exist_ok=True)
    path=cache/specification['url'].rsplit('/',1)[-1]
    if path.is_file():
        data=path.read_bytes()
        if len(data)==specification['bytes'] and hashlib.sha256(data).hexdigest()==specification['sha256']:
            return data
    with urlopen(Request(specification['url'],headers={'User-Agent':'Imaginery-Studio/0.5.0'}),timeout=60) as response:data=response.read()
    if len(data)!=specification['bytes'] or hashlib.sha256(data).hexdigest()!=specification['sha256']:
        raise RuntimeError('Pinned source archive identity mismatch: '+specification['name'])
    temporary=path.with_name(path.name+'.partial');temporary.write_bytes(data);os.replace(temporary,path)
    return data


def debian_payload(data):
    if data[:8]!=b'!<arch>\n':raise RuntimeError('Invalid Debian ar container')
    offset=8;payload=None
    while offset+60<=len(data):
        header=data[offset:offset+60];size=int(header[48:58].strip());name=header[:16].decode().strip().rstrip('/')
        body=data[offset+60:offset+60+size];offset+=60+size+(size%2)
        if name.startswith('data.tar.'):payload=body;break
    if payload is None:raise RuntimeError('Pinned Debian archive has no data container')
    return payload


def retain_fonts(root, cache=None):
    """Restore the exact licensed DejaVu 2.37 files from pinned Debian archives."""
    root=Path(root).resolve();target=root/'assets/fonts';target.mkdir(parents=True,exist_ok=True)
    source=ROOT/'assets/fonts/FONT_PROVENANCE_LINUX.json'
    provenance=json.loads(source.read_text(encoding='utf-8'))
    expected={entry['path']:entry for entry in provenance['files']}
    if not expected or any(Path(name).name!=name or not name.endswith('.ttf') for name in expected):
        raise RuntimeError('Invalid bundled font inventory')
    sources=json.loads((ROOT/'tools/linux_runtime_v050_sources.json').read_text())['fonts']
    def verified(name):
        path=target/name;entry=expected[name]
        return path.is_file() and not path.is_symlink() and path.stat().st_size==entry['bytes'] and sha(path)==entry['sha256']
    pending={name for name in expected if not verified(name)}
    notices=[]
    # Notices and all font members are validated together on first materialization.
    if pending or not (target/'DejaVu-Debian-copyright.txt').is_file():
        found=set()
        for specification in sources:
            data=pinned_archive(specification,cache)
            with tarfile.open(fileobj=io.BytesIO(debian_payload(data)),mode='r:*') as archive:
                for member in archive:
                    name=Path(member.name).name
                    if not member.isfile():continue
                    if name in expected:
                        raw=archive.extractfile(member).read();entry=expected[name]
                        if len(raw)!=entry['bytes'] or hashlib.sha256(raw).hexdigest()!=entry['sha256']:
                            raise RuntimeError('Pinned font archive member differs: '+name)
                        if name in found:raise RuntimeError('Duplicated font in pinned archives: '+name)
                        found.add(name)
                        if name in pending:
                            temporary=(target/name).with_name(name+'.partial');temporary.write_bytes(raw);os.replace(temporary,target/name)
                    elif member.name.endswith('/copyright'):
                        notices.append(specification['name']+' '+specification['version']+'\n'+archive.extractfile(member).read().decode('utf-8'))
        if found!=set(expected):raise RuntimeError('Pinned font archives do not supply the complete inventory')
        (target/'DejaVu-Debian-copyright.txt').write_text('\n\n'.join(notices),encoding='utf-8')
    if not all(verified(name) for name in expected):raise RuntimeError('Bundled font byte identity differs')
    copy_file(ROOT/'assets/fonts/DejaVu-LICENSE.txt',target/'DejaVu-LICENSE.txt')
    provenance.pop('source_directory',None)
    provenance.update(family='DejaVu 2.37',distribution_version='2.37-8',sources=sources,
                      distribution_license_file='DejaVu-Debian-copyright.txt')
    (target/'FONT_PROVENANCE_LINUX.json').write_text(json.dumps(provenance,indent=2)+'\n',encoding='utf-8')
    result={'status':'passed','fonts':len(expected),'bytes':sum(entry['bytes'] for entry in expected.values()),
            'all_declared_hashes_verified':True,'sources':sources}
    print(json.dumps(result),flush=True)
    return result


def retain_gles(runtime, cache=None):
    """Fetch the one absent build-host GL dispatch library by immutable identity."""
    specification=json.loads((ROOT/'tools/linux_runtime_v050_sources.json').read_text())['libgles2']
    payload=debian_payload(pinned_archive(specification,cache))
    with tarfile.open(fileobj=io.BytesIO(payload),mode='r:*') as archive:
        library=next(member for member in archive if member.isfile() and Path(member.name).name.startswith('libGLESv2.so.2.'))
        target=runtime/'lib/libGLESv2.so.2';target.parent.mkdir(exist_ok=True)
        target.write_bytes(archive.extractfile(library).read())
        notice=next(member for member in archive if member.isfile() and member.name.endswith('/copyright'))
        folder=runtime/'licenses/system/libgles2';folder.mkdir(parents=True,exist_ok=True)
        (folder/'copyright').write_bytes(archive.extractfile(notice).read())
    source=runtime/'sources/libgles2';source.mkdir(parents=True,exist_ok=True)
    (source/'SOURCE.json').write_text(json.dumps(specification,indent=2)+'\n')


def build(output, cache=None):
    if sys.platform!='linux' or sys.version_info[:2]!=(3,12):
        raise RuntimeError('This builder targets CPython 3.12 Linux; Windows uses build_windows.py')
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=True)
    retain_fonts(output.parent,cache)
    selected,dependency_audit=distributions()
    packages=output/'python'
    if any(Path(dist.locate_file('')).resolve()==packages.resolve() for dist in selected):
        raise RuntimeError('Build the runtime using an independent environment, not the output being replaced')
    if packages.exists():shutil.rmtree(packages)
    packages.mkdir(exist_ok=True)
    print('Copying '+str(len(selected))+' exact Python distributions',flush=True)
    records=[copy_distribution(dist,packages) for dist in selected]
    # Never retain environment injection files from a previous local build.
    for path in packages.glob('*.pth'):path.unlink()
    cpython=output/'cpython';stdlib=Path(sysconfig.get_path('stdlib')).resolve()
    copy_file(Path(sys.executable).resolve(),cpython/'bin/python3.12')
    copy_tree(stdlib,cpython/'lib/python3.12',skip={'site-packages','test','tests','idlelib','ensurepip'})
    for path in (Path(sys.base_prefix)/'lib').iterdir():
        if path.is_file() and '.so' in path.name:copy_file(path,cpython/'lib'/path.name)
        elif path.is_dir() and path.name.startswith(('tcl','tk','itcl','thread')):copy_tree(path,cpython/'lib'/path.name)
    native_source=ROOT/'runtime/native'
    if native_source.is_symlink() and native_source.absolute()==(output/'native').absolute():
        temporary=output/'native-materialized';copy_tree(native_source.resolve(),temporary)
        native_source.unlink();temporary.rename(native_source)
    else:copy_tree(native_source,output/'native')
    for name in ('sources','models','licenses'):copy_tree(ROOT/'runtime'/name,output/name)
    for name in ('ffmpeg','ffprobe','node'):
        source=shutil.which(name)
        if not source:raise RuntimeError('Missing native executable: '+name)
        copy_file(source,output/'bin'/name)
    llvm=Path('/usr/lib/x86_64-linux-gnu/libLLVM.so.19.1')
    if not llvm.is_file():raise RuntimeError('LLVM19.1 shared library is required for this build')
    copy_file(llvm,output/'lib'/llvm.name)
    # Libraries loaded with dlopen do not appear in extension-module DT_NEEDED.
    for name in ('libcairo.so.2','libportaudio.so.2','libsndfile.so.1','libGLESv2.so.2'):
        candidates=[Path('/usr/lib/x86_64-linux-gnu'),Path('/lib/x86_64-linux-gnu')]
        candidate=next((base/name for base in candidates if (base/name).is_file()),None)
        if candidate:copy_file(candidate,output/'lib'/name)
        elif name=='libGLESv2.so.2':retain_gles(output,cache)
        else:raise RuntimeError('Required build-host shared library is absent: '+name)
    print('Collecting native dependency closure',flush=True)
    omitted=omit_unconsumed_qt_plugins(output)
    closure=native_closure(output)
    closure['unconsumed_qt_plugins_not_packaged']=omitted
    retained_libraries={item['soname']:item for item in closure['bundled_libraries']}
    for library in (output/'lib').iterdir():
        if not library.is_file() or library.name in retained_libraries:continue
        candidates=[Path('/usr/lib/x86_64-linux-gnu'),Path('/lib/x86_64-linux-gnu'),Path('/usr/lib/x86_64-linux-gnu/pulseaudio'),ROOT.parent/'native_system/usr/lib/x86_64-linux-gnu']
        origin=next((base/library.name for base in candidates if (base/library.name).is_file() and sha(base/library.name)==sha(library)),None)
        if origin:retained_libraries[library.name]={'soname':library.name,'sha256':sha(library),'original_path':str(origin)}
    closure['bundled_libraries']=list(retained_libraries.values())
    native_sources=system_notices(output,closure['bundled_libraries']+[
        {'soname':name,'original_path':shutil.which(name)} for name in ('ffmpeg','ffprobe')]+[
        {'soname':llvm.name,'original_path':str(llvm)}])
    (output/'native_dependencies_v050.json').write_text(json.dumps({**closure,'sources':native_sources},indent=2))
    pins='\n'.join(item['name']+'=='+item['version'] for item in records)+'\n'
    (ROOT/'requirements-runtime-v050.lock').write_text('# Resolved and exercised CPython3.12 Linux closure.\n'+pins)
    (output/'requirements.lock').write_text(pins)
    models=model_inventory(output)
    notice=['Imaginery Studio v0.5.0 third party runtime notices','',
        'Original upstream licenses remain attached to each Python distribution and native source pack.',
        'Native receipts identify retained binary hashes, available package versions and source notices. System notices are retained under licenses/system.',
        'Models retain their pinned manifests, source URLs, model cards and original licenses under models/.',
        'CPython is retained unchanged, including lib/python3.12/LICENSE.txt. Qt and other shared libraries remain separately replaceable.','']
    for item in records:notice.append(item['name']+' '+item['version']+'; '+item['source_url']+'; '+', '.join('python/'+path for path in item['license_files']))
    (output/'THIRD_PARTY_NOTICES_v050.txt').write_text('\n'.join(notice)+'\n')
    links=[str(path.relative_to(output)) for path in output.rglob('*') if path.is_symlink()]
    if links:raise RuntimeError('Portable runtime still contains symlinks: '+str(links))
    files=[{'path':str(path.relative_to(output)),'bytes':path.stat().st_size,'sha256':sha(path)} for path in sorted(output.rglob('*'))
           if path.is_file() and path.name!='PACKAGE_MANIFEST_v050.json' and '__pycache__' not in path.parts and path.suffix not in {'.pyc','.pyo'}]
    manifest={'schema':'imaginery.portable-runtime.v2','version':'0.5.0','platform':{'system':platform.system(),
        'architecture':platform.machine(),'glibc':platform.libc_ver(),'python':platform.python_version()},
        'python_distributions':records,'dependency_resolution':dependency_audit,'native_dependency_audit':closure,
        'models':models,'files':files,'file_count':len(files),'bytes':sum(item['bytes'] for item in files),
        'symlinks':[],'development_environment_required':False,'network_required_at_runtime':False}
    (output/'PACKAGE_MANIFEST_v050.json').write_text(json.dumps(manifest,indent=2))
    print(json.dumps({'status':'built','path':str(output),'files':len(files),'bytes':manifest['bytes'],'packages':len(records)}),flush=True)
    return manifest


def refresh_manifest(output):
    output=Path(output).resolve();path=output/'PACKAGE_MANIFEST_v050.json'
    manifest=json.loads(path.read_text());manifest['models']=model_inventory(output)
    if any(item.is_symlink() for item in output.rglob('*')):raise RuntimeError('Portable runtime contains a symlink')
    files=[{'path':str(item.relative_to(output)),'bytes':item.stat().st_size,'sha256':sha(item)} for item in sorted(output.rglob('*'))
           if item.is_file() and item.name!='PACKAGE_MANIFEST_v050.json' and '__pycache__' not in item.parts and item.suffix not in {'.pyc','.pyo'}]
    manifest.update(files=files,file_count=len(files),bytes=sum(item['bytes'] for item in files))
    path.write_text(json.dumps(manifest,indent=2));print(json.dumps({'status':'manifest_refreshed','files':len(files),'bytes':manifest['bytes']}))
    return manifest


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=ROOT/'runtime')
    mode=parser.add_mutually_exclusive_group();mode.add_argument('--refresh-manifest',action='store_true');mode.add_argument('--fonts-only',action='store_true')
    parser.add_argument('--download-cache',type=Path)
    args=parser.parse_args()
    if args.fonts_only:retain_fonts(args.output.resolve().parent,args.download_cache)
    elif args.refresh_manifest:refresh_manifest(args.output)
    else:build(args.output,args.download_cache)
