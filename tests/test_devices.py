"""Selection policy is independent of hardware; native smoke checks are separate."""
import unittest
from unittest.mock import patch

from imaginery.devices import DeviceError, _drjit_cuda_indices, select_backend, select_mitsuba_device


def device(backend, kind, index=None, **extra):
    return {"backend": backend, "device_type": kind, "device_index": index,
            "device": kind if index is None else f"{kind}:{index}", "available": True, **extra}


class DeviceSelectionTests(unittest.TestCase):
    def setUp(self):
        self.devices = [device("mitsuba", "cpu"), device("luxcore", "cpu"),
            device("luxcore", "opencl", 3, name="AMD Radeon"),
            device("mitsuba", "cuda", 1, name="NVIDIA")]

    def test_auto_prefers_actual_gpu_and_respects_explicit_backend(self):
        self.assertEqual(select_backend({}, devices=self.devices)["device"], "cuda:1")
        selected = select_backend({"backend": "luxcore"}, devices=self.devices)
        self.assertEqual(selected["device"], "opencl:3")
        self.assertFalse(selected["automatic_cpu_selection"])

    def test_numeric_indices_are_not_assumed_dense(self):
        self.assertEqual(select_backend({"device": "opencl:3"}, devices=self.devices)["backend"], "luxcore")
        with self.assertRaises(DeviceError):
            select_backend({"device": "opencl:0"}, devices=self.devices)

    def test_explicit_gpu_and_backend_mismatch_never_fall_back_to_cpu(self):
        for settings in ({"device": "cuda"}, {"device": "opencl"}, {"device": "gpu"},
                         {"backend": "mitsuba", "device": "opencl:3"}):
            with self.subTest(settings=settings), self.assertRaises(DeviceError):
                select_backend(settings, devices=self.devices[:2])
        selected = select_backend({}, devices=self.devices[:2])
        self.assertEqual(selected["device_type"], "cpu")
        self.assertTrue(selected["automatic_cpu_selection"])

    def test_invalid_request_does_not_probe_or_render(self):
        for settings in ({"backend": "fake"}, {"device": "opencl:-1"}, {"device": "cuda:abc"}):
            with self.assertRaises(DeviceError):
                select_backend(settings, devices=self.devices)

    def test_drjit_compatible_ordinals_map_to_actual_driver_ordinals(self):
        class NativeAPI:
            current = 0
            def jit_cuda_device_count(self): return 2
            def jit_cuda_device(self): return self.current
            def jit_cuda_device_raw(self): return [1, 4][self.current]
            def jit_cuda_set_device(self, index): self.current = index
        api = NativeAPI()
        self.assertEqual(_drjit_cuda_indices(api), [(0, 1), (1, 4)])
        self.assertEqual(api.current, 0)
        with patch("imaginery.devices._drjit_cuda_api", return_value=api), \
             patch("drjit.has_backend", return_value=True):
            selected = select_mitsuba_device(device("mitsuba", "cuda", 4))
        self.assertEqual(selected["drjit_device_index"], 1)
        self.assertEqual(api.jit_cuda_device_raw(), 4)


if __name__ == "__main__":
    unittest.main()
