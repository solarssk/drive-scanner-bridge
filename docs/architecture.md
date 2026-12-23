# Architecture

**In short:** Samba receives the scan. The uploader waits for a stable file and sends it to Drive.
SQLite records the result so the service can recover after a restart.

**Trouble after a restart?** [Check an uncertain upload](#resolve-an-unverified-upload) before sending the file again.

## Contents

<details>
<summary>Jump to a section</summary>

- [Why the bridge exists](#why-the-bridge-exists)
- [How a scan travels](#how-a-scan-travels)
- [How a file is processed](#how-a-file-is-processed)
- [No duplicates and no lost scans](#no-duplicates-and-no-lost-scans)
- [Deciding when a file is complete](#deciding-when-a-file-is-complete)
- [Retries](#retries)
- [The scanner side](#the-scanner-side)
- [Single-service rehearsal](#single-service-rehearsal)

</details>

## Why the bridge exists

On the original NAS, some scans appeared in File Station but never appeared
in Drive. The bridge sends each file to the Drive API instead of relying
on a filesystem notification.

<details>
<summary>What the NAS logs showed</summary>

`synotifyd` received a change and created `@drive.synotifyd.queue.toread.*`.
The queue generation increased while `minimum gen in EventManager` stayed
at zero. A manual rescan made the file visible. The bridge needs no rescan.

</details>

## How a scan travels

The two services share an inbox. Only the uploader talks to Drive.

```mermaid
flowchart TD
    scanner["Scanner"] -->|"SMB1"| smb["Samba"]
    smb --> inbox[("Private inbox")]
    inbox --> up["Uploader"]
    up <--> db[("SQLite history")]
    up -->|"HTTPS"| drive["Drive Team Folder"]
```

| Component | Role |
|---|---|
| `smb1-printer` | A Samba container (`dperson/samba`) forced to the SMB1/NT1 dialect, because the scanner speaks nothing newer. It no longer mounts `/volume1/printer`. |
| `scanner_incoming` | A Docker volume shared by both containers. Working storage only: files stay until the upload is confirmed. |
| `drive-uploader` | This project's Python service. It watches `/incoming` and uploads to Synology Drive. |
| `uploader_state` | A Docker volume with the SQLite ledger and the heartbeat file. |
| Team Folder `printer` | A normal DSM shared folder. Only `drive-uploader` writes to it, through the Drive API. |

**Network and privileges.** `drive-uploader` is not on `smb1_network`. It only needs
outbound HTTPS to the DSM port of the NAS, so it stays off that network (least privilege)
and reaches the NAS through the default Docker bridge. If your routing does not allow
that, see [Troubleshooting](troubleshooting.md#drive-uploader-cannot-reach-the-nas).

## How a file is processed

Detection and stability checks run in memory. SQLite tracks the remaining states.
The development build adds `unresolved` for uncertain deliveries.

```mermaid
stateDiagram-v2
    [*] --> detected: new file in /incoming
    detected --> stable: size and mtime unchanged<br/>for STABILITY_CHECKS checks
    stable --> pending: hashed, row created
    pending --> uploading: upload starts
    uploading --> uploaded: Drive accepted it
    uploading --> pending: local open failed or authentication rejected
    uploading --> unresolved: delivery uncertain
    unresolved --> uploaded: digest verified
    uploaded --> [*]: apply retention policy
```

| Stage | Meaning |
|---|---|
| `detected` | The file was seen. It may still be written. |
| `stable` | It stayed unchanged long enough, and it can be opened for reading. |
| `pending` | Its SHA-256 hash is recorded. It waits for upload or for a retry. |
| `uploading` | An upload is in flight. |
| `unresolved` | Delivery needs verification. Keep the local copy and retry the lookup. |
| `uploaded` | Drive accepted the file. The local copy is deleted afterwards (default). |

## No duplicates and no lost scans

The worker compares file contents and records delivery before cleanup.
These rules describe the development build. Keep backups when changing versions.

| # | Rule | Why |
|---|---|---|
| 1 | Files are identified by **content hash**, not by name. | The scanner reuses names such as `SCN_0001.pdf`, so a name cannot answer "did I already handle this". |
| 2 | A file is deleted **only after** `uploaded` is committed. | A crash in between leaves a harmless local copy, never a lost scan. |
| 3 | A failed HTTP response does **not** prove the upload failed. | The server may have stored the file before the connection broke. |
| 4 | `conflict_action=autorename` is a safety net, not the dedup mechanism. | It only covers the scanner reusing a name for different content. |
| 5 | Identical content means the same document. | The second copy is removed locally and not uploaded again. |

Rules 2 and 5 are always logged, for example
`duplicate content detected ... removing local duplicate without re-upload`. They are
never silent.

### Removing a confirmed local copy

The worker takes the same inbox lock as the embedded receiver and atomically
moves the candidate into a private `.cleanup-<uuid>` directory on the inbox
volume. It verifies SHA-256 there before deleting the private entry. A new
scan at the public path stays untouched. This applies to immediate cleanup,
duplicates and retention. Only the embedded receiver participates in the lock.
External writers must finish writing before handing a file to the uploader.

On a mismatch or interrupted cleanup, the worker restores the file with a
hard link that cannot overwrite a newer scan. Startup checks these directories
before polling. If the original name is occupied, look for
`recovered-<uuid>` with the original extension. If both names are occupied
or recovery fails, inspect the logged directory and preserve its contents.
The inbox needs local filesystem support for directory locks and hard links.

### What happens after a crash

Before sending, the worker commits the attempt number, destination folder, exact
upload name (including any date prefix), account fingerprint and content SHA-256.
A retry after an authentication rejection keeps that target across midnight and
restarts. Changing the server or account pauses the old attempt.

A direct success needs the requested name and a nonempty string file ID.
After a crash, lost reply, conflict, unexpected rename or malformed receipt,
the worker checks the saved folder. Automatic confirmation requires the exact
name, file ID and matching SHA-256. A missing entry cannot prove absence.
Drive may omit hashes or return only the first page. In that case the worker
keeps the file and retries verification at the last backoff interval.

### Resolve an unverified upload

For builds with `unresolved` records, pause scanning and stop the uploader.
[Back up](deployment.md#backup) the inbox and database, including the WAL.
Keep the original account and destination available.

1. Inspect the affected records in `/data/state.db` using SQLite.

   ```sql
   SELECT sha256, original_name, destination, upload_name, attempts
   FROM files WHERE state = 'unresolved';
   ```

2. Check the original folder, including renamed copies. Older rows may lack
   a destination. Compare downloaded bytes with the recorded SHA-256 digest.
   Preserve any newer file that reused the local name.
3. Choose the action below. If you edit SQLite, use a transaction and restrict
   it to `WHERE sha256='<full digest>' AND state='unresolved'`. Confirm exactly
   one row changed before committing.

| Evidence | Action |
|---|---|
| Delivery still uncertain | Leave the row and file untouched. |
| Verified Drive copy | Record `state='uploaded'`, `uploaded_name`, `uploaded_file_id`, `updated_at=unixepoch()` and `last_error=NULL`. |
| Confirmed absent and local digest matches | Restore the original account. Set `state='pending'` and `next_retry_at=0`. |

Restart the uploader and check the heartbeat before resuming scanning.
Never clear the ledger to force a retry.

## Deciding when a file is complete

The scanner may write a file in pieces, and uploading too early would send a partial scan.
Detection is polling, not inotify: the whole premise of this project is that the NAS
filesystem notifications are unreliable.

```mermaid
flowchart TD
    A["Poll /incoming"] --> B{"Candidate?<br/>not hidden, not .tmp or .part"}
    B -- "no" --> A
    B -- "yes" --> C{"size and mtime same<br/>as at the last check?"}
    C -- "no" --> D["Start counting again at 1"] --> A
    C -- "yes" --> E{"At least STABILITY_INTERVAL<br/>since the last counted check?"}
    E -- "no" --> A
    E -- "yes" --> F["Count + 1"]
    F --> G{"Count reached STABILITY_CHECKS<br/>and the file can be read?"}
    G -- "no" --> A
    G -- "yes" --> H["Report as stable, once"]
```

- **Real time, not poll count.** The settle time is enforced separately from the polling
  rate, so a fast `SCAN_INTERVAL_SECONDS` does not shorten it. Taking (and deleting) a
  file the scanner still has open can make the scanner's own SMB session fail.
- **Ignored files:** hidden files (`.foo`), editor lock files (`~foo`), and partial-write
  suffixes (`.tmp`, `.part`, `.partial`, `.crdownload`).
- **Reported once.** A stable file is not reported again while it stays unchanged. Without
  this, a file waiting through retry backoff would be re-hashed and re-logged on every
  poll. The logic is `StabilityTracker` in
  [`scanner.py`](../uploader/scanner_drive_bridge/scanner.py).

## Retries

For a local read failure or authentication rejection, the default
`RETRY_BACKOFF_SECONDS` schedule works as follows.

| Failure | Delay | Log |
|---|---|---|
| 1 to 5 | 5, 15, 30, 60, then 300 seconds | `WARNING` · `upload failed attempt=N` |
| 6 | 300 seconds | `ERROR` · `permanent upload failure` |
| 7 onward | 300 seconds | `ERROR` · `upload still failing` |

> [!IMPORTANT]
> A file is never given up on and never deleted after a failure. It is deleted only after
> a confirmed upload.

"Permanent" means "an operator should look at this", not "the service stopped trying".
The last interval repeats for as long as the problem lasts.
SQLite stores the failure count separately from upload attempts. A failed
hash read advances the delay across restarts without recording a new upload
attempt. Confirmed delivery resets the failure count.

## The scanner side

The scanner configuration does not change. It connects to the same fixed `SMB1_STATIC_IP`
over SMB1/NT1, with the same Samba compatibility settings as before:

- protocol fixed to NT1 for server and client
- `ntlm auth` and `lanman auth` enabled
- signing and encryption disabled
- recycle bin disabled (`-r`)

The one change is where the share is stored: `/share` is backed by the `scanner_incoming`
volume instead of a bind mount to `/volume1/printer`.

## Single-service rehearsal

The [rehearsal](deployment.md#rehearse-the-single-service-layout) attaches
`drive-uploader` to both the project bridge and an isolated scanner network.
The fixed address belongs to the service on the scanner network. The project
has its own `scanner_incoming` and `uploader_state` volumes. Its only process
validates settings and exits before the worker starts.

---

[All guides](README.md) · [Back to top](#architecture)
