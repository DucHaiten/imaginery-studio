"""Small, audited semantic contracts for existing native measurement routes.

These signatures describe supplied arrays and actual result paths. They do not
infer a scene specification from prose or make a measured value a quality proof.
"""
from __future__ import annotations

import copy
from pathlib import Path


def _contract(denotation, typ, port, *, units='1', frame='none', state='immutable', **extra):
    return {'denotation': denotation, 'type': typ, 'units': units, 'frame': frame,
            'clock': 'static', 'information': ['public'], 'state': state,
            'subject': '?observation_set', 'port': port, **extra}


def signature(operation):
    """Return only a reviewed contract with arguments the existing route accepts."""
    if operation == 'geometry.intersections':
        value = {
            'inputs': {
                'vertices': _contract('mesh_vertex_positions', 'array', 'vertices',
                    units='m', frame='?world_frame', shape=[-1, 3], dtype='number'),
                'faces': _contract('mesh_triangle_indices', 'array', 'faces',
                    shape=[-1, 3], dtype='integer'),
            },
            'outputs': {
                'intersection_count': {'path': 'intersections', 'contract': _contract(
                    'triangle_surface_intersection_count', 'scalar', 'intersection_count',
                    state='measured', domain={'min': 0})},
                'complete': {'path': 'complete', 'contract': _contract(
                    'triangle_pair_scan_complete', 'boolean', 'complete', state='measured')},
            },
            'scope': 'Raw supplied triangles; default native tolerance and pair budget; shared borders excluded.',
        }
    elif operation == 'reference.calibrate':
        value = {
            'inputs': {
                'world_points': _contract('camera_control_world_points', 'array', 'world_points',
                    units='m', frame='?world_frame', shape=[-1, 3], dtype='number'),
                'image_points': _contract('camera_control_image_points', 'array', 'image_points',
                    units='px', frame='image_xy', shape=[-1, 2], dtype='number'),
                'camera': _contract('camera_calibration_seed', 'object', 'camera_seed',
                    units='mixed', frame='?world_frame'),
            },
            'outputs': {
                'camera': {'path': 'camera', 'contract': _contract(
                    'camera_fitted_to_supplied_controls', 'object', 'fitted_camera',
                    units='mixed', frame='?world_frame', state='measured')},
                'rms_px': {'path': 'rms_px', 'contract': _contract(
                    'control_point_reprojection_rms', 'scalar', 'rms_px', units='px',
                    frame='image_xy', state='measured', domain={'min': 0})},
            },
            'scope': 'Supplied 3D/2D controls only; no view_id means the route does not edit the scene.',
        }
    else:
        return None
    # Native calls here read supplied values and return measurements. A failed
    # or incomplete measurement still retains its ordinary route status.
    return {**copy.deepcopy(value), 'effects': [], 'cost': 1,
            'cost_basis': 'one native measurement invocation, not an elapsed-time estimate'}


def dependencies(operation):
    """Implementation files used by the two admitted wrappers."""
    names = {
        'geometry.intersections': ('geometry_v050.py', 'meshes.py'),
        'reference.calibrate': ('extension_routes.py', 'reference.py', 'reconstruction.py'),
    }.get(operation, ())
    return [Path(__file__), *(Path(__file__).with_name(name) for name in names)]
