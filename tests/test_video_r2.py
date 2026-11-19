"""The public native exporter must resume R2 history without a seam."""
import importlib.util
from pathlib import Path
import tempfile
import unittest


class R2VideoTests(unittest.TestCase):
    def test_native_export_and_checkpoint_continuation(self):
        path=Path(__file__).resolve().parents[1]/'tools/verify_r2_runtime.py'
        spec=importlib.util.spec_from_file_location('verify_r2_runtime',path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            result=module.verify(directory)
            self.assertEqual(result['status'],'passed')
            self.assertTrue(result['resume_pixel_identical'])


if __name__=='__main__':unittest.main()
