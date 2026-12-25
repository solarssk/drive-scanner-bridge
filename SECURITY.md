# Security policy

## Reporting a vulnerability

**[Report privately through GitHub Security Advisories](https://github.com/solarssk/drive-scanner-bridge/security/advisories/new)**

Use this channel for suspected weaknesses in credentials, DSM login or
legacy SMB authentication, including NTLM, LAN Manager and signing settings.
Keep these reports out of public issues and pull requests.

Include the version, affected component and observed behavior. Remove passwords,
session IDs, personal documents and identifying details from any example.
This personal project has no guaranteed response time.

## Supported versions

Report issues in the latest published release or the current candidate on `main`.
Older releases may need to be upgraded to receive a fix. This is a best-effort personal project.

## Scope

| Affected component | Where to report |
|---|---|
| Uploader, Drive API client or the embedded receiver or Compose configuration shipped here | [Private advisory](https://github.com/solarssk/drive-scanner-bridge/security/advisories/new) |
| DSM or Synology Drive Server itself | Synology |
| Samba itself | Samba project |
| Ordinary bug, feature request or documentation typo | [Public issue](https://github.com/solarssk/drive-scanner-bridge/issues/new/choose) |

For configuration help, see [secrets and credentials](docs/security.md#secrets-and-credentials)
or [connection troubleshooting](docs/troubleshooting.md#symptoms).
