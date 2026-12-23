FROM devopsigor/amneziawg:v3.1.20261221-1

ENV PYTHONUNBUFFERED=1

# Stage 1 preflight/user-space tools. No kernel modules are installed.
RUN apk add --no-cache \
    bash \
    curl \
    iproute2 \
    iptables \
    ipset \
    jq \
    nftables \
    python3 \
    tini

COPY run.sh /run.sh
COPY scripts/prepare_config.py /scripts/prepare_config.py
COPY scripts/preflight.py /scripts/preflight.py

RUN chmod 755 /run.sh /scripts/prepare_config.py /scripts/preflight.py

ENTRYPOINT ["/sbin/tini", "--", "/run.sh"]
