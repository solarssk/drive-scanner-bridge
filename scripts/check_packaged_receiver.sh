#!/usr/bin/env bash
# Linux CI only. No published ports, production mounts or external routes.
set -euo pipefail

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
  scanner-drive-bridge-uploader:ci /check.py "$gateway")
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
for port in 445 139; do
  python3 -c 'import sys; sys.stdout.buffer.write(sys.argv[1].encode() + bytes(range(256)) * 769)' "$port" > scan.bin
  timeout 30 smbclient //server/printshare -I "$address" -p "$port" \
    --option='disable netbios=no' --option='client min protocol=NT1' -m NT1 -U '%' -N -c "put scan.bin scan-$port.pdf"
done
wait_for_log 'Both scans received'
docker exec "$container" python3 -c 'import json; assert json.load(open("/data/heartbeat.json"))["receiver_status"] == "ready"'
docker exec -e SYNOLOGY_HOST=https://drive.invalid -e SYNOLOGY_USERNAME=test-account \
  -e SYNOLOGY_PASSWORD=test-credential "$container" python3 -m scanner_drive_bridge.main healthcheck
docker kill --signal TERM "$container" >/dev/null
status=$(timeout 60 docker wait "$container")
[[ "$status" == 0 ]]
docker logs "$container" 2>&1 | grep -q '^Packaged receiver passed$'
