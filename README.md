# Drive Scanner Bridge

[![CI](https://github.com/solarssk/drive-scanner-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/solarssk/drive-scanner-bridge/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/solarssk/drive-scanner-bridge)](https://github.com/solarssk/drive-scanner-bridge/releases)
[![Platforms](https://img.shields.io/badge/platforms-amd64%20%7C%20arm64-blue)](docs/deployment.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/solarssk/drive-scanner-bridge/badge)](https://securityscorecards.dev/viewer/?uri=github.com/solarssk/drive-scanner-bridge)

**Send scans from older SMB1 printers directly to Synology Drive without enabling SMB1 on DSM.**

## How it works

```mermaid
flowchart LR
    S["Scanner"] -->|"SMB1"| B["Drive Scanner Bridge"]
    B -->|"HTTPS"| D["Synology Drive"]
```

- One Docker container receives scans and uploads them to a Drive Team Folder.
- A private inbox and SQLite history preserve files while delivery is pending.
- Identical documents are recognized by SHA-256, not by their filename.

> [!IMPORTANT]
> The single-container 1.0.0 build on `main` is a release candidate under test.
> For the published 0.1.7 image, use the [matching deployment guide](https://github.com/solarssk/drive-scanner-bridge/blob/0.1.7/docs/deployment.md).

## Quick start

| Step | Guide |
|---|---|
| 1. Prepare | [Docker, scanner network and Drive account](docs/deployment.md#before-you-start) |
| 2. Install | [Docker Compose](docs/deployment.md#install-with-docker-compose) or [Portainer](docs/deployment.md#install-with-portainer) |
| 3. Verify | [Check the connection and send a test scan](docs/deployment.md#check-that-it-works) |

Already running 0.1.7? [Back up and migrate](docs/deployment.md#update-to-a-new-release) before replacing Samba.

## Scanner compatibility

Canon MAXIFY MB5100 series, firmware 4.020, has delivered multi-page PDFs during physical testing.
Other devices must be qualified individually. See [tested hardware, limits and settings](docs/compatibility.md).

## Configuration

| I want to… | Where to start |
|---|---|
| Set the printer address and credentials | [Scanner settings](docs/configuration.md#scanner-address-check) |
| Change the Drive folder | [Drive connection](docs/configuration.md#connection-to-synology-drive) |
| Keep local copies | [Retention](docs/configuration.md#the-local-inbox) |
| Investigate a missing scan | [Troubleshooting](docs/troubleshooting.md#a-scan-did-not-arrive-in-synology-drive) |

## Security at a glance

SMB1 remains unencrypted. Keep it on an isolated network, allow only the printer,
use separate credentials and verify the NAS certificate.
[Security guide](docs/security.md) · [Private vulnerability reporting](SECURITY.md)

## Documentation

[All guides](docs/README.md) · [Architecture](docs/architecture.md) · [Release history](CHANGELOG.md)

## Contributing

[Contribution guide](CONTRIBUTING.md) · [Development checks](docs/development.md#run-the-checks)

## License

[MIT](LICENSE)
