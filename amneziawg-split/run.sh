#!/usr/bin/env bash
# Selective Spotify IPv4 routing through AmneziaWG on the HAOS host.
#
# The VPN interface is created with Table=off.  The original direct default
# route is never changed; only the destination routes maintained by
# route_manager.py go through the VPN.
set -Eeuo pipefail

DATA_DIR="/data"
OPTIONS_FILE="${DATA_DIR}/options.json"
IFACE="awgspot0"
VPN_CONFIG=""
CONFIG_SOURCE="file"
LOG_LEVEL="info"
REFRESH_INTERVAL="60"
STALE_AFTER="1800"
CLIENT_ROUTING_ENABLED="false"
_LOG_THRESHOLD=20

TMP_DIR=""
TMP_CONF=""
META_FILE=""
READY_FILE=""
CLIENT_READY_FILE=""
CLIENT_PID=""
CLIENT_ACTIVE=0
MANAGER_PID=""
ROUTE_MANAGER_DEAD=0
CLIENT_DEGRADED=0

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
    if [ -n "${CLIENT_PID:-}" ] && kill -0 "$CLIENT_PID" >/dev/null 2>&1; then
        kill -TERM "$CLIENT_PID" >/dev/null 2>&1
        for _ in $(seq 1 30); do
            kill -0 "$CLIENT_PID" >/dev/null 2>&1 || break
            sleep 0.2
        done
        if kill -0 "$CLIENT_PID" >/dev/null 2>&1; then
            kill -KILL "$CLIENT_PID" >/dev/null 2>&1
        fi
        wait "$CLIENT_PID" >/dev/null 2>&1
    fi
    if [ -n "${MANAGER_PID:-}" ] && kill -0 "$MANAGER_PID" >/dev/null 2>&1; then
        kill -TERM "$MANAGER_PID" >/dev/null 2>&1
        for _ in $(seq 1 25); do
            kill -0 "$MANAGER_PID" >/dev/null 2>&1 || break
            sleep 0.2
        done
        if kill -0 "$MANAGER_PID" >/dev/null 2>&1; then
            kill -KILL "$MANAGER_PID" >/dev/null 2>&1
        fi
        wait "$MANAGER_PID" >/dev/null 2>&1
    fi
    if [ -n "${TMP_CONF:-}" ] && [ -f "$TMP_CONF" ] && ip link show dev "$IFACE" >/dev/null 2>&1; then
        awg-quick down "$TMP_CONF" >/dev/null 2>&1
    fi
    if ip link show dev "$IFACE" >/dev/null 2>&1; then
        ip link del dev "$IFACE" >/dev/null 2>&1
    fi
    if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
    log info "cleanup complete; original direct default route was never changed"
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
CONFIG_SOURCE="$(jq -r '.config_source // "file"' "$OPTIONS_FILE")"
LOG_LEVEL="$(jq -r '.log_level // "info"' "$OPTIONS_FILE")"
REFRESH_INTERVAL="$(jq -r '.refresh_interval // 60' "$OPTIONS_FILE")"
STALE_AFTER="$(jq -r '.stale_after // 1800' "$OPTIONS_FILE")"
CLIENT_ROUTING_ENABLED="$(jq -r '.client_routing_enabled // false' "$OPTIONS_FILE")"
_LOG_THRESHOLD="$(log_level_num "$LOG_LEVEL")"

log info "amneziawg-split starting: Spotify-only routing"
log info "interface=$IFACE"
log info "VPN config contents and private keys are never logged"
case "$CONFIG_SOURCE" in
    file|inline) ;;
    *) die "config_source must be file or inline" ;;
esac
[ -c /dev/net/tun ] || die "/dev/net/tun is not available"
if ip link show dev "$IFACE" >/dev/null 2>&1; then
    die "interface $IFACE already exists"
fi
if ip -4 route show default 2>/dev/null | grep -Eq 'dev awg'; then
    die "an existing AmneziaWG default route is active; stop the full-tunnel add-on before starting selective routing"
fi
if [ -n "$(ip -6 route show default 2>/dev/null || true)" ]; then
    die "IPv6 default route exists; selective routing supports IPv4 only and refuses to leak IPv6"
fi
if ! ip -4 route show default 2>/dev/null | grep -q .; then
    die "no IPv4 default route"
fi
if ! [[ "$REFRESH_INTERVAL" =~ ^[0-9]+$ ]] || (( REFRESH_INTERVAL < 15 || REFRESH_INTERVAL > 3600 )); then
    die "refresh_interval must be an integer between 15 and 3600"
fi
if ! [[ "$STALE_AFTER" =~ ^[0-9]+$ ]] || (( STALE_AFTER < 300 || STALE_AFTER > 86400 )); then
    die "stale_after must be an integer between 300 and 86400"
fi
if (( STALE_AFTER < REFRESH_INTERVAL * 2 )); then
    die "stale_after must be at least twice refresh_interval"
fi

log debug "kernel: $(uname -r)"
log debug "awg: $(awg --version 2>&1 | head -1)"
for tool in awg awg-quick ip curl python3 jq; do
    command -v "$tool" >/dev/null 2>&1 || die "required tool unavailable: $tool"
done

ORIG_DEFAULT="$(ip -4 route show default 2>/dev/null | head -n 1 || true)"
log info "original default route left unchanged: ${ORIG_DEFAULT:-<unknown>}"

TMP_DIR="$(mktemp -d /tmp/amneziawg-split.XXXXXX)"
TMP_CONF="${TMP_DIR}/${IFACE}.conf"
META_FILE="${TMP_DIR}/metadata.json"
READY_FILE="${TMP_DIR}/ready"
CLIENT_READY_FILE="${TMP_DIR}/client-ready"

if [ "$CONFIG_SOURCE" = "inline" ]; then
    INLINE_CONFIG="${TMP_DIR}/vpn-inline.conf"
    if ! python3 /scripts/materialize_inline_config.py "$OPTIONS_FILE" "$INLINE_CONFIG"; then
        die "inline VPN config could not be materialized; no route changes were made"
    fi
    chmod 600 "$INLINE_CONFIG"
    INPUT_CONFIG="$INLINE_CONFIG"
    log info "VPN config source: inline (materialized as a private temporary file)"
else
    [ -n "$VPN_CONFIG" ] || die "vpn_config option is empty"
    [ -r "$VPN_CONFIG" ] || die "VPN config not found or unreadable: $VPN_CONFIG"
    INPUT_CONFIG="$VPN_CONFIG"
    log info "VPN config source: file"
fi

if ! python3 /scripts/prepare_tunnel_config.py \
    --input "$INPUT_CONFIG" \
    --output "$TMP_CONF" \
    --metadata-out "$META_FILE"; then
    die "VPN config validation failed; no route changes were made"
fi
chmod 600 "$TMP_CONF" "$META_FILE"
log info "temporary config prepared: Table=off, no hooks, no DNS directives"

log info "starting AmneziaWG interface $IFACE"
if ! awg-quick up "$TMP_CONF"; then
    die "awg-quick up failed"
fi
ip link show dev "$IFACE" >/dev/null 2>&1 || die "VPN interface $IFACE was not created"

if ip -4 route show default 2>/dev/null | grep -q "dev ${IFACE}"; then
    die "unexpected default route through $IFACE after interface start"
fi
log info "sysctl: ip_forward=$(cat /proc/sys/net/ipv4/ip_forward 2>/dev/null || echo '?') all.rp_filter=$(cat /proc/sys/net/ipv4/conf/all/rp_filter 2>/dev/null || echo '?') ${IFACE}.rp_filter=$(cat /proc/sys/net/ipv4/conf/${IFACE}/rp_filter 2>/dev/null || echo '?')"

python3 /scripts/route_manager.py \
    --interface "$IFACE" \
    --options "$OPTIONS_FILE" \
    --metadata "$META_FILE" \
    --ready-file "$READY_FILE" \
    --refresh-interval "$REFRESH_INTERVAL" \
    --stale-after "$STALE_AFTER" \
    --log-level "$LOG_LEVEL" &
MANAGER_PID=$!
log info "Spotify route manager started (pid $MANAGER_PID)"

READY=0
for _ in $(seq 1 90); do
    if ! kill -0 "$MANAGER_PID" >/dev/null 2>&1; then
        wait "$MANAGER_PID" || true
        die "route manager exited during startup"
    fi
    if [ -s "$READY_FILE" ]; then
        READY=1
        break
    fi
    sleep 1
done
[ "$READY" = "1" ] || die "route manager did not become ready"
log info "route manager ready"

if ip -4 route show default 2>/dev/null | grep -q "dev ${IFACE}"; then
    die "unexpected default route through $IFACE"
fi

HANDSHAKE_OK=0
for _ in $(seq 1 30); do
    if awg show "$IFACE" latest-handshakes 2>/dev/null \
        | awk '$2 + 0 > 0 {found=1} END {exit(found ? 0 : 1)}'; then
        HANDSHAKE_OK=1
        break
    fi
    if ! kill -0 "$MANAGER_PID" >/dev/null 2>&1; then
        wait "$MANAGER_PID" || true
        die "route manager exited before VPN handshake"
    fi
    sleep 1
done
[ "$HANDSHAKE_OK" = "1" ] || die "AmneziaWG handshake not confirmed"
log info "AmneziaWG handshake confirmed"

DIRECT_EGRESS="$(curl -4 -sS --max-time 20 https://api.ipify.org 2>/dev/null || true)"
DIRECT_EGRESS="$(printf '%s' "$DIRECT_EGRESS" | head -c 64 | tr -d '\r\n')"
log info "direct non-Spotify egress probe: ${DIRECT_EGRESS:-<unavailable>}"

NON_SPOTIFY_ROUTE="$(ip -4 route get 1.1.1.1 2>&1 || true)"
case "$NON_SPOTIFY_ROUTE" in
    *"dev ${IFACE}"*) die "non-Spotify route unexpectedly uses $IFACE" ;;
    *) log debug "non-Spotify route check: $NON_SPOTIFY_ROUTE" ;;
esac

if [ "$CLIENT_ROUTING_ENABLED" = "true" ]; then
    python3 /scripts/client_gateway.py \
        --interface "$IFACE" \
        --options "$OPTIONS_FILE" \
        --metadata "$META_FILE" \
        --ready-file "$CLIENT_READY_FILE" \
        --log-level "$LOG_LEVEL" &
    CLIENT_PID=$!
    CLIENT_READY=0
    log info "LAN client gateway starting (pid $CLIENT_PID)"
    for _ in $(seq 1 60); do
        if ! kill -0 "$CLIENT_PID" >/dev/null 2>&1; then
            wait "$CLIENT_PID" || true
            CLIENT_PID=""
            break
        fi
        if [ -s "$CLIENT_READY_FILE" ]; then
            CLIENT_READY=1
            break
        fi
        sleep 1
    done
    if [ "$CLIENT_READY" = "1" ]; then
        CLIENT_ACTIVE=1
        log info "LAN client gateway ready"
    else
        if [ -n "$CLIENT_PID" ] && kill -0 "$CLIENT_PID" >/dev/null 2>&1; then
            kill -TERM "$CLIENT_PID" >/dev/null 2>&1
            for _ in $(seq 1 30); do
                kill -0 "$CLIENT_PID" >/dev/null 2>&1 || break
                sleep 0.2
            done
            if kill -0 "$CLIENT_PID" >/dev/null 2>&1; then
                kill -KILL "$CLIENT_PID" >/dev/null 2>&1
            fi
            wait "$CLIENT_PID" >/dev/null 2>&1
        fi
        CLIENT_PID=""
        CLIENT_ACTIVE=0
        log error "LAN client routing failed to start; Spotify-only routing continues"
    fi
fi

log info "selective Spotify tunnel is active; non-Spotify traffic uses the original default route"
while true; do
    sleep 10
    if [ "$CLIENT_ACTIVE" = "1" ] && ! kill -0 "$CLIENT_PID" >/dev/null 2>&1; then
        wait "$CLIENT_PID" >/dev/null 2>&1 || true
        CLIENT_PID=""
        CLIENT_ACTIVE=0
        log error "LAN client gateway exited; direct traffic still uses the original route, but client DNS/routing is no longer active"
    fi
    if ! ip link show dev "$IFACE" >/dev/null 2>&1; then
        if [ "$CLIENT_ACTIVE" = "1" ]; then
            if [ "$CLIENT_DEGRADED" = "0" ]; then
                log error "VPN interface $IFACE disappeared; selected LAN traffic stays blackholed, direct traffic and DNS continue. Restart the add-on to restore VPN."
                CLIENT_DEGRADED=1
            fi
        else
            die "VPN interface $IFACE disappeared"
        fi
    elif [ "$ROUTE_MANAGER_DEAD" = "0" ] && ! kill -0 "$MANAGER_PID" >/dev/null 2>&1; then
        wait "$MANAGER_PID" >/dev/null 2>&1 || true
        ROUTE_MANAGER_DEAD=1
        if [ "$CLIENT_ACTIVE" = "1" ]; then
            if [ "$CLIENT_DEGRADED" = "0" ]; then
                log error "Spotify route manager exited; LAN client gateway remains active, but host Spotify routing may be degraded. Restart the add-on to restore the Spotify route manager."
                CLIENT_DEGRADED=1
            fi
        else
            die "route manager exited"
        fi
    fi
    if ip -4 route show default 2>/dev/null | grep -q "dev ${IFACE}"; then
        die "default route unexpectedly changed to $IFACE"
    fi
done
