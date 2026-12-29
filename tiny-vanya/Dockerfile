FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/data/huggingface \
    HF_HUB_DISABLE_TELEMETRY=1

WORKDIR /app

# git is needed for the dizione dependency, which tiny-vanya installs from
# GitHub. The rest of the runtime dependencies arrive as wheels.
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY server.py run.py /app/

EXPOSE 10303

CMD ["python3", "/app/run.py"]
