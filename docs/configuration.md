# Configuration

**In short:** set values in `.env` or Portainer, then recreate the affected container.
A restart alone keeps the old environment. The reference covers 1.0.0. For the previous two-container layout, see the [0.1.7 Compose file](https://github.com/solarssk/drive-scanner-bridge/blob/0.1.7/docker-compose.yml).

| Task | Start here |
|---|---|
| Configure the scanner | [Receiver IP, printer IP and password file](#scanner-address-check) |
| Sign in to Drive | [Host, account and destination](#connection-to-synology-drive) |
| Keep files after delivery | [Retention examples](#the-local-inbox) |
| Test the receiver | [Isolated rehearsal](deployment.md#rehearse-the-single-service-layout) |

## Contents

<details>
<summary>Jump to a section</summary>

- [How settings reach the container](#how-settings-reach-the-container)
- [Connection to Synology Drive](#connection-to-synology-drive)
- [Detecting new files](#detecting-new-files)
- [Retries](#retries)
- [The local inbox](#the-local-inbox)
- [Health check and logging](#health-check-and-logging)
- [Scanner address check](#scanner-address-check)
- [Compose-only settings](#compose-only-settings)
- [Paths inside the container](#paths-inside-the-container)

</details>

## How settings reach the container

1. Use [the example](../.env.example) for a new installation. Keep your existing `.env` when updating.
2. Settings marked **¹** are absent from `.env` or fixed by Compose.
   To override one, pass a value for a single command with
   `docker compose exec -e NAME=value ...` or edit the service environment.
3. Run `docker compose config --quiet`, then `docker compose up -d`.
   In Portainer, update the stack. [Check Drive access](deployment.md#check-that-it-works).

<details>
<summary>How the service interprets values</summary>

- File settings (`NAME_FILE`) take precedence over direct secrets (`NAME`).
  See [credential storage](security.md#secrets-and-credentials).
- Empty optional values use defaults. Missing required settings or invalid
  numbers stop startup. Read the log for the setting name.
- `1`, `true`, `yes` and `on` mean true, regardless of case. Other nonempty
  values mean false.

</details>

## Connection to Synology Drive

| Setting | Default and behavior |
|---|---|
| `SYNOLOGY_HOST` | **Required.** Direct HTTPS origin of DSM, for example `https://192.0.2.10:5001`. |
| `SYNOLOGY_USERNAME` | `prt01` in Compose. Required when running the service directly. DSM account that owns the uploads. |
| `SYNOLOGY_PASSWORD_FILE` ¹ | `/run/secrets/synology_password`. File with the DSM password. Required by the receiver. |
| `SYNOLOGY_PASSWORD` ¹ | Only for uploader-only tools. The receiver requires the file. |
| `SYNOLOGY_DESTINATION` | `/team-folders/printer`. Drive path that receives the files. The Team Folder must already exist. |
| `SYNOLOGY_VERIFY_TLS` | `true`. Required for all connections. See [security.md](security.md#tls-to-the-nas). |
| `SYNOLOGY_CA_FILE` | Empty. Optional PEM bundle path inside the container. Explicit paths must be readable and valid. When empty, use `/run/secrets/synology_ca` if present, otherwise use default trust. |
| `SYNOLOGY_OTP_CODE` ¹ | No default. One-time code for a manual check. It expires. See [security.md](security.md#two-factor-authentication). |
| `CONFLICT_ACTION` | `autorename`. What Synology does when a file with the same name exists. `autorename` never overwrites. |
| `HTTP_TIMEOUT_SECONDS` ¹ | `30`. Timeout of each request to the NAS. |

## Detecting new files

How a file is judged complete is explained in
[architecture.md](architecture.md#deciding-when-a-file-is-complete). The receiver stages open writes privately. For external inbox writers, increase the two stability settings if needed. After the first observation, the settle time is approximately `(STABILITY_CHECKS - 1) × STABILITY_INTERVAL_SECONDS`, subject to polling. With one check, a readable file may be marked stable on its first observation. For Canon multi-session PDFs the separate 60-second quiet period applies.

| Setting | Default and behavior |
|---|---|
| `SCAN_INTERVAL_SECONDS` | `2`. How often `/incoming` is listed. Affects responsiveness only. |
| `STABILITY_INTERVAL_SECONDS` | `2`. Minimum real time between two checks that count. |
| `STABILITY_CHECKS` | `2`. How many identical checks make a file stable. Must be at least `1`. |

## Retries

| Setting | Default and behavior |
|---|---|
| `RETRY_BACKOFF_SECONDS` | `5,15,30,60,300`. Comma-separated wait times in seconds. The last value repeats forever. |

## The local inbox

By default `/incoming` is a staging area that is emptied after each confirmed upload.

| Setting | Default and behavior |
|---|---|
| `DELETE_AFTER_UPLOAD` | `true`. Delete the local file after the upload is confirmed. |
| `LOCAL_RETENTION_HOURS` | Unset. Only with `DELETE_AFTER_UPLOAD=false`: remove a kept copy this many hours after its confirmed upload. Unset keeps copies forever. |
| `TIMESTAMP_UPLOAD_FILENAME` | `false`. Prefix the name **sent to Synology Drive** with today's date, for example `2026-08-22_SCN_0001.pdf`. Cosmetic. |

### Choose how long to keep a copy

| Scanner behavior | Settings |
|---|---|
| Does not need its previous scans | Leave `DELETE_AFTER_UPLOAD=true`. |
| Needs one day of local recovery copies | Set `DELETE_AFTER_UPLOAD=false` and `LOCAL_RETENTION_HOURS=24` for one day of history. |
| Needs longer local retention | Set `DELETE_AFTER_UPLOAD=false` and leave `LOCAL_RETENTION_HOURS` empty. Monitor disk usage. |

The date prefix affects only the name sent to Drive. The uploader checks
content to recognize retained copies even when the scanner reuses a filename.

## Health check and logging

| Setting | Default and behavior |
|---|---|
| `HEALTHCHECK_MAX_LOOP_AGE_SECONDS` | `120`. The container is unhealthy if the worker heartbeat is older than this. Points to a stuck process. |
| `HEALTHCHECK_MAX_BACKLOG_AGE_SECONDS` | `21600` (6 h). The container is unhealthy if the oldest pending file is older than this. Points to a long-lived backlog. |
| `LOG_LEVEL` | `INFO`. Python log level. Use `DEBUG` for connection diagnostics. Never share raw logs publicly. |

The check verifies the standard Linux mounts at `/incoming` and `/data`.
Custom directories are checked for availability and writes without requiring
a separate mount. Each probe writes and syncs one byte in a temporary file.
An unverified delivery reports unhealthy immediately. Idle time since the
last upload does not trigger an alert. See [recovery steps](troubleshooting.md#the-health-check-reports-unhealthy).

With the embedded receiver active, the worker reports local listener status
for TCP 445 and 139 and flags an accept loop without progress for over 30 seconds.
The check also counts queued files and reserved partial bytes against the
1,000,000,000-byte limit. It does not probe network reachability from the printer.
Uploader-only deployments skip these receiver checks.

Run the check by hand with
`docker compose exec drive-uploader python3 -m scanner_drive_bridge.main healthcheck`.

## Scanner address check

The built-in receiver checks both addresses before accepting scans.
These settings apply to the embedded receiver, not the 0.1.7 Samba stack.

| Variable | Default | Meaning |
|---|---|---|
| `SMB1_STATIC_IP` | Required | Keep the existing receiver address on `smb1_network`. This is also the only bind address for the embedded receiver. |
| `SMB1_SCANNER_IP` | Required | Set the printer's fixed source IPv4 address before running the check. Reserve it in DHCP if needed. |
| `SMB1_MULTIPART_PDF` | `false` | Enable for Canon MAXIFY multi-session PDF scans. See [scanner compatibility](compatibility.md#canon-maxify-setup). |
| `SMB1_ALLOW_SHARED_PASSWORD` | `false` | Explicit legacy migration exception allowing identical scanner and Drive passwords. Keep disabled for new installations. See [credential risks](security.md#secrets-and-credentials). |
| `SMB1_PASSWORD_FILE` | `/run/secrets/smb1_password` | Used by the deployment check and the [receiver image](roadmap/1.0.0-single-container-smb1.md#test-the-authenticated-receiver). Use one line without a colon. |

Use two distinct IPv4 addresses. Wildcards, hostnames, subnets and port numbers
are rejected. Keep the receiver on the scanner network and restrict access at the
firewall. An address match alone cannot authenticate a scanner.

Run this example from `uploader/` with Python 3.13, replacing both addresses.

```sh
SMB1_STATIC_IP=192.0.2.20 SMB1_SCANNER_IP=192.0.2.21 python3 -m scanner_drive_bridge.smb1_server.preflight
```

Exit code 0 means the address settings passed validation. Exit code 1 names the
setting to fix. The check opens no ports and does not verify interface assignment,
routing, firewall rules or credentials.

### Check the planned deployment

Use a free receiver address and the read-only secrets mount. Run before starting the service. Keep
the share `printshare` and the scanner account `prt01`. Prepare two
UTF-8 password files in `secrets/`, named `smb1_password` and `synology_password`.
Each file must contain one password and be readable by the container user.
Do not change the working scanner or Samba service during this check.

```sh
docker compose run --rm --entrypoint python3 drive-uploader -m scanner_drive_bridge.smb1_server.preflight --deployment
```

This checks the two addresses, the Drive HTTPS configuration, the upload account,
an absolute destination such as `/team-folders/printer` and both password files.
It never falls back to a plain Drive password for this check. A successful result
does not enable the embedded receiver or verify either password against a device.
Before migration, verify on the isolated scanner network that the printer can
connect and that another client and the DSM-facing network cannot reach either
TCP 445 or 139.

The [standalone rehearsal](deployment.md#rehearse-the-single-service-layout)
uses [.env.preflight.example](../.env.preflight.example). Both IPv4 values
and the HTTPS origin are mandatory. The read-only mount comes from
`preflight-secrets/` under the project directory. Keep the two synthetic
filenames shown in the rehearsal. The legacy Samba password is unused.

## Compose-only settings

These are used by `docker-compose.yml` itself and never reach the service.

| Setting | Required | Meaning |
|---|---|---|
| `PROJECT_DIR` | Portainer | Absolute path on the Docker host containing `secrets/`. Defaults to the Compose project directory. |

## Paths inside the container

| Variable | Default | Content |
|---|---|---|
| `INCOMING_DIR` | `/incoming` | The shared inbox (the `scanner_incoming` volume). |
| `STATE_DB_PATH` | `/data/state.db` | The SQLite ledger (the `uploader_state` volume). |
| `HEARTBEAT_PATH` | `/data/heartbeat.json` | Written by the worker loop, read by the health check. |

These have no reason to change with the shipped compose file.

---

[All guides](README.md) · [Back to top](#configuration)
