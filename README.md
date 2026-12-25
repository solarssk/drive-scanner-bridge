# Drive Scanner Bridge

<p align="center">
  <strong>Keep your old scanner. Send documents straight to Synology Drive.</strong><br>
  One self-hosted Docker container with a built-in SMB1 receiver. No separate Samba container or SMB1 on DSM.
</p>

![A scanner and a NAS linked by a software Docker container](docs/assets/scanner-bridge-hero.jpg)

<p align="center">
  <a href="https://github.com/solarssk/drive-scanner-bridge/actions/workflows/ci.yml"><img src="https://github.com/solarssk/drive-scanner-bridge/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://codecov.io/gh/solarssk/drive-scanner-bridge"><img src="https://codecov.io/gh/solarssk/drive-scanner-bridge/graph/badge.svg" alt="Code coverage"></a>
  <a href="https://sonarcloud.io/summary/new_code?id=solarssk_drive-scanner-bridge"><img src="https://sonarcloud.io/api/project_badges/measure?project=solarssk_drive-scanner-bridge&metric=alert_status" alt="SonarCloud Quality Gate"></a>
  <a href="https://securityscorecards.dev/viewer/?uri=github.com/solarssk/drive-scanner-bridge"><img src="https://api.securityscorecards.dev/projects/github.com/solarssk/drive-scanner-bridge/badge" alt="OpenSSF Scorecard"></a>
</p>

<p align="center">
  <a href="https://github.com/solarssk/drive-scanner-bridge/releases"><img src="https://img.shields.io/github/v/release/solarssk/drive-scanner-bridge?color=066fd1" alt="Latest release"></a>
  <a href="https://github.com/solarssk/drive-scanner-bridge/pkgs/container/drive-scanner-bridge"><img src="https://img.shields.io/badge/Docker-amd64%20%7C%20arm64-2496ED?logo=docker&logoColor=white" alt="Docker: amd64 and arm64"></a>
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/solarssk/drive-scanner-bridge" alt="MIT License"></a>
</p>

**[Quick start](#quick-start)** · **[Scanner compatibility](docs/compatibility.md)** · **[Migration from 0.1.7](docs/migration.md)** · **[All guides](docs/README.md)**

---

## How it works

Older printers and multifunction devices, such as the Canon MAXIFY, may offer **scan to folder** only over SMB1. Drive Scanner Bridge receives those scans on a restricted network and sends documents to Synology Drive over verified HTTPS. You can scan to your NAS without enabling SMB1 on DSM or deploying a separate Samba container.

```mermaid
flowchart LR
    S["Scanner"] -->|"SMB1 / NTLMv2"| R["Receiver"]
    subgraph B["Drive Scanner Bridge · one container"]
        R --> Q[("Private inbox")]
        Q --> U["Uploader"]
    end
    U -->|"HTTPS"| D["Synology Drive"]
```

See the [architecture guide](docs/architecture.md) for the upload history, retries and recovery.

## Features

| | What you get |
|---|---|
| 📄 **Scanner reception** | Built-in write-only SMB1 receiver with NTLMv2 on ports 445 and 139. |
| 🔄 **Reliable delivery** | Persistent inbox and SQLite history, with recovery after interrupted uploads. |
| 🧾 **Document integrity** | SHA-256 deduplication and private staging for incomplete multipart PDFs. |
| 🔒 **Restricted access** | Fixed scanner address, verified TLS to DSM and a non-root container. |
| 📦 **Simple deployment** | One image for amd64 and arm64. Install with Docker Compose or Portainer. |

## Quick start

| Step | Guide |
|---|---|
| 1. Prepare | [Docker, scanner network and Drive account](docs/deployment.md#before-you-start) |
| 2. Install | [Docker Compose](docs/deployment.md#install-with-docker-compose) or [Portainer](docs/deployment.md#install-with-portainer) |
| 3. Verify | [Check the connection and send a test scan](docs/deployment.md#check-that-it-works) |

For a fresh Docker Compose installation, start with the published release:

```bash
git clone --branch 1.0.0 https://github.com/solarssk/drive-scanner-bridge.git
cd drive-scanner-bridge
cp .env.example .env
```

[Prepare the scanner network and configure the account and password files](docs/deployment.md#choose-an-install-path) before starting:

```bash
docker compose pull
docker compose up -d --wait
docker compose exec drive-uploader python3 -m scanner_drive_bridge.test_connection
```

The published image is [`ghcr.io/solarssk/drive-scanner-bridge:1.0.0`](https://github.com/solarssk/drive-scanner-bridge/pkgs/container/drive-scanner-bridge).

> [!TIP]
> Already running 0.1.7 with Samba? Follow the [migration and rollback guide](docs/migration.md) before changing your stack.

## Scanner compatibility

| Tested device | Firmware | Result |
|---|---|---|
| Canon MAXIFY MB5100 series | 4.020 | Physical multi-page PDFs delivered to Drive; release 1.0.0 verified on hardware. |
| Synology DSM / Drive Server | 7.4.1 / 4.0.4 | Files API v11 verified. |

Other devices must be qualified individually. See [settings, limits and qualification steps](docs/compatibility.md), or [report your scanner](https://github.com/solarssk/drive-scanner-bridge/issues/new?template=compatibility.yml).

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

| | Guides |
|---|---|
| 🚀 **Install** | [Deployment](docs/deployment.md) · [Migration](docs/migration.md) |
| ⚙️ **Operate** | [Configuration](docs/configuration.md) · [Troubleshooting](docs/troubleshooting.md) |
| 🔍 **Understand** | [Architecture](docs/architecture.md) · [Compatibility](docs/compatibility.md) · [Security](docs/security.md) |
| 🛠️ **Develop** | [Development](docs/development.md) · [Maintenance](docs/maintenance.md) · [Releasing](docs/releasing.md) |

[All guides](docs/README.md) · [Release history](CHANGELOG.md)

## Contributing

[Contribution guide](CONTRIBUTING.md) · [Development checks](docs/development.md#run-the-checks)

## License

[MIT](LICENSE)
