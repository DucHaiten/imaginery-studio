#!/usr/bin/env python3
"""Retain upstream license texts that several native binary wheels omit."""
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import quote
import concurrent.futures,hashlib,json,re,time

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'runtime/licenses/upstream'

def get(url):
    for attempt in range(3):
        try:
            with urlopen(Request(url,headers={'User-Agent':'Imaginery-source-notices/1.0'}),timeout=20) as response:return response.read()
        except Exception:
            if attempt==2:raise
            time.sleep(.3)

def main():
    OUT.mkdir(parents=True,exist_ok=True);jobs=[];records=[];errors=[]
    def add(name,url,component,revision):jobs.append((name,url,component,revision))
    for name in ['LICENSE.txt','COPYING.txt']:
        add('cython/'+name,'https://raw.githubusercontent.com/cython/cython/3.3.1/'+name,'Cython','3.3.1')
    for name in ['LICENSE.txt','third-party-programs.txt']:
        add('oidn/'+name,'https://raw.githubusercontent.com/RenderKit/oidn/v2.5.1/'+name,'Open Image Denoise','2.5.1')
    for repository,folder in [('pyside/pyside-setup','pyside'),('qt/qtbase','qtbase')]:
        url=f'https://code.qt.io/cgit/{repository}.git/tree/LICENSES?h=6.10.1'
        html=get(url).decode();names=sorted(set(re.findall(r'LICENSES/([^?<>\'\"]+)',html)))
        if not names:raise ValueError('No source license files: '+url)
        for name in names:
            add(folder+'/'+name,f'https://code.qt.io/cgit/{repository}.git/plain/LICENSES/{name}?h=6.10.1',repository,'6.10.1')
        if folder=='qtbase':add(folder+'/REUSE.toml',f'https://code.qt.io/cgit/{repository}.git/plain/REUSE.toml?h=6.10.1',repository,'6.10.1')
    # Resolve the exact submodule revisions recorded by the installed renderer
    # releases, rather than taking license text from a moving default branch.
    dependencies=[]
    for repository,revision in [('mitsuba-renderer/mitsuba3','v3.9.1'),('mitsuba-renderer/drjit','v1.5.0')]:
        url=f'https://api.github.com/repos/{repository}/contents/ext?ref={revision}'
        entries=json.loads(get(url));records.append({'component':repository,'revision':revision,'dependency_listing_url':url,'dependencies':entries})
        for entry in entries:
            match=re.match(r'https://github.com/(.+)/tree/([a-f0-9]+)',entry.get('html_url',''))
            if match:dependencies.append((entry['name'],match.group(1),match.group(2)))
    def collect(dependency):
        name,repository,revision=dependency
        entries=json.loads(get(f'https://api.github.com/repos/{repository}/contents?ref={revision}'))
        found=[]
        for entry in entries:
            if entry['type']=='file' and any(term in entry['name'].lower() for term in ['license','copying','copyright','notice']):
                found.append((name+'/'+entry['name'],entry['download_url'],repository,revision))
        # Several small header libraries retain their copyright and license in
        # the README or header itself instead of a standalone LICENSE file.
        if not found:
            for entry in entries:
                if entry['type']=='file' and (entry['name'].lower().startswith('readme') or entry['name'] in ['tinyformat.h','rgb2spec.h','pugixml.hpp']):
                    found.append((name+'/'+entry['name'],entry['download_url'],repository,revision))
        return found
    for dependency,found in zip(sorted(set(dependencies)),concurrent.futures.ThreadPoolExecutor(4).map(collect,sorted(set(dependencies)))):
        jobs.extend(found)
        if not found:errors.append({'component':dependency[1],'error':'No root license or README found'})
    def save(job):
        name,url,component,revision=job;path=OUT/name;path.parent.mkdir(parents=True,exist_ok=True)
        data=path.read_bytes() if path.is_file() else get(url);path.write_bytes(data)
        return {'component':component,'revision':revision,'source_url':url,'path':str(path.relative_to(ROOT)),'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        futures={pool.submit(save,job):job for job in jobs}
        for future in concurrent.futures.as_completed(futures):
            try:records.append(future.result())
            except Exception as exc:errors.append({'job':futures[future],'error':str(exc)})
    report={'purpose':'Original license and copyright texts for native wheel contents; exact upstream revisions retained.','files':sorted([r for r in records if r.get('path')],key=lambda r:r['path']),'dependency_sources':[r for r in records if r.get('dependencies')],'errors':errors}
    (ROOT/'runtime/licenses/upstream-sources.json').write_text(json.dumps(report,indent=2));print(json.dumps({'downloaded_notices':len(report['files']),'errors':errors},indent=2))
    if errors:raise SystemExit(1)

if __name__=='__main__':main()
