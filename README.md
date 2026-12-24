# Drive Scanner Bridge

[![CI](https://github.com/solarssk/drive-scanner-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/solarssk/drive-scanner-bridge/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/solarssk/drive-scanner-bridge)](https://github.com/solarssk/drive-scanner-bridge/releases)
[![Platforms](https://img.shields.io/badge/platforms-amd64%20%7C%20arm64-blue)](docs/deployment.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/solarssk/drive-scanner-bridge/badge)](https://securityscorecards.dev/viewer/?uri=github.com/solarssk/drive-scanner-bridge)

**Send scans from an older SMB1 printer to Synology Drive without enabling SMB1 on DSM.**

[Install with Compose](docs/deployment.md#install-with-docker-compose) · [Use Portainer](docs/deployment.md#install-with-portainer) · [Find a missing scan](docs/troubleshooting.md#a-scan-did-not-arrive-in-synology-drive)

## How it works

The scanner saves a document to a private share. The uploader waits for the file
to stop changing and sends it through the Drive API. This avoids waiting for
Drive to notice a file copied into a shared folder.

```mermaid
flowchart TD
    S["Scanner"] -->|"SMB1 · printshare"| A["Built-in receiver"]
    A --> B[("Private inbox")]
    B --> C["Drive uploader"]
    C -->|"HTTPS"| D["Synology Drive Team Folder"]
    C <--> E[("Upload history")]
```

> [!IMPORTANT]
> This branch runs the receiver and uploader in **one container**. Build the image locally for testing.
> Running 0.1.7? Keep the [two-container installation](https://github.com/solarssk/drive-scanner-bridge/blob/0.1.7/docs/deployment.md) until you have tested your scanner and rollback.

## Quick start

You need Docker, an isolated network called `smb1_network`, and the Team Folder
`printer` in Synology Drive. The full procedure, including Portainer, is in
[docs/deployment.md](docs/deployment.md).

1. [Check your NAS and network](docs/deployment.md#before-you-start). Keep the unencrypted scanner share on an isolated network.
2. Install with [Docker Compose](docs/deployment.md#install-with-docker-compose) or [Portainer](docs/deployment.md#install-with-portainer).
3. [Check Drive access](docs/deployment.md#check-that-it-works), then [scan one test page](docs/deployment.md#send-your-first-scan).

**Success** means you can open the complete page in Synology Drive. A healthy container alone cannot confirm delivery.

## Scanner compatibility

| Scanner | Firmware | Hardware test | Status |
|---|---|---|---|
| Canon MAXIFY MB5100 series | 4.020 | SMB1 on TCP 445, NTLMv2, 2 and 10 pages | PDF hashes matched on the experimental receiver. Packaged build pending verification. |

Set `SMB1_MULTIPART_PDF=true` for this scanner. It closes the PDF between
pages and opens it again in another session. Allow a minute after the last
close, plus the normal upload delay. Keep pauses under a minute. A complete
page can look like the end of the job.

The receiver checks the classic PDF header, cross-reference offset and end
marker. It does not parse the entire document. Use this mode only with scanners
that produce classic PDF cross-reference tables. Limit PDF names to 217 UTF-8 bytes. A one-byte write check is
kept in memory, without exposing other files to the scanner.

If a PDF is missing, check the inbox for hidden `.dsb-*` files waiting for
completion and `.held-*` copies from interrupted writes. They count toward
the inbox limit. Stop the receiver and back up the inbox before manual recovery.
[Test a complete page](docs/deployment.md#send-your-first-scan) before retiring Samba.

## Configuration

| I want to… | Where to start |
|---|---|
| Change the destination | [Drive connection](docs/configuration.md#connection-to-synology-drive) |
| Retain local copies | [Local copies](docs/configuration.md#the-local-inbox) |
| Give a slow scanner more time | [File detection](docs/configuration.md#detecting-new-files) |
| Move to a new version | [Backup](docs/deployment.md#backup) and [update](docs/deployment.md#update-to-a-new-release) |

## Security at a glance

Use a separate scanner password and a restricted DSM account. Mount both
passwords as files and verify the NAS certificate. See the [security guide](docs/security.md)
or [report a vulnerability privately](SECURITY.md).

## Documentation

Testing the next release? Use the [isolated Compose rehearsal](docs/deployment.md#rehearse-the-single-service-layout) on a disposable host.

[All guides](docs/README.md) · [Troubleshooting](docs/troubleshooting.md) · [Architecture](docs/architecture.md) · [Release history](CHANGELOG.md)

## Contributing

Start with the [contribution guide](CONTRIBUTING.md) and [local checks](docs/development.md#run-the-checks).

## License

[MIT](LICENSE)
