"""One concrete factory body invocation in its own process (not a sandbox)."""
import importlib.util
import json
from pathlib import Path
import sys

def main():
    body,input_path,output_path=map(Path,sys.argv[1:4])
    spec=importlib.util.spec_from_file_location('imaginery_generated_tool',body)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    function=getattr(module,'run',None)
    if not callable(function):raise TypeError('Factory module must define run(input)')
    result=function(json.loads(input_path.read_text(encoding='utf-8')))
    output_path.write_text(json.dumps(result,allow_nan=False,ensure_ascii=False),encoding='utf-8')

if __name__=='__main__':main()
