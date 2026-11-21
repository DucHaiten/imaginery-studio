"""Native actor LBS adapter. Source binding identity stays on the authored rest mesh.

The native worker consumes float32, CSR influences and column-vector affine
frames. Its geometric normals are distinct from authored skin normals.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

import numpy as np


def deformation_options(value=None):
    value = dict(value or {})
    if set(value) - {'backend', 'normal_policy'}:
        raise ValueError('Unknown actor deformation option')
    backend = value.get('backend', 'cpu')
    policy = value.get('normal_policy', 'skin')
    if backend not in {'cpu', 'd3d12', 'd3d12_warp'}:
        raise ValueError('Actor deformation backend must be cpu, d3d12 or d3d12_warp')
    if policy not in {'skin', 'geometry'}:
        raise ValueError('Actor normal policy must be skin or geometry')
    return {'backend': backend, 'normal_policy': policy}


def _identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def actor_request(vertices, faces, rig, skin, kinematics, *, morph_offsets=None,
                  uv=None, backend='d3d12'):
    """Convert a validated native actor binding into the complete native ABI.

    Actor joint frames and vertices are in the same entity-local metre frame.
    Entity world transforms remain outside deformation, as in the CPU path.
    Generations are deterministic tokens of retained content, not wall clocks.
    The complete hashes are also retained in adapter identity for validation.
    """
    from .actors import mesh_identity, validate_rig
    from .meshes import validate_mesh_arrays
    validate_rig(rig)
    checked = validate_mesh_arrays(vertices, faces)
    vertices, faces = checked['vertices'], checked['faces']
    if skin.get('mesh_identity') != mesh_identity(vertices, faces) or skin.get('rig_identity') != rig['identity']:
        raise ValueError('Skin binding is stale for the original actor rest mesh or rig')
    order = [joint['id'] for joint in rig['joints']]
    if skin.get('joint_order') != order or kinematics.get('rig_identity') != rig['identity']:
        raise ValueError('Actor GPU palette order or rig identity differs')
    joints = np.asarray(skin['joint_indices'])
    weights = np.asarray(skin['weights'], dtype=np.float64)
    if (joints.shape != (len(vertices), 4) or joints.dtype.kind not in 'iu'
            or weights.shape != joints.shape or not np.isfinite(weights).all()
            or np.any(weights < 0) or np.any(joints < 0) or np.any(joints >= len(order))
            or not np.allclose(weights.sum(axis=1), 1, rtol=0, atol=1e-6)):
        raise ValueError('Actor GPU binding requires every normalized N by 4 influence')
    rest = [joint['rest_world_matrix'] for joint in rig['joints']]
    pose = [kinematics['world_matrices'][name] for name in order]
    request = {'rest_positions': vertices.tolist(), 'faces': faces.tolist(),
               'bone_rest_world': copy.deepcopy(rest), 'bone_pose_world': copy.deepcopy(pose),
               'mesh_rest_world': np.eye(4).tolist(), 'mesh_pose_world': np.eye(4).tolist(),
               'influences': {'offsets': (np.arange(len(vertices)+1)*4).tolist(),
                              'joints': joints.reshape(-1).tolist(), 'weights': weights.reshape(-1).tolist()},
               'require_tangents': False, 'backend': backend}
    if uv is not None:
        texture = np.asarray(uv, dtype=float)
        if texture.shape != (len(vertices), 2) or not np.isfinite(texture).all():
            raise ValueError('Actor UV must remain finite N by 2')
        request['uv'] = texture.tolist()
    if morph_offsets is not None:
        delta = np.asarray(morph_offsets, dtype=float)
        if delta.shape != vertices.shape or not np.isfinite(delta).all():
            raise ValueError('Actor morph offsets must be finite N by 3 in the rest frame')
        request['morphs'] = [{'mode': 'delta', 'positions': delta.tolist(), 'weight': 1.0}]
    mesh_hash = _identity({'vertices': request['rest_positions'], 'faces': request['faces'],
                           'influences': request['influences'], 'morphs': request.get('morphs'), 'uv': request.get('uv')})
    palette_hash = _identity({'rest': rest, 'pose': pose, 'joint_order': order})
    for name, digest in (('mesh', mesh_hash), ('palette', palette_hash)):
        request[name+'_generation'] = request['expected_'+name+'_generation'] = int(digest[:8], 16)
    identity = {'schema': 'imaginery.actor-gpu-adapter.v1', 'rest_mesh_identity': skin['mesh_identity'],
                'rig_identity': rig['identity'], 'mesh_content_sha256': mesh_hash,
                'palette_content_sha256': palette_hash, 'joint_order': order,
                'coordinate_frame': 'entity-local metres; entity world transform remains in scene',
                'matrix_convention': 'row-major affine matrices acting on column vectors',
                'influence_count': int(joints.size), 'morph_before_skin': morph_offsets is not None}
    # Exercise the same complete preflight used by execution before returning a plan.
    from .gpu_deform import prepare
    packed = prepare(request)
    identity['packed_input_sha256'] = packed['input_sha256']
    return request, identity


def deform_actor(vertices, faces, rig, skin, kinematics, *, normals=None, uv=None,
                 morph_offsets=None, backend='d3d12', normal_policy='skin', root=None, output_dir=None):
    options = deformation_options({'backend': backend, 'normal_policy': normal_policy})
    request, identity = actor_request(vertices, faces, rig, skin, kinematics,
                                      morph_offsets=morph_offsets, uv=uv, backend=options['backend'])
    from .gpu_deform import execute
    package = Path(root or os.environ.get('IMAGINERY_ROOT', Path(__file__).resolve().parents[2]))
    result = execute(request, package, output_dir=output_dir)
    if result.get('status') != 'completed' or result['receipt'].get('input_sha256') != identity['packed_input_sha256']:
        raise ValueError('Actor native result does not identify its complete packed input')
    positions = np.asarray(result['positions'], dtype=float)
    if positions.shape != np.asarray(vertices).shape or not np.isfinite(positions).all():
        raise ValueError('Actor native positions have an invalid shape or value')
    output_normals = None
    if options['normal_policy'] == 'geometry':
        output_normals = np.asarray(result['normals'], dtype=float)
    elif normals is not None:
        # Preserve the existing CPU skin-normal contract explicitly. The GPU
        # geometric normal is retained in its receipt/output, never substituted.
        indices = np.asarray(skin['joint_indices'], dtype=int)
        weights = np.asarray(skin['weights'], dtype=float)
        matrices = np.asarray([np.asarray(kinematics['world_matrices'][j['id']]) @
                               np.asarray(j['inverse_bind_matrix']) for j in rig['joints']])
        output_normals = np.einsum('nk,nkij,nj->ni', weights, matrices[indices, :3, :3], np.asarray(normals))
        lengths = np.linalg.norm(output_normals, axis=1)
        if np.any(lengths <= 0):
            raise ValueError('Skin pose collapsed a normal direction')
        output_normals /= lengths[:, None]
    from .meshes import validate_mesh_arrays
    checked = validate_mesh_arrays(positions, faces, output_normals)
    identity.update(backend=backend, normal_policy=normal_policy,
                    normal_execution='CPU authored skin transform' if normal_policy == 'skin' else 'native triangle gather',
                    native_receipt=result['receipt'], receipt_path=result.get('receipt_path'))
    return {'vertices': checked['vertices'].tolist(), 'faces': checked['faces'].tolist(),
            'normals': None if checked['normals'] is None else checked['normals'].tolist(),
            'kinematics': kinematics, 'method': 'owned D3D12 morph then linear blend skinning',
            'deformation': identity}
