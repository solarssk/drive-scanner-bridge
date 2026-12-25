# Troubleshooting

**In short:** check the scanner and uploader logs for the same time window before retrying.

## Contents

[Missing scan](#a-scan-did-not-arrive-in-synology-drive) · [Error messages](#symptoms) · [Health check](#the-health-check-reports-unhealthy)

## A scan did not arrive in Synology Drive

Run these commands from the Compose project directory. In Portainer, open
**Containers → Logs** for the `drive-uploader` service.

```bash
docker compose ps
docker compose logs --since 15m drive-uploader
```

| What you find | What to do next |
|---|---|
| No sign of a scanner connection | Check the [server, share and username](deployment.md#send-your-first-scan). |
| The file is still changing | Let the job finish. Check [multipart timing](compatibility.md#canon-maxify-setup). |
| Login or upload failed | Match the error in [Symptoms](#symptoms). Keep the original file. |
| Upload confirmed | Check the selected Team Folder, date prefix and any renamed copy. |
| Delivery is uncertain | [Verify the existing copy](architecture.md#resolve-an-unverified-upload) before retrying. |

An empty inbox can also mean the upload succeeded and the local copy was removed.
Do not reset the upload history to force a retry.

### The printer reports a login error

Check the service log for `Classic NTLMv2 session accepted` or
`Extended NTLMv2 session accepted`. Some printers reconnect after the first
attempt. Check the last result before changing credentials.

- No connection recorded? Verify the printer source IP, receiver address and firewall.
- Setup rejected? Check `prt01`, the scanner password file and NTLMv2 support.
- Session accepted? Check the share name and follow the file through the inbox and Drive.

If the session stops after login, look for `SMB session interrupted`.
Use the stage to decide what to check next.

| Stage | What happened |
|---|---|
| `receive` | Reading the next frame failed or the scanner disconnected during a write. The command refers to the previous request, if any. |
| `request` | The receiver could not process the request. Check the share for `0x75` or the file creation settings for `0xA2`. |
| `reply` | The receiver could not send the response. Check the inbox and Drive before retrying a scan. |

If the peer disconnected immediately after setup, it sent no further command.
When reporting a problem, include the port, stage, command code and error type.
Keep packet contents and credentials private.

## Symptoms

| Symptom | Go to |
|---|---|
| `exec: "sh": executable file not found` | [No shell](#there-is-no-shell-in-the-container) |
| The uploader cannot reach the NAS | [Network](#drive-uploader-cannot-reach-the-nas) |
| `error_code 103` at login | [Error 103](#login-works-in-the-browser-but-the-service-reports-error_code-103) |
| Login fails over HTTP or through a proxy | [Proxy login](#login-fails-over-plain-http-or-through-a-proxy) |
| `destination team folder was not found` | [Team Folder](#uploads-fail-with-destination-team-folder-was-not-found) |
| Uploads succeed but verification fails | [Verification](#uploads-succeed-but-folder-verification-does-not-recognize-the-result) |
| Container is `unhealthy` | [Health check](#the-health-check-reports-unhealthy) |

## There is no shell in the container

**Symptom.** Opening a console fails with
`OCI runtime exec failed: exec: "sh": executable file not found`.

**Cause.** The image is distroless. It has no shell on purpose; see
[security.md](security.md#image-build).

**Fix.** Run a specific command directly. `docker exec` runs exactly that command and needs
no shell:

```bash
docker compose exec drive-uploader python3 -m scanner_drive_bridge.main healthcheck
docker compose exec drive-uploader python3 -c "print(open('/data/heartbeat.json').read())"
```

In Portainer's console dialog, replace the pre-filled command (`/bin/sh`) with `python3` to
get an interactive interpreter. From there:

```python
print(open('/data/heartbeat.json').read())
from scanner_drive_bridge.main import run_healthcheck; run_healthcheck()
```

> [!WARNING]
> Do not call the module as `-m ... healthcheck` inside that interpreter. It raises
> `SystemExit` into the session.

## drive-uploader cannot reach the NAS

**Symptom.** Connection errors to the DSM address at startup.

**Cause.** The container has two network interfaces. If the NAS name resolves to the host on a macvlan subnet, the receiver may have no route to it. A healthy local listener does not prove that Drive is reachable.

**Fix.** Check the configured DSM hostname, port and outbound route from the
Docker bridge. Allow the uploader to reach the DSM HTTPS port. Keep the scanner
network isolated. Repeat the [connection check](deployment.md#check-that-it-works).

## Login works in the browser but the service reports error_code 103

**Cause.** A mismatch between the API versions the service uses and what the NAS offers.

**Fix.** Find the startup log line `discovered Synology API versions: ...`. It shows what the
NAS advertises for `SYNO.API.Auth`, `SYNO.SynologyDrive.Files` and
`SYNO.SynologyDrive.TeamFolders`. Compare it with the DSM API documentation for your
version. What has been verified is in
[synology-client.md](synology-client.md#compatibility).

## Login fails over plain HTTP or through a proxy

Use the direct [HTTPS address of the NAS](security.md#tls-to-the-nas).
Check the certificate name and CA file. Keep credentials in the POST body.
Query strings can appear in error messages and access logs.

## Uploads fail with "destination team folder was not found"

**Cause.** The Team Folder does not exist. The bridge does not create it.

**Fix.** Create it in Synology Drive: Admin Console, Team Folders. The name must match the
last part of `SYNOLOGY_DESTINATION` (default `/team-folders/printer`).

## Uploads succeed but folder verification does not recognize the result

**Cause.** Drive may omit a content digest, return a partial listing or use an unexpected response shape.
A name and size match cannot prove delivery.

**Fix.** Follow [unverified delivery recovery](architecture.md#resolve-an-unverified-upload).
Keep local bytes and the ledger until you compare the remote document by digest.
Do not enable request-body logging or reset the database.

### Multipart scan missing or incomplete

| Inbox entry | What to do |
|---|---|
| `.dsb-*` | Wait for the 60-second quiet window and a valid PDF footer. If scanning is finished but the PDF remains incomplete and the scanner does not reopen it, stop the receiver, back up the staged file, inspect a copy and rescan if the PDF cannot be opened in full. |
| `.held-*` | Earlier version retained after an interrupted reopen. Stop the receiver and back up before manual recovery. |
| `.smb-*.partial` | In-progress transfer. Do not remove while the receiver is active. |

See [Canon compatibility](compatibility.md#canon-maxify-setup). Do not rename hidden partials directly into the upload queue.

## The health check reports unhealthy

Messages depend on the image version. Receiver alerts apply only to builds running the embedded listener.
The check reports the first active problem. Run it again after each fix.
An idle scanner is healthy if the worker keeps polling and storage accepts writes.

| Message | What to check |
|---|---|
| Invalid configuration | Check the required settings and the NAS certificate bundle. Recreate the container after changing the environment. |
| Volume missing | Stop scanning and restore the original inbox or state mount. Do not initialize a fresh ledger to clear this alert. |
| Write failed | Check free space, quota, ownership and read-only mounts. A restart cannot repair permissions or a full disk. |
| Heartbeat missing or invalid | Wait for the first poll. If the error persists, check the worker logs and heartbeat path. |
| Worker heartbeat stale or clock incorrect | Check the system clock and stalled I/O. The default loop age limit is 120 seconds. |
| Scanner listener unavailable | Check the reported port (TCP 445 or 139), receiver address and port ownership. Correct conflicts before restarting. |
| Scanner accept loop stalled or receiver stopped | Check shutdown events and host resource pressure. If the receiver should be running, restart after correcting the cause and verify both ports. |
| Invalid receiver status | Check the image version and the heartbeat volume. Wait for a fresh heartbeat from the same worker. |
| Scanner inbox full or unreadable | Check access, outstanding uploads, retention and active scans. Restore delivery or free confirmed copies. Restarting cannot drain the queue. Never delete an active partial. |
| Unverified Drive delivery | [Verify the delivery](architecture.md#resolve-an-unverified-upload). Restarting cannot prove that Drive accepted the scan. |
| Upload backlog too old | Check Drive availability and permissions. The oldest queued scan exceeded the configured limit (6 hours by default). |

**Fix.** Read `docker compose logs drive-uploader` and the `last_error` field of the
heartbeat:

```bash
docker compose exec drive-uploader python3 -c "print(open('/data/heartbeat.json').read())"
```

The image has no `cat`, which is why the command uses Python.

---

[All guides](README.md) · [Back to top](#troubleshooting)
