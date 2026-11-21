"""The native uploader must be disabled before ORT creates its environment."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from imaginery import runtime_paths


def test_runtime_reasserts_supported_preinit_opt_out(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(
        disable_telemetry_events=lambda: calls.append(os.environ["ORT_DISABLE_TELEMETRY"])))
    # Exercise the actual initialized runtime. An empty temporary directory is
    # not a second valid native LLVM installation on Windows.
    root = Path(os.environ.get('IMAGINERY_ROOT') or Path(__file__).resolve().parents[1])
    runtime_paths.configure_runtime(root)
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    runtime_paths.configure_runtime(root)
    assert calls == ["1", "1"]
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"


def test_fresh_native_onnx_import_has_preinit_opt_out():
    root = Path(__file__).resolve().parents[1]
    script = (
        "import sys,os,json;from pathlib import Path;root=Path(sys.argv[1]);"
        "sys.path[:0]=[str(root/'app'),str(root/'runtime/python')];"
        "assert 'onnxruntime' not in sys.modules;"
        "import imaginery;assert 'onnxruntime' not in sys.modules;"
        "assert os.environ['ORT_DISABLE_TELEMETRY']=='1';"
        "from imaginery.runtime_paths import private_onnxruntime;ort=private_onnxruntime();"
        "print(json.dumps({'version':ort.__version__,'providers':ort.get_available_providers(),"
        "'telemetry_preinit':os.environ['ORT_DISABLE_TELEMETRY']}))"
    )
    env = dict(os.environ, IMAGINERY_ROOT=str(root), ORT_DISABLE_TELEMETRY="0")
    result = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(root)],
                            env=env, capture_output=True, text=True, timeout=45, check=True)
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report["telemetry_preinit"] == "1"
    assert "CPUExecutionProvider" in report["providers"]
