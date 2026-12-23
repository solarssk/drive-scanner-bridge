# Deployment

**In short:** run the stack with Docker Compose over SSH or with Portainer, check the
connection before you trust it with real scans, and update by changing one image tag. This
page also covers rollback and backup.

## Contents

- [Before you start](#before-you-start)
- [Rehearse the single-service layout](#rehearse-the-single-service-layout)
- [Choose an install path](#choose-an-install-path)
- [Install with Docker Compose](#install-with-docker-compose)
- [Install with Portainer](#install-with-portainer)
- [Check that it works](#check-that-it-works)
- [Update to a new release](#update-to-a-new-release)
- [Roll back](#roll-back)
- [Backup](#backup)

## Before you start

| You need | Notes |
|---|---|
| Docker (Container Manager) on the NAS | |
| The Docker network `smb1_network` | It already exists in the setup this project extends. |
| The Team Folder `printer` in Synology Drive | The bridge does not create it. |
| A DSM account for the uploads | The examples use `prt01`. It needs write access to that Team Folder. |

The image is published to `ghcr.io/solarssk/drive-scanner-bridge` for `linux/amd64` and
`linux/arm64`. Each release has one exact version tag, and there is no `latest`.

> [!TIP]
> If the package is private, log in once with `docker login ghcr.io` and a GitHub personal
> access token with the `read:packages` scope.

## Rehearse the single-service layout

Use a fresh checkout on a disposable Docker host. Leave the working stack,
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

## Choose an install path

| | Docker Compose | Portainer |
|---|---|---|
| Where you work | SSH on the NAS | The Portainer web UI |
| How the image arrives | `docker compose up` pulls it | The stack pulls it |
| How you update | `git pull`, then `docker compose pull` | Edit the image tag in the stack, update the stack |
| Extra setting | none | `PROJECT_DIR`, so the `secrets` mount resolves |

Both use the same `docker-compose.yml`, unchanged.

## Install with Docker Compose

1. Get the repository and create your settings file:

   ```bash
   git clone https://github.com/solarssk/drive-scanner-bridge.git
   cd drive-scanner-bridge
   cp .env.example .env
   ```

2. Edit `.env`. At minimum set `SYNOLOGY_HOST`, `SMB1_STATIC_IP` and `SMB_PRT01_PASSWORD`.
   Every setting is listed in [configuration.md](configuration.md).

3. Store the DSM password in a file. It is mounted into the container read-only:

   ```bash
   printf '%s' 'the DSM password of the upload account' > secrets/synology_password
   ```

   If the NAS uses a self-signed certificate, also put the CA certificate in
   `secrets/synology_ca`. Without that file the container uses its default trust store.

4. Start the stack and watch the uploader log:

   ```bash
   docker compose up -d
   docker compose logs -f drive-uploader
   ```

   You should see `authenticated to Synology Drive` and
   `destination team folder 'printer' verified`.

<details>
<summary>Build the image yourself instead of pulling it</summary>

For development, or when there is no registry access, build under the name the compose
file expects before `up`:

```bash
docker build -t ghcr.io/solarssk/drive-scanner-bridge:0.1.7 ./uploader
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
   `uploader/`, with the Dockerfile at the root of the archive. Name the image exactly like
   the `image:` line in `docker-compose.yml`.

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
   - Build method: **Web editor**. Paste the contents of `docker-compose.yml` unchanged.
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

The default check signs in, lists Team Folders and reads the configured
destination. It reports success without printing folder contents.

Use a disposable destination for the optional write check. Replace the example
path with a test folder you control. The check uploads one uniquely named file
and verifies its name and ID before deletion. If it exits with an error, inspect
the folder for a leftover test file.

```bash
docker compose exec -e SYNOLOGY_DESTINATION=/team-folders/bridge-test \
  -e SCANNER_BRIDGE_TEST_UPLOAD=true drive-uploader \
  python3 -m scanner_drive_bridge.test_connection
```

> [!NOTE]
> The image has no shell, so Portainer's console cannot open `/bin/sh`. Run the check
> from SSH, or see
> [Troubleshooting](troubleshooting.md#there-is-no-shell-in-the-container) for the console.

## Update to a new release

1. Read the notes on the
   [Releases page](https://github.com/solarssk/drive-scanner-bridge/releases).
   Before changing images, [back up the stopped stack](#backup).
2. Change to the new exact version tag. Never use a moving tag, so it is always clear
   which image the container runs.

   | Path | How |
   |---|---|
   | Compose | `git pull`, then `docker compose pull drive-uploader`, then `docker compose up -d` |
   | Portainer | Change the version in the `image:` line of the stack YAML, then Update the stack with **Re-pull image** ticked |

3. Watch `docker compose logs -f drive-uploader`. The start-up sequence shows
   authentication, the destination check and recovery of interrupted uploads.

Keep the same volume mappings for an in-place update. After upgrading from
0.1.7, check the queue. An interrupted upload or a previous retry can become
`unresolved` because its delivery cannot be verified. Keep those files for review.

## Roll back

Rehearse on isolated copies with synthetic scans, a test destination and a
spare address. Keep the production inbox and scanner out of the rehearsal.

1. Pause scanning and wait for open writes to finish. Record the current image
   versions, volume mappings and receiver IP assignment. Check that the previous
   images, configuration and a verified pre-upgrade [backup](#backup) are available.
2. Stop the receiver, then the worker. Save a **second**, separate backup of the
   candidate, including its ledger and any new arrivals. Keep both backups intact.
3. Restore the pre-upgrade set into fresh volumes. Never point an older uploader
   at a migrated database. Keep both workers stopped while comparing the two
   inboxes, ledgers and Drive downloads by SHA-256. A name can be reused.
4. Hold new or uncertain files outside both inboxes. A retained file may already
   be in Drive. A pending file in the old snapshot may have reached Drive since
   the snapshot. Set those copies aside before restarting. If an old retry could
   replay a confirmed or uncertain delivery, keep the worker stopped until the
   queue is reconciled. Record each decision and recover only verified missing
   content, using a distinct name if necessary.
5. Check that the candidate has released the receiver address before assigning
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
