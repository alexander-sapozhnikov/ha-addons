FROM devopsigor/amneziawg:v3.1.20261221-1

ENV PYTHONUNBUFFERED=1

RUN apk add --no-cache \
    bash \
    ca-certificates \
    curl \
    iproute2 \
    jq \
    python3 \
    tini

COPY run.sh /run.sh
COPY scripts/prepare_tunnel_config.py /scripts/prepare_tunnel_config.py
COPY scripts/route_manager.py /scripts/route_manager.py

RUN chmod 755 /run.sh /scripts/prepare_tunnel_config.py /scripts/route_manager.py

ENTRYPOINT ["/sbin/tini", "--", "/run.sh"]
