FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/data/huggingface \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    jq \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# TeraTTSv2 subclasses transformers.PreTrainedModel, so torch is required even
# though inference runs through ONNX Runtime. Use the CPU wheel.
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir \
      --index-url https://download.pytorch.org/whl/cpu \
      torch && \
    pip install --no-cache-dir -r requirements.txt

COPY server.py tts_engine.py text_utils.py run.sh /app/
RUN chmod +x /app/run.sh

CMD ["/app/run.sh"]
