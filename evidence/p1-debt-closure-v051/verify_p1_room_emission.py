"""Verify ordinary bulb emission and single-field rejection on the P1 room."""
import argparse
import json
from pathlib import Path
import tempfile
import zipfile

from pygltflib import GLTF2

from imaginery.assets import export_glb
from imaginery.portability import verify_bundle
from imaginery.production_check import inspect_export
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.store import ProjectStore


def measure(source_bundle, original_glb):
    extension = 'KHR_materials_emissive_strength'
    verify_bundle(source_bundle)
    with tempfile.TemporaryDirectory() as temp:
        temporary = Path(temp)
        project = temporary / 'room-source'
        with zipfile.ZipFile(source_bundle) as archive:
            archive.extractall(project)
        store = ProjectStore.open(project)
        delivered = temporary / 'fresh-room.glb'
        export_glb(store.snapshot(), store.project_dir, delivered, export_mode='static_snapshot',
                   require_material_fidelity=True)
        original = inspect_export(store, {'path': str(original_glb), 'require_material_fidelity': True})
        fresh = inspect_export(store, {'path': str(delivered), 'require_material_fidelity': True})
        assert original['passed'] and fresh['passed'], (original['blockers'], fresh['blockers'])
        mutations = {}
        for case, code in {
            'missing_color': 'export_emission_color_changed',
            'changed_color': 'export_emission_color_changed',
            'missing_strength': 'export_emission_strength_changed',
            'changed_strength': 'export_emission_strength_changed',
        }.items():
            gltf = GLTF2().load(str(delivered))
            bulb = next(material for material in gltf.materials
                        if material.extras['imaginery_material_id'] == 'room-material-bulb')
            if case == 'missing_color':
                bulb.emissiveFactor = None
            elif case == 'changed_color':
                bulb.emissiveFactor = [1., .7, .5]
            elif case == 'missing_strength':
                bulb.extensions.pop(extension)
            else:
                bulb.extensions[extension]['emissiveStrength'] = 2.5
            changed = temporary / f'{case}.glb'
            gltf.save_binary(str(changed))
            report = inspect_export(store, {'path': str(changed), 'require_material_fidelity': True})
            assert not report['passed'] and report['blocker_count'] == 1, report['blockers']
            assert [(item['code'], item['material_id']) for item in report['blockers']] == [
                (code, 'room-material-bulb')]
            mutations[case] = {'sha256': report['artifact']['sha256'], 'blockers': report['blockers']}
    return {
        'schema': 'imaginery.p1-room-glb-emission-verification.v1',
        'implementation_hash': implementation_hash(),
        'source_bundle_sha256': file_sha256(source_bundle),
        'retained_original_glb_sha256': original['artifact']['sha256'],
        'retained_original_passed': original['passed'],
        'fresh_export_sha256': fresh['artifact']['sha256'],
        'fresh_export_passed': fresh['passed'],
        'fresh_export_consumers': fresh['consumer']['parsers'],
        'fresh_export_measured_bulb': fresh['measurements']['emission']['room-material-bulb'],
        'independent_single_field_mutations': mutations,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_bundle', type=Path)
    parser.add_argument('original_glb', type=Path)
    parser.add_argument('report', type=Path)
    arguments = parser.parse_args()
    result = measure(arguments.source_bundle.resolve(), arguments.original_glb.resolve())
    arguments.report.write_text(json.dumps(result, indent=2) + '\n')
