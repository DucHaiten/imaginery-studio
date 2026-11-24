"""Derive a compact membership index from the immutable retained archive inventory."""
import hashlib
import json
from pathlib import Path

root = Path(__file__).resolve().parent
plan = json.loads((root/'plan.json').read_text())
source = Path(plan['archive_inventory']['path'])
payload = source.read_bytes()
assert hashlib.sha256(payload).hexdigest() == plan['archive_inventory']['sha256']
inventory = json.loads(payload)
value = {'schema':'imaginery.retained-archive-payload-membership.v1',
         'source_inventory':plan['archive_inventory'],
         'payload_sha256':sorted(inventory['objects']),
         'payload_count':len(inventory['objects']),
         'derivation':'Exact sorted key set of the content-addressed immutable inventory objects map.'}
output = root/'retained-payload-identities.json'
assert not output.exists()
output.write_text(json.dumps(value,indent=2)+'\n')
print(json.dumps({'path':str(output),'bytes':output.stat().st_size,'payloads':value['payload_count'],
                  'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}))
