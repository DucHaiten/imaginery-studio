"""Independently bind the compact catalogue and five sources to the old archive."""
from pathlib import Path
import hashlib
import json

ROOT=Path(__file__).resolve().parent


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def record(path):
    path=Path(path)
    return {'path':str(path),'sha256':sha(path),'bytes':path.stat().st_size}


plan=json.loads((ROOT/'plan.json').read_text())
original=Path(plan['archive_inventory']['path'])
assert sha(original)==plan['archive_inventory']['sha256']
with original.open() as stream:
    inventory=json.load(stream)
catalogue=json.loads((ROOT/'retained-payload-identities.json').read_text())
assert catalogue['source_inventory']==plan['archive_inventory']
assert catalogue['payload_sha256']==sorted(inventory['objects'])
assert catalogue['payload_count']==len(inventory['objects'])
entries=inventory.get('entries',inventory.get('files'))
assert isinstance(entries,list), list(inventory)
bound=[]
for source in plan['sources']:
    expected=source['retained_archive_entry']
    found=[entry for entry in entries if isinstance(entry,dict) and entry.get('path')==expected['path']
           and all(entry.get(key)==value for key,value in expected.items())]
    assert len(found)==1,(source['id'],len(found))
    path=Path(source['project'])/'project.json'
    assert sha(path)==expected['sha256']==source['project_json_sha256']
    assert path.stat().st_size==expected['size']==source['project_json_bytes']
    bound.append({'source_id':source['id'],'source':record(path),'actual_original_archive_entry':found[0],
                  'exact_retained_archive_identity':True})
result={'schema':'imaginery.retained-consumer-catalogue-verification.v1','passed':True,
    'original_archive_inventory':record(original),'original_inventory_entry_count':len(entries),
    'compact_payload_catalogue':record(ROOT/'retained-payload-identities.json'),
    'exact_sorted_payload_key_set':True,'payload_count':len(inventory['objects']),
    'sources':bound,'executed_harness':record(__file__)}
output=ROOT/'retained-catalogue-verification.json'
assert not output.exists()
output.write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({'passed':True,'retained_sources':len(bound),'inventory_entries':len(entries),
    'payloads':len(inventory['objects']),'path':str(output)}))
