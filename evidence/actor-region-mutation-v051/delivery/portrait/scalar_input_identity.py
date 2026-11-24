"""Independent ordinary-JSON decoded value identity for bounded export inputs."""
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import math
import resource


def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def value_identity(value):
    digest=hashlib.sha256()
    encoder=json.JSONEncoder(sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
    for chunk in encoder.iterencode(value):digest.update(chunk.encode('utf-8'))
    counts={'dict':0,'list':0,'str':0,'int':0,'float':0,'bool':0,'null':0,'negative_float_zero':0}
    def visit(item):
        kind=type(item)
        if kind is dict:
            counts['dict']+=1
            for key,child in item.items():
                if type(key) is not str:raise ValueError('JSON key is not a string')
                visit(child)
        elif kind is list:
            counts['list']+=1
            for child in item:visit(child)
        elif kind is float:
            counts['float']+=1
            if not math.isfinite(item):raise ValueError('Nonfinite input')
            if item==0 and math.copysign(1.0,item)<0:counts['negative_float_zero']+=1
        elif kind is int:counts['int']+=1
        elif kind is bool:counts['bool']+=1
        elif kind is str:counts['str']+=1
        elif item is None:counts['null']+=1
        else:raise ValueError('Unexpected decoded JSON type')
    visit(value)
    return {'canonical_value_sha256':digest.hexdigest(),'type_profile':counts,
            'canonical_encoding':'stdlib JSONEncoder: sorted keys, compact separators, ensure_ascii=False, allow_nan=False; streamed UTF-8 SHA256'}

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('input',type=Path);parser.add_argument('output',type=Path);args=parser.parse_args()
    opener=gzip.open if args.input.suffix=='.gz' else open
    with opener(args.input,'rt',encoding='utf-8') as stream:value=json.load(stream)
    result={'schema':'imaginery.ordinary-json-value-identity.v1','input':{'path':str(args.input),'sha256':sha(args.input),'bytes':args.input.stat().st_size},
            'decoder':'Unmodified Python json.load with default float/int decoders','value_identity':value_identity(value),
            'timeline_time':value.get('timeline',{}).get('time'),'driver_sha256':sha(__file__),
            'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024}
    with args.output.open('x') as stream:json.dump(result,stream,indent=2);stream.write('\n')
    print(json.dumps({'input':str(args.input),'identity':result['value_identity']['canonical_value_sha256'],'timeline_time':result['timeline_time'],'peak_rss_bytes':result['peak_rss_bytes']}),flush=True)

if __name__=='__main__':main()
