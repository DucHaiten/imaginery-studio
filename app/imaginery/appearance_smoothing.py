"""Source-owned Catmull-Clark smoothing of attached quad surfaces.

Geometry is smoothed on an explicitly welded cage. Each source triangle keeps
its own piecewise-linear UV chart. The ordinary attachment reader remains the
owner of live skin, morph and joint inputs after one atomic source replacement.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np

from .appearance_hair import (_read_binding, _checked, _mesh, _arrays, _document,
                              _reference, _binding_identity, bind_attachment)
from .geometry_v050 import _normals
from .meshes import validate_mesh_arrays
from .reconstruction_surface import catmull_clark_operator, catmull_clark_surface


SCHEMA = 'imaginery.attachment-quad-smoothing.v1'


def _integer_array(value, shape, label):
    result = np.asarray(value)
    if result.dtype.kind not in 'iu' or result.shape != shape:
        raise ValueError(label + ' must have the declared integer dimensions')
    return result.astype(np.int64)


def _manifold_quads(quads, vertex_count):
    """Require an oriented manifold with one connected face fan per vertex."""
    edges = {}
    incident = [[] for _ in range(vertex_count)]
    for face_id, polygon in enumerate(quads):
        if len(set(map(int, polygon))) != 4:
            raise ValueError('A welded quad must have four distinct corners')
        for v in polygon:
            incident[int(v)].append(face_id)
        for i, a in enumerate(polygon):
            b = polygon[(i + 1) % 4]
            edges.setdefault(tuple(sorted((int(a), int(b)))), []).append((face_id, int(a), int(b)))
    fan_links = [[] for _ in range(vertex_count)]
    for (a, b), uses in edges.items():
        if len(uses) > 2:
            raise ValueError('Smoothing requires a manifold quad cage')
        if len(uses) == 2:
            if uses[0][1:] != uses[1][1:][::-1]:
                raise ValueError('Smoothing requires consistently oriented shared edges')
            for v in (a, b):
                fan_links[v].append((uses[0][0], uses[1][0]))
    for v, faces in enumerate(incident):
        if not faces:
            raise ValueError('Every smoothing cage vertex must belong to a source quad')
        neighbors = {face: set() for face in faces}
        for a, b in fan_links[v]:
            neighbors[a].add(b); neighbors[b].add(a)
        reached, pending = set(), [faces[0]]
        while pending:
            face = pending.pop()
            if face not in reached:
                reached.add(face); pending.extend(neighbors[face] - reached)
        if len(reached) != len(faces):
            raise ValueError('Smoothing requires one connected face fan at each vertex')


def _retained_makehuman_cage(document, current, root):
    """Read exact original polygon/corner ancestry, retaining present edits."""
    from .oral_makehuman import _obj
    witness = document
    seen = set()
    owner = tuple(document[key] for key in ('attachment_id', 'entity_id', 'parent_actor_id', 'parent_part_id'))
    reads = []
    while True:
        from .appearance_hair import SCHEMA as VERTEX_SCHEMA, PROFILE as VERTEX_PROFILE
        from .appearance_surface_attachment import SCHEMA as SURFACE_SCHEMA, PROFILE as SURFACE_PROFILE
        if (witness.get('schema'), witness.get('profile')) not in ((VERTEX_SCHEMA, VERTEX_PROFILE), (SURFACE_SCHEMA, SURFACE_PROFILE)):
            raise ValueError('Retained smoothing ancestry has an unsupported binding schema')
        identity = witness.get('identity')
        if identity != _binding_identity(witness) or identity in seen:
            raise ValueError('Retained smoothing ancestry has an invalid or cyclic identity')
        seen.add(identity)
        if tuple(witness.get(key) for key in ('attachment_id', 'entity_id', 'parent_actor_id', 'parent_part_id')) != owner:
            raise ValueError('Retained smoothing ancestry changed its source owner')
        if witness.get('child_topology') != document['child_topology']:
            raise ValueError('Retained smoothing ancestry changed its source topology')
        if witness.get('recipe', {}).get('profile') == 'makehuman_hm08_cards':
            break
        previous = witness.get('previous_binding')
        if previous is None:
            raise ValueError('Attachment has no retained MakeHuman quad ancestry')
        reads.append(copy.deepcopy(previous))
        witness = json.loads(_checked(previous, root).read_text())
    recipe = witness['recipe']
    refs = [recipe['sources']['obj'], recipe['correspondence']]
    reads.extend(copy.deepcopy(refs))
    raw_vertices, raw_uv, polygons, _ = _obj(_checked(refs[0], root))
    if not polygons or any(len(face) != 4 for face in polygons):
        raise ValueError('Retained smoothing profile requires an all-quad source')
    with np.load(_checked(refs[1], root), allow_pickle=False) as archive:
        obj_indices = archive['obj_vertex_indices'].copy()
        uv_indices = archive['obj_uv_indices'].copy()
        source_triangles = archive['obj_triangle_vertices'].copy()
    # Reconstruct the original importer corner order, independently of the
    # claimed correspondence arrays, before using any weld relationship.
    pairs, lookup, triangles = [], {}, []
    for polygon in polygons:
        for k in (1, 2):
            triangle = []
            for corner in (polygon[0], polygon[k], polygon[k + 1]):
                pair = tuple(map(int, corner))
                if pair not in lookup:
                    lookup[pair] = len(pairs); pairs.append(pair)
                triangle.append(pair[0])
            triangles.append(triangle)
    expected = np.asarray(pairs, dtype=np.int64)
    if (obj_indices.dtype.kind not in 'iu' or uv_indices.dtype.kind not in 'iu'
            or not np.array_equal(obj_indices, expected[:, 0])
            or not np.array_equal(uv_indices, expected[:, 1])
            or not np.array_equal(source_triangles, np.asarray(triangles))
            or len(expected) != len(current['vertices'])
            or np.any(expected[:, 0] < 0) or np.any(expected[:, 0] >= len(raw_vertices))
            or np.any(expected[:, 1] < 0) or np.any(expected[:, 1] >= len(raw_uv))):
        raise ValueError('Retained OBJ corner correspondence differs from its source')
    quads = np.asarray([[lookup[tuple(map(int, corner))] for corner in polygon]
                        for polygon in polygons], dtype=np.int64)
    return {'quads': quads, 'welded_vertex_indices': obj_indices}, reads


def smooth_arrays(current, effective, definition, levels):
    """Pure source transformation; no project mutation or texture resampling."""
    if isinstance(levels, (bool, np.bool_)) or not isinstance(levels, (int, np.integer)) or not 1 <= levels <= 3:
        raise ValueError('Surface smoothing requires one to three integer levels')
    if not isinstance(definition, dict) or set(definition) != {'quads', 'welded_vertex_indices'}:
        raise ValueError('Explicit smoothing cage requires quads and welded_vertex_indices')
    count = len(current['vertices'])
    quads = np.asarray(definition['quads'])
    if quads.dtype.kind not in 'iu' or quads.ndim != 2 or quads.shape[1] != 4 or not len(quads):
        raise ValueError('Surface smoothing quads require a nonempty integer four-corner array')
    if np.any(quads < 0) or np.any(quads >= count):
        raise ValueError('Surface smoothing quad corner is outside its source')
    quads = quads.astype(np.int64)
    wanted_faces = np.stack((quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]), axis=1).reshape(-1, 3)
    if not np.array_equal(wanted_faces, current['faces']):
        raise ValueError('Current triangle order differs from the complete explicit quad cage')
    weld_indices = _integer_array(definition['welded_vertex_indices'], (count,), 'Welded vertex indices')
    if np.any(weld_indices < 0):
        raise ValueError('Welded vertex indices cannot be negative')
    unique, first = np.unique(weld_indices, return_index=True)
    if not np.array_equal(unique, np.arange(len(unique))) or len(np.unique(quads)) != count:
        raise ValueError('Every source vertex and contiguous welded index must be retained')
    effective = np.asarray(effective, dtype=float)
    if effective.shape != (count, 3) or not np.isfinite(effective).all():
        raise ValueError('Effective source rest positions must be finite and complete')
    # Compare before rounding: smoothing may not erase a differential authored
    # seam edit or a distinct parent-rest shift even below Float32 precision.
    if not np.array_equal(effective[first][weld_indices], effective):
        raise ValueError('Current UV duplicates have different geometry; welding would erase an authored edit')
    effective = np.asarray(effective, '<f4').astype(float)
    cage = effective[first]
    welded_quads = weld_indices[quads]
    _manifold_quads(welded_quads, len(cage))
    uv = np.asarray(current.get('uv'), dtype=float)
    if uv.shape != (count, 2) or not np.isfinite(uv).all():
        raise ValueError('Surface smoothing requires complete finite source UV coordinates')
    operator,refined_polygons=catmull_clark_operator(welded_quads,len(cage),levels=levels)
    independent,faces,checked_polygons,triangle_tags=catmull_clark_surface(cage,welded_quads,levels=levels,face_tags=np.arange(len(quads)))
    smooth=operator@cage
    operator_error=float(np.abs(smooth-independent).max())
    operator_bound=64*np.finfo(float).eps*max(float(np.max(np.abs(cage))),np.finfo(float).tiny)
    if operator_error>operator_bound:raise ValueError('Existing subdivision operator and surface evaluator disagree')
    if not all(np.array_equal(a,b) for a,b in zip(refined_polygons,checked_polygons)):
        raise ValueError('Subdivision operator and face evaluator disagree')
    smooth=np.asarray(smooth,'<f4').astype(float)
    validate_mesh_arrays(smooth,faces)
    # Track each child quad in its original unit-square parameter domain.
    # Geometry uses the welded OBJ connectivity. UV remains the original
    # piecewise-linear two-triangle map, including its authored seams and any
    # existing reversed UV triangle. Bilinear UV would fold four source charts.
    uv_weights=np.broadcast_to(np.eye(4),(len(quads),4,4)).copy()
    face_tags=np.arange(len(quads))
    for _ in range(levels):
        centre=uv_weights.mean(axis=1)
        children=[]
        for k in range(4):
            children.append(np.stack((uv_weights[:,k],(uv_weights[:,k]+uv_weights[:,(k+1)%4])/2,
                centre,(uv_weights[:,k]+uv_weights[:,(k-1)%4])/2),axis=1))
        uv_weights=np.stack(children,axis=1).reshape(-1,4,4)
        face_tags=np.repeat(face_tags,4)
    if not np.array_equal(triangle_tags,np.repeat(face_tags,2)):raise ValueError('Face-varying UV order lost source ownership')
    u=uv_weights[:,:,1]+uv_weights[:,:,2];v=uv_weights[:,:,2]+uv_weights[:,:,3]
    diagonal=u-v
    uv_weights=np.where((v<=u)[:,:,None],
        np.stack((1-u,u-v,v,np.zeros_like(u)),axis=2),
        np.stack((1-v,np.zeros_like(u),u,v-u),axis=2))
    if np.any(uv_weights<0) or not np.all(uv_weights.sum(axis=2)==1):
        raise ValueError('Source-triangle UV coordinates are not convex')
    uv64=np.einsum('fck,fkj->fcj',uv_weights,np.asarray(current['uv'])[quads[face_tags]])
    uv32=np.asarray(uv64,'<f4')
    refined_polygons=np.asarray(refined_polygons,int)
    patterns=[];source_faces=[];flipped_diagonals=0
    for f in range(len(refined_polygons)):
        pattern=np.array([[0,1,2],[0,2,3]])
        side=diagonal[f,pattern]
        if np.any((side.min(axis=1)<0)&(side.max(axis=1)>0)):
            pattern=np.array([[0,1,3],[1,2,3]]);flipped_diagonals+=1
            side=diagonal[f,pattern]
        if np.any((side.min(axis=1)<0)&(side.max(axis=1)>0)):
            raise ValueError('A smoothed parameter cell crosses the original UV diagonal')
        patterns.append(pattern)
        source_faces.extend((2*face_tags[f]+(side.mean(axis=1)<0)).tolist())
    patterns=np.asarray(patterns,int);source_faces=np.asarray(source_faces,int)
    faces=np.take_along_axis(refined_polygons[:,None,:],patterns,axis=2).reshape(-1,3)
    validate_mesh_arrays(smooth,faces)
    normals=_normals(smooth,faces)
    lookup={};render_indices=[];geometry_ids=[];render_uv=[];uv_sources=[];uv_shares=[]
    for f,polygon in enumerate(refined_polygons):
        corners=[]
        for corner,vertex in enumerate(polygon):
            tex=uv32[f,corner]
            shares=uv_weights[f,corner]
            # Distinct authored UV vertices remain distinct even when their
            # numeric coordinates coincide. A shared source edge has the same
            # sorted sparse UV stencil on both incident faces.
            stencil=tuple(sorted((int(i),float(w)) for i,w in zip(quads[face_tags[f]],shares) if w>0))
            key=(int(vertex),stencil)
            if key not in lookup:
                lookup[key]=len(geometry_ids);geometry_ids.append(int(vertex));render_uv.append(tex)
                uv_sources.append(quads[face_tags[f]]);uv_shares.append(uv_weights[f,corner])
            corners.append(lookup[key])
        render_indices.extend([[corners[i] for i in triangle] for triangle in patterns[f]])
    geometry_ids=np.asarray(geometry_ids,int)
    arrays={'vertices':smooth[geometry_ids],'faces':np.asarray(render_indices,int),
        'normals':normals[geometry_ids],'uv':np.asarray(render_uv)}
    checked=validate_mesh_arrays(**arrays)
    arrays={k:checked[k].astype(int if k=='faces' else float) for k in arrays}
    def signed_areas(uv):
        a,b=uv[:,1]-uv[:,0],uv[:,2]-uv[:,0]
        return (a[:,0]*b[:,1]-a[:,1]*b[:,0])/2
    original_area=signed_areas(np.asarray(current['uv'])[wanted_faces])
    output_area=signed_areas(arrays['uv'][arrays['faces']])
    exact_triangles=np.take_along_axis(uv64[:,None,:,:],patterns[:,:,:,None],axis=2).reshape(-1,3,2)
    exact_area=signed_areas(exact_triangles)
    exact_sum=np.bincount(source_faces,weights=exact_area,minlength=len(original_area))
    rounding=64*np.finfo(float).eps*(np.abs(original_area)+np.bincount(source_faces,weights=np.abs(exact_area),minlength=len(original_area)))
    if np.any(np.abs(exact_sum-original_area)>rounding):
        raise ValueError('Exact source-triangle UV coverage changed')
    output_sum=np.bincount(source_faces,weights=output_area,minlength=len(original_area))
    area_error=np.abs(output_sum-original_area)
    actual_triangles=arrays['uv'][arrays['faces']]
    delta=actual_triangles-exact_triangles
    edge_a=exact_triangles[:,1]-exact_triangles[:,0];edge_b=exact_triangles[:,2]-exact_triangles[:,0]
    delta_a=delta[:,1]-delta[:,0];delta_b=delta[:,2]-delta[:,0]
    def cross_bound(a,b):return np.abs(a[:,0]*b[:,1])+np.abs(a[:,1]*b[:,0])
    determinant_bound=(cross_bound(edge_a,delta_b)+cross_bound(delta_a,edge_b)+cross_bound(delta_a,delta_b))/2
    area_tolerance=np.bincount(source_faces,weights=determinant_bound,minlength=len(original_area))+rounding
    if np.any(output_area==0) or np.any(np.sign(output_area)!=np.sign(original_area[source_faces])):
        raise ValueError('Face-varying UV subdivision produced a collapsed or reversed source chart')
    if np.any(area_error>area_tolerance):raise ValueError('Face-varying UV subdivision changed source quad coverage')
    if (np.any(arrays['uv'].min(axis=0)<np.asarray(current['uv']).min(axis=0)) or
            np.any(arrays['uv'].max(axis=0)>np.asarray(current['uv']).max(axis=0))):
        raise ValueError('UV subdivision left the retained source coverage bounds')
    new_corners=np.asarray(smooth)[:len(cage)]
    corner_change=np.linalg.norm(new_corners-cage,axis=1)
    mapping={'input_welded_vertex_indices':weld_indices.astype(np.int64),
        'source_effective_rest_positions':effective,'source_welded_control_positions':cage,
        'source_welded_quads':welded_quads.astype(np.int64),'source_uv_split_quads':quads.astype(np.int64),
        'position_operator_data':operator.data,'position_operator_indices':operator.indices,
        'position_operator_indptr':operator.indptr,'position_operator_shape':np.asarray(operator.shape,np.int64),
        'refined_welded_quads':refined_polygons.astype(np.int64),
        'render_welded_vertex_indices':geometry_ids.astype(np.int64),
        'render_uv_source_corner_indices':np.asarray(uv_sources,np.int64),
        'render_uv_source_corner_weights':np.asarray(uv_shares),
        'triangle_source_quad_indices':triangle_tags.astype(np.int64),
        'triangle_source_face_indices':source_faces.astype(np.int64)}
    report={'subdivision':'Existing Studio Catmull-Clark, cubic boundary rule','levels':levels,
        'control_vertices':len(cage),'source_uv_split_vertices':len(effective),'source_quads':len(quads),
        'smooth_welded_vertices':len(smooth),'render_uv_split_vertices':len(arrays['vertices']),
        'result_triangles':len(arrays['faces']),'operator_vs_surface_max_component_error_m':operator_error,
        'operator_vs_surface_error_bound_m':float(operator_bound),
        'source_uv_duplicate_positions_exact':True,
        'control_id_rule':'Input welded cage indices retain their semantic row IDs; their output positions move according to the Catmull-Clark stencil. The complete original cage and CSR mapping are retained.',
        'control_corner_displacement_m':{'median':float(np.median(corner_change)),'maximum':float(corner_change.max())},
        'normals':'Area-weighted geometric normals recomputed on Float32 smoothed welded OBJ topology, then duplicated across UV seams.',
        'uv_rule':'Piecewise-linear face-varying interpolation from the original two UV triangles of each quad, preserving their original diagonal in parameter space. Geometry is independently Catmull-Clark. Distinct source UV stencils preserve seams even at numerically equal coordinates.',
        'uv_original_opposite_sign_triangle_pairs_retained':int(np.sum(np.sign(original_area.reshape(-1,2)[:,0])!=np.sign(original_area.reshape(-1,2)[:,1]))),
        'parameter_cell_diagonals_changed_to_preserve_original_uv_triangle':flipped_diagonals,
        'uv_source_triangle_signed_area_max_error':float(area_error.max()),
        'uv_source_triangle_signed_area_tolerance':'Exact source coverage plus the sum of analytically propagated Float32 vertex-quantization determinant bounds and64 Float64 eps arithmetic allowance',
        'uv_zero_area_triangles':int(np.sum(output_area==0)),'uv_new_reversed_triangles':int(np.sum(np.sign(output_area)!=np.sign(original_area[source_faces]))),
        'source_uv_bounds':[np.asarray(current['uv']).min(axis=0).tolist(),np.asarray(current['uv']).max(axis=0).tolist()],
        'result_uv_bounds':[arrays['uv'].min(axis=0).tolist(),arrays['uv'].max(axis=0).tolist()],
        'mesh_validation':checked['report'],
        'metadata_scope':'Explicit authored smoothing of the supplied current quad cage; no inferred asset metadata flag.',
        'visual_quality_accepted':False}
    return arrays, mapping, report

def smooth_attachment(source, root, args):
    """Build one validated source proposal and immutable operation witness."""
    root = Path(root).resolve()
    attachment_id = args.get('attachment_id')
    reference = source.get('actor_attachments', {}).get(attachment_id)
    if reference is None:
        raise ValueError('Surface smoothing needs an existing attachment owner')
    doc, parent, entity, current, data, anchors = _read_binding(source, root, reference)
    if doc['attachment_id'] != attachment_id:
        raise ValueError('Surface smoothing source key differs from its binding owner')
    if args.get('expected_binding_identity') != doc['identity']:
        raise ValueError('Surface smoothing needs the exact current binding identity')
    if len(current['parts']) != 1 or set(entity.get('geometry', {})) != {'parts'} or len(entity['geometry']['parts']) != 1:
        raise ValueError('Surface smoothing supports one explicitly owned source part')
    old_part = entity['geometry']['parts'][0]
    allowed = {'id', 'path', 'format', 'artifact_sha256', 'vertex_count', 'triangle_count', 'material'}
    if set(old_part) - allowed or entity.get('params'):
        raise ValueError('Surface smoothing cannot migrate additional owned source part metadata')
    input_mesh = _reference(root / old_part['path'], root)
    if old_part.get('artifact_sha256') != input_mesh['sha256']:
        raise ValueError('Surface smoothing source mesh bytes differ from their declared identity')
    profile = args.get('profile', 'explicit_quads')
    reads = [copy.deepcopy(reference), copy.deepcopy(doc['coordinates']), input_mesh]
    if profile == 'retained_makehuman_quads':
        if 'cage' in args:
            raise ValueError('Retained smoothing profile does not accept a replacement cage')
        definition, ancestry_reads = _retained_makehuman_cage(doc, current, root)
        reads.extend(ancestry_reads)
    elif profile == 'explicit_quads':
        definition = args.get('cage')
    else:
        raise ValueError('Unknown surface smoothing source profile')
    parent_points = np.asarray(parent['rest_mesh']['vertices'])[anchors]
    if 'anchor_barycentric_weights' in data:
        parent_points = np.einsum('ni,nij->nj', data['anchor_barycentric_weights'], parent_points)
    effective = np.asarray(current['vertices']) + parent_points - data['anchor_rest_positions']
    arrays, mapping, report = smooth_arrays(current, effective, definition, args.get('levels', 1))
    report['current_effective_rest_carry_max_m'] = float(np.linalg.norm(effective - np.asarray(current['vertices']), axis=1).max())
    # Recheck the actually consumed source bytes before creating new immutable
    # files. Failed preflight never updates a project revision or its inputs.
    for ref in reads:
        _checked(ref, root)
    proposal = copy.deepcopy(source)
    target = next(e for e in proposal['entities'] if e['id'] == doc['entity_id'])
    mapping_ref = _arrays(root, 'quad-smoothing-correspondence', mapping)
    record = {'schema': SCHEMA, 'profile': profile, 'attachment_id': attachment_id,
        'input_mesh': input_mesh, 'input_binding': copy.deepcopy(reference),
        'source_reads': reads, 'correspondence': mapping_ref, 'report': report,
        'owned_writes': ['entities.' + doc['entity_id'] + '.geometry', 'actor_attachments.' + attachment_id],
        'public_operation': 'actor.smooth_surface',
        'source_rule': 'Current effective rest cage including parent-rest shifts; preserve source UV charts; geometric normals recomputed on welded smoothed source',
        'consumer_rule': 'Existing live parent skin/morph clocks and ordinary native/GLB consumers; no frame bake'}
    record_ref = _document(root, 'quad-smoothing-source', record)
    mesh = _mesh(root, old_part['id'], arrays['vertices'], arrays['faces'], arrays['normals'], arrays['uv'])
    if 'material' in old_part:
        mesh['material'] = old_part['material']
    mesh['authoring'] = {'quad_smoothing': record_ref}
    target['geometry']['parts'] = [mesh]
    request = {'actor_id': doc['parent_actor_id'], 'parent_part_id': doc['parent_part_id'],
        'entity_id': doc['entity_id'], 'attachment_id': attachment_id, 'profile': 'explicit',
        'deformation_profile': doc['profile'],
        'exclude_joint_ids': doc['ownership_policy']['excluded_joint_ids'], 'replace_identity': doc['identity']}
    proposal, binding = bind_attachment(proposal, root, request)
    _read_binding(proposal, root, proposal['actor_attachments'][attachment_id])
    expected = copy.deepcopy(source)
    next(e for e in expected['entities'] if e['id'] == doc['entity_id'])['geometry'] = copy.deepcopy(target['geometry'])
    expected['actor_attachments'][attachment_id] = copy.deepcopy(proposal['actor_attachments'][attachment_id])
    if proposal != expected:
        raise AssertionError('Surface smoothing changed protected source')
    for ref in reads:
        _checked(ref, root)
    return proposal, {**binding, 'smoothing': record_ref, 'report': report,
                      'source_profile': profile, 'owned_writes': record['owned_writes'],
                      'parent_source_unchanged': proposal['actors'] == source['actors'],
                      'visual_quality_accepted': False}


def dispatch_smoothing(service, args):
    source = service.store.snapshot()
    revision = source['revision']
    if args.get('expected_revision', revision) != revision:
        from .store import RevisionConflict
        raise RevisionConflict('Surface smoothing operation has a stale source revision')
    proposal, result = smooth_attachment(source, service.store.project_dir, args)
    commit = service.store.execute('source.replace', {'source': proposal, 'script': 'native:actor.smooth_surface'}, revision)
    return {**result, 'revision': commit['revision'], 'effects': commit['effects']}
