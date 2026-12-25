#!/bin/bash
set -e

OPTIONS=/data/options.json
VOICE=$(jq -r '.voice // "ru_f1"' "${OPTIONS}")
LANGUAGE=$(jq -r '.language // "ru"' "${OPTIONS}")
DURATION_SCALE=$(jq -r '.duration_scale // 1.0' "${OPTIONS}")
THREADS=$(jq -r '.threads // 4' "${OPTIONS}")
RUACCENT_MODE=$(jq -r '.ruaccent_mode // "full"' "${OPTIONS}")
DIFFUSION_MODEL=$(jq -r '.diffusion_model // "distilled"' "${OPTIONS}")
DEBUG=$(jq -r '.debug_logging // false' "${OPTIONS}")

LOG_LEVEL=INFO
if [ "${DEBUG}" = "true" ]; then
    LOG_LEVEL=DEBUG
fi

mkdir -p /data/huggingface

echo "[teratts2] starting Wyoming TTS (voice=${VOICE}, language=${LANGUAGE}, duration_scale=${DURATION_SCALE}, threads=${THREADS}, ruaccent=${RUACCENT_MODE}, diffusion=${DIFFUSION_MODEL})"

exec python3 /app/server.py \
    --port 10302 \
    --voice "${VOICE}" \
    --language "${LANGUAGE}" \
    --duration-scale "${DURATION_SCALE}" \
    --threads "${THREADS}" \
    --ruaccent-mode "${RUACCENT_MODE}" \
    --diffusion-model "${DIFFUSION_MODEL}" \
    --cache-dir /data/huggingface \
    --log-level "${LOG_LEVEL}"
