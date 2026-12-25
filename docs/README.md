# Drive Scanner Bridge guides

**In short:** choose the task you want to finish. For a new installation, start with the network check.

[Project home](../README.md) · [Release history](../CHANGELOG.md) · [Report a security issue](../SECURITY.md)

![A scanner, the bridge and a NAS connected in a single workflow](assets/scanner-bridge-hero.jpg)

## Start here

| | What to do |
|---|---|
| 🔍 **Prepare** | [Check compatibility](compatibility.md), [prerequisites](deployment.md#before-you-start) and reserve a receiver address. |
| 📦 **Install** | Choose [Docker Compose](deployment.md#install-with-docker-compose) or [Portainer](deployment.md#install-with-portainer). |
| ✅ **Verify** | [Check the Drive account](deployment.md#check-that-it-works) and [send a test page](deployment.md#send-your-first-scan). |

## Run the bridge

| What do you see? | Next step |
|---|---|
| The scanner reports success but Drive is empty | [Trace the scan](troubleshooting.md#a-scan-did-not-arrive-in-synology-drive) |
| The container reports `unhealthy` | [Read the health message](troubleshooting.md#the-health-check-reports-unhealthy) |
| The scanner keeps using the same name | [Keep recent scans](configuration.md#the-local-inbox) |
| A long scan arrives incomplete | [Check multipart behavior](compatibility.md#canon-maxify-setup) and [recover safely](troubleshooting.md#multipart-scan-missing-or-incomplete) |
| The NAS has a private certificate | [Configure trust](security.md#tls-to-the-nas) |
| An upload has an uncertain result | [Check delivery before retrying](architecture.md#resolve-an-unverified-upload) |

---

## Maintain the installation

| Task | Guide |
|---|---|
| Settings | [Configuration](configuration.md) |
| Back up or upgrade | [Backup](deployment.md#backup) · [Migration and rollback](migration.md) |
| Protect the installation | [Security](security.md) |
| Device qualification | [Compatibility](compatibility.md) |

## Understand or change the code

| Task | Guide |
|---|---|
| Follow a document through the service | [Architecture](architecture.md) and [Drive API compatibility](synology-client.md#compatibility) |
| Make a change | [Contributing](../CONTRIBUTING.md), [development](development.md) and [documentation rules](AGENTS.md) |
| Investigate CI | [Workflow jobs](../.github/workflows/README.md) and [helper scripts](../scripts/README.md) |
| Maintain the repository | [Maintenance](maintenance.md) and [release procedure](releasing.md) |
| Track the embedded receiver | [Roadmap](roadmap/README.md) |
