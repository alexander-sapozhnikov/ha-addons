FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
        torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir \
        "wyoming>=1.5.0" \
        numpy \
        scipy \
        omegaconf \
        ru-normalizr

COPY server.py /app/server.py
COPY run.py /app/run.py

ENV WYOMING_URI="tcp://0.0.0.0:10200"
ENV SILERO_SPEAKER="v5_ru"
ENV SILERO_VOICE="xenia"
ENV SILERO_SAMPLE_RATE="48000"
ENV TORCH_HOME="/data/torch"

EXPOSE 10200

CMD ["python3", "/app/run.py"]
