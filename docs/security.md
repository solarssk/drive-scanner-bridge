# Security

**In short:** isolate the scanner, use separate passwords and verify the NAS certificate.
[Report a suspected vulnerability privately](../SECURITY.md).

| Check before scanning | What to verify |
|---|---|
| Scanner | Only the intended device can reach the legacy share. |
| DSM account | It can write to the destination and has no unnecessary privileges. |
| Docker host | Only trusted operators can read the configuration and inspect containers. |

## Contents

<details>
<summary>Jump to a section</summary>

- [Secrets and credentials](#secrets-and-credentials)
- [Two-factor authentication](#two-factor-authentication)
- [TLS to the NAS](#tls-to-the-nas)
- [Container hardening](#container-hardening)
- [Image build](#image-build)
- [Vulnerability scanning](#vulnerability-scanning)
- [Supply chain](#supply-chain)

</details>

## Secrets and credentials

The receiver requires two password files with different passwords by default. Restrict access to the
secrets directory and backups. The service creates a private credential file
in its temporary filesystem for the lifetime of the receiver.

| Secret | How it is supplied |
|---|---|
| Synology Drive password (account `prt01`) | File `secrets/synology_password`, mounted read-only at `/run/secrets/synology_password` and read through `SYNOLOGY_PASSWORD_FILE`. |
| Custom or self-signed CA (optional) | File `secrets/synology_ca`, mounted at `/run/secrets/synology_ca` and read through `SYNOLOGY_CA_FILE`. |
| Scanner password for `prt01` | File `secrets/smb1_password`, mounted read-only. Use one UTF-8 line without a colon. |

For an existing scanner that cannot change credentials during migration, `SMB1_ALLOW_SHARED_PASSWORD=true` permits reuse explicitly. This increases the impact of a compromised scanner credential: it also grants access to the Drive account. Keep the exception disabled for new installations and use an isolated scanner network.

`secrets/` and `.env` are ignored by git. Only `secrets/.gitkeep` is tracked.

Drive login sends credentials in the POST body. Session IDs stay out of URLs; the upload uses the login cookie. Keep passwords, session IDs, filenames and folder names out of public support tickets.

## Two-factor authentication

The uploader needs a dedicated DSM account for unattended access.
A fixed `SYNOLOGY_OTP_CODE` expires and only helps with a manual check.
Confirm the account can sign in under your DSM policy before deployment.

<details>
<summary>Use a current code for a one-time check</summary>

With `SYNOLOGY_OTP_CODE` already exported in your shell, run the following
command and remove the variable afterwards.

```bash
docker compose exec -e SYNOLOGY_OTP_CODE drive-uploader python3 -m scanner_drive_bridge.test_connection
unset SYNOLOGY_OTP_CODE
```

</details>

## TLS to the NAS

The 1.0.0 receiver requires verified HTTPS. Keep verification enabled on older images too.

Use the final HTTPS origin in `SYNOLOGY_HOST`, with an optional port and no
credentials, path, query or fragment. Redirects are rejected. The certificate
must cover the configured DNS name or IP address. Keep `SYNOLOGY_VERIFY_TLS=true`.
Disabling verification prevents startup.

For an internal CA, put its public PEM certificate in `secrets/synology_ca`.
To require that file even if the mount is missing, set
`SYNOLOGY_CA_FILE=/run/secrets/synology_ca`. A missing explicit bundle or
invalid PEM prevents startup. Restart the uploader after replacing certificates.

This is the main reason the project has its own API client; see
[synology-client.md](synology-client.md).

## Container hardening

Set in `docker-compose.yml` for `drive-uploader`:

- Runs as a fixed non-root user, `1048:100`, independent of the DSM login account.
- Read-only root filesystem. Only `/incoming`, `/data` and a `/tmp` tmpfs are writable.
- Drop all capabilities and add only `NET_BIND_SERVICE` for ports 139 and 445. Keep `no-new-privileges`.
- No published host ports or Docker socket. SMB binds to the scanner-facing address only.
- An IP allowlist and NTLMv2 restrict access. SMB1 traffic remains unencrypted.
  Restrict the scanner network and verify that a second client and the Drive network cannot use the share.

Both roles share a process and both secrets. Limit the DSM account to the required folder.
The [offline rehearsal](deployment.md#rehearse-the-single-service-layout) checks local settings only.

## Image build

The `Dockerfile` is a multi-stage build:

- The builder installs locked Python dependencies. The receiver uses GSS-NTLMSSP for extended setup.
  Classic setup uses Debian PyCryptodome for the NT password primitive and Python HMAC
  for NTLMv2 verification. Both paths require the designated scanner account.
  A failed extended exchange never grants a classic session. A new connection
  must negotiate independently. Guest access, LM-only and NTLMv1 responses are rejected.
- The final image uses [Google's distroless `python3-debian13`](https://github.com/GoogleContainerTools/distroless).
  It has no shell, package manager, coreutils or `perl`, so there are no unused operating
  system packages to patch.
- The builder uses the same Python version (3.13) as the final image, so the compiled
  extension of `charset_normalizer` (a dependency of `requests`) stays compatible instead
  of silently falling back to the pure-Python path.
- Both base images are pinned by digest. A base-image change is therefore always a
  reviewable pull request and never a silent `:latest` drift.
- Python dependencies are installed from a hash-locked `requirements.txt`.

## Vulnerability scanning

Scan the published image yourself after any base-image change. This is the scanner and the
flags CI uses, and it needs no account:

```bash
trivy image --severity CRITICAL,HIGH --ignore-unfixed ghcr.io/solarssk/drive-scanner-bridge:1.0.0
```

Results change as new vulnerabilities and fixes appear. The checks below
filter out findings with no published fix.

| Where | What it checks | Effect |
|---|---|---|
| `ci.yml`, job `build-image` | CRITICAL findings that have a fix | Fails the pull request. |
| `weekly-image-scan.yml` | CRITICAL and HIGH findings that have a fix, weekly | Does not block merges. |
| `release-image.yml` | CRITICAL and HIGH findings that have a fix, for `amd64` and `arm64` separately | Stops the publish. The image is scanned **before** it is pushed. |

<details>
<summary>Why the thresholds differ and why the base image changed</summary>

Pull requests are gated only on CRITICAL because HIGH findings in operating system
packages often trail Google's own distroless rebuilds by days. Gating every pull request
on them would block unrelated work for something no code change here can fix.

The base moved from `python3-debian12` to `python3-debian13` in 0.1.1. The debian12 image
had not picked up Debian's fixes for weeks (25 fixable HIGH findings, red in the weekly
scan from 2026-09-14). The debian13 image had no fixable CRITICAL or HIGH findings.

</details>

## Supply chain

What protects the project from a bad dependency, a compromised action or a tampered image:

| Control | What it does |
|---|---|
| Hash-locked Python dependencies | The image installs `requirements.txt` with `--require-hashes`, and CI checks that the lock covers everything `pyproject.toml` declares. The dev tools CI runs are locked the same way (`requirements-dev.txt`). |
| Pinned base images | Both bases are pinned by digest. |
| Actions pinned to a commit | Every action is pinned to a full commit SHA, with the version in a comment. |
| Dependabot with a cooldown | Weekly, grouped, and a version is proposed only 7 days after it is published. A compromised release is usually pulled within days. Security updates ignore the cooldown. |
| `pip-audit` | Audits the dependencies in every CI run. |
| Workflow lint | `actionlint` checks correctness, `zizmor` checks safety (template injection, permissions, unpinned actions). |
| Secret scan | `gitleaks` scans the commits of each run, next to GitHub's own secret scanning and push protection. |
| SBOM per release | A CycloneDX file per platform is attached to the GitHub Release. |
| OpenSSF Scorecard | An independent, public score of these practices. Report-only, never a merge gate. |

### Reading the SBOM

Each release has `sbom-linux-amd64.cdx.json` and `sbom-linux-arm64.cdx.json` as assets. They
list every package inside the image that was scanned and pushed. To check a past release
against a new CVE without pulling the image:

```bash
trivy sbom --severity CRITICAL,HIGH sbom-linux-amd64.cdx.json
```

> [!NOTE]
> The SBOMs are attached right after the image is published. If that step could not run
> (for example when a release is repeated after the image already exists), the release run
> shows a warning and the image is still fine.

---

[All guides](README.md) · [Back to top](#security)
