# The Synology Drive client

**In short:** the uploader asks DSM which API versions it supports before signing in.

| Verified on Synology | Value |
|---|---|
| DSM / Drive Server | 7.4.1 / 4.0.3 and 4.0.4 |
| Files API | Version 11 |
| Upload | `path` includes the filename and `type` is `file` |

The published embedded receiver has been verified with a physical scanner. See [compatibility](compatibility.md).

## Contents

- [Why a hand-written client](#why-a-hand-written-client)
- [What the client does](#what-the-client-does)
- [Compatibility](#compatibility)

## Why a hand-written client

<details>
<summary>Compare the original dependency review with the built-in client</summary>

Before writing code, the library
[`zbjdonald/synology-drive-api`](https://github.com/zbjdonald/synology-drive-api) was
reviewed as a dependency. It was rejected:

| Concern | The library | This client |
|---|---|---|
| Maintenance | Unmaintained: the last commit is from 18 December 2023 | Small enough to own |
| TLS | Forces `verify=False` for any HTTPS host that looks like an IPv4 literal (`netloc.count('.') >= 3`), which is how most NAS devices are reached on a LAN. `SYNOLOGY_VERIFY_TLS` and `SYNOLOGY_CA_FILE` would have no effect. | Verified HTTPS is required |
| Dependencies | Requires `selenium` unconditionally, for a spreadsheet-conversion feature this service never uses | Only `requests` |
| API versions | A hardcoded `version=2`. An open issue reports `error_code 103` ("method does not exist") at login, which fits version drift. | Versions are discovered from the NAS |
| Upload call | Right shape (`POST entry.cgi`, `method=upload`, multipart file) but parameters (`dest_folder_path`) from an older API version | Parameters verified on a real NAS; see [Compatibility](#compatibility) |

</details>

## What the client does

[`synology.py`](../uploader/scanner_drive_bridge/synology.py) uses `requests`.

- **Verified HTTPS is required.** Use the [TLS settings](security.md#tls-to-the-nas)
  to trust an internal CA.
- **API versions are discovered, not hardcoded.** At connect time it calls
  `SYNO.API.Info` to learn which versions this NAS supports. This protects against the
  version drift behind the `error_code 103` problem above.
- **Credentials go in the POST body.** They are never put in the query string; see
  [security.md](security.md#secrets-and-credentials).

When Drive rejects an expired session during a listing, the client signs in
again and repeats the read once. Writes stay under the uploader's
[recovery policy](architecture.md#what-happens-after-a-crash). On shutdown
the worker attempts to sign out and closes the HTTP session. The optional connectivity probe uses an identity-checked deletion task, waits for completion and checks that the test file is no longer listed.

For another NAS, compare its `discovered Synology API versions` log entry
with the results above.

## Compatibility

**Tested without a NAS.** The automated tests mock the Synology API completely and make
no network calls. CI also runs `docker compose config` and builds the image from scratch.

**Tested on real hardware.** DSM 7.4.1 and Drive Server 4.0.3 / 4.0.4 delivered scans through
Files API v11 without a manual NAS rescan. The fixtures retain observed fields with synthetic names and IDs.

| Observation | Evidence and handling |
|---|---|
| Discovery | [API versions fixture](../uploader/tests/fixtures/drive-4.0.4-discovery.json) |
| Upload, conflict and listing | [Files fixture](../uploader/tests/fixtures/drive-4.0.4-files.json). Conflicting names can be renamed by Drive. |
| Logged-out session / denied directory | Both returned code 1002. Renew a listing once; keep an uncertain upload for reconciliation. |
| Cleanup | [Task fixture](../uploader/tests/fixtures/drive-4.0.4-cleanup.json). Wait for the task and verify removal. |
| Malformed responses | Synthetic tests, not captured NAS replies. |

### Checks for a different NAS

- **API parameters.** Confirm the advertised version and expected upload fields.
  Version 11 rejected `dest_folder_path`. Inspect responses privately.
- **File ownership.** Test the mounted inbox and state volume with UID 1048.
  A bare container can hide ownership errors in a multi-stage build.
- **Slow transfers.** Leave enough [settle time](configuration.md#detecting-new-files)
  for pauses between writes. Removing a file too early can interrupt the scanner.

- **Scanners that number their own files.** Some scanners choose the next filename by
  listing the share. If yours does, see `DELETE_AFTER_UPLOAD` and `LOCAL_RETENTION_HOURS`
  in [configuration.md](configuration.md#the-local-inbox).

---

[All guides](README.md) · [Back to top](#the-synology-drive-client)
