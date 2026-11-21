"""Ordinary service raster calls retain native outputs and scoped receipts."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from imaginery.service import StudioService
from imaginery.store import ProjectStore
from test_gpu_raster_v050 import scene,strict_triangle_masks


@pytest.mark.skipif(sys.platform!='win32',reason='The owned Direct3D12 raster worker requires actual Windows execution')
def test_normal_service_raster_retains_actual_substrate_and_complete_native_bytes(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'raster-project'))
    try:
        request=scene();result=service.call('gpu.raster',request)
        assert result['status']=='completed' and result['receipt']['native']['readback_after_fence']
        inside,outside=strict_triangle_masks(request['width'],request['height'])
        color=np.asarray(result['color']);ids=np.asarray(result['object_ids'])
        np.testing.assert_allclose(color[inside],np.broadcast_to([2,.25,.125,1],(inside.sum(),4)),rtol=0,atol=2e-6)
        assert np.all(ids[inside]==1) and np.all(ids[outside]==0)
        assert result['receipt']['proof_domains']==['actualCPU','native']
        assert result['receipt']['native']['backend']=='d3d12_warp'
        receipt=Path(result['receipt_path']);retained=json.loads(receipt.read_text())
        assert retained['color']==result['color'] and retained['receipt']==result['receipt']
        assert receipt.parent.joinpath('output.bin').is_file() and receipt.parent.joinpath('raster.hlsl').is_file()
        resolution=service.call('capability.resolve',{'operation':'gpu.raster'})
        assert resolution['provider']['module']=='gpu_raster'
    finally:service.manager.close()
