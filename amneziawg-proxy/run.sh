#!/usr/bin/env bash
# Experimental isolated full-tunnel VPN + HTTP proxy for Browser/Playwright.
# The add-on has its own network namespace; it does not use host_network.
set -Eeuo pipefail

DATA_DIR="/data"
OPTIONS_FILE="${DATA_DIR}/options.json"
LISTEN_PORT="1080"
LOG_LEVEL="info"
_LOG_THRESHOLD=20
VPN_CONFIG=""
IFACE="awgproxy0"

TMP_DIR=""
TMP_CONF=""
META_FILE=""
ORIG_DEFAULT_LINE=""
ORIG_GW=""
ORIG_DEV=""
ENDPOINT_IPS=()
ENDPOINT_ROUTE_ADDED=0
DEFAULT_REPLACED=0
PROXY_PID=""
RESOLV_BACKUP="${DATA_DIR}/resolv.conf.before"
RESOLV_CHANGED=0

log_level_num() {
    case "$1" in
        debug) echo 10 ;;
        info) echo 20 ;;
        warning) echo 30 ;;
        error) echo 40 ;;
        *) echo 20 ;;
    esac
}

log() {
    local level="$1"
    shift
    local number
    number="$(log_level_num "$level")"
    if (( number >= _LOG_THRESHOLD )); then
        printf '%s [%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$level" "$*"
    fi
}

die() {
    log error "$*"
    exit 1
}

cleanup() {
    local rc=$?
    trap - EXIT INT TERM HUP
    set +e

    log info "cleanup started"
    if [ -n "${PROXY_PID:-}" ] && kill -0 "$PROXY_PID" >/dev/null 2>&1; then
        kill "$PROXY_PID" >/dev/null 2>&1
        wait "$PROXY_PID" >/dev/null 2>&1
    fi
    if [ "$DEFAULT_REPLACED" = "1" ]; then
        ip route del default dev "$IFACE" >/dev/null 2>&1
        if [ -n "$ORIG_GW" ]; then
            ip route add default via "$ORIG_GW" dev "$ORIG_DEV" >/dev/null 2>&1
        else
            ip route add default dev "$ORIG_DEV" >/dev/null 2>&1
        fi
    fi
    if [ "$ENDPOINT_ROUTE_ADDED" = "1" ]; then
        for endpoint_ip in "${ENDPOINT_IPS[@]}"; do
            if [ -n "$ORIG_GW" ]; then
                ip route del "$endpoint_ip/32" via "$ORIG_GW" dev "$ORIG_DEV" >/dev/null 2>&1
            else
                ip route del "$endpoint_ip/32" dev "$ORIG_DEV" >/dev/null 2>&1
            fi
        done
    fi
    if [ -n "${TMP_CONF:-}" ] && [ -f "$TMP_CONF" ] && ip link show dev "$IFACE" >/dev/null 2>&1; then
        awg-quick down "$TMP_CONF" >/dev/null 2>&1
    fi
    if ip link show dev "$IFACE" >/dev/null 2>&1; then
        ip link del dev "$IFACE" >/dev/null 2>&1
    fi
    if [ "$RESOLV_CHANGED" = "1" ] && [ -f "$RESOLV_BACKUP" ]; then
        cp "$RESOLV_BACKUP" /etc/resolv.conf >/dev/null 2>&1
    fi
    if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
    log info "cleanup complete: interface $IFACE removed"
    exit "$rc"
}

trap cleanup EXIT
trap 'exit 0' INT
trap 'exit 0' TERM
trap 'exit 0' HUP

if [ ! -r "$OPTIONS_FILE" ]; then
    die "options file is missing or unreadable"
fi

VPN_CONFIG="$(jq -r '.vpn_config // empty' "$OPTIONS_FILE")"
LISTEN_PORT="$(jq -r '.listen_port // 1080' "$OPTIONS_FILE")"
LOG_LEVEL="$(jq -r '.log_level // "info"' "$OPTIONS_FILE")"
_LOG_THRESHOLD="$(log_level_num "$LOG_LEVEL")"

log info "amneziawg-proxy test add-on starting"
log info "interface=$IFACE; proxy_port=$LISTEN_PORT"
log info "VPN config contents and private keys are never logged"

[ -n "$VPN_CONFIG" ] || die "vpn_config option is empty"
[ -r "$VPN_CONFIG" ] || die "VPN config not found or unreadable: $VPN_CONFIG"
[[ "$LISTEN_PORT" =~ ^[0-9]+$ ]] || die "invalid listen_port"
(( LISTEN_PORT >= 1024 && LISTEN_PORT <= 65535 )) || die "listen_port must be 1024-65535"
[ -c /dev/net/tun ] || die "/dev/net/tun is not available"
if ip link show dev "$IFACE" >/dev/null 2>&1; then
    die "interface $IFACE already exists"
fi

log debug "kernel: $(uname -r)"
log debug "awg: $(awg --version 2>&1 | head -1)"
for tool in awg awg-quick ip curl python3 jq gost; do
    if command -v "$tool" >/dev/null 2>&1; then
        log debug "tool available: $tool"
    else
        die "required tool unavailable: $tool"
    fi
done

ORIG_DEFAULT_LINE="$(ip -4 route show default 2>/dev/null | head -n 1 || true)"
[ -n "$ORIG_DEFAULT_LINE" ] || die "no IPv4 default route in the add-on network namespace"
ORIG_GW="$(awk '{for (i = 1; i <= NF; i++) if ($i == "via") print $(i + 1)}' <<< "$ORIG_DEFAULT_LINE")"
ORIG_DEV="$(awk '{for (i = 1; i <= NF; i++) if ($i == "dev") print $(i + 1)}' <<< "$ORIG_DEFAULT_LINE")"
[ -n "$ORIG_DEV" ] || die "cannot parse original default route: $ORIG_DEFAULT_LINE"
log info "original container default: $ORIG_DEFAULT_LINE"

TMP_DIR="$(mktemp -d /tmp/amneziawg-proxy.XXXXXX)"
TMP_CONF="${TMP_DIR}/${IFACE}.conf"
META_FILE="${TMP_DIR}/metadata.json"

if ! python3 /scripts/prepare_tunnel_config.py \
    --input "$VPN_CONFIG" \
    --output "$TMP_CONF" \
    --metadata-out "$META_FILE"; then
    die "VPN config validation failed; no network changes were made"
fi
chmod 600 "$TMP_CONF" "$META_FILE"
log info "temporary config prepared: IPv4 full tunnel, Table=off, no hooks, no DNS directives"

ENDPOINT_HOST="$(jq -r '.endpoint_host' "$META_FILE")"
mapfile -t ENDPOINT_IPS < <(python3 - "$ENDPOINT_HOST" <<'PY'
import socket, sys
host = sys.argv[1]
try:
    infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)
except socket.gaierror:
    infos = []
for info in infos:
    print(info[4][0])
PY
)
[ "${#ENDPOINT_IPS[@]}" -gt 0 ] || die "could not resolve VPN endpoint"
log info "VPN endpoint resolved to ${#ENDPOINT_IPS[@]} IPv4 address(es)"

log info "starting AmneziaWG interface $IFACE"
if ! awg-quick up "$TMP_CONF"; then
    die "awg-quick up failed"
fi
ip link show dev "$IFACE" >/dev/null 2>&1 || die "VPN interface $IFACE was not created"

for endpoint_ip in "${ENDPOINT_IPS[@]}"; do
    if [ -n "$ORIG_GW" ]; then
        ip route add "$endpoint_ip/32" via "$ORIG_GW" dev "$ORIG_DEV" || die "could not add endpoint bypass route"
    else
        ip route add "$endpoint_ip/32" dev "$ORIG_DEV" || die "could not add endpoint bypass route"
    fi
done
ENDPOINT_ROUTE_ADDED=1

ip route replace default dev "$IFACE" || die "could not replace default route"
DEFAULT_REPLACED=1
ROUTE_GET="$(ip -4 route get 1.1.1.1 2>&1 || true)"
case "$ROUTE_GET" in
    *"dev ${IFACE}"*) log info "full-tunnel default route verified: $ROUTE_GET" ;;
    *) die "default route does not use $IFACE: $ROUTE_GET" ;;
esac

cp /etc/resolv.conf "$RESOLV_BACKUP" 2>/dev/null || true
{
    printf 'nameserver 1.1.1.1\n'
    printf 'nameserver 8.8.8.8\n'
} > /etc/resolv.conf
RESOLV_CHANGED=1
log info "container DNS set for the isolated proxy namespace only"

DNS_COUNT="$(python3 - <<'PY'
import socket
try:
    print(len(socket.getaddrinfo("www.youtube.com", 443, socket.AF_INET, socket.SOCK_STREAM)))
except OSError:
    print(0)
PY
)"
if [ "$DNS_COUNT" = "0" ]; then
    die "DNS resolution through the tunnel failed"
fi
log info "DNS resolution through tunnel: OK"

EGRESS_IP="$(curl -4 -sS --max-time 20 https://api.ipify.org 2>/dev/null || true)"
EGRESS_IP="$(printf '%s' "$EGRESS_IP" | head -c 64 | tr -d '\r\n')"
if [[ ! "$EGRESS_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    die "egress IP check failed"
fi
log info "egress IP through VPN: $EGRESS_IP"

YOUTUBE_CODE="$(curl -4 -k -sS -o /dev/null -w '%{http_code}' --max-time 20 https://www.youtube.com/ 2>/dev/null || true)"
log info "container HTTPS probe of youtube.com: HTTP ${YOUTUBE_CODE:-000}"

HANDSHAKE_OK=0
for _ in $(seq 1 15); do
    if awg show "$IFACE" latest-handshakes 2>/dev/null | awk '$2 + 0 > 0 {found=1} END {exit(found ? 0 : 1)}'; then
        HANDSHAKE_OK=1
        break
    fi
    sleep 1
done
[ "$HANDSHAKE_OK" = "1" ] || die "AmneziaWG handshake not confirmed"
log info "AmneziaWG handshake confirmed"

gost -L "http://:${LISTEN_PORT}" > "${DATA_DIR}/gost.log" 2>&1 &
PROXY_PID=$!
sleep 1
if ! kill -0 "$PROXY_PID" >/dev/null 2>&1; then
    log error "gost failed to start: $(tail -n 5 "${DATA_DIR}/gost.log" 2>/dev/null || true)"
    die "HTTP proxy did not start"
fi
log info "HTTP proxy listening inside add-on network on port ${LISTEN_PORT}"
log info "prototype is up; stop the add-on to remove its interface and restore its own default route"

while true; do
    sleep 10
    if ! ip link show dev "$IFACE" >/dev/null 2>&1; then
        die "VPN interface $IFACE disappeared"
    fi
    if ! kill -0 "$PROXY_PID" >/dev/null 2>&1; then
        die "HTTP proxy process exited"
    fi
    CURRENT_DEFAULT="$(ip -4 route show default 2>/dev/null | head -n 1 || true)"
    case "$CURRENT_DEFAULT" in
        *"dev ${IFACE}"*) ;;
        *) die "container default route no longer uses $IFACE" ;;
    esac
done
