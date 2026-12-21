FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir \
    "wyoming>=1.5.0" \
    sherpa-onnx \
    huggingface_hub \
    numpy

COPY server.py /app/server.py
COPY run.py /app/run.py

ENV WYOMING_URI="tcp://0.0.0.0:10300"
ENV HF_REPO="Altushkins/GigaAM-v4-onnx"
ENV GIGAAM_V4_VARIANT="rnnt"
ENV HF_HOME="/data/hf"

EXPOSE 10300

CMD ["python3", "/app/run.py"]
