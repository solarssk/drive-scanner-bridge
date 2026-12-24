# Deployment

**In short:** test the single-container build on an isolated network and verify delivery in Drive.
For the published version, use the [0.1.7 instructions](https://github.com/solarssk/drive-scanner-bridge/blob/0.1.7/docs/deployment.md).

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

> [!WARNING]
> This build requires NT1 extended security with NTLMv2. Test the printer before retiring Samba.
> Keep SMB1 disabled on DSM. Restrict the scanner network to the intended printer.

| Check | Expected result |
|---|---|
| Docker host | Docker Compose v2 or later and an external `smb1_network` reachable from the printer |
| Addresses | One free receiver IP on that network and a different, fixed source IP for the printer |
| Drive | A writable test Team Folder and an HTTPS origin reachable from the container with a trusted certificate |
| Storage | Writable inbox and state volumes for UID 1048, GID 100. Keep a verified [backup](#backup) before upgrading. |

## Choose an install path

Use the same checkout for the image and stack. Build on the target Docker engine.
Use a separate project, spare address and disposable destination for a rehearsal.

1. Copy [.env.example](../.env.example) to `.env` in a fresh checkout. Set `SMB1_STATIC_IP` (receiver),
   `SMB1_SCANNER_IP` (printer) and `SYNOLOGY_HOST` (DSM). Adjust the Drive user and folder if needed.
2. Create two different UTF-8 files under `secrets/`. Put one password per file.
   Use `smb1_password` for the scanner (no colon) and `synology_password` for DSM.
   Allow UID 1048 to read the files and traverse the directory. Restrict other users.
3. Build from the repository root and check the external network.

   ```bash
   docker build -t scanner-drive-bridge-receiver:local ./uploader
   docker network inspect smb1_network
   ```

If you are moving from 0.1.7, follow [the migration steps](#update-to-a-new-release) before starting.
For a fresh installation, choose one of the following methods.

## Install with Docker Compose

1. Check that the only service is `drive-uploader`. Run the offline check with the receiver address free.

   ```bash
   docker compose config --services
   docker compose run --rm --entrypoint python3 drive-uploader -m scanner_drive_bridge.smb1_server.preflight --deployment
   ```

2. Expect `Deployment settings valid.` before starting. This only checks local settings.

   ```bash
   docker compose up -d --wait
   docker compose logs --tail 50 drive-uploader
   ```

3. Look for `Scanner receiver listening`, Drive authentication and destination verification.
   A healthy container can still have an unreachable Drive account.

## Install with Portainer

1. In **Images**, verify that the target engine has `scanner-drive-bridge-receiver:local`.
   Keep automatic image pulling off for this unpublished build.
2. In **Stacks**, create a test stack with the contents of [docker-compose.yml](../docker-compose.yml).
   Set the three required values above and `PROJECT_DIR` to the absolute **host** directory containing
   `secrets/`. Keep passwords out of the web editor and stack environment.
3. Deploy. Verify one running service, two data volumes, the read-only secrets directory
   and the receiver IP on `smb1_network`. Check the service logs and [verify Drive](#check-that-it-works).

## Check that it works

Run the connectivity check before you trust the stack with real scans:

```bash
docker compose exec drive-uploader python3 -m scanner_drive_bridge.test_connection
```

The check signs in and reads the destination. On 0.1.7, check the folder
list and warnings even if the command exits successfully. Keep the output
private because it may contain folder names. In Portainer, run the same
Python command using the actual container name shown in Portainer.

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
| Password | The password in `secrets/smb1_password` |
| Protocol | SMB1 / NT1 with NTLMv2 extended security |

For a single path field, use `\\192.0.2.20\printshare` with your receiver address.
The Drive path `/team-folders/printer` belongs in the uploader settings.

## Update to a new release

For a rehearsal, restore isolated copies of both volumes and use a spare address.
Keep the original project and secrets available for rollback.

1. Pause scanning. Check open writes, pending jobs and the actual mounts. Save the old Compose
   file, stack settings and exact image versions. In the **old** project stop `smb1`, then
   `drive-uploader`. [Back up the stopped stack](#backup).
2. Keep the existing project name and volume mappings for an in-place migration.
   For a copy, map only the restored volumes. Check that no other worker owns them.
   Confirm that the old receiver released its address.
3. Follow [image and password setup](#choose-an-install-path). Move the share password out of
   `SMB_PRT01_PASSWORD` and into its file. If it matched the DSM password, choose a different
   scanner password and update the printer profile. Keep the old settings in the encrypted backup.
4. Replace the stack definition. In Compose, run the [preflight](#install-with-docker-compose)
   and start the service. In Portainer, update the existing stack with the new definition
   and check all mounts before deploying. Leave the old Samba service stopped.
5. Check the restored inbox and history. Keep any [unverified delivery](architecture.md#resolve-an-unverified-upload)
   for reconciliation. Verify a new scan by digest. Keep rollback data until acceptance.

For a published release use the matching Compose file and exact image tag from the
[release notes](https://github.com/solarssk/drive-scanner-bridge/releases).

## Roll back

Rehearse on isolated copies with synthetic scans, a test destination and a
spare address. Keep the production inbox and scanner out of the rehearsal.

1. **Record the current installation.** Pause scanning and wait for open writes to finish. Record the current image
   versions, volume mappings and receiver IP assignment. Check that the previous
   images, configuration and a verified pre-upgrade [backup](#backup) are available.
2. **Preserve new arrivals.** Stop the single service and wait for it to exit. Save a **second**, separate backup of the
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
| Portainer | Check the environment, stack and mounts in Containers. Stop the single service, or Samba then the uploader on 0.1.7. In Stacks, restore the saved definition and settings with the restored volumes. Check the network and image tags before **Update the stack**. Keep the old volumes. |

For a return to plain Samba, restore the original share mapping without an
uploader. Reconcile files first. Copying the entire inbox into the share can
duplicate deliveries or overwrite a different scan with the same name.

## Backup

Pause intake and wait for open writes. Run `docker compose stop drive-uploader` for the single service. On 0.1.7 [stop Samba first](#roll-back). Confirm all writers have stopped. Save these together under one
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
by itself. It has its own synthetic settings and exits without starting the worker.

1. Check that the project name `scanner-preflight`, the network name
   `scanner-preflight-lan` and subnet `192.0.2.0/24` are unused. Build the
   current checkout and create two synthetic files readable by UID 1048.

   ```bash
   docker build --target uploader -t scanner-drive-bridge-uploader:ci ./uploader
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
