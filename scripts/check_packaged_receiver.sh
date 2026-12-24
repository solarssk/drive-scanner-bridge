#!/usr/bin/env bash
# Linux CI only. No published ports, production mounts or external routes.
set -euo pipefail

args=()
image=scanner-drive-bridge-uploader:ci
if [[ ${1:-} == --authenticated ]]; then
  args=(--authenticated)
  image=scanner-drive-bridge-receiver:ci
fi
work=$(mktemp -d)
network="scanner-ci-${work##*/}"
container=""
cleanup() {
  if [[ -n "$container" ]]; then
    docker logs "$container" || true
    docker rm -fv "$container" >/dev/null || true
  fi
  docker network rm "$network" >/dev/null || true
  rm -rf "$work"
}
docker network create --internal "$network" >/dev/null
trap cleanup EXIT
gateway=$(docker network inspect -f '{{(index .IPAM.Config 0).Gateway}}' "$network")
container=$(docker run -d --network "$network" --read-only --cap-drop=ALL --cap-add=NET_BIND_SERVICE \
  --user 1048:100 --security-opt no-new-privileges --entrypoint python3 \
  --mount "type=bind,src=$PWD/scripts/check_packaged_receiver.py,dst=/check.py,readonly" \
  --tmpfs /tmp:mode=1777,size=8m "$image" /check.py "$gateway" "${args[@]}")
address=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$container")
wait_for_log() {
  for _ in {1..30}; do
    if docker logs "$container" 2>&1 | grep -qF "$1"; then return 0; fi
    [[ $(docker inspect -f '{{.State.Running}}' "$container") == true ]] || return 1
    sleep 1
  done
  return 1
}
wait_for_log 'Scanner receiver listening'
cd "$work"
client() {
  local options=()
  if [[ ${4:-} == classic ]]; then
    options+=('--option=client use spnego=no' '--option=client ntlmv2 auth=yes')
  fi
  timeout 30 smbclient //server/printshare -I "$address" -p "$1" \
    --option='disable netbios=no' --option='client min protocol=NT1' -m NT1 -W WORKGROUP \
    "${options[@]}" -U "$2" -c "put scan.bin $3" </dev/null
}
if [[ ${1:-} == --authenticated ]]; then
  umask 077
  printf '%s' 'synthetic-SMB1_PASSWORD_FILE' > valid
  printf '%s' 'synthetic-invalid' > invalid
  printf '%s' 'rejected' > scan.bin
  if PASSWD_FILE="$work/invalid" client 445 prt01 denied.pdf >reject.log 2>&1; then exit 1; fi
  grep -q NT_STATUS_LOGON_FAILURE reject.log
  if PASSWD_FILE="$work/valid" client 139 other unknown.pdf >reject.log 2>&1; then exit 1; fi
  grep -q NT_STATUS_LOGON_FAILURE reject.log
  if PASSWD_FILE="$work/invalid" client 139 prt01 bad-classic.pdf classic >reject.log 2>&1; then exit 1; fi
  grep -q NT_STATUS_LOGON_FAILURE reject.log
  docker exec "$container" python3 -c 'from pathlib import Path; assert not list(Path("/incoming").iterdir())'
fi
for port in 445 139; do
  python3 -c 'import sys; sys.stdout.buffer.write(sys.argv[1].encode() + bytes(range(256)) * 769)' "$port" > scan.bin
  if [[ ${1:-} == --authenticated ]]; then
    PASSWD_FILE="$work/valid" client "$port" prt01 "scan-$port.pdf"
    python3 -c 'import sys; sys.stdout.buffer.write(sys.argv[1].encode() + bytes(range(256)) * 769)' "classic-$port" > scan.bin
    PASSWD_FILE="$work/valid" client "$port" prt01 "classic-$port.pdf" classic
    wait_for_log "Classic NTLMv2 session accepted on port $port"
  else
    client "$port" '%' "scan-$port.pdf"
  fi
done
wait_for_log 'All scans received'
docker exec "$container" python3 -c 'import json; assert json.load(open("/data/heartbeat.json"))["receiver_status"] == "ready"'
docker exec -e SYNOLOGY_HOST=https://drive.invalid -e SYNOLOGY_USERNAME=test-account \
  -e SYNOLOGY_PASSWORD=test-credential "$container" python3 -m scanner_drive_bridge.main healthcheck
docker kill --signal TERM "$container" >/dev/null
status=$(timeout 60 docker wait "$container")
[[ "$status" == 0 ]]
docker logs "$container" 2>&1 | grep -q '^Packaged receiver passed$'
