# uploader

**In short:** the Python service that does the work. It watches `/incoming`, decides when a
file is complete, and uploads it to Synology Drive. The project overview is in the
[main README](../README.md).

## Layout

| Follow a scan | Module |
|---|---|
| Start the worker | [main.py](scanner_drive_bridge/main.py) |
| Receive a file with the embedded receiver | [smb1_server](scanner_drive_bridge/smb1_server) |
| Wait for a stable file | [scanner.py](scanner_drive_bridge/scanner.py) |
| Schedule an upload or retry | [worker.py](scanner_drive_bridge/worker.py) |
| Check previous deliveries | [state.py](scanner_drive_bridge/state.py) |
| Call Drive | [synology.py](scanner_drive_bridge/synology.py) |
| Diagnose a connection | [test_connection.py](scanner_drive_bridge/test_connection.py) |
| Read settings | [config.py](scanner_drive_bridge/config.py) |

See [tests](tests), the [Dockerfile](Dockerfile) and the [dependency lock procedure](../docs/maintenance.md#python-dependencies).

## Run the checks

Start at the repository root with Python 3.13.

```bash
cd uploader
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .
.venv/bin/ruff check . ../scripts
.venv/bin/mypy
.venv/bin/pytest -q
```

More in [docs/development.md](../docs/development.md).

## The image

```mermaid
flowchart TD
    D["distroless-base<br/>python3-debian13<br/>source of passwd and group"] --> B
    B["builder<br/>python:3.13-slim<br/>installs locked dependencies to /deps"] -->|"/deps, user entry,<br/>/incoming, /data"| F["final image<br/>distroless python3-debian13<br/>no shell, runs as 1048:100"]
```

The receiver target also carries the native authentication libraries. Build the default target for actual scans; use the uploader-only target for isolated tests. Both base images are pinned by digest. Details: [docs/security.md](../docs/security.md#image-build).

## Rules for changes here

Read [AGENTS.md](AGENTS.md) before changing `worker.py` or `state.py`. Review [delivery and recovery](../docs/architecture.md#what-happens-after-a-crash) before changing retry behavior.
