#!/usr/bin/env bash
# Experimental full IPv4 default route through AmneziaWG on the HAOS host.
# The original default route is kept as a higher-metric fallback.
set -Eeuo pipefail

DATA_DIR="/data"
OPTIONS_FILE="${DATA_DIR}/options.json"
IFACE="awgfull0"
VPN_CONFIG=""
LOG_LEVEL="info"
_LOG_THRESHOLD=20

TMP_DIR=""
TMP_CONF=""
META_FILE=""
EXCEPTIONS_FILE=""
ORIG_GW=""
ORIG_DEV=""
MIN_METRIC=""
VPN_METRIC=""
DEFAULT_ADDED=0
ADDED_ROUTES=()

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
    if [ "$DEFAULT_ADDED" = "1" ] && [ -n "$VPN_METRIC" ]; then
        ip route del default dev "$IFACE" metric "$VPN_METRIC" >/dev/null 2>&1
    fi
    for ip in "${ADDED_ROUTES[@]:-}"; do
        [ -n "$ip" ] || continue
        if [ -n "$ORIG_GW" ]; then
            ip route del "$ip/32" via "$ORIG_GW" dev "$ORIG_DEV" >/dev/null 2>&1
        else
            ip route del "$ip/32" dev "$ORIG_DEV" >/dev/null 2>&1
        fi
    done
    if [ -n "${TMP_CONF:-}" ] && [ -f "$TMP_CONF" ] && ip link show dev "$IFACE" >/dev/null 2>&1; then
        awg-quick down "$TMP_CONF" >/dev/null 2>&1
    fi
    if ip link show dev "$IFACE" >/dev/null 2>&1; then
        ip link del dev "$IFACE" >/dev/null 2>&1
    fi
    if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
    log info "cleanup complete"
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
LOG_LEVEL="$(jq -r '.log_level // "info"' "$OPTIONS_FILE")"
_LOG_THRESHOLD="$(log_level_num "$LOG_LEVEL")"

log info "amneziawg-full test add-on starting"
log info "interface=$IFACE"
log info "VPN config contents and private keys are never logged"
[ -n "$VPN_CONFIG" ] || die "vpn_config option is empty"
[ -r "$VPN_CONFIG" ] || die "VPN config not found or unreadable: $VPN_CONFIG"
[ -c /dev/net/tun ] || die "/dev/net/tun is not available"
if ip link show dev "$IFACE" >/dev/null 2>&1; then
    die "interface $IFACE already exists"
fi

log debug "kernel: $(uname -r)"
log debug "awg: $(awg --version 2>&1 | head -1)"
for tool in awg awg-quick ip curl python3 jq; do
    command -v "$tool" >/dev/null 2>&1 || die "required tool unavailable: $tool"
done

if [ -n "$(ip -6 route show default 2>/dev/null || true)" ]; then
    die "IPv6 default route exists; this test add-on only routes IPv4, refusing to leak IPv6"
fi

MIN_METRIC="$(ip -4 -j route show default 2>/dev/null | jq -r 'if length > 0 then ([.[].metric // 0] | min) else empty end')"
[ -n "$MIN_METRIC" ] || die "no IPv4 default route"
[[ "$MIN_METRIC" =~ ^[0-9]+$ ]] || die "cannot parse default-route metric"
(( MIN_METRIC > 0 )) || die "existing default-route metric is 0; cannot add a preferred VPN route safely"
VPN_METRIC=$((MIN_METRIC - 1))
ORIG_GW="$(ip -4 -j route show default 2>/dev/null | jq -r 'sort_by(.metric // 0)[0].gateway // empty')"
ORIG_DEV="$(ip -4 -j route show default 2>/dev/null | jq -r 'sort_by(.metric // 0)[0].dev // empty')"
[ -n "$ORIG_DEV" ] || die "cannot parse original default route device"
log info "original IPv4 default metric=$MIN_METRIC dev=$ORIG_DEV gateway=${ORIG_GW:-<none>}"
log info "VPN default route metric=$VPN_METRIC (lower metric wins; original remains as fallback)"

TMP_DIR="$(mktemp -d /tmp/amneziawg-full.XXXXXX)"
TMP_CONF="${TMP_DIR}/${IFACE}.conf"
META_FILE="${TMP_DIR}/metadata.json"
EXCEPTIONS_FILE="${TMP_DIR}/exceptions.txt"

if ! python3 /scripts/prepare_tunnel_config.py \
    --input "$VPN_CONFIG" \
    --output "$TMP_CONF" \
    --metadata-out "$META_FILE"; then
    die "VPN config validation failed; no route changes were made"
fi
chmod 600 "$TMP_CONF" "$META_FILE"

if ! python3 /scripts/resolve_exceptions.py "$OPTIONS_FILE" "$META_FILE" > "$EXCEPTIONS_FILE"; then
    die "could not resolve VPN endpoint or direct exceptions; no route changes were made"
fi
chmod 600 "$EXCEPTIONS_FILE"
log info "direct/exception IPv4 addresses: $(tr '\n' ' ' < "$EXCEPTIONS_FILE")"

log info "starting AmneziaWG interface $IFACE"
if ! awg-quick up "$TMP_CONF"; then
    die "awg-quick up failed"
fi
ip link show dev "$IFACE" >/dev/null 2>&1 || die "VPN interface $IFACE was not created"

while IFS= read -r ip; do
    [ -n "$ip" ] || continue
    if ip route show "$ip/32" | grep -q .; then
        log debug "direct route already exists for $ip"
        continue
    fi
    if [ -n "$ORIG_GW" ]; then
        ip route add "$ip/32" via "$ORIG_GW" dev "$ORIG_DEV" || die "could not add direct route for $ip"
    else
        ip route add "$ip/32" dev "$ORIG_DEV" || die "could not add direct route for $ip"
    fi
    ADDED_ROUTES+=("$ip")
done < "$EXCEPTIONS_FILE"

ip route add default dev "$IFACE" metric "$VPN_METRIC" || die "could not add preferred VPN default route"
DEFAULT_ADDED=1

ROUTE_GET="$(ip -4 route get 1.1.1.1 2>&1 || true)"
case "$ROUTE_GET" in
    *"dev ${IFACE}"*) log info "VPN preferred default route verified: $ROUTE_GET" ;;
    *) die "preferred default route does not use $IFACE: $ROUTE_GET" ;;
esac

# Verify that the endpoint and every configured remote-access exception bypass
# the VPN. This includes the AutoSSH VPS and the external Caddy hostname when
# configured in direct_ips/direct_hosts.
while IFS= read -r ip; do
    [ -n "$ip" ] || continue
    DIRECT_PROBE="$(ip -4 route get "$ip" 2>&1 || true)"
    case "$DIRECT_PROBE" in
        *"dev ${IFACE}"*) die "direct exception $ip unexpectedly uses VPN" ;;
        *) log debug "direct exception route: $DIRECT_PROBE" ;;
    esac
done < "$EXCEPTIONS_FILE"
log info "direct exception routes verified; remote access should stay outside VPN"

EGRESS_IP="$(curl -4 -sS --max-time 20 https://api.ipify.org 2>/dev/null || true)"
EGRESS_IP="$(printf '%s' "$EGRESS_IP" | head -c 64 | tr -d '\r\n')"
[[ "$EGRESS_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "egress IP check through VPN failed"
log info "egress IP through VPN: $EGRESS_IP"

SPOTIFY_GETHOST="$(python3 - <<'PY'
import socket
try:
    print(sorted({x[4][0] for x in socket.getaddrinfo("api.spotify.com", 443, socket.AF_INET, socket.SOCK_STREAM)})[0])
except Exception:
    pass
PY
)"
[ -n "$SPOTIFY_GETHOST" ] || die "cannot resolve api.spotify.com"
SPOTIFY_CODE="$(curl -4 -sS -o /dev/null -w '%{http_code}' --max-time 20 https://api.spotify.com/v1/ 2>/dev/null || true)"
SPOTIFY_ACCOUNTS_CODE="$(curl -4 -sS -o /dev/null -w '%{http_code}' --max-time 20 https://accounts.spotify.com/ 2>/dev/null || true)"
log info "Spotify API DNS OK; api.spotify.com HTTP ${SPOTIFY_CODE:-000}; accounts.spotify.com HTTP ${SPOTIFY_ACCOUNTS_CODE:-000}"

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

log info "full test tunnel is active; original default route remains as fallback"
log info "local connected routes, VPN endpoint and listed direct IPs stay outside the tunnel"
while true; do
    sleep 10
    if ! ip link show dev "$IFACE" >/dev/null 2>&1; then
        die "VPN interface $IFACE disappeared; original default route should remain"
    fi
    if ! ip route show default dev "$IFACE" metric "$VPN_METRIC" >/dev/null 2>&1; then
        die "preferred VPN default route disappeared"
    fi
done
