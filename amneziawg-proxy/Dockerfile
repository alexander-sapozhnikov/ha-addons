FROM devopsigor/amneziawg:v3.1.20261221-1

ENV PYTHONUNBUFFERED=1

RUN apk add --no-cache \
    bash \
    curl \
    gost \
    iproute2 \
    jq \
    python3 \
    tini

COPY run.sh /run.sh
COPY scripts/prepare_tunnel_config.py /scripts/prepare_tunnel_config.py

RUN chmod 755 /run.sh /scripts/prepare_tunnel_config.py

ENTRYPOINT ["/sbin/tini", "--", "/run.sh"]
