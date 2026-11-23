"""Independent surface correspondence and ownership checks for eye appearance."""
import copy
import hashlib

import numpy as np
from PIL import Image
import pytest

from imaginery import appearance_eye as eye
from imaginery import appearance_makehuman


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_radial_barycentric_intersections_are_geometric_not_nearest_vertex():
    vertices = np.array([[0, 0, 2], [2, 0, 2], [0, 2, 2], [2, 2, 2]], float)
    faces = np.array([[0, 1, 2], [1, 3, 2]])
    uv = vertices[:, :2]/2
    directions = np.array([[.25, .25, 1], [.75, .75, 1], [2, 2, 1]], float)
    hit, mapped, selected, weights = eye._radial_transfer([0, 0, 0], directions, vertices, faces, uv[faces])
    np.testing.assert_array_equal(hit, [True, True, False])
    np.testing.assert_allclose(mapped[:2], [[.25, .25], [.75, .75]], rtol=0, atol=.000000000001)
    reconstructed = np.sum(vertices[faces[selected[:2]]]*weights[:2, :, None], axis=1)
    np.testing.assert_allclose(reconstructed, directions[:2]*2, rtol=0, atol=.000000000001)
    assert selected[2] == -1 and not weights[2].any()
    other = eye._radial_transfer([0, 0, 0], directions, vertices, faces[::-1], uv[faces[::-1]])
    np.testing.assert_array_equal(mapped, other[1])


def _fixture(root, monkeypatch):
    cube = np.array([[0,0,0],[1,0,0],[1,1,0],[0,1,0],
                     [0,0,1],[1,0,1],[1,1,1],[0,1,1]], float)
    cube_faces = [[0,1,2],[0,2,3],[4,6,5],[4,7,6],[0,4,5],[0,5,1],
                  [1,5,6],[1,6,2],[2,6,7],[2,7,3],[3,7,4],[3,4,0]]
    source_vertices, source_uv, source_faces = [], [], []
    for side, centre in enumerate(([-2.,0,0],[2.,0,0])):
        source_vertices.extend(np.array(centre)+np.array([[0,0,2],[2,0,-.5],[0,2,-.5],[-2,0,-.5],[0,-2,-.5]]))
        source_uv.extend(np.array([.25+.5*side,.5])+np.array([[0,0],[.18,0],[0,.18],[-.18,0],[0,-.18]]))
        source_faces.extend((np.array([[0,1,2],[0,2,3],[0,3,4],[0,4,1]])+5*side).tolist())
    source_vertices, source_uv = np.asarray(source_vertices), np.asarray(source_uv)
    base = np.vstack((cube, source_vertices))
    base_path = root/'base.obj'
    base_path.write_text('\n'.join('v '+' '.join(map(str,row)) for row in base)+'\n')
    obj = root/'eye.obj'
    lines = ['# CC0 synthetic test fixture']
    lines += ['v '+' '.join(map(str,row)) for row in source_vertices]
    lines += ['vt '+' '.join(map(str,row)) for row in source_uv]
    lines += ['f '+' '.join(str(i+1)+'/'+str(i+1) for i in face) for face in source_faces]
    obj.write_text('\n'.join(lines)+'\n')
    proxy = root/'eye.mhclo'
    proxy.write_text('# CC0 synthetic test fixture\nbasemesh hm08\nx_scale 0 1 1\ny_scale 0 3 1\nz_scale 0 4 1\nverts 0\n'+'\n'.join(str(i+8) for i in range(len(source_vertices)))+'\n')
    material, license = root/'eye.mhmat', root/'license.md'
    material.write_text('# CC0 synthetic fixture\ndiffuseTexture source.png\n')
    license.write_text('CC0 synthetic fixture')
    y,x=np.mgrid[:64,:64]
    rgb=np.stack((40+2*x,50+2*y,70+x+y),axis=-1).astype(np.uint8)
    pixels=np.dstack((rgb,np.full((64,64),255,np.uint8)))
    image=root/'source.png';Image.fromarray(pixels,'RGBA').save(image)
    vertices,uv,faces=cube.tolist(),[[.1,.1]]*8,copy.deepcopy(cube_faces)
    parts=[{'id':'anatomy','vertex_start':0,'vertex_count':8,'face_start':0,'face_count':12}]
    eyes=[]
    globe=np.array([[0,0,1],[1,0,0],[0,1,0],[-1,0,0],[0,-1,0],[0,0,-1]],float)
    globe_faces=np.array([[0,1,2],[0,2,3],[0,3,4],[0,4,1],[5,2,1],[5,3,2],[5,4,3],[5,1,4]])
    iris=np.array([[.2,0,1],[0,.2,1],[-.2,0,1]],float);iris/=np.linalg.norm(iris,axis=1)[:,None]
    for number,centre in enumerate(([-2.,0,0],[2.,0,0])):
        record={'id':str(number),'centre_m':centre,'frame':{'right':[1,0,0],'forward':[0,0,1]},
                'sphere_part_id':'eye-'+str(number),'caps':[{'part_id':'ocular-'+str(number)+'-iris'}]}
        eyes.append(record)
        for name,points,triangles,coords in [(record['sphere_part_id'],globe,globe_faces,
            [[.5,0],[0,.5],[.25,.5],[.5,.5],[.75,.5],[.5,1]]),
            (record['caps'][0]['part_id'],iris,[[0,1,2]],[[.1,.1],[.2,.1],[.1,.2]])]:
            start=len(vertices);fstart=len(faces);vertices.extend((points+centre).tolist());uv.extend(coords)
            faces.extend((np.asarray(triangles)+start).tolist());parts.append({'id':name,'vertex_start':start,
                'vertex_count':len(points),'face_start':fstart,'face_count':len(triangles)})
    actor={'rest_mesh':{'vertices':vertices,'faces':faces,'uv':uv,'parts':parts},
           'ocular_region':{'eyes':eyes},'pupil_owner':{'protected':'unchanged'},'rig':{'protected':True}}
    context={'positions':np.asarray(vertices),'faces':np.asarray(faces), 'parts':{p['id']:p for p in parts},
             'skin':parts[0], 'mapping':{'template_vertex_indices':np.arange(8)},
             'dependencies':[{'path':base_path.name,'sha256':sha(base_path),'immutable':True}],
             'affine_max_component_error_m':0.}
    monkeypatch.setattr(appearance_makehuman,'_source_context',lambda a,r:context)
    monkeypatch.setattr(appearance_makehuman,'PINNED_BASE_SHA256',sha(base_path))
    monkeypatch.setattr(eye,'EYE_OBJ_SHA256',sha(obj));monkeypatch.setattr(eye,'EYE_MHCLO_SHA256',sha(proxy))
    sources={name:{'path':path.name,'sha256':sha(path),'immutable':True} for name,path in
             [('obj',obj),('mhclo',proxy),('material',material),('diffuse',image),('license',license)]}
    return actor,sources,pixels


def test_source_eye_transfer_atlas_and_posterior_scope_preserve_actor(tmp_path,monkeypatch):
    actor,sources,pixels=_fixture(tmp_path,monkeypatch)
    original=copy.deepcopy(actor);prior={p.name:sha(p) for p in tmp_path.iterdir()}
    values,report=eye.makehuman_eye_appearance(actor,tmp_path,sources,[.63,.62,.55],tmp_path/'atlas.png')
    image=np.asarray(Image.open(tmp_path/'atlas.png'))
    np.testing.assert_array_equal(image[16:80,16:80],pixels[...,:3])
    assert actor==original and prior=={p.name:sha(p) for p in tmp_path.iterdir() if p.name!='atlas.png'}
    assert len(values)==4 and report['pupil_source_unchanged']
    assert report['source_block_texels_exact'] and not report['source_block_rescaled']
    for row in report['parts']:
        assert row['source_pixel_correspondence_max_error']<.0001
        assert row['minimum_abs_double_uv_area']>0
        assert values[row['part_id']].dtype==np.dtype('<f4')
        if row['part_id'].endswith('-iris'):
            assert row['posterior_fill_triangles']==0
            directions=np.array([[.2,0,1],[0,.2,1],[-.2,0,1]],float)
            directions/=np.linalg.norm(directions,axis=1)[:,None]
            distance=2/(directions[:,2]+1.25*(np.abs(directions[:,0])+np.abs(directions[:,1])))
            points=directions*distance[:,None]
            centre=np.array([.25 if row['eye_id']=='0' else .75,.5])
            expected=centre+points[:,:2]*[.09,-.09]
            np.testing.assert_allclose(row['source_uv_per_target_vertex'],expected,rtol=0,atol=.00000000001)
        else:
            assert row['posterior_fill_triangles']==4
            assert row['posterior_corner_minimum_angle_degrees']==90


def test_anterior_missing_support_is_not_relabelled_as_posterior_fill():
    with pytest.raises(ValueError,match='Uncovered anterior'):
        eye._pack_coordinates(np.array([[.2,.2],[.3,.2],[.2,.3]]),np.array([True,True,False]),
            np.array([[0,1,2]]),np.array([[.2,.2],[.3,.2],[.2,.3]]),
            np.array([[0,0,1],[0,0,1],[0,0,1.]]),np.array([0,0,1]),np.array([64,64]),512)


def test_source_hash_and_opaque_footprint_rejections_make_no_output(tmp_path,monkeypatch):
    actor,sources,pixels=_fixture(tmp_path,monkeypatch)
    bad=copy.deepcopy(sources);bad['diffuse']['sha256']='0'*64
    with pytest.raises(ValueError,match='bytes changed'):
        eye.makehuman_eye_appearance(actor,tmp_path,bad,[.63,.62,.55],tmp_path/'bad.png')
    pixels[32,16,3]=0
    path=tmp_path/'source.png';Image.fromarray(pixels,'RGBA').save(path);sources['diffuse']['sha256']=sha(path)
    with pytest.raises(ValueError,match='alpha|opaque'):
        eye.makehuman_eye_appearance(actor,tmp_path,sources,[.63,.62,.55],tmp_path/'bad.png')
    assert not (tmp_path/'bad.png').exists()
