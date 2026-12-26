FROM devopsigor/amneziawg:v3.1.20261221-1

ENV PYTHONUNBUFFERED=1

RUN apk add --no-cache \
    bash \
    ca-certificates \
    curl \
    dnsmasq \
    iptables \
    iproute2 \
    jq \
    nftables \
    py3-dnspython \
    python3 \
    tini

COPY run.sh /run.sh
COPY scripts/prepare_tunnel_config.py /scripts/prepare_tunnel_config.py
COPY scripts/route_manager.py /scripts/route_manager.py
COPY scripts/client_gateway.py /scripts/client_gateway.py
COPY scripts/dns_proxy.py /scripts/dns_proxy.py
COPY scripts/materialize_inline_config.py /scripts/materialize_inline_config.py

RUN chmod 755 /run.sh \
    /scripts/prepare_tunnel_config.py \
    /scripts/route_manager.py \
    /scripts/client_gateway.py \
    /scripts/dns_proxy.py \
    /scripts/materialize_inline_config.py

ENTRYPOINT ["/sbin/tini", "--", "/run.sh"]
