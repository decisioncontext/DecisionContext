#!/usr/bin/env bash
# Share the dev app with other devices on your Wi-Fi over HTTPS (WSL2 on Windows 10).
#   ./scripts/lan-share.sh          start the HTTPS proxy and forward https://<LAN-IP>:8443 into WSL
#   ./scripts/lan-share.sh --off    stop the proxy and remove the forwarding + firewall rule
#
# HTTPS is required: browsers only allow camera/mic on https:// (or localhost).
# A Caddy proxy (Docker) terminates TLS on :8443 with its own local CA, routes /ws/*
# to the backend (:8001) and everything else to the frontend (:3001), so the app
# servers stay bound to 127.0.0.1. Windows asks for admin approval (UAC) to set up
# port forwarding. Re-run after a reboot/WSL restart (WSL's internal IP changes).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/backend/.env"
STATE_DIR="$ROOT_DIR/.lan-https"
PS1_WIN="$(wslpath -w "$ROOT_DIR/scripts/lan-share.ps1")"
CONTAINER=decisioncontext-lan-https
TURN_CONTAINER=decisioncontext-turn
# Set up under the old name? Keep its certificate, which other laptops may already trust.
CADDY_VOLUME=decisioncontext-caddy-data
if docker volume inspect 1context-caddy-data >/dev/null 2>&1; then CADDY_VOLUME=1context-caddy-data; fi
PORT=8443
TURN_PORT=3478

run_elevated() {
  echo "Approve the Windows admin prompt (UAC) to continue..."
  powershell.exe -NoProfile -Command \
    "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"$PS1_WIN\" $1'"
  # The elevated window can't print here; show its transcript instead.
  powershell.exe -NoProfile -Command "Get-Content \"\$env:TEMP\\decisioncontext-lan-share.log\"" | tr -d '\r' \
    | grep -E "Forwarding|Removed|Listen on|Address|^-|^[0-9]|rror" || true
}

if [ "${1:-}" = "--off" ]; then
  docker rm -f 1context-lan-https 1context-turn >/dev/null 2>&1 || true
  docker rm -f "$CONTAINER" >/dev/null 2>&1 && echo "Stopped HTTPS proxy." || true
  docker rm -f "$TURN_CONTAINER" >/dev/null 2>&1 && echo "Stopped TURN relay." || true
  sed -i -E '/^TURN_(URLS|SECRET)=/d' "$ENV_FILE" 2>/dev/null || true
  run_elevated "-Remove"
  exit 0
fi

if grep -qiE '^ENABLE_SAMPLE_WORKSPACE=(true|1|yes)' "$ENV_FILE" 2>/dev/null; then
  echo "Refusing to share: ENABLE_SAMPLE_WORKSPACE=true in backend/.env lets unauthenticated" >&2
  echo "requests act as the sample admin. Set it to false (real logins) first." >&2
  exit 1
fi

WSL_IP="$(ip -4 -o addr show eth0 | awk '{print $4}' | cut -d/ -f1)"
LAN_IP="$(powershell.exe -NoProfile -Command \
  "(Get-NetIPConfiguration | Where-Object { \$_.IPv4DefaultGateway -ne \$null -and \$_.NetAdapter.Status -eq 'Up' } | Select-Object -First 1).IPv4Address.IPAddress" \
  | tr -d '\r')"
[ -n "$WSL_IP" ] && [ -n "$LAN_IP" ] || { echo "Could not detect WSL IP ($WSL_IP) or LAN IP ($LAN_IP)." >&2; exit 1; }

mkdir -p "$STATE_DIR"
cat > "$STATE_DIR/Caddyfile" <<EOF
{
	local_certs
	skip_install_trust
	# Browsers send no SNI when connecting to an IP address.
	default_sni $LAN_IP
	http_port 8480
	auto_https disable_redirects
}

https://$LAN_IP:$PORT, https://localhost:$PORT {
	tls internal
	reverse_proxy /ws/* 127.0.0.1:8001
	reverse_proxy 127.0.0.1:3001
}
EOF

docker rm -f "$CONTAINER" 1context-lan-https >/dev/null 2>&1 || true
docker run -d --name "$CONTAINER" --restart unless-stopped --network host \
  -v "$STATE_DIR/Caddyfile:/etc/caddy/Caddyfile:ro" \
  -v "$CADDY_VOLUME:/data" \
  caddy:2.11.8 >/dev/null
echo "HTTPS proxy running on :$PORT"

# TURN relay for calls: when two laptops can't connect directly (Windows Firewall,
# hidden .local addresses), both send media over TCP to this relay instead. It may
# only relay between its own allocations, never to other hosts on the network.
[ -s "$STATE_DIR/turn-secret" ] || python3 -c 'import secrets; print(secrets.token_urlsafe(40))' > "$STATE_DIR/turn-secret"
TURN_SECRET="$(cat "$STATE_DIR/turn-secret")"
docker rm -f "$TURN_CONTAINER" 1context-turn >/dev/null 2>&1 || true
docker run -d --name "$TURN_CONTAINER" --restart unless-stopped --network host coturn/coturn:4.18.0 \
  -n --log-file=stdout --fingerprint \
  --listening-ip="$WSL_IP" --relay-ip="$WSL_IP" --listening-port=$TURN_PORT \
  --min-port=49160 --max-port=49200 --no-tls \
  --use-auth-secret --static-auth-secret="$TURN_SECRET" --realm=decisioncontext \
  --denied-peer-ip=0.0.0.0-255.255.255.255 --allowed-peer-ip="$WSL_IP" --no-multicast-peers >/dev/null
echo "TURN relay running on :$TURN_PORT (TCP)"
sed -i -E '/^TURN_(URLS|SECRET)=/d' "$ENV_FILE"
{
  echo "TURN_URLS=turn:$LAN_IP:$TURN_PORT?transport=tcp"
  echo "TURN_SECRET=$TURN_SECRET"
} >> "$ENV_FILE"

run_elevated "-WslIp $WSL_IP -LanIp $LAN_IP -Ports $PORT,$TURN_PORT"

cat <<EOF

Start (or restart) the app so it picks up the TURN relay and accepts this address:
  NEXT_ALLOWED_DEV_ORIGINS=$LAN_IP ./scripts/dev.sh

On the other laptop open:  https://$LAN_IP:$PORT
It warns that the certificate isn't trusted (it comes from this machine's private CA).
Choose Advanced -> Proceed. To remove the warning, install the CA on that laptop:
  $STATE_DIR/decisioncontext-local-ca.crt
EOF
docker cp "$CONTAINER:/data/caddy/pki/authorities/local/root.crt" "$STATE_DIR/decisioncontext-local-ca.crt" >/dev/null 2>&1 \
  || { sleep 3; docker cp "$CONTAINER:/data/caddy/pki/authorities/local/root.crt" "$STATE_DIR/decisioncontext-local-ca.crt" >/dev/null 2>&1 || true; }
