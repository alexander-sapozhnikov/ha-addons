#!/usr/bin/env bash
# Stage 1 prototype: bring up AmneziaWG with Table=off and route exactly one
# test IP. Must run with host_network, NET_ADMIN and /dev/net/tun.
set -Eeuo pipefail

DATA_DIR="/data"
OPTIONS_FILE="${DATA_DIR}/options.json"
RUNS_DIR="${DATA_DIR}/runs"

VPN_CONFIG=""
TEST_IP=""
TEST_FAMILY=""
TEST_PREFIX=""
PROBE_HOST=""
IFACE=""
LOG_LEVEL="info"
_LOG_THRESHOLD=20

TMP_DIR=""
TMP_CONF=""
SNAP_DIR=""
ROUTE_ADDED=0
DEFAULT_V4_BEFORE=""
DEFAULT_V6_BEFORE=""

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
    if [ -n "${IFACE:-}" ] && [ -n "${TEST_FAMILY:-}" ] && [ -n "${TEST_PREFIX:-}" ]; then
        if [ "$ROUTE_ADDED" = "1" ]; then
            if [ "$TEST_FAMILY" = "4" ]; then
                ip route del "$TEST_PREFIX" dev "$IFACE" >/dev/null 2>&1
            else
                ip -6 route del "$TEST_PREFIX" dev "$IFACE" >/dev/null 2>&1
            fi
        fi
    fi

    if [ -n "${IFACE:-}" ] && ip link show dev "$IFACE" >/dev/null 2>&1; then
        if [ -n "${TMP_CONF:-}" ] && [ -f "$TMP_CONF" ] && command -v awg-quick >/dev/null 2>&1; then
            awg-quick down "$TMP_CONF" >/dev/null 2>&1
        fi
        if ip link show dev "$IFACE" >/dev/null 2>&1; then
            ip link del dev "$IFACE" >/dev/null 2>&1
        fi
    fi

    if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi

    if [ -n "${IFACE:-}" ]; then
        if ip link show dev "$IFACE" >/dev/null 2>&1; then
            log warning "cleanup left interface $IFACE present"
        else
            log info "cleanup complete: interface $IFACE removed"
        fi
    fi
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
TEST_IP="$(jq -r '.test_ip // empty' "$OPTIONS_FILE" | tr -d '[:space:]')"
PROBE_HOST="$(jq -r '.probe_host // empty' "$OPTIONS_FILE" | xargs)"
IFACE="$(jq -r '.interface // "awgtest0"' "$OPTIONS_FILE")"
LOG_LEVEL="$(jq -r '.log_level // "info"' "$OPTIONS_FILE")"
_LOG_THRESHOLD="$(log_level_num "$LOG_LEVEL")"

log info "amneziawg-client Stage 1 prototype starting"
log info "interface=$IFACE; test_ip=$TEST_IP; probe_host=${PROBE_HOST:-<test-ip>}"
log info "VPN config contents and private keys are never logged"

[ -n "$VPN_CONFIG" ] || die "vpn_config option is empty"
[ -r "$VPN_CONFIG" ] || die "VPN config not found or unreadable: $VPN_CONFIG"
[ -n "$TEST_IP" ] || die "test_ip option is empty"
[[ "$IFACE" =~ ^[a-zA-Z0-9_-]{1,15}$ ]] || die "invalid interface name"
[ -c /dev/net/tun ] || die "/dev/net/tun is not available"

TEST_FAMILY="$(python3 -c 'import ipaddress,sys; print(ipaddress.ip_address(sys.argv[1]).version)' "$TEST_IP" 2>/dev/null || true)"
[ -n "$TEST_FAMILY" ] || die "test_ip must be a single IPv4 or IPv6 address"
if [ "$TEST_FAMILY" = "4" ]; then
    TEST_PREFIX="${TEST_IP}/32"
else
    TEST_PREFIX="${TEST_IP}/128"
fi

for tool in awg awg-quick ip iptables-save nft ipset curl jq python3; do
    if command -v "$tool" >/dev/null 2>&1; then
        log debug "tool available: $tool"
    else
        log warning "tool unavailable: $tool"
    fi
done
log debug "kernel: $(uname -r)"
log debug "iproute2: $(ip -V 2>&1 | head -1)"
log debug "awg: $(awg --version 2>&1 | head -1)"

if ip link show dev "$IFACE" >/dev/null 2>&1; then
    die "interface $IFACE already exists; refusing to modify an existing interface"
fi

RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
SNAP_DIR="${RUNS_DIR}/${RUN_ID}"
mkdir -p "$SNAP_DIR"
log info "preflight snapshots: $SNAP_DIR"

snapshot() {
    local prefix="$1"
    ip -j addr show > "${SNAP_DIR}/${prefix}_ip_addr.json" 2>/dev/null || true
    ip -j route show table all > "${SNAP_DIR}/${prefix}_ip_route.json" 2>/dev/null || true
    ip rule > "${SNAP_DIR}/${prefix}_ip_rule.txt" 2>/dev/null || true
    ip -6 rule > "${SNAP_DIR}/${prefix}_ip_rule6.txt" 2>/dev/null || true
    iptables-save > "${SNAP_DIR}/${prefix}_iptables.txt" 2>/dev/null || true
    nft list ruleset > "${SNAP_DIR}/${prefix}_nft.txt" 2>/dev/null || true
    ipset list -n > "${SNAP_DIR}/${prefix}_ipset.txt" 2>/dev/null || true
    ip route show default > "${SNAP_DIR}/${prefix}_default_v4.txt" 2>/dev/null || true
    ip -6 route show default > "${SNAP_DIR}/${prefix}_default_v6.txt" 2>/dev/null || true
}

snapshot before
DEFAULT_V4_BEFORE="$(ip route show default 2>/dev/null || true)"
DEFAULT_V6_BEFORE="$(ip -6 route show default 2>/dev/null || true)"
log debug "ip_forward=$(sysctl -n net.ipv4.ip_forward 2>/dev/null || echo unknown)"
log debug "src_valid_mark=$(sysctl -n net.ipv4.conf.all.src_valid_mark 2>/dev/null || echo unknown)"

TMP_DIR="$(mktemp -d /tmp/amneziawg-client.XXXXXX)"
TMP_CONF="${TMP_DIR}/${IFACE}.conf"
META_FILE="${TMP_DIR}/metadata.json"

if ! python3 /scripts/prepare_config.py \
    --input "$VPN_CONFIG" \
    --output "$TMP_CONF" \
    --metadata-out "$META_FILE" \
    --test-ip "$TEST_IP"; then
    die "VPN config validation failed; no network changes were made"
fi
chmod 600 "$TMP_CONF" "$META_FILE"
log info "temporary config prepared: Table=off; hooks disabled; DNS untouched; AllowedIPs=${TEST_PREFIX}"

if ! python3 /scripts/preflight.py --metadata "$META_FILE"; then
    die "address conflict preflight failed; no network changes were made"
fi

log info "starting AmneziaWG interface $IFACE"
if ! awg-quick up "$TMP_CONF"; then
    die "awg-quick up failed"
fi

if ! ip link show dev "$IFACE" >/dev/null 2>&1; then
    die "VPN interface $IFACE was not created"
fi

DEFAULT_V4_AFTER_UP="$(ip route show default 2>/dev/null || true)"
DEFAULT_V6_AFTER_UP="$(ip -6 route show default 2>/dev/null || true)"
if [ "$DEFAULT_V4_AFTER_UP" != "$DEFAULT_V4_BEFORE" ]; then
    die "IPv4 default route changed after awg-quick up; refusing to continue"
fi
if [ "$DEFAULT_V6_AFTER_UP" != "$DEFAULT_V6_BEFORE" ]; then
    die "IPv6 default route changed after awg-quick up; refusing to continue"
fi

log info "adding the only managed route: ${TEST_PREFIX} via ${IFACE}"
if [ "$TEST_FAMILY" = "4" ]; then
    ip route add "$TEST_PREFIX" dev "$IFACE" || die "could not add test route"
    ROUTE_ADDED=1
    ROUTE_GET="$(ip route get "$TEST_IP" 2>&1 || true)"
else
    ip -6 route add "$TEST_PREFIX" dev "$IFACE" || die "could not add test route"
    ROUTE_ADDED=1
    ROUTE_GET="$(ip -6 route get "$TEST_IP" 2>&1 || true)"
fi

case "$ROUTE_GET" in
    *"dev ${IFACE}"*) log info "test route verified: $ROUTE_GET" ;;
    *) die "test route does not use $IFACE: $ROUTE_GET" ;;
esac

DEFAULT_V4_AFTER_ROUTE="$(ip route show default 2>/dev/null || true)"
DEFAULT_V6_AFTER_ROUTE="$(ip -6 route show default 2>/dev/null || true)"
if [ "$DEFAULT_V4_AFTER_ROUTE" != "$DEFAULT_V4_BEFORE" ]; then
    die "IPv4 default route changed after adding test route"
fi
if [ "$DEFAULT_V6_AFTER_ROUTE" != "$DEFAULT_V6_BEFORE" ]; then
    die "IPv6 default route changed after adding test route"
fi

probe_test_target() {
    local code
    if [ -n "$PROBE_HOST" ]; then
        if [ "$TEST_FAMILY" = "6" ]; then
            code="$(curl -k -sS -o /dev/null -w '%{http_code}' \
                --connect-timeout 5 --max-time 10 \
                --resolve "${PROBE_HOST}:443:[${TEST_IP}]" \
                "https://${PROBE_HOST}/" 2>/dev/null || true)"
        else
            code="$(curl -k -sS -o /dev/null -w '%{http_code}' \
                --connect-timeout 5 --max-time 10 \
                --resolve "${PROBE_HOST}:443:${TEST_IP}" \
                "https://${PROBE_HOST}/" 2>/dev/null || true)"
        fi
    elif [ "$TEST_FAMILY" = "6" ]; then
        code="$(curl -k -sS -o /dev/null -w '%{http_code}' \
            --connect-timeout 5 --max-time 10 \
            "https://[${TEST_IP}]/" 2>/dev/null || true)"
    else
        code="$(curl -k -sS -o /dev/null -w '%{http_code}' \
            --connect-timeout 5 --max-time 10 \
            "https://${TEST_IP}/" 2>/dev/null || true)"
    fi
    printf '%s' "${code:-000}"
}

PROBE_CODE="000"
for attempt in 1 2 3; do
    PROBE_CODE="$(probe_test_target)"
    if [ "$PROBE_CODE" != "000" ]; then
        break
    fi
    log warning "initial test probe attempt ${attempt} returned no HTTP response"
    sleep 1
done
log info "test target probe result: HTTP ${PROBE_CODE}"

HANDSHAKE_FOUND=0
for _ in $(seq 1 20); do
    if awg show "$IFACE" latest-handshakes 2>/dev/null | awk '$2 + 0 > 0 {found=1} END {exit(found ? 0 : 1)}'; then
        HANDSHAKE_FOUND=1
        break
    fi
    sleep 1
done
if [ "$HANDSHAKE_FOUND" != "1" ]; then
    die "no AmneziaWG handshake confirmed within 20 seconds"
fi
log info "AmneziaWG handshake confirmed"

TRANSFER="$(awg show "$IFACE" transfer 2>/dev/null | awk '{rx += $2; tx += $3} END {printf "rx=%d tx=%d", rx, tx}' || true)"
log info "transfer counters: ${TRANSFER:-unavailable}"

snapshot after
log info "after snapshots: $SNAP_DIR"

compare_snapshot() {
    local name="$1"
    local before_file="${SNAP_DIR}/before_${name}.txt"
    local after_file="${SNAP_DIR}/after_${name}.txt"
    if [ ! -e "$before_file" ] || [ ! -e "$after_file" ]; then
        log debug "snapshot comparison skipped: $name"
        return
    fi
    local before_hash after_hash
    case "$name" in
        iptables)
            # iptables-save prints timestamps and per-chain packet/byte
            # counters; those are volatile even when no rule changed.
            before_hash="$(sed -E -e '/^#/d' -e 's/^(:[^ ]+ [A-Z]+) \[[0-9]+:[0-9]+\]$/\1/' "$before_file" | sha256sum | awk '{print $1}')"
            after_hash="$(sed -E -e '/^#/d' -e 's/^(:[^ ]+ [A-Z]+) \[[0-9]+:[0-9]+\]$/\1/' "$after_file" | sha256sum | awk '{print $1}')"
            ;;
        nft)
            before_hash="$(sed -E 's/counter packets [0-9]+ bytes [0-9]+/counter/g' "$before_file" | sha256sum | awk '{print $1}')"
            after_hash="$(sed -E 's/counter packets [0-9]+ bytes [0-9]+/counter/g' "$after_file" | sha256sum | awk '{print $1}')"
            ;;
        *)
            before_hash="$(sha256sum "$before_file" | awk '{print $1}')"
            after_hash="$(sha256sum "$after_file" | awk '{print $1}')"
            ;;
    esac
    if [ "$before_hash" = "$after_hash" ]; then
        log info "unchanged before/after: ${name} (normalized hash ${before_hash:0:12})"
    else
        log warning "snapshot differs before/after: ${name}; inspect ${SNAP_DIR}"
    fi
}

compare_snapshot iptables
compare_snapshot nft
compare_snapshot ipset
compare_snapshot ip_rule
compare_snapshot ip_rule6

if grep -q "awg-quick" "${SNAP_DIR}/after_iptables.txt" 2>/dev/null || \
   grep -q "wg-quick-${IFACE}" "${SNAP_DIR}/after_nft.txt" 2>/dev/null; then
    log warning "awg-quick firewall rules were found in the after snapshot"
else
    log info "no awg-quick firewall rules are present after startup"
fi

if [ "$PROBE_CODE" = "000" ]; then
    die "test target did not return an HTTP response through the VPN route"
fi

log info "prototype is up; main/default routes unchanged; managed route: ${TEST_PREFIX} via ${IFACE}"
log info "the add-on will keep the interface up until stopped; stop it to restore the network"

PROBE_FAILURES=0
PROBE_TICK=0
while true; do
    sleep 10
    if ! ip link show dev "$IFACE" >/dev/null 2>&1; then
        die "VPN interface $IFACE disappeared"
    fi

    CURRENT_V4="$(ip route show default 2>/dev/null || true)"
    CURRENT_V6="$(ip -6 route show default 2>/dev/null || true)"
    if [ "$CURRENT_V4" != "$DEFAULT_V4_BEFORE" ]; then
        die "IPv4 default route changed while running"
    fi
    if [ "$CURRENT_V6" != "$DEFAULT_V6_BEFORE" ]; then
        die "IPv6 default route changed while running"
    fi

    if [ "$TEST_FAMILY" = "4" ]; then
        CURRENT_ROUTE="$(ip route get "$TEST_IP" 2>&1 || true)"
    else
        CURRENT_ROUTE="$(ip -6 route get "$TEST_IP" 2>&1 || true)"
    fi
    case "$CURRENT_ROUTE" in
        *"dev ${IFACE}"*) ;;
        *) die "test route no longer uses $IFACE" ;;
    esac

    PROBE_TICK=$((PROBE_TICK + 10))
    if [ "$PROBE_TICK" -ge 60 ]; then
        PROBE_TICK=0
        PROBE_CODE="$(probe_test_target)"
        if [ "$PROBE_CODE" = "000" ]; then
            PROBE_FAILURES=$((PROBE_FAILURES + 1))
            log warning "periodic test probe failed (${PROBE_FAILURES}/3)"
            if [ "$PROBE_FAILURES" -ge 3 ]; then
                die "test target unavailable through VPN three times; rolling back"
            fi
        else
            PROBE_FAILURES=0
            log debug "periodic test probe: HTTP ${PROBE_CODE}"
        fi
    fi
done
