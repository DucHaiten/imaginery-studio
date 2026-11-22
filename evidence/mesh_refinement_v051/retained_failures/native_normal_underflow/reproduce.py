"""Read the retained pre-guard PLY with the actual current native consumer."""
from pathlib import Path
import hashlib
import json
import math
import numpy as np
import mitsuba as mi

mi.set_variant('llvm_ad_rgb')
path = Path(__file__).with_name('normal-underflow.ply')
mesh = mi.load_dict({'type': 'ply', 'filename': str(path.resolve())})
normal = np.asarray(mi.traverse(mesh)['vertex_normals']).reshape(-1, 3)[-1]
safe = lambda x: float(x) if math.isfinite(float(x)) else 'NaN' if math.isnan(float(x)) else 'Infinity' if x > 0 else '-Infinity'
result = {'artifact': str(path.resolve()), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
          'native_variant': mi.variant(), 'mitsuba_version': mi.__version__,
          'loaded_centroid_normal': [safe(x) for x in normal],
          'native_normal_finite': bool(np.isfinite(normal).all()),
          'scope': 'Observed Float32 normalize-on-load defect in this retained candidate, before the centroid-refinement normalizability guard'}
Path(__file__).with_name('observed-result.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
