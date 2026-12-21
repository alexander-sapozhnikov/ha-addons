FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Pin the upstream project to a known commit.
RUN git clone https://github.com/some1-in-here/silero-tts-onnx.git /opt/silero-tts-onnx \
    && cd /opt/silero-tts-onnx \
    && git checkout 5449bae2b4afe742185ad39f9d817c3565f6232d \
    && pip install --no-cache-dir /opt/silero-tts-onnx \
    && pip install --no-cache-dir "wyoming>=1.5.0"

COPY server.py /app/server.py
COPY run.py /app/run.py

ENV WYOMING_URI="tcp://0.0.0.0:10200"
ENV SILERO_VERSION="v5_6_ru"
ENV SILERO_VOICE="xenia"
ENV SILERO_MODELS_DIR="/data/models"

EXPOSE 10200

CMD ["python3", "/app/run.py"]
