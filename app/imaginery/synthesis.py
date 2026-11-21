"""Finite typed arithmetic synthesis with sealed, separately supplied validation.

The search receives public examples and an explicit finite grammar.  It does not
read validation examples, previous validation outputs or expected result files.
It enumerates syntax, never identifies programs just because training outputs
coincide.  Qualification is a separate operation on immutable candidate bytes.
"""
from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass
import hashlib
import inspect
import itertools
import json
import math
import marshal
from pathlib import Path
import time
import uuid

from .store import atomic_json, digest
from .file_lock import exclusive_file_lock

SCHEMA = 'imaginery.typed-synthesis/1'
IR_SCHEMA = 'imaginery.finite-arithmetic-ir/2'
DIMENSIONS = ('mass', 'length', 'time', 'current', 'temperature', 'amount', 'luminosity')
DIM_ALIASES = {'M':'mass', 'L':'length', 'T':'time', 'I':'current', 'K':'temperature',
               'N':'amount', 'J':'luminosity'}
CONSTANTS = {'zero':0.0, 'one':1.0, 'minus_one':-1.0, 'two':2.0, 'half':0.5, 'pi':math.pi}
ARITIES = {'add':2, 'sub':2, 'mul':2, 'div':2, 'neg':1, 'dot':2, 'select_lt':4, 'norm':1}


class DomainError(ValueError):
    """The public domain or an actual intermediate value is not defined."""


class BudgetError(RuntimeError):
    """An admitted finite execution budget was exhausted."""


def _integer(value, name, minimum=1, maximum=1000000):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{name} must be an integer in [{minimum}, {maximum}]')
    return value


def _finite(value, name='value'):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise DomainError(name + ' must be finite numeric data')
    return float(value)


def _dimensions(value):
    if isinstance(value, dict):
        clean = {}
        for key, exponent in value.items():
            key = DIM_ALIASES.get(key, key)
            if key not in DIMENSIONS or type(exponent) is not int or abs(exponent) > 16:
                raise ValueError('Invalid unit dimension')
            if key in clean:
                raise ValueError('Duplicate unit dimension')
            clean[key] = exponent
        return tuple(clean.get(key, 0) for key in DIMENSIONS)
    if isinstance(value, (list, tuple)) and len(value) == 7:
        if not all(type(x) is int and abs(x) <= 16 for x in value):
            raise ValueError('Invalid unit dimension')
        return tuple(value)
    if value is None:
        return (0,) * 7
    raise ValueError('Dimensions need seven integer exponents or named SI dimensions')


@dataclass(frozen=True)
class ValueType:
    size: int
    dimensions: tuple
    frame: str | None = None
    clock: str | None = None
    role: str = 'vector'

    def record(self):
        return {'size':self.size, 'dimensions':list(self.dimensions), 'frame':self.frame,
                'clock':self.clock, 'role':self.role}


def value_type(spec):
    kind = spec.get('kind', 'scalar')
    if kind not in {'scalar', 'vector'}:
        raise ValueError('The admitted arithmetic domain is scalar or finite vector')
    size = 1 if kind == 'scalar' else _integer(spec.get('size', 3), 'vector size', 2, 64)
    frame, clock = spec.get('frame'), spec.get('clock')
    if frame is not None and (not isinstance(frame, str) or not frame):
        raise ValueError('Frame must be an explicit nonempty identity')
    if clock is not None and (not isinstance(clock, str) or not clock):
        raise ValueError('Clock must be an explicit nonempty identity')
    role = spec.get('role', 'scalar' if size == 1 else 'vector')
    if role not in {'scalar', 'vector', 'point'} or (size == 1 and role != 'scalar'):
        raise ValueError('Invalid arithmetic value role')
    return ValueType(size, _dimensions(spec.get('dimensions')), frame, clock, role)


def _interval(spec, typ):
    domain = spec.get('domain')
    if not isinstance(domain, dict) or 'min' not in domain or 'max' not in domain:
        raise ValueError('Each owned input needs an explicit bounded public domain')
    lo, hi = domain['min'], domain['max']
    lo = list(lo) if isinstance(lo, list) else [lo] * typ.size
    hi = list(hi) if isinstance(hi, list) else [hi] * typ.size
    if len(lo) != typ.size or len(hi) != typ.size:
        raise ValueError('Input interval shape mismatch')
    result = tuple((_finite(a, 'lower bound'), _finite(b, 'upper bound')) for a, b in zip(lo, hi))
    if any(a > b for a, b in result):
        raise ValueError('Inverted public input domain')
    if domain.get('nonzero') and any(a <= 0 <= b for a, b in result):
        raise ValueError('A nonzero public domain must have bounds excluding zero')
    return result


def _merge_identity(a, b, name):
    if a is not None and b is not None and a != b:
        raise DomainError('Incompatible ' + name)
    return a if a is not None else b


def combine_type(op, types):
    if op == 'select_lt':
        left,right,yes,no=types
        if left!=right or left.size!=1 or left.role!='scalar':
            raise DomainError('Conditional comparison requires scalar operands with the same units, frame and clock')
        if yes!=no:raise DomainError('Conditional branches require identical output type, units, frame and clock')
        return yes
    if op == 'norm':
        if types[0].size==1 or types[0].role!='vector':raise DomainError('Native norm requires an explicit finite vector')
        return ValueType(1,types[0].dimensions,None,types[0].clock,'scalar')
    if op == 'neg':
        if types[0].role == 'point':
            raise DomainError('An affine point cannot be negated')
        return types[0]
    a, b = types
    frame = _merge_identity(a.frame, b.frame, 'frames')
    clock = _merge_identity(a.clock, b.clock, 'clocks')
    if op in {'add', 'sub'}:
        if a.size != b.size or a.dimensions != b.dimensions:
            raise DomainError('Addition and subtraction require matching shape and units')
        if a.frame != b.frame or a.clock != b.clock:
            raise DomainError('Addition and subtraction require the same frame and clock')
        if a.role == 'point' or b.role == 'point':
            if op == 'sub' and a.role == b.role == 'point':
                role = 'vector'
            elif a.role == 'point' and b.role == 'vector':
                role = 'point'
            elif op == 'add' and a.role == 'vector' and b.role == 'point':
                role = 'point'
            else:
                raise DomainError('Invalid affine point operation')
        else:
            role = a.role
        return ValueType(a.size, a.dimensions, frame, clock, role)
    if a.role == 'point' or b.role == 'point':
        raise DomainError('Affine points require an explicit frame-origin conversion')
    if op == 'dot':
        if a.size == 1 or a.size != b.size or a.frame != b.frame or a.clock != b.clock:
            raise DomainError('Dot product requires vectors in one frame and clock')
        return ValueType(1, tuple(x+y for x,y in zip(a.dimensions,b.dimensions)), None, clock, 'scalar')
    if op == 'mul':
        if a.size > 1 and b.size > 1:
            raise DomainError('Vector multiplication requires an explicit primitive such as dot')
        dimensions = tuple(x+y for x,y in zip(a.dimensions,b.dimensions))
        return ValueType(max(a.size,b.size), dimensions, frame, clock,
                         'scalar' if max(a.size,b.size) == 1 else 'vector')
    if op == 'div':
        if b.size != 1:
            raise DomainError('Arithmetic division requires a scalar denominator')
        dimensions = tuple(x-y for x,y in zip(a.dimensions,b.dimensions))
        return ValueType(a.size, dimensions, frame, clock, a.role)
    raise ValueError('Unadmitted arithmetic operation: ' + str(op))


def combine_interval(op, bounds):
    if op == 'select_lt':
        return tuple((min(a[0],b[0]),max(a[1],b[1])) for a,b in zip(bounds[2],bounds[3]))
    if op == 'norm':
        minimum=math.sqrt(math.fsum((0 if lo<=0<=hi else min(abs(lo),abs(hi)))**2 for lo,hi in bounds[0]))
        maximum=math.sqrt(math.fsum(max(abs(lo),abs(hi))**2 for lo,hi in bounds[0]))
        if not math.isfinite(maximum):raise DomainError('Native norm can overflow in the admitted public domain')
        error=math.ulp(1.0)*8*len(bounds[0])
        return ((max(0,minimum*(1-error)),math.nextafter(maximum*(1+error),math.inf)),)
    if op == 'neg':
        return tuple((-hi,-lo) for lo,hi in bounds[0])
    a,b = bounds
    if op in {'add','sub'}:
        result = tuple((x[0]+y[0],x[1]+y[1]) if op == 'add' else
                       (x[0]-y[1],x[1]-y[0]) for x,y in zip(a,b))
    elif op == 'div':
        lo,hi = b[0]
        if lo <= 0 <= hi:
            raise DomainError('Intermediate denominator can be zero in the public domain')
        reciprocal = (1/hi,1/lo)
        result = tuple((min(x*y for x in v for y in reciprocal),
                        max(x*y for x in v for y in reciprocal)) for v in a)
    elif op in {'mul','dot'}:
        aa = a if len(a)>1 else a*len(b)
        bb = b if len(b)>1 else b*len(a)
        products = [(min(x*y for x in v for y in w),max(x*y for x in v for y in w)) for v,w in zip(aa,bb)]
        result = (tuple(sum(p[i] for p in products) for i in range(2)),) if op == 'dot' else tuple(products)
    else:
        raise ValueError('Unsupported interval operation')
    if not all(math.isfinite(x) for pair in result for x in pair):
        raise DomainError('Intermediate arithmetic can overflow in the public domain')
    return result


def _value_components(value, typ):
    if typ.size == 1:
        return (_finite(value),)
    if not isinstance(value, (list,tuple)) or len(value) != typ.size:
        raise DomainError('Input/output vector shape mismatch')
    return tuple(_finite(x) for x in value)


def _public_input(spec, values):
    if not isinstance(values, dict) or set(values) != set(spec['inputs']):
        raise DomainError('Actual input keys differ from the owned ToolSpec')
    result = {}
    for name, descriptor in spec['inputs'].items():
        typ = value_type(descriptor);interval = _interval(descriptor,typ)
        actual = _value_components(values[name],typ)
        if any(value < lo or value > hi for value,(lo,hi) in zip(actual,interval)):
            raise DomainError('Actual input is outside the admitted public domain: '+name)
        result[name] = actual[0] if typ.size == 1 else list(actual)
    return result


def _calculate(op, values):
    if op == 'select_lt':return copy.deepcopy(values[2] if values[0]<values[1] else values[3])
    if op == 'norm':return _native_norm({'vector':values[0]})
    if op == 'neg':
        a = values[0]
        return [-x for x in a] if isinstance(a,list) else -a
    a,b = values
    aa = a if isinstance(a,list) else [a]
    bb = b if isinstance(b,list) else [b]
    if op == 'dot':
        return math.fsum(x*y for x,y in zip(aa,bb))
    count=max(len(aa),len(bb));aa=aa*count if len(aa)==1 else aa;bb=bb*count if len(bb)==1 else bb
    if op == 'add':result=[x+y for x,y in zip(aa,bb)]
    elif op == 'sub':result=[x-y for x,y in zip(aa,bb)]
    elif op == 'mul':result=[x*y for x,y in zip(aa,bb)]
    elif op == 'div':
        if any(y==0 for y in bb):raise DomainError('Intermediate denominator is zero')
        result=[x/y for x,y in zip(aa,bb)]
    else:raise ValueError('Unknown arithmetic primitive')
    if not all(math.isfinite(x) for x in result):raise DomainError('Nonfinite intermediate result')
    return result[0] if count==1 else result


def normalize_spec(spec):
    spec=copy.deepcopy(spec)
    if not isinstance(spec,dict) or not isinstance(spec.get('id'),str) or not spec['id']:
        raise ValueError('Synthesis requires a stable ToolSpec id')
    inputs=spec.get('inputs')
    if not isinstance(inputs,dict) or not 1 <= len(inputs) <= 16:
        raise ValueError('Finite grammar requires one to sixteen owned inputs')
    for name,descriptor in inputs.items():
        if not isinstance(name,str) or not name.isidentifier() or not isinstance(descriptor,dict):
            raise ValueError('Owned inputs need named typed descriptors')
        if descriptor.get('information','public') != 'public':
            raise ValueError('Only public owned inputs may be search terminals')
        _interval(descriptor,value_type(descriptor))
    output=value_type(spec.get('output',{}))
    if 'domain' in spec.get('output',{}):_interval(spec['output'],output)
    grammar=spec.setdefault('grammar',{})
    operations=grammar.setdefault('operations',['add','sub','mul','div'])
    if not isinstance(operations,list) or not operations or len(set(operations))!=len(operations) or any(x not in ARITIES for x in operations):
        raise ValueError('Grammar contains an unadmitted arithmetic primitive')
    constants=grammar.setdefault('constants',[])
    if not isinstance(constants,list) or any(x not in CONSTANTS for x in constants):
        raise ValueError('Search constants must name admitted generic constants')
    required=spec.setdefault('required_inputs',list(inputs))
    if not isinstance(required,list) or not set(required)<=set(inputs):
        raise ValueError('Required dependency set references an unknown input')
    limits=spec.setdefault('limits',{})
    for name,default,maximum in [('max_nodes',9,19),('max_candidates',200000,2000000),
        ('fuel',10000,1000000),('max_stack',512,100000),('max_array_elements',4096,1000000),
        ('max_allocation_bytes',1000000,100000000),('max_output_bytes',100000,10000000),
        ('max_branches',32,100000),('max_branch_depth',16,128),('max_host_calls',32,10000)]:
        limits[name]=_integer(limits.get(name,default),name,1,maximum)
    timeout=_finite(limits.get('max_seconds',15),'search time budget')
    if not 0 < timeout <= 300:raise ValueError('Search time budget must be positive and at most 300 seconds')
    limits['max_seconds']=timeout
    if spec.get('effects',[]) not in ([],['pure']):
        raise ValueError('Arithmetic grammar admits only pure effects')
    spec['effects']=[]
    _semantic_admission(spec)
    # Canonical serialization is also a strict finite JSON validation.
    json.dumps(spec,sort_keys=True,allow_nan=False)
    return spec


def _semantic_admission(spec):
    meaning=spec.get('meaning','typed_arithmetic')
    if meaning=='instantaneous_force':
        raise DomainError('Finite endpoint velocity samples do not determine instantaneous force')
    if meaning=='constant_mass_average_force':
        conditions=spec.get('assumptions',{})
        required={'constant_mass':True,'inertial_frame':True,'velocity_measure':'center_of_mass',
                  'time_measure':'positive_interval','output_time_kind':'average'}
        if any(conditions.get(key)!=value for key,value in required.items()):
            raise DomainError('Average force requires declared constant mass, COM velocities and one inertial frame')
        target=value_type(spec['output'])
        if target.dimensions != (1,1,-2,0,0,0,0):
            raise DomainError('Average force output has incompatible dimensions')
        velocities=[value_type(x) for x in spec['inputs'].values() if value_type(x).dimensions==(0,1,-1,0,0,0,0)]
        if len(velocities)<2 or len({(x.frame,x.clock,x.size) for x in velocities})!=1 or velocities[0].frame is None:
            raise DomainError('Endpoint velocities must share one explicit inertial frame and clock')
        times=[_interval(x,value_type(x)) for x in spec['inputs'].values() if value_type(x).dimensions==(0,0,1,0,0,0,0)]
        if not times or any(v[0][0]<=0 for v in times):
            raise DomainError('Time intervals must have a strictly positive public domain')


@dataclass
class CandidateNode:
    ast: dict
    typ: ValueType
    interval: tuple
    dependencies: frozenset
    size: int
    values: tuple
    canonical: str


def infer_ast(ast, spec):
    """Recompute every node's static type and domain, without trusting metadata."""
    op=ast.get('op')
    if op=='input':
        name=ast.get('name')
        if name not in spec['inputs']:raise DomainError('AST uses an unowned input')
        descriptor=spec['inputs'][name];typ=value_type(descriptor)
        return typ,_interval(descriptor,typ),frozenset([name])
    if op=='constant':
        name=ast.get('name')
        if name not in spec['grammar']['constants']:raise DomainError('AST uses an unadmitted constant')
        value=CONSTANTS[name]
        return ValueType(1,(0,)*7,None,None,'scalar'),((value,value),),frozenset()
    if op not in spec['grammar']['operations']:raise DomainError('AST uses a removed primitive')
    args=ast.get('args')
    if not isinstance(args,list) or len(args)!=ARITIES[op]:raise ValueError('Malformed typed AST')
    children=[infer_ast(x,spec) for x in args]
    return combine_type(op,[x[0] for x in children]),combine_interval(op,[x[1] for x in children]),frozenset().union(*(x[2] for x in children))


def compile_ir(ast,spec):
    spec=normalize_spec(spec);instructions=[]
    def lower(node):
        args=[lower(child) for child in node.get('args',[])]
        typ,bounds,dependencies=infer_ast(node,spec)
        instruction={'op':'host_call' if node['op']=='norm' else node['op'],'args':args,'type':typ.record(),
                     'domain':[list(x) for x in bounds],'dependencies':sorted(dependencies)}
        if 'name' in node:instruction['name']=node['name']
        if node['op']=='norm':
            instruction['host_operation']='vector.norm'
            instruction['implementation_identity']=host_body_identity(_native_norm,_native_norm_dependencies())
        index=len(instructions);instructions.append(instruction);return index
    output=lower(ast)
    if len(instructions)>spec['limits']['max_nodes']:raise BudgetError('AST exceeds admitted node budget')
    typ,bounds,deps=infer_ast(ast,spec)
    if typ != value_type(spec['output']):raise DomainError('AST output type does not fulfill ToolSpec')
    if 'domain' in spec['output']:
        target_bounds=_interval(spec['output'],typ)
        if any(lo<admitted_lo or hi>admitted_hi for (lo,hi),(admitted_lo,admitted_hi) in zip(bounds,target_bounds)):
            raise DomainError('AST output domain exceeds the declared ToolSpec output contract')
    if not set(spec['required_inputs']) <= deps:raise DomainError('AST omits a required public dependency')
    result={'schema':IR_SCHEMA,'instructions':instructions,'output':output,'spec':spec,
            'effect_set':[],'dependency_set':sorted(deps),'spec_sha256':digest(spec)}
    result['program_sha256']=digest(result)
    return result


def _verify_ir(program):
    if program.get('schema')!=IR_SCHEMA:raise ValueError('Unknown finite IR schema')
    payload={k:v for k,v in program.items() if k!='program_sha256'}
    if digest(payload)!=program.get('program_sha256'):raise ValueError('Finite IR bytes changed since compilation')
    spec=normalize_spec(program['spec'])
    if digest(spec)!=program['spec_sha256']:raise ValueError('Finite IR ToolSpec changed')
    if not isinstance(program.get('instructions'),list) or not 1<=len(program['instructions'])<=spec['limits']['max_nodes']:
        raise BudgetError('Finite IR exceeds the sealed instruction bound')
    nodes=[]
    for index,instruction in enumerate(program['instructions']):
        op=instruction['op'];refs=instruction.get('args',[])
        if not isinstance(refs,list) or any(type(x) is not int or not 0<=x<index for x in refs):
            raise ValueError('Finite IR has forward references, cycles or invalid stack indices')
        if op=='host_call' and instruction.get('host_operation')!='vector.norm':raise ValueError('IR names an unadmitted native host body')
        node={'op':'norm' if op=='host_call' else op}
        if op in {'input','constant'}:
            if refs:raise ValueError('Terminal IR instruction has arguments')
            node['name']=instruction.get('name')
        else:node['args']=[nodes[x] for x in refs]
        typ,bounds,deps=infer_ast(node,spec)
        if instruction.get('type')!=typ.record() or instruction.get('dependencies')!=sorted(deps) or instruction.get('domain')!=[list(x) for x in bounds]:
            raise ValueError('Finite IR type/domain/dependency metadata is not derived from its body')
        nodes.append(node)
    output=program.get('output')
    if type(output) is not int or not 0<=output<len(nodes):raise ValueError('Invalid finite IR output')
    if compile_ir(nodes[output],spec)!=program:raise ValueError('Finite IR has unused or reordered instructions')
    return spec


def execute_ir(program, inputs, *, limits=None):
    """Synchronous owner entry for the checked conditional/async-host interpreter."""
    try:asyncio.get_running_loop()
    except RuntimeError:return asyncio.run(execute_ir_async(program,inputs,limits=limits))
    raise RuntimeError('An async owner must await execute_ir_async rather than nest an event loop')


def _native_norm(values):
    import numpy as np
    return float(np.linalg.norm(values['vector']))


def _native_norm_dependencies():
    import numpy as np
    from numpy._core import _multiarray_umath
    from numpy.linalg import _umath_linalg
    return [np.__file__,np.linalg.__file__,_multiarray_umath.__file__,_umath_linalg.__file__]


def _ir_descriptor(instruction):
    typ=instruction['type'];bounds=instruction['domain'];size=typ['size']
    return {'kind':'scalar' if size==1 else 'vector','size':size,'dimensions':typ['dimensions'],
            'frame':typ['frame'],'clock':typ['clock'],'role':typ['role'],
            'domain':{'min':bounds[0][0] if size==1 else [x[0] for x in bounds],
                      'max':bounds[0][1] if size==1 else [x[1] for x in bounds]}}


async def execute_ir_async(program, inputs, *, limits=None):
    """Execute only the selected branch, with checked stack, fuel and host calls.

    Static checking still proves every admitted branch defined over the public
    domain. Host instructions dispatch the actual pinned NumPy native body via
    the same typed, awaited owner boundary used by other explicit host calls.
    This profile has no arbitrary jumps, unbounded loops or stateful effects.
    """
    spec=_verify_ir(program);inputs=_public_input(spec,inputs)
    budget=dict(spec['limits'])
    for key,value in (limits or {}).items():
        if key not in budget or key=='max_seconds':raise ValueError('Unknown execution budget')
        value=_integer(value,key)
        if value>budget[key]:raise ValueError('Invocation cannot enlarge sealed execution limits')
        budget[key]=value
    values={};trace=[];fuel=budget['fuel'];allocated=0;branches=0;host_calls=0;peak_stack=0;host_receipts=[]
    async def evaluate(index,depth=1,branch_depth=0):
        nonlocal fuel,allocated,branches,host_calls,peak_stack
        if index in values:return values[index]
        instruction=program['instructions'][index]
        size=instruction['type']['size'];fuel-=1+size
        if fuel<0:raise BudgetError('Finite IR instruction fuel exhausted')
        peak_stack=max(peak_stack,depth)
        if depth>budget['max_stack']:raise BudgetError('Finite IR evaluation stack limit exceeded')
        if size>budget['max_array_elements']:raise BudgetError('Finite IR array limit exceeded')
        allocated+=size*8
        if allocated>budget['max_allocation_bytes']:raise BudgetError('Finite IR allocation limit exceeded')
        op=instruction['op']
        if op=='input':value=copy.deepcopy(inputs[instruction['name']])
        elif op=='constant':value=CONSTANTS[instruction['name']]
        elif op=='select_lt':
            branches+=1;branch_depth+=1
            if branches>budget['max_branches']:raise BudgetError('Finite IR branch fuel exhausted')
            if branch_depth>budget['max_branch_depth']:raise BudgetError('Finite IR branch depth exceeded')
            left=await evaluate(instruction['args'][0],depth+1,branch_depth)
            right=await evaluate(instruction['args'][1],depth+1,branch_depth)
            selected=2 if left<right else 3
            value=copy.deepcopy(await evaluate(instruction['args'][selected],depth+1,branch_depth))
            trace.append({'instruction':index,'op':'branch_decision','selected_argument':selected,'fuel_remaining':fuel})
        elif op=='host_call':
            host_calls+=1
            if host_calls>budget['max_host_calls']:raise BudgetError('Finite IR host-call fuel exhausted')
            source_index=instruction['args'][0];vector=await evaluate(source_index,depth+1,branch_depth)
            entry={'function':_native_norm,'identity':instruction['implementation_identity'],'effects':[],
                   'dependency_paths':_native_norm_dependencies(),
                   'inputs':{'vector':_ir_descriptor(program['instructions'][source_index])},
                   'output':_ir_descriptor(instruction)}
            if fuel<1:raise BudgetError('Finite IR host instruction fuel exhausted')
            actual=await execute_host_calls([{'operation':'vector.norm','input':{'vector':vector}}],
                registry={'vector.norm':entry},allowed_effects=(),fuel=fuel,max_calls=1,max_output_bytes=budget['max_output_bytes'])
            fuel=actual['fuel_remaining'];host_receipts.extend(actual['receipts']);value=actual['outputs'][0]
        else:value=_calculate(op,[await evaluate(i,depth+1,branch_depth) for i in instruction['args']])
        parts=value if isinstance(value,list) else [value]
        if len(parts)!=size or not all(math.isfinite(x) for x in parts):raise DomainError('Invalid intermediate result')
        values[index]=value
        trace.append({'instruction':index,'op':op,'value_sha256':digest(value),'fuel_remaining':fuel})
        return value
    value=await evaluate(program['output'])
    result={'value':value,'program_sha256':program['program_sha256'],'input_sha256':digest(inputs),
            'trace':trace,'instructions_executed':len(values),'allocated_numeric_bytes':allocated,
            'fuel_used':budget['fuel']-fuel,'effects':[],'branches_executed':branches,'host_calls_executed':host_calls,
            'peak_stack_depth':peak_stack,'host_receipts':host_receipts}
    if len(json.dumps(result,allow_nan=False).encode())>budget['max_output_bytes']:
        raise BudgetError('Finite IR output byte limit exceeded')
    return result


def host_body_identity(function, dependency_paths=()):
    """Bind an admitted callback to executable code and declared file bytes."""
    code=getattr(function,'__code__',None)
    if code is None:raise ValueError('Host callback needs inspectable code or an explicit Python adapter')
    closure=[]
    for cell in (getattr(function,'__closure__',None) or ()):
        value=cell.cell_contents
        if inspect.ismodule(value):
            filename=getattr(value,'__file__',None)
            if not filename:raise ValueError('Host closure module has no bound file identity')
            closure.append({'module':value.__name__,'sha256':hashlib.sha256(Path(filename).read_bytes()).hexdigest()})
        else:
            try:closure.append(json.loads(json.dumps(value,sort_keys=True,allow_nan=False)))
            except (ValueError,TypeError):raise ValueError('Host closure contains unbound dynamic state')
    files=[]
    source=inspect.getsourcefile(function)
    for path in ([source] if source else [])+list(dependency_paths):
        path=Path(path).resolve();files.append({'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    return digest({'code':hashlib.sha256(marshal.dumps(code)).hexdigest(),
                   'defaults':getattr(function,'__defaults__',None),'closure':closure,'files':files})


async def execute_host_calls(calls, *, registry, allowed_effects=(), fuel=1000,
                             max_calls=32, max_output_bytes=1000000):
    """Finite typed async bridge; callbacks and identities come from the owner.

    This is a separate explicit effect boundary, never available to arithmetic
    enumeration. The owner supplies actual functions and declared typed domains.
    Each call is awaited, independently bounded and traced before publication.
    """
    fuel=_integer(fuel,'host instruction fuel');max_calls=_integer(max_calls,'host call limit')
    if not isinstance(calls,list) or len(calls)>max_calls:raise BudgetError('Host call count exceeds admitted limit')
    results=[];receipts=[];used=0
    for call in calls:
        fuel-=1
        if fuel<0:raise BudgetError('Host instruction fuel exhausted')
        name=call.get('operation');entry=registry.get(name)
        if not entry or not callable(entry.get('function')) or not entry.get('identity'):
            raise ValueError('Typed host operation has no admitted actual body')
        actual_identity=host_body_identity(entry['function'],entry.get('dependency_paths',()))
        if actual_identity!=entry['identity']:raise ValueError('Typed host operation body changed since admission')
        effects=set(entry.get('effects',[]))
        if not effects<=set(allowed_effects):raise ValueError('Host call effects exceed admitted scope')
        arguments=_public_input({'inputs':entry['inputs']},call.get('input'))
        output_type=value_type(entry['output'])
        timeout=_finite(call.get('timeout_seconds',10),'host timeout')
        if not 0<timeout<=60:raise ValueError('Host timeout outside admitted range')
        started=time.perf_counter()
        function=entry['function']
        if inspect.iscoroutinefunction(function):pending=asyncio.create_task(function(arguments))
        else:pending=asyncio.create_task(asyncio.to_thread(function,arguments))
        try:
            value=await asyncio.wait_for(asyncio.shield(pending),timeout=timeout)
        except BaseException:
            # A logical timeout cannot retire a running thread's resource/effects.
            # Drain its actual completion before this owner exits. Hard realtime
            # isolation requires the caller's process-based native owner.
            try:await asyncio.shield(pending)
            except BaseException:pass
            raise
        parts=_value_components(value,output_type)
        if 'domain' in entry['output']:
            domain=_interval(entry['output'],output_type)
            if any(x<lo or x>hi for x,(lo,hi) in zip(parts,domain)):raise DomainError('Host output violates admitted domain')
        used+=len(json.dumps(value,allow_nan=False).encode())
        if used>max_output_bytes:raise BudgetError('Host output allocation limit exceeded')
        if host_body_identity(function,entry.get('dependency_paths',()))!=actual_identity:
            raise ValueError('Host operation implementation changed during execution')
        results.append(value);receipts.append({'operation':name,'implementation_identity':actual_identity,
            'input_sha256':digest(arguments),'output_sha256':digest(value),'effects':sorted(effects),
            'elapsed_seconds':time.perf_counter()-started,'completed':True})
    return {'outputs':results,'receipts':receipts,'fuel_remaining':fuel,'output_bytes':used}


def _matches(value,expected,absolute,relative):
    if isinstance(value,list):
        return isinstance(expected,list) and len(value)==len(expected) and all(_matches(x,y,absolute,relative) for x,y in zip(value,expected))
    expected=_finite(expected,'expected observation')
    return math.isclose(value,expected,rel_tol=relative,abs_tol=absolute)


def _cases(spec,cases,minimum=2):
    if not isinstance(cases,list) or len(cases)<minimum:raise ValueError('At least two independent input observations are required')
    keys=set()
    for case in cases:
        if not isinstance(case,dict) or not {'input','expected'}<=set(case):raise ValueError('Observations require input and measured expected output')
        _value_components(case['expected'],value_type(spec['output']))
        keys.add(_validation_input_identity(spec,case['input']))
    if len(keys)!=len(cases):raise ValueError('Observation inputs must be distinct')
    return keys


def _validation_input_identity(spec,values):
    # The interpreter consumes numeric values, so JSON integer/float spelling
    # and signed zero cannot create a supposedly independent observation.
    normalized=_public_input(spec,values)
    def numeric(value):
        if isinstance(value,list):return [numeric(x) for x in value]
        return 0. if value==0 else value
    return digest({key:numeric(value) for key,value in normalized.items()})


def _partitions(total,count):
    if count==1:
        if total>=1:yield (total,)
        return
    for first in range(1,total-count+2):
        for rest in _partitions(total-first,count-1):yield (first,)+rest


def synthesize(spec,training_cases,*,cancel=None):
    """Typed bottom-up syntax enumeration without semantic-output deduplication."""
    spec=normalize_spec(spec);_cases(spec,training_cases)
    tolerance=spec.get('tolerance',{});absolute=_finite(tolerance.get('absolute',1e-9));relative=_finite(tolerance.get('relative',1e-9))
    if absolute<0 or relative<0:raise ValueError('Output tolerance must be nonnegative')
    target=value_type(spec['output']);required=set(spec['required_inputs'])
    output_bounds=_interval(spec['output'],target) if 'domain' in spec['output'] else None
    by_size={};seen=set();stats={'generated':0,'type_rejected':0,'domain_rejected':0,'duplicate_syntax':0,
                               'evaluated':0,'output_signature_pruning':False,'rejected_candidates':[]}
    stats['native_host_training_calls']=0
    started=time.monotonic();limits=spec['limits'];rejected=[]
    def check_budget():
        if cancel and cancel():raise InterruptedError('Synthesis cancelled')
        if stats['generated']>=limits['max_candidates']:raise BudgetError('Candidate enumeration budget exhausted')
        if time.monotonic()-started>limits['max_seconds']:raise BudgetError('Candidate search time budget exhausted')
    def consider(ast,typ,bounds,deps,size,values):
        canonical=json.dumps(ast,sort_keys=True,separators=(',',':'))
        if canonical in seen:stats['duplicate_syntax']+=1;return None
        seen.add(canonical);node=CandidateNode(ast,typ,bounds,deps,size,tuple(values),canonical)
        by_size.setdefault(size,[]).append(node);stats['evaluated']+=1
        if typ==target and required<=deps:
            if output_bounds and any(lo<allowed_lo or hi>allowed_hi for (lo,hi),(allowed_lo,allowed_hi) in zip(bounds,output_bounds)):
                stats['domain_rejected']+=1;return None
            errors=[i for i,(value,case) in enumerate(zip(values,training_cases)) if not _matches(value,case['expected'],absolute,relative)]
            if not errors:return node
            if len(rejected)<64:rejected.append({'ast_sha256':digest(ast),'size':size,'failed_public_case_indices':errors})
        return None
    try:
        for name,descriptor in spec['inputs'].items():
            typ=value_type(descriptor);stats['generated']+=1
            node=consider({'op':'input','name':name},typ,_interval(descriptor,typ),frozenset([name]),1,[c['input'][name] for c in training_cases])
            if node:return _search_result(node,spec,stats,rejected,started)
        for name in spec['grammar']['constants']:
            value=CONSTANTS[name];stats['generated']+=1
            node=consider({'op':'constant','name':name},ValueType(1,(0,)*7,None,None,'scalar'),((value,value),),frozenset(),1,[value]*len(training_cases))
            if node:return _search_result(node,spec,stats,rejected,started)
        for size in range(2,limits['max_nodes']+1):
            # Only earlier sizes are consumed, so no node can contain itself.
            for op in spec['grammar']['operations']:
                arity=ARITIES[op]
                for partition in _partitions(size-1,arity):
                    pools=[by_size.get(n,[]) for n in partition]
                    if any(not x for x in pools):continue
                    for children in itertools.product(*pools):
                        check_budget();stats['generated']+=1
                        try:typ=combine_type(op,[x.typ for x in children])
                        except DomainError:stats['type_rejected']+=1;continue
                        try:bounds=combine_interval(op,[x.interval for x in children])
                        except (DomainError,OverflowError):stats['domain_rejected']+=1;continue
                        values=[_calculate(op,[x.values[i] for x in children]) for i in range(len(training_cases))]
                        if op=='norm':stats['native_host_training_calls']+=len(training_cases)
                        node=consider({'op':op,'args':[x.ast for x in children]},typ,bounds,
                                      frozenset().union(*(x.dependencies for x in children)),size,values)
                        if node:return _search_result(node,spec,stats,rejected,started)
        reason='finite_grammar_exhausted'
    except BudgetError as error:reason=str(error)
    return {'status':'requires_implementation','search_complete':reason=='finite_grammar_exhausted',
            'reason':reason,'scope':'Only this admitted grammar, bounded node size and conservative domain analysis.',
            'not_a_general_unsat_proof':True,'statistics':stats,'rejected_candidates':rejected,
            'frontier':{'max_generated_size':max(by_size,default=0),'retained_syntax_nodes':len(seen)},
            'elapsed_seconds':time.monotonic()-started,'spec_sha256':digest(spec)}


def _search_result(node,spec,stats,rejected,started):
    ir=compile_ir(node.ast,spec)
    return {'status':'candidate','ast':node.ast,'ir':ir,'type':node.typ.record(),
            'dependencies':sorted(node.dependencies),'statistics':stats,'rejected_candidates':rejected,
            'search_complete':False,'scope':'First matching typed body in finite syntax order; independent qualification is still required.',
            'elapsed_seconds':time.monotonic()-started,'spec_sha256':digest(spec)}


class SynthesisFactory:
    def __init__(self,store):
        self.store=store;self.folder=store.project_dir/'recipes'/'synthesis'

    def _path(self,candidate_id):
        if not isinstance(candidate_id,str) or len(candidate_id)!=32 or any(x not in '0123456789abcdef' for x in candidate_id):
            raise ValueError('Invalid sealed synthesis candidate identity')
        return self.folder/candidate_id

    def dependency_basis(self,candidate_id,include_qualification=False):
        """Read the actual sealed inputs consumed by a task without creating files.

        Missing and changed bytes remain part of the dependency record so a
        previously completed task cannot silently reuse a stale result. Runtime
        reads still verify the seal and interpreter before executing anything.
        """
        folder=self._path(candidate_id)
        names=['candidate.json','seal.json']
        if include_qualification:names.append('qualification.json')
        files={}
        for name in names:
            path=folder/name
            files[name]={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()
                         if path.is_file() else None}
        basis={'candidate_id':candidate_id,'files':files,
               'interpreter_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        if (folder/'candidate.json').is_file():
            try:
                record=json.loads((folder/'candidate.json').read_text())
                if record.get('origin',{}).get('kind')=='configured_external_proposal':
                    from .tool_proposal import candidate_origin_basis
                    basis['external_origin']=candidate_origin_basis(record,folder)
            except (OSError,ValueError,KeyError) as exc:
                basis['external_origin']={'unreadable':type(exc).__name__+': '+str(exc)}
        return basis

    def resolve_missing(self,request):
        """Attempt a missing finite arithmetic need once, then qualify separately.

        This owner keeps validation values out of the search call. The immutable
        candidate is written before those values are passed to qualification.
        Failure is retained, with no hidden repair/retry using the exposed split.
        """
        if set(request)-{'spec','training_cases','validation_cases','expected_hash'}:
            raise ValueError('Missing-body synthesis requires an exact typed spec and separate observations')
        validation=copy.deepcopy(request['validation_cases'])
        spec=normalize_spec(request['spec']);_cases(spec,validation)
        candidate=self.synthesize({'spec':spec,'training_cases':request['training_cases'],
                                   'validation_commitment':digest(validation)})
        if candidate['status']!='candidate':
            return {'status':'requires_implementation','candidate':candidate,
                    'reason':'The exact admitted finite grammar has no accepted body within its search budget.'}
        qualification=self.qualify({'candidate_id':candidate['candidate_id'],'validation_cases':validation,
                                   **({'expected_hash':request['expected_hash']} if request.get('expected_hash') else {})})
        return {'status':'qualified' if qualification['status']=='passed' else 'requires_implementation',
                'candidate':candidate,'qualification':qualification,
                'provider':qualification.get('factory',{}).get('provider')}

    def synthesize(self,request):
        if set(request)-{'spec','training_cases','validation_commitment'}:
            raise ValueError('Synthesis input may contain only public spec/training and an opaque validation commitment')
        commitment=request.get('validation_commitment')
        if not isinstance(commitment,str) or len(commitment)!=64 or any(x not in '0123456789abcdef' for x in commitment):
            raise ValueError('Seal a separate validation split commitment before synthesis')
        spec=normalize_spec(request['spec']);cases=copy.deepcopy(request['training_cases'])
        result=synthesize(spec,cases)
        candidate_id=uuid.uuid4().hex;folder=self._path(candidate_id);folder.mkdir(parents=True)
        record={'schema':SCHEMA,'candidate_id':candidate_id,'spec':spec,'training_cases':cases,
                'validation_commitment':commitment,'result':result,'created_ns':time.time_ns(),
                'interpreter_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        atomic_json(folder/'candidate.json',record)
        seal={'candidate_sha256':hashlib.sha256((folder/'candidate.json').read_bytes()).hexdigest(),
              'sealed_ns':time.time_ns(),'validation_values_available_to_search':False}
        atomic_json(folder/'seal.json',seal)
        return {**result,'candidate_id':candidate_id,'sealed':seal,
                'candidate_path':str(folder/'candidate.json'),'qualification':'not_run'}

    def _read(self,candidate_id):
        folder=self._path(candidate_id);record=json.loads((folder/'candidate.json').read_text());seal=json.loads((folder/'seal.json').read_text())
        if hashlib.sha256((folder/'candidate.json').read_bytes()).hexdigest()!=seal['candidate_sha256']:
            raise ValueError('Sealed synthesis candidate bytes changed')
        if hashlib.sha256(Path(__file__).read_bytes()).hexdigest()!=record['interpreter_sha256']:
            raise ValueError('Synthesis interpreter changed since candidate sealing')
        if record['result']['status']!='candidate':raise ValueError('Search frontier has no executable candidate')
        if record.get('origin'):
            from .tool_proposal import verify_candidate_origin
            verify_candidate_origin(record,folder)
        return folder,record,seal

    def qualify(self,request):
        folder,record,seal=self._read(request['candidate_id']);cases=copy.deepcopy(request['validation_cases']);spec=record['spec']
        if digest(cases)!=record['validation_commitment']:raise ValueError('Validation values differ from the presealed independent split')
        validation_inputs=_cases(spec,cases);training_inputs=_cases(spec,record['training_cases'])
        if validation_inputs&training_inputs:raise ValueError('Independent validation repeats public training inputs')
        used_path=self.folder/'validation-use.json'
        with exclusive_file_lock(self.folder/'validation-use.lock'):
            old=json.loads(used_path.read_text()) if used_path.is_file() else {}
            if old.get('schema')=='imaginery.validation-exposure/3':used=old
            else:
                # Recover input identities from retained earlier qualifications.
                # A legacy interrupted exposure without those identities cannot
                # establish a new candidate's validation independence.
                splits=old['splits'] if old.get('schema')=='imaginery.validation-exposure/2' else old
                used={'schema':'imaginery.validation-exposure/3','splits':dict(splits),'inputs':{},'unresolved_legacy':[]}
                for commitment,prior_id in splits.items():
                    prior_path=self._path(prior_id)/'qualification.json'
                    if not prior_path.is_file():used['unresolved_legacy'].append(prior_id);continue
                    prior_result=json.loads(prior_path.read_text())
                    if prior_result.get('validation_commitment')!=commitment:
                        raise ValueError('Legacy validation exposure differs from its retained qualification')
                    checks=prior_result.get('checks',[])
                    if not checks:used['unresolved_legacy'].append(prior_id)
                    for checked in checks:
                        identity=checked.get('typed_input_sha256')
                        if not isinstance(identity,str) or len(identity)!=64:
                            used['unresolved_legacy'].append(prior_id);continue
                        used['inputs'][identity]=prior_id
            prior=used['splits'].get(record['validation_commitment'])
            if prior and prior!=record['candidate_id']:
                raise ValueError('This withheld split was already exposed; a new candidate needs fresh validation')
            if any(identity!=record['candidate_id'] for identity in used.get('unresolved_legacy',[])):
                raise ValueError('Cannot establish validation independence from a legacy interrupted exposure')
            overlap={identity:used['inputs'][identity] for identity in validation_inputs
                     if identity in used['inputs'] and used['inputs'][identity]!=record['candidate_id']}
            if overlap:
                raise ValueError('Validation inputs were already exposed; reordering, relabelling or mixing a split cannot make them independent')
            used['splits'][record['validation_commitment']]=record['candidate_id']
            for identity in validation_inputs:used['inputs'][identity]=record['candidate_id']
            # Commit all exposure identities before evaluating any expected value,
            # so a crash between observations does not restore heldout status.
            atomic_json(used_path,used)
        if (folder/'qualification.json').is_file():
            return json.loads((folder/'qualification.json').read_text())
        tolerance=spec.get('tolerance',{});absolute=tolerance.get('absolute',1e-9);relative=tolerance.get('relative',1e-9)
        receipts=[]
        for case in cases:
            actual=execute_ir(record['result']['ir'],case['input'])
            receipts.append({'input_sha256':digest(case['input']),'typed_input_sha256':_validation_input_identity(spec,case['input']),
                'expected_sha256':digest(case['expected']),
                'observed':actual,'passed':_matches(actual['value'],case['expected'],absolute,relative)})
        passed=all(x['passed'] for x in receipts)
        result={'candidate_id':record['candidate_id'],'status':'passed' if passed else 'failed',
                'sealed_ns':seal['sealed_ns'],'validated_ns':time.time_ns(),'candidate_sha256':seal['candidate_sha256'],
                'validation_commitment':record['validation_commitment'],'checks':receipts,
                'scope':'Declared finite pure arithmetic domain; no general semantic or physical claim beyond the sealed assumptions.'}
        if passed:
            from .capabilities import ToolFactory
            program=record['result']['ir'];interpreter_hash=record['interpreter_sha256']
            code=('import hashlib, json\nfrom pathlib import Path\nfrom imaginery import synthesis\n'
                  +'PROGRAM = json.loads('+repr(json.dumps(program,sort_keys=True))+')\n'
                  +'def run(values):\n'
                  +'    if hashlib.sha256(Path(synthesis.__file__).read_bytes()).hexdigest() != '+repr(interpreter_hash)+':\n'
                  +'        raise ValueError("Sealed finite interpreter changed")\n'
                  +'    return synthesis.execute_ir(PROGRAM, values)\n')
            qualification=[]
            for case in cases:
                expected=case['expected'];values=expected if isinstance(expected,list) else [expected];checks=[]
                for i,value in enumerate(values):
                    path='value.'+str(i) if isinstance(expected,list) else 'value';margin=max(absolute,abs(value)*relative)
                    checks.append({'path':path,'min':value-margin,'max':value+margin,'finite':True})
                qualification.append({'input':case['input'],'checks':checks})
            provider_spec={'id':spec['id'],'version':spec.get('version','1'),'input_type':'object','output_type':'object',
                'units':'mixed','frame':spec['output'].get('frame','none'),'domain':'typed_arithmetic',
                'synthesis_candidate':record['candidate_id'],'typed_spec':spec,
                'synthesis_seal':seal,'resources':{'cpu':1,'ram_bytes':256000000}}
            if spec.get('semantic_signature') is not None:
                provider_spec['semantic_signature']=copy.deepcopy(spec['semantic_signature'])
                provider_spec['pure']=True;provider_spec['effects']=[]
            build={'spec':provider_spec,'code':code,'qualification_cases':qualification}
            if request.get('expected_hash'):build['expected_hash']=request['expected_hash']
            result['factory']=ToolFactory(self.store).build(build)
        atomic_json(folder/'qualification.json',result)
        return result

    def invoke(self,request):
        folder,record,_=self._read(request['candidate_id'])
        path=folder/'qualification.json'
        if not path.is_file() or json.loads(path.read_text()).get('status')!='passed':
            raise ValueError('Independent qualification is required before normal use')
        from .capabilities import CapabilityRegistry,ToolFactory
        found=CapabilityRegistry(self.store).resolve({'operation':record['spec']['id']})
        provider=found['provider']
        if not provider or provider.get('synthesis_candidate')!=record['candidate_id']:
            raise ValueError('Current provider is not this sealed synthesis candidate')
        return ToolFactory(self.store).invoke(provider,request['input'])
