#!/bin/bash
set -e

# HA writes add-on options to /data/options.json
OPTIONS=/data/options.json
VOICE=$(    jq -r '.voice    // "F2"'   "${OPTIONS}")
LANGUAGE=$( jq -r '.language // "ru"'   "${OPTIONS}")
QUALITY=$(  jq -r '.quality  // 5'      "${OPTIONS}")
SPEED=$(    jq -r '.speed    // 1.0'    "${OPTIONS}")
STRESS_ENABLED=$(jq -r 'if .enable_stress == null then true else .enable_stress end' "${OPTIONS}")

MODEL_DIR=/data/models/onnx
STYLE_DIR=/data/models/voice_styles
BASE_URL="https://huggingface.co/Supertone/supertonic-3/resolve/main"

DICT=/data/russian_accents_full.sacc
DICT_URL="https://github.com/davnozdu/supertonic-dictionaries/releases/download/russian-v1.1/russian_accents_full.sacc"
DICT_SHA256="a1ac32606e99f6d8ab8e8ce796b0005b0693908555460656976c54e171658b27"

# ── Download models on first run ──────────────────────────────────────────────
if [ ! -f "${MODEL_DIR}/vocoder.onnx" ]; then
    echo "[supertonic] First run: downloading Supertonic 3 models (~380 MB)..."
    mkdir -p "${MODEL_DIR}" "${STYLE_DIR}"

    for f in duration_predictor.onnx text_encoder.onnx vector_estimator.onnx vocoder.onnx tts.json unicode_indexer.json; do
        echo "[supertonic]   ↓ ${f}"
        curl -fsSL --retry 3 "${BASE_URL}/onnx/${f}" -o "${MODEL_DIR}/${f}"
    done

    for v in M1 M2 M3 M4 M5 F1 F2 F3 F4 F5; do
        echo "[supertonic]   ↓ voice style ${v}"
        curl -fsSL --retry 3 "${BASE_URL}/voice_styles/${v}.json" -o "${STYLE_DIR}/${v}.json"
    done

    echo "[supertonic] Models downloaded successfully."
fi

# ── Download Russian stress/ё dictionary on first run ────────────────────────
if [ "${STRESS_ENABLED}" = "true" ] && [ ! -f "${DICT}" ]; then
    echo "[supertonic] First run: downloading Russian accent dictionary (~171 MB)..."
    curl -fL --retry 3 "${DICT_URL}" -o "${DICT}.part"
    echo "${DICT_SHA256}  ${DICT}.part" | sha256sum -c -
    mv "${DICT}.part" "${DICT}"
    echo "[supertonic] Dictionary downloaded successfully."
fi

if [ "${STRESS_ENABLED}" = "true" ]; then
    STRESS_FLAG="--stress"
else
    STRESS_FLAG="--no-stress"
fi
echo "[supertonic] Starting Wyoming TTS (voice=${VOICE}, lang=${LANGUAGE}, quality=${QUALITY}, speed=${SPEED}, stress=${STRESS_ENABLED})"

exec python /app/server.py \
    --onnx-dir  "${MODEL_DIR}" \
    --voice-dir "${STYLE_DIR}" \
    --dict      "${DICT}" \
    --port      10300 \
    --voice     "${VOICE}" \
    --lang      "${LANGUAGE}" \
    --steps     "${QUALITY}" \
    --speed     "${SPEED}" \
    "${STRESS_FLAG}"
