import json
import os
import sys

# HAOS writes add-on options to /data/options.json.
# Keys are exported as environment variables before the server starts.
try:
    with open("/data/options.json", encoding="utf-8") as fh:
        options = json.load(fh)
    for key, value in options.items():
        if value is not None and value != "":
            os.environ[key] = str(value)
except FileNotFoundError:
    pass

version = os.environ.get("SILERO_VERSION", "v5_6_ru")
models_dir = os.environ.get("SILERO_MODELS_DIR", "/data/models")
model_dir = os.path.join(models_dir, version)

# Download the checkpoint on first start (inside the persistent /data directory).
try:
    from silero_onnx.model_download import download_model, is_complete_bundle

    if not is_complete_bundle(model_dir, version):
        print(f"[silero-onnx] downloading model {version} into {models_dir}...", flush=True)
        download_model(version, root=models_dir)
    else:
        print(f"[silero-onnx] model {version} already present", flush=True)
except Exception as exc:  # noqa: BLE001
    print(f"[silero-onnx] model preparation failed: {exc}", flush=True)
    raise

os.execv(sys.executable, [sys.executable, "/app/server.py"])
