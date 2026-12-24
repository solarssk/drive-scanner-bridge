# Roadmap

**In short:** the next release aims to replace Samba with an embedded receiver while keeping the scanner destination unchanged.

[All guides](../README.md) · [Published changes](../../CHANGELOG.md) · [Full 1.0.0 design](1.0.0-single-container-smb1.md)

## Which instructions apply?

| Goal | Use |
|---|---|
| Run the published two-container stack | [Installation guide](https://github.com/solarssk/drive-scanner-bridge/blob/0.1.7/docs/deployment.md) |
| Test the proposed layout on an isolated host | [One-shot Compose rehearsal](../deployment.md#rehearse-the-single-service-layout) |
| Review work in progress | [Release checklist](1.0.0-single-container-smb1.md#release-checklist) |
| Plan acceptance testing | [Hardware checks](1.0.0-single-container-smb1.md#what-only-the-real-scanner-can-tell-us) |

The rehearsal checks configuration and exits. Keep the existing receiver in place
until access controls and delivery have been verified with the scanner.

## How a plan is used

1. Add `<version>-<short-name>.md` here and link it from this page.
2. Track the work in a milestone named after the version, with an issue for each task.
3. When the release ships, update its status here and record the result in the changelog.
