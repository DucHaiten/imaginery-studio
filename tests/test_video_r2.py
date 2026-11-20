"""The public native exporter must resume R2 history without a seam."""
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import traceback
import unittest


class R2VideoTests(unittest.TestCase):
    def test_display_history_resets_when_exposure_changes(self):
        import copy
        from imaginery.video import _history_key, _resolve_history_key
        source = {'id': 'exposure-history', 'revision': 1,
                  'camera': {'exposure': 0, 'fov': 50},
                  'materials': {}, 'lights': [], 'environment': {}}
        changed = copy.deepcopy(source)
        changed['camera']['exposure'] = 1
        # Exposure edits do not invalidate transport radiance, but they must
        # invalidate the separate tone-mapped resolved-image history.
        self.assertEqual(_history_key(source, [], {}), _history_key(changed, [], {}))
        self.assertNotEqual(_resolve_history_key(source, [], {}),
                            _resolve_history_key(changed, [], {}))
        changed = copy.deepcopy(source)
        changed['environment'] = {'strength': 2}
        self.assertNotEqual(_resolve_history_key(source, [], {}),
                            _resolve_history_key(changed, [], {}))

    def test_native_export_and_checkpoint_continuation(self):
        path=Path(__file__).resolve().parents[1]/'tools/verify_r2_runtime.py'
        spec=importlib.util.spec_from_file_location('verify_r2_runtime',path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            try:
                result=module.verify(directory)
                self.assertEqual(result['status'],'passed')
                self.assertTrue(result['resume_native_numerically_equivalent'])
            except BaseException:
                destination=os.environ.get('IMAGINERY_FAILED_VIDEO_EVIDENCE')
                if destination:
                    failure=traceback.format_exc()
                    retained=None
                    try:
                        root=Path(destination).expanduser().resolve()
                        if root.is_relative_to(Path(directory).resolve()):
                            raise ValueError('Evidence destination must be outside the temporary render directory')
                        root.mkdir(parents=True,exist_ok=True)
                        retained=Path(tempfile.mkdtemp(prefix='r2-video-failure-',dir=root))
                        (retained/'failure.txt').write_text(failure,encoding='utf-8')
                        shutil.copytree(directory,retained/'native-output')
                        print(f'R2 failed video evidence: {retained}',file=sys.stderr,flush=True)
                    except Exception as evidence_error:
                        print(f'R2 failed video evidence could not be fully preserved: {evidence_error}; destination={retained or destination}',file=sys.stderr,flush=True)
                raise


if __name__=='__main__':unittest.main()
