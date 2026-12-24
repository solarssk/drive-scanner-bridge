#!/usr/bin/env bash
# Linux CI, disposable Docker daemon. Only synthetic data and internal networks.
set -euo pipefail

work=$(mktemp -d)
prefix="dsb-$(openssl rand -hex 6)"
export PROJECT_DIR="$work"
export SMB1_STATIC_IP=192.0.2.20 SMB1_SCANNER_IP=192.0.2.21
# No Drive server here. Connection failures are expected while testing local readiness.
export SYNOLOGY_HOST=https://127.0.0.1:1
mkdir "$work/secrets"
printf %s synthetic-scanner > "$work/secrets/smb1_password"
printf %s synthetic-drive > "$work/secrets/synology_password"
chmod 755 "$work/secrets"
chmod 644 "$work/secrets/"*
cat > "$work/networks.yml" <<YAML
services:
  drive-uploader:
    image: scanner-drive-bridge-receiver:local
    pull_policy: never
networks:
  default:
    internal: true
  smb1_network:
    name: $prefix
YAML

compose() {
  docker compose -p "$prefix-$1" --env-file .env.preflight.example \
    -f docker-compose.yml -f "$work/networks.yml" "${@:2}"
}
cleanup() {
  for scenario in fresh upgrade; do
    compose "$scenario" down --volumes || true
  done
  docker network rm "$prefix" || true
  rm -rf "$work"
}
docker network create --internal --subnet 192.0.2.0/24 "$prefix"
trap cleanup EXIT

probe() {
  local host=$1 policy=$2
  shift 2
  docker run --rm -i --pull never "$@" --entrypoint python3 \
    scanner-drive-bridge-receiver:local - "$host" "$policy" <<'PY'
import socket, sys

host, policy = sys.argv[1:]
host = socket.gethostbyname(host)
for port in (445, 139):
    print(f"{host}:{port} expecting {policy}", flush=True)
    try:
        client = socket.create_connection((host, port), timeout=3)
    except ConnectionRefusedError:
        if policy == "refused":
            continue
        raise
    with client:
        if policy == "refused":
            raise AssertionError("SMB exposed on the Drive network")
        # No request bytes. Only the designated scanner may wait for negotiation.
        client.settimeout(1)
        try:
            closed = client.recv(1) == b""
        except ConnectionResetError:
            closed = True
        except TimeoutError:
            if policy == "accepted":
                continue
            raise
        if policy != "closed" or not closed:
            raise AssertionError("Unexpected scanner access policy")
PY
}

check_access() {
  probe "$SMB1_STATIC_IP" accepted --network "$prefix" --ip "$SMB1_SCANNER_IP"
  probe "$SMB1_STATIC_IP" closed --network "$prefix" --ip 192.0.2.22
  probe drive-uploader refused --network "$prefix-${1}_default"
}

check_startup() {
  local scenario=$1
  compose "$scenario" up -d --wait --wait-timeout 60
  compose "$scenario" exec -T drive-uploader python3 - "$scenario" <<'PY'
import json, os, sqlite3, sys
from pathlib import Path
assert (os.getuid(), os.getgid()) == (1048, 100)
assert json.loads(Path("/data/heartbeat.json").read_text())["receiver_status"] == "ready"
with sqlite3.connect("file:/data/state.db?mode=ro", uri=True) as db:
    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert "destination" in {r[1] for r in db.execute("PRAGMA table_info(files)")}
    rows = db.execute("SELECT original_name, state FROM files").fetchall()
    if sys.argv[1] == "upgrade":
        assert rows == [("verified.pdf", "uploaded")]
        assert Path("/incoming/.inventory").read_text() == "preserved"
    else:
        assert not rows
PY
  check_access "$scenario"
}

for scenario in fresh upgrade; do
  if [[ "$scenario" == upgrade ]]; then
    # Seed only the disposable project with the same frozen schema as the ledger tests.
    python3 - <<'PY' > "$work/schema.sql"
import ast
from pathlib import Path
module = ast.parse(Path("uploader/tests/test_migration.py").read_text())
print(next(ast.literal_eval(n.value) for n in module.body if isinstance(n, ast.Assign)
           and n.targets[0].id == "LEGACY_SCHEMA"))
PY
    compose upgrade run --rm -T --entrypoint python3 drive-uploader -c '
import sqlite3, sys
from pathlib import Path
with sqlite3.connect("/data/state.db") as db:
    db.execute(sys.stdin.read())
    db.execute("INSERT INTO files (sha256,original_name,size,state,first_seen_at,updated_at) VALUES (?,?,?,?,?,?)",
               ("a"*64,"verified.pdf",1,"uploaded",1,1))
Path("/incoming/.inventory").write_text("preserved")
' < "$work/schema.sql"
  fi
  check_startup "$scenario"
  compose "$scenario" stop drive-uploader
  check_startup "$scenario"
  compose "$scenario" down
done
