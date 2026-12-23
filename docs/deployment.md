# Deployment

**In short:** install the two-container release, check Drive access and send one test page.

**New installation** · [Requirements](#before-you-start) · [Compose](#install-with-docker-compose) · [Portainer](#install-with-portainer)

**Existing installation** · [Backup](#backup) · [Upgrade](#update-to-a-new-release) · [Rollback](#roll-back)

## Contents

<details>
<summary>Jump to a section</summary>

- [Before you start](#before-you-start)
- [Choose an install path](#choose-an-install-path)
- [Install with Docker Compose](#install-with-docker-compose)
- [Install with Portainer](#install-with-portainer)
- [Check that it works](#check-that-it-works)
- [Send your first scan](#send-your-first-scan)
- [Update to a new release](#update-to-a-new-release)
- [Roll back](#roll-back)
- [Backup](#backup)
- [Development only · rehearse the single-service layout](#rehearse-the-single-service-layout)

</details>

## Before you start

| Check | Ready when |
|---|---|
| Docker | Container Manager is running. For SSH, `docker compose version` works. |
| Scanner network | The external network `smb1_network` exists. Reserve a free address on its subnet. |
| NAS paths | Review the Samba state, log and cache paths under `/volume2/docker/smb1-printer`. Adjust them for your NAS. |
| Synology Drive | Enable `printer` as a Team Folder. Give the upload account write access. |
| Credentials | Choose different passwords for Samba and DSM. Check the [NAS certificate](security.md#tls-to-the-nas). |

SMB1 traffic is unencrypted. Restrict access to the scanner and keep SMB1 disabled on DSM.
Use the Compose file from the same release as the image.

The image is published to `ghcr.io/solarssk/drive-scanner-bridge` for `linux/amd64` and
`linux/arm64`. Each release has one exact version tag, and there is no `latest`.

> [!TIP]
> If the package is private, log in once with `docker login ghcr.io` and a GitHub personal
> access token with the `read:packages` scope.

## Choose an install path

| | Docker Compose | Portainer |
|---|---|---|
| Where you work | SSH on the NAS | The Portainer web UI |
| How the image arrives | `docker compose up` pulls it | The stack pulls it |
| How you update | Check out the release tag and pull its image | Edit the image tag in the stack, update the stack |
| Extra setting | none | `PROJECT_DIR`, so the `secrets` mount resolves |

Both use the [release Compose file](https://github.com/solarssk/drive-scanner-bridge/blob/0.1.7/docker-compose.yml). Choose one method for the stack.

## Install with Docker Compose

1. Get the repository and create your settings file:

   ```bash
   git clone --branch 0.1.7 https://github.com/solarssk/drive-scanner-bridge.git
   cd drive-scanner-bridge
   cp .env.example .env
   ```

2. Set these values in `.env`. Restrict the file to the operator with `chmod 600 .env`.

   | Setting | Example or source |
   |---|---|
   | `SMB1_STATIC_IP` | Receiver address, for example `192.0.2.20` |
   | `SMB_PRT01_PASSWORD` | Password for the scanner share |
   | `SYNOLOGY_HOST` | HTTPS address matching the NAS certificate |
   | `SYNOLOGY_USERNAME` | DSM account, defaults to `prt01` |

3. Create `secrets/synology_password` with a text editor. Enter only the DSM password.
   Allow the uploader (UID 1048, GID 100) to read it. For an internal CA, follow
   [TLS to the NAS](security.md#tls-to-the-nas).

4. Start the stack and watch the uploader log:

   ```bash
   docker compose config --quiet
   docker compose up -d
   docker compose logs -f drive-uploader
   ```

   You should see `authenticated to Synology Drive` and
   `destination team folder 'printer' verified`. Continue to [Check that it works](#check-that-it-works).

<details>
<summary>Build the image yourself instead of pulling it</summary>

For development, or when there is no registry access, build a local image, then set the uploader
`image:` in your test copy of Compose to `scanner-drive-bridge-uploader:local`.

```bash
docker build -t scanner-drive-bridge-uploader:local ./uploader
```

</details>

## Install with Portainer

<details>
<summary>Why this path differs from plain Compose</summary>

The Portainer container usually cannot read host paths such as `/volume1/...`. A `build:`
section that points at a host path then fails with `Cannot locate specified Dockerfile`,
even though the path is valid on the NAS. Bind mounts are not affected, because `dockerd`
runs natively on DSM and sees the whole disk.

Portainer also tries to build any stack service that has a `build:` section, even when a
matching image already exists. For that reason `docker-compose.yml` has no `build:` for
`drive-uploader`. The image always comes from the registry, or must already exist locally
under the same name.

</details>

1. **Image.** Nothing to build: the stack pulls
   `ghcr.io/solarssk/drive-scanner-bridge:0.1.7`. If the package is private, add the
   registry once under Registries, Add registry, Custom, with URL `ghcr.io`, your GitHub
   user name and a token with `read:packages`.

   <details>
   <summary>No registry access</summary>

   Images, Build a new image, method **Upload**. Upload a tarball of the contents of
   `uploader/`, with the Dockerfile at the root of the archive. Use a distinct local tag and set the same tag
   in the stack before deploying.

   </details>

2. **Secret.** Create a folder on the NAS and put the password file in it, for example
   with File Station:

   ```text
   /volume1/docker/scanner-drive-bridge/secrets/synology_password
   ```

   The file contains the plain-text DSM password. You can add `secrets/synology_ca` next
   to it.

3. **Stack.** Stacks, Add stack:
   - Name: `scanner-drive-bridge` (or any name).
   - Build method: **Web editor**. Paste the release Compose file with your NAS paths.
   - Environment variables, at least:

     | Variable | Value |
     |---|---|
     | `PROJECT_DIR` | `/volume1/docker/scanner-drive-bridge` |
     | `SMB_PRT01_PASSWORD` | the Samba password of `prt01` |
     | `SMB1_STATIC_IP` | a free fixed IP on your `smb1_network` subnet |
     | `SYNOLOGY_HOST` | the URL of your NAS, for example `https://192.0.2.10:5001` |

     Add any other setting from [configuration.md](configuration.md) that you need.
   - Click **Deploy the stack**.

4. **Watch the start.** Containers, `drive-uploader`, Logs. Look for
   `authenticated to Synology Drive` and `destination team folder 'printer' verified`. If
   the NAS is briefly unreachable, the uploader keeps retrying; see
   [Troubleshooting](troubleshooting.md).

## Check that it works

Run the connectivity check before you trust the stack with real scans:

```bash
docker compose exec drive-uploader python3 -m scanner_drive_bridge.test_connection
```

The check signs in and reads the destination. On 0.1.7, check the folder
list and warnings even if the command exits successfully. Keep the output
private because it may contain folder names. In Portainer, run the same
Python command with `docker exec drive-uploader` over SSH.

If you see a login or folder error, [diagnose it](troubleshooting.md#symptoms)
before scanning.

<details>
<summary>Optional write test in a disposable Team Folder</summary>

Use a disposable destination for the optional write check. Replace the example
path with a test folder you control. The check uploads one uniquely named file
and attempts to delete it. The development build also checks the returned name and ID. If it exits with an error, inspect
the folder for a leftover test file.

```bash
docker compose exec -e SYNOLOGY_DESTINATION=/team-folders/bridge-test \
  -e SCANNER_BRIDGE_TEST_UPLOAD=true drive-uploader \
  python3 -m scanner_drive_bridge.test_connection
```

</details>

For a shell-free check in Portainer, see [console commands](troubleshooting.md#there-is-no-shell-in-the-container).

## Send your first scan

1. Create a network-folder destination on the scanner. Use the values below.
2. Scan one non-sensitive page with a distinctive mark and note the time.
3. Open Synology Drive and check the page in `printer`. Confirm the full page
   is readable. If it is missing, [trace the scan](troubleshooting.md#a-scan-did-not-arrive-in-synology-drive)
   before sending another copy.

| Scanner field | Value |
|---|---|
| Server | `SMB1_STATIC_IP`, the receiver address |
| Share | `printshare` |
| User | `prt01` |
| Password | The value of `SMB_PRT01_PASSWORD` |
| Protocol | SMB1 / NT1 |

For a single path field, use `\\192.0.2.20\printshare` with your receiver address.
The Drive path `/team-folders/printer` belongs in the uploader settings.

## Update to a new release

1. Read the notes on the
   [Releases page](https://github.com/solarssk/drive-scanner-bridge/releases).
   Before changing images, [back up the stopped stack](#backup).
2. Change to the new exact version tag. Never use a moving tag, so it is always clear
   which image the container runs.

   | Path | How |
   |---|---|
   | Compose | Fetch tags, check out the desired release, review the mounts, then run `docker compose pull drive-uploader` and `docker compose up -d` |
   | Portainer | Change the version in the `image:` line of the stack YAML, then Update the stack with **Re-pull image** ticked |

3. Watch `docker compose logs -f drive-uploader`. The start-up sequence shows
   authentication, the destination check and recovery of interrupted uploads.

Keep the same volume mappings for an in-place update. After upgrading from
0.1.7, check the queue. An interrupted upload or a previous retry can become
`unresolved` because its delivery cannot be verified. Keep those files for review.

## Roll back

Rehearse on isolated copies with synthetic scans, a test destination and a
spare address. Keep the production inbox and scanner out of the rehearsal.

1. **Record the current installation.** Pause scanning and wait for open writes to finish. Record the current image
   versions, volume mappings and receiver IP assignment. Check that the previous
   images, configuration and a verified pre-upgrade [backup](#backup) are available.
2. **Preserve new arrivals.** Stop the receiver, then the worker. Save a **second**, separate backup of the
   candidate, including its ledger and any new arrivals. Keep both backups intact.
3. **Restore into isolation.** Restore the pre-upgrade set into fresh volumes. Never point an older uploader
   at a migrated database. Keep both workers stopped while comparing the two
   inboxes, ledgers and Drive downloads by SHA-256. A name can be reused.
4. **Reconcile deliveries.** Hold new or uncertain files outside both inboxes. A retained file may already
   be in Drive. A pending file in the old snapshot may have reached Drive since
   the snapshot. Set those copies aside before restarting. If an old retry could
   replay a confirmed or uncertain delivery, keep the worker stopped until the
   queue is reconciled. Record each decision and recover only verified missing
   content, using a distinct name if necessary.
5. **Return the address.** Check that the candidate has released the receiver address before assigning
   it to the previous receiver. Start only the restored stack. Verify one
   synthetic scan by downloading it and comparing its digest. Confirm the
   queue is accounted for before resuming scanning or retiring any volume.

| Tool | Stop and restore |
|---|---|
| Compose | Check `docker compose ps` and the actual mounts. For the two-service stack run `docker compose stop smb1`, then `docker compose stop drive-uploader`. Restore the saved Compose file and settings, verify the restored mounts and address, then run `docker compose up -d`. Never use `down -v`. |
| Portainer | Check the environment, stack and mounts in Containers. Stop the receiver and uploader in order. In Stacks, restore the saved definition and settings with the restored volumes. Check the network and image tags before **Update the stack**. Keep the old volumes. |

For a return to plain Samba, restore the original share mapping without an
uploader. Reconcile files first. Copying the entire inbox into the share can
duplicate deliveries or overwrite a different scan with the same name.

## Backup

Pause intake, wait for writers to finish and stop the receiver and then the uploader
using the [stop commands](#roll-back). Confirm they are stopped. Save these together under one
backup ID with restricted access.

- The entire `scanner_incoming` volume, including hidden files.
- The complete stopped `uploader_state` volume, including any SQLite WAL and
  sidecar files. Copying only the database can miss committed work.
- The stack definition, pinned image versions, network settings, Samba state,
  configuration, certificates and secrets. Encrypt the backup.

Restore to an isolated directory and check file digests, ownership and
permissions. Run `PRAGMA integrity_check;` on a disposable restored SQLite
copy and require `ok`. Check the queue against the saved inventory. Continue
backing up the Drive Team Folder separately.

For the offline ledger rehearsal run
`cd uploader && python -m pytest -q tests/test_migration.py` from the repository
root with development dependencies installed. This uses a simulated Drive
client. Container startup, address handoff and real delivery still need a
separate rehearsal.

## Rehearse the single-service layout

<details>
<summary>Development only · test a disposable environment</summary>

Use a fresh checkout of `main` on a disposable Docker host. This check exits without accepting scans. Leave the working stack,
its IP and its volumes alone. Run [compose.preflight.yml](../compose.preflight.yml)
by itself. Combining it with the release file would retain the Samba service.

1. Check that the project name `scanner-preflight`, the network name
   `scanner-preflight-lan` and subnet `192.0.2.0/24` are unused. Build the
   current checkout and create two synthetic files readable by UID 1048.

   ```bash
   docker build -t scanner-drive-bridge-uploader:ci ./uploader
   docker network create --internal --subnet 192.0.2.0/24 scanner-preflight-lan
   mkdir preflight-secrets
   printf '%s' synthetic-drive > preflight-secrets/synology_password
   printf '%s' synthetic-scanner > preflight-secrets/smb1_password
   chmod 755 preflight-secrets
   chmod 644 preflight-secrets/smb1_password preflight-secrets/synology_password
   ```

2. Check that the only service is `drive-uploader`. Run the check and
   look for `Deployment settings valid.` and exit code 0.

   ```bash
   candidate=(docker compose -p scanner-preflight --env-file .env.preflight.example -f compose.preflight.yml)
   "${candidate[@]}" config --services
   "${candidate[@]}" up --exit-code-from drive-uploader
   ```

3. Inspect the stopped container and its two project volumes. Release the
   test network after checking that no other test depends on it.

   ```bash
   "${candidate[@]}" ps -a
   "${candidate[@]}" down
   docker network rm scanner-preflight-lan
   ```

The check leaves the named test volumes in place. CI also claims the address
with a disposable container before and after the check. This exercises Docker
address allocation only. It opens no SMB listener and performs no Drive upload.
Keep the [rollback plan](#roll-back) and verify authentication, scanner delivery
and restoration on copies before changing the default stack.

</details>

---

[All guides](README.md) · [Back to top](#deployment)
