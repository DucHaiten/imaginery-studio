#!/usr/bin/env python3
"""Exercise R2 cancellation/resume and the fixed native fixture's numerical equivalence."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time


def fixture():
    from imaginery.store import empty_project
    source=empty_project('R2 native moving fixture')
    source.update(id='r2-runtime-fixture',revision=1,seed=60218)
    source['camera'].update(position=[0,-4,2],target=[0,0,.45],fov=46,
                            aperture_radius=0,exposure=0,profile='neutral',shutter=0)
    source['materials']['blue']={'id':'blue','type':'principled','base_color':[.08,.32,.62],
                                  'roughness':.35,'metallic':.2}
    source['entities']=[
        {'id':'ground','kind':'rectangle','position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],
         'material':'default','params':{'size':[20,20]},'geometry':{},'visible':True},
        {'id':'moving','kind':'sphere','position':[-.25,0,.5],'rotation':[0,0,0],'scale':[1,1,1],
         'material':'blue','params':{'radius':.5},'geometry':{},'visible':True}]
    source['environment'].update(type='constant',color=[.7,.8,1],strength=.5)
    source['lights']=[{'id':'softbox','type':'area','position':[0,-1,4],
                      'rotation':[180,0,0],'color':[1,.9,.8],'intensity':8,'size':[2,2],'enabled':True}]
    source['timeline'].update(evaluate=True,duration=1,fps=6,tracks=[
        {'target':'moving','property':'position','interpolation':'linear',
         'keyframes':[{'time':0,'value':[-.25,0,.5]},{'time':1,'value':[.25,0,.5]}]}])
    return source


def compare_native_sequences(work_dir, resumed, uninterrupted, source, backend='mitsuba', device='cpu'):
    """Compare retained files only; these tolerances are not general render/film QA limits.

    Windows CI run 44599236007 retained differences before the resume boundary:
    raw RGB <= 0.119 micro, reconstructed RGB <= 2.027 micro, PNG <= 1 level at
    one or two pixels. Exact temporal checkpoint continuation remains a separate
    np.array_equal gate in tests/test_temporal.py. No native render is performed here.
    """
    import importlib.metadata
    import numpy as np
    from PIL import Image
    import mitsuba as mi
    from imaginery.store import digest, evaluate_timeline

    work = Path(work_dir).resolve()
    width, height, count, fps, spp, warmup, cancelled_after = 128, 80, 6, 6, 12, 2, 3
    shape = (height, width, 3)
    limits = {'raw_linear': {'rtol': .000001, 'atol': .0000002},
              'reconstructed_linear': {'rtol': 0, 'atol': .000003},
              'png': {'max_absolute_channel_delta_255': 1, 'max_changed_pixel_fraction': .001}}
    failures, contracts, frames = [], {}, []

    def check(name, condition, details=None):
        contracts[name] = bool(condition)
        if not condition:
            failures.append({'contract': name, 'details': details})

    def metrics(a, b, rtol=0, atol=0, png=False):
        result = {'shapes': [list(a.shape), list(b.shape)],
                  'dtypes': [str(a.dtype), str(b.dtype)],
                  'shape_valid': a.shape == shape and b.shape == shape,
                  'all_finite': bool(np.isfinite(a).all() and np.isfinite(b).all()),
                  'equivalent': False}
        if not result['shape_valid'] or not result['all_finite']:
            return result
        delta = np.abs(a.astype(np.float64) - b.astype(np.float64))
        changed = np.any(delta != 0, axis=2)
        result.update(exact_array_equal=bool(np.array_equal(a, b)),
                      max_absolute_error=float(delta.max()),
                      mean_absolute_error=float(delta.mean()),
                      changed_channels=int(np.count_nonzero(delta)),
                      changed_pixels=int(np.count_nonzero(changed)),
                      changed_pixel_fraction=float(np.mean(changed)))
        if png:
            result['equivalent'] = (a.dtype == np.uint8 and b.dtype == np.uint8 and
                                    result['max_absolute_error'] <= limits['png']['max_absolute_channel_delta_255'] and
                                    result['changed_pixel_fraction'] <= limits['png']['max_changed_pixel_fraction'])
        else:
            allowed = atol + rtol * np.abs(b.astype(np.float64))
            result['values_outside_tolerance'] = int(np.count_nonzero(delta > allowed))
            result['equivalent'] = (a.dtype == np.float32 and b.dtype == np.float32 and
                                    result['values_outside_tolerance'] == 0)
        result['equivalent'] = bool(result['equivalent'])
        return result

    expected_settings = {'width': width, 'height': height, 'spp': spp, 'denoise': False,
                         'integrator': 'path', 'max_depth': 12, 'batch_spp': 12,
                         'tile_size': 128, 'backend': backend, 'device': device, 'aov': True}
    expected_sequence = {'status': 'completed', 'source_revision': source['revision'],
                         'source_hash': digest(source), 'fps': fps, 'duration_seconds': 1,
                         'frame_count': count, 'completed_frames': count, 'dimensions': [width, height],
                         'settings': expected_settings, 'source_start_seconds': 0,
                         'reconstruction': {'mode': 'r2', 'settings': {'spatial_iterations': 0, 'shutter_fraction': 0},
                                            'final_resolve': {'shutter_fraction': 0},
                                            'warmup_frames': warmup, 'warmup_completed': warmup,
                                            'native_resolution': True, 'upscale': False}}
    for name, sequence in (('resumed', resumed), ('uninterrupted', uninterrupted)):
        for key, expected in expected_sequence.items():
            check(f'{name}.sequence.{key}', sequence.get(key) == expected)
        blur = sequence.get('motion_blur', {})
        check(f'{name}.sequence.motion_blur', blur.get('applied') is False and
              blur.get('shutter_seconds') == 0 and blur.get('temporal_samples') == 1)
        check(f'{name}.sequence.frame_records', len(sequence.get('frames', [])) == count)
        for state_name in ('temporal_checkpoint', 'resolve_checkpoint'):
            saved = sequence.get(state_name, {})
            state_path = work / f'{name}-frames' / saved.get('path', 'missing-state')
            check(f'{name}.sequence.{state_name}', saved.get('frame_index') == count-1
                  and state_path.is_file()
                  and hashlib.sha256(state_path.read_bytes()).hexdigest() == saved.get('sha256'))
    for key in ('render_identity', 'implementation', 'motion_blur'):
        check(f'sequence.{key}.unchanged', bool(resumed.get(key)) and resumed.get(key) == uninterrupted.get(key))
    check('sequence.resume_count', resumed.get('resume_count') == 1 and not uninterrupted.get('resume_count', 0))

    recorded_versions = None
    for index in range(count):
        frame = {'index': index, 'time': index / fps,
                 'relation_to_resume': 'before_resume' if index < cancelled_after else 'after_resume'}
        try:
            metadata, snapshots, pngs, png_hashes = [], [], [], []
            expected_snapshot = evaluate_timeline(source, index / fps)
            seed = (int(source['seed']) + index * 104729) & 0xffffffff
            for name, sequence in (('resumed', resumed), ('uninterrupted', uninterrupted)):
                folder = work / f'{name}-frames'
                rendered = folder / f'render_{index:06d}'
                record = sequence['frames'][index]
                meta = json.loads((rendered / 'frame.json').read_text(encoding='utf-8'))
                snapshot = json.loads((rendered / 'snapshot.json').read_text(encoding='utf-8'))
                metadata.append(meta); snapshots.append(snapshot)
                prefix = f'{name}.frame[{index}]'
                check(prefix + '.time', record['index'] == index and record['time'] == index / fps and
                      meta.get('frame_time') == index / fps)
                check(prefix + '.source', {k: v for k, v in snapshot.items() if k not in
                      ('source_hash', 'compiled_revision', 'compiler', 'compiler_hash')} == expected_snapshot)
                check(prefix + '.compiled_source', snapshot.get('source_hash') == digest(source) and
                      snapshot.get('compiled_revision') == source['revision'] and
                      snapshot.get('compiler') == 'Imaginery source compiler v1' and
                      bool(snapshot.get('compiler_hash')) and digest(snapshot) == meta.get('snapshot_sha256'))
                check(prefix + '.metadata', meta.get('status') == 'completed' and meta.get('finite') is True and
                      meta.get('source_id') == source['id'] and meta.get('revision') == source['revision'] and
                      meta.get('dimensions') == [width, height] and meta.get('width') == width and meta.get('height') == height and
                      record.get('renderer') == meta.get('renderer'))
                check(prefix + '.camera', record.get('camera') == meta.get('camera') == expected_snapshot['camera'])
                settings = meta.get('settings', {})
                check(prefix + '.settings', all(settings.get(k) == v for k, v in expected_settings.items()) and
                      settings.get('seed') == seed)
                sampling = meta.get('sampling', {})
                completed = sampling.get('complete_pixel_samples', 0)
                check(prefix + '.samples', sampling.get('requested_spp') == spp and
                      (completed == width * height * spp if backend == 'mitsuba' else completed >= width * height * spp))
                reconstruction = meta.get('reconstruction', {})
                result = reconstruction.get('result', {})
                check(prefix + '.reconstruction', record.get('reconstruction') == reconstruction and
                      reconstruction.get('mode') == 'r2' and reconstruction.get('native_resolution') is True and
                      reconstruction.get('frame_index') == index and reconstruction.get('history_step') == index + warmup and
                      result.get('frame_index') == index + warmup and result.get('raw_linear_unchanged') is True and
                      result.get('spatial', {}).get('passes') == 0 and
                      reconstruction.get('spatial_resolver', {}).get('history_feedback') is False)
                final = reconstruction.get('final_resolve', {})
                check(prefix + '.final_resolve', bool(final.get('algorithm')) and
                      final.get('frame_index') == index + warmup)
                check(prefix + '.auxiliary_prefilter',
                      reconstruction.get('spatial_resolver', {}).get('clean_aux') is True and
                      reconstruction.get('spatial_resolver', {}).get('auxiliary_prefilter') ==
                      'OIDN RT auxiliary-only filters')
                png = folder / f'frame_{index:06d}.png'
                png_hashes.append(hashlib.sha256(png.read_bytes()).hexdigest())
                check(prefix + '.png_sha256', png_hashes[-1] == record.get('sha256'))
                with Image.open(png) as image:
                    pngs.append(np.array(image, copy=True))

            a, b = metadata
            check(f'frame[{index}].snapshots.unchanged', snapshots[0] == snapshots[1])
            for key in ('settings', 'sampling', 'renderer', 'display_profile', 'motion_blur', 'color', 'aov'):
                check(f'frame[{index}].{key}.unchanged', key in a and a[key] == b.get(key))
            check(f'frame[{index}].scene_shapes_materials_lights.unchanged',
                  {k: v for k, v in a['scene_audit'].items() if k != 'scene_cache'} ==
                  {k: v for k, v in b['scene_audit'].items() if k != 'scene_cache'})
            for key in ('algorithm', 'implementation_sha256', 'settings', 'settings_sha256', 'device',
                        'history_key', 'reset_reason', 'scope'):
                check(f'frame[{index}].r2.{key}.unchanged', key in a['reconstruction']['result'] and
                      a['reconstruction']['result'][key] == b['reconstruction']['result'].get(key))
            check(f'frame[{index}].implementation.unchanged',
                  a['reconstruction']['implementation'] == b['reconstruction']['implementation'] == resumed['implementation'])
            check(f'frame[{index}].spatial_resolver.unchanged',
                  {k: v for k, v in a['reconstruction']['spatial_resolver'].items() if k != 'seconds_synchronized'} ==
                  {k: v for k, v in b['reconstruction']['spatial_resolver'].items() if k != 'seconds_synchronized'})
            final_a, final_b = a['reconstruction']['final_resolve'], b['reconstruction']['final_resolve']
            # This is an observational float64 reduction of float32 weights,
            # not state used to render. Retained cubic fixture frames 2 and 4
            # differ by 0.000000000041 and 0.000000000024 here despite identical
            # native/reconstructed buffers and unchanged pixel contracts.
            # Compare at the weight buffer's actual precision; all invariant
            # metadata, counts and other summaries remain exact comparisons.
            observational = {'seconds_synchronized', 'seconds', 'mean_history_weight'}
            check(f'frame[{index}].final_resolve.unchanged',
                  {k: v for k, v in final_a.items() if k not in observational} ==
                  {k: v for k, v in final_b.items() if k not in observational})
            mean_a, mean_b = final_a.get('mean_history_weight'), final_b.get('mean_history_weight')
            mean_valid = (isinstance(mean_a, (int, float)) and not isinstance(mean_a, bool)
                          and isinstance(mean_b, (int, float)) and not isinstance(mean_b, bool)
                          and np.isfinite(mean_a) and np.isfinite(mean_b)
                          and 0 <= mean_a <= .900001 and 0 <= mean_b <= .900001)
            mean_same = bool(mean_valid and np.float32(mean_a) == np.float32(mean_b))
            mean_detail = {'resumed': mean_a, 'uninterrupted': mean_b,
                           'absolute_difference': abs(mean_a - mean_b) if mean_valid else None,
                           'equal_at_weight_buffer_float32_precision': mean_same}
            check(f'frame[{index}].final_resolve.mean_weight_float32', mean_same, mean_detail)
            frame['final_resolve_observational_mean_weight'] = mean_detail
            frame.update(seed=seed, snapshot_sha256=a['snapshot_sha256'],
                         png_sha256={'resumed': png_hashes[0], 'uninterrupted': png_hashes[1]},
                         png_byte_identical=png_hashes[0] == png_hashes[1], png=metrics(*pngs, png=True))
            for label, filename in (('raw_linear', 'linear.exr'), ('reconstructed_linear', 'reconstructed.exr')):
                paths = [work / f'{name}-frames' / f'render_{index:06d}' / filename
                         for name in ('resumed', 'uninterrupted')]
                arrays = [np.array(mi.Bitmap(str(path)), copy=True) for path in paths]
                frame[label] = metrics(*arrays, **limits[label])
                frame[label]['sha256'] = {name: hashlib.sha256(path.read_bytes()).hexdigest()
                                         for name, path in zip(('resumed', 'uninterrupted'), paths)}
            check(f'frame[{index}].native_buffer_shapes_and_types',
                  all(frame[label]['shape_valid'] and frame[label]['dtypes'] == [dtype, dtype]
                      for label, dtype in (('png', 'uint8'), ('raw_linear', 'float32'), ('reconstructed_linear', 'float32'))))
            if recorded_versions is None:
                recorded_versions = {'renderer': a['renderer'],
                                     'r2_algorithm': a['reconstruction']['result']['algorithm'],
                                     'r2_implementation_sha256': a['reconstruction']['result']['implementation_sha256'],
                                     'spatial_resolver': {k: a['reconstruction']['spatial_resolver'].get(k)
                                                          for k in ('algorithm', 'binding_version', 'device', 'quality')}}
        except Exception as exc:
            frame['read_error'] = f'{type(exc).__name__}: {exc}'
            check(f'frame[{index}].readable', False, frame['read_error'])
        frames.append(frame)

    numeric_passed = all(all(frame.get(key, {}).get('equivalent', False)
                            for key in ('raw_linear', 'reconstructed_linear', 'png')) for frame in frames)
    equivalent = bool(not failures and numeric_passed)
    identical = all(frame.get('png_byte_identical', False) for frame in frames)
    return {'comparison_version': 'r2-native-fixture-equivalence-v2',
            'comparison_tool_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'status': 'passed' if equivalent else 'failed',
            'scope': 'Only the fixed 128x80, six-frame, 6 FPS, 12 SPP moving-sphere fixture with two warmups and resume after frame 2; not full-film QA or general renderer tolerances',
            'qualification': 'PNG byte equality is observed separately. Independent native/OIDN renders can differ before resume; this comparison does not replace exact R2 checkpoint-state testing.',
            'evidence_basis': {'github_run': 44599236007, 'artifact': 14565294546,
                               'source_commit': 'e4874cf67ded7d9830c2b0412d3fe03cbfe0706d',
                               'retained_report': 'evidence/r2/windows-native-exit-run8.json'},
            'tolerances': limits, 'reference_for_relative_error': 'uninterrupted linear RGB',
            'observational_metadata_policy': 'Only final-resolve mean_history_weight is compared after float32 rounding, matching its source weight buffer. Timings are excluded; all invariant metadata/counts and all original native/pixel tolerances remain unchanged.',
            'exact_checkpoint_state_gate': 'tests/test_temporal.py::test_checkpoint_resume_matches_uninterrupted_numerical_history (np.array_equal, unchanged)',
            'recorded_versions': recorded_versions,
            'comparison_versions': {name: importlib.metadata.version(name) for name in ('numpy', 'Pillow', 'mitsuba')},
            'source_hash': digest(source), 'render_identity': resumed.get('render_identity'),
            'implementation_basis_sha256': digest(resumed.get('implementation', {})),
            'source_time_sample_shape_contracts_unchanged': not failures,
            'contracts': contracts, 'contract_failures': failures,
            'resume_pixel_identical': identical,
            'resume_native_numerically_equivalent': equivalent, 'frames': frames}


def verify(work_dir, backend='mitsuba', device='cpu'):
    import numpy as np
    from PIL import Image
    from imaginery import __version__
    from imaginery.store import atomic_json,digest
    from imaginery.video import export_video
    from imaginery.temporal import VERSION,IMPLEMENTATION_SHA256
    work=Path(work_dir).resolve();work.mkdir(parents=True,exist_ok=True)
    source=fixture();before=digest(source)
    options={'width':128,'height':80,'spp':12,'fps':6,'duration':1,
             'backend':backend,'device':device,'batch_spp':12,'tile_size':128,
             'reconstruction':'r2','warmup_frames':2,'keep_linear':True,
             'encoder_crf':14}
    cancel=work/'cancel.request'
    cancel.unlink(missing_ok=True)
    def interrupt(event):
        if event['phase']=='video' and event['completed']==3:cancel.touch()
    first=export_video(source,work,work/'resumed.mp4',options,cancel_path=cancel,progress=interrupt)
    assert first['status']=='cancelled' and first['completed_frames']==3,first
    cancel.unlink()
    resumed=export_video(source,work,work/'resumed.mp4',{**options,'resume':True})
    assert resumed['status']=='completed' and resumed['completed_frames']==6,resumed
    clean=export_video(source,work,work/'uninterrupted.mp4',options)
    comparison=compare_native_sequences(work,resumed,clean,source,backend,device)
    atomic_json(work/'native-equivalence.json',comparison)
    assert comparison['resume_native_numerically_equivalent'], 'Fixed native fixture numerical/contract mismatch; see native-equivalence.json'
    statistics=[f['reconstruction']['result']['temporal'] for f in resumed['frames']]
    assert all(f['reconstruction']['spatial_resolver']['history_feedback'] is False for f in resumed['frames'])
    assert all(f['reconstruction']['result']['spatial']['passes']==0 for f in resumed['frames'])
    assert max(f['accepted_pixels'] for f in statistics)>0,'No actual previous-frame contribution'
    assert max(f['reconstruction']['final_resolve']['accepted_pixels'] for f in resumed['frames'])>0, 'Final R2TAA history did not contribute'
    assert max(f['maximum_history_weight'] for f in statistics)<=.900001
    assert digest(source)==before,'Export modified authored source'
    ffmpeg=os.environ.get('IMAGINERY_FFMPEG')
    if not ffmpeg:
        import imageio_ffmpeg
        ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
    decoded=subprocess.run([ffmpeg,'-v','error','-i',str(work/'resumed.mp4'),
                            '-f','rawvideo','-pix_fmt','rgb24','pipe:1'],capture_output=True,timeout=60,check=True).stdout
    assert len(decoded)==6*128*80*3,'Decoded frame count or dimensions mismatch'
    pixels=np.frombuffer(decoded,dtype=np.uint8).reshape(6,80,128,3).astype(np.float32)
    pngs=np.stack([np.asarray(Image.open(work/'resumed-frames'/f'frame_{i:06d}.png').convert('RGB'),dtype=np.float32)
                   for i in range(6)])
    errors=np.mean(np.abs(pixels-pngs),axis=(1,2,3))
    assert float(errors.max())<8,errors
    report={'status':'passed','app_version':__version__,'platform':platform.platform(),
            'scope':'Actual native source motion, geometric guides, R2 reuse, cancel/checkpoint/resume, decoded MP4 RGB',
            'r2_version':VERSION,'r2_implementation_sha256':IMPLEMENTATION_SHA256,
            'spatial_resolver':'OIDN with prefiltered auxiliary images after R2 radiance accumulation; independent post-OIDN R2TAA display history',
            'backend':resumed['frames'][0]['renderer'],'dimensions':[128,80],'fps':6,'frames':6,
            'source_unchanged':True,'cancelled_after':3,
            'resume_pixel_identical':comparison['resume_pixel_identical'],
            'resume_native_numerically_equivalent':comparison['resume_native_numerically_equivalent'],
            'native_equivalence':comparison,
            'accepted_history_pixels':[f['accepted_pixels'] for f in statistics],
            'maximum_history_weight':max(f['maximum_history_weight'] for f in statistics),
            'decoded_frame_mae_255':errors.tolist(),
            'video':str(work/'resumed.mp4'),'sha256':hashlib.sha256((work/'resumed.mp4').read_bytes()).hexdigest()}
    atomic_json(work/'verification.json',report)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--runtime-root',type=Path)
    parser.add_argument('--backend',default='mitsuba',choices=['mitsuba','luxcore'])
    parser.add_argument('--device',default='cpu')
    args=parser.parse_args()
    app=Path(__file__).resolve().parents[1];runtime=(args.runtime_root or app).resolve()
    native=runtime/'runtime/lib'
    if sys.platform.startswith('linux') and str(native) not in os.environ.get('LD_LIBRARY_PATH','').split(os.pathsep):
        env=dict(os.environ);env['LD_LIBRARY_PATH']=str(native)
        os.execve(sys.executable,[sys.executable,'-I',str(Path(__file__).resolve()),*sys.argv[1:]],env)
    sys.path[:0]=[str(app/'app'),str(runtime/'runtime/python')]
    os.environ['IMAGINERY_ROOT']=str(runtime)
    os.environ.setdefault('IMAGINERY_RENDER_THREADS','2')
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(runtime)
    from imaginery.renderer import release_native_resources
    try:
        started=time.monotonic()
        result=verify(args.work_dir,args.backend,args.device)
        result['elapsed_seconds']=time.monotonic()-started
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
        print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))
    finally:
        release_native_resources()


if __name__=='__main__':main()
