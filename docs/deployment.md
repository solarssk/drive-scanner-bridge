# Deployment

**In short:** deploy the 1.0 single-container image and verify delivery in Drive.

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
> This build requires NT1 with NTLMv2. Check scanner compatibility before deployment.
> Keep SMB1 disabled on DSM. Restrict the scanner network to the intended printer.

| Check | Expected result |
|---|---|
| Docker host | Docker Compose v2 or later and an external `smb1_network` reachable from the printer |
| Addresses | One free receiver IP on that network and a different, fixed source IP for the printer |
| Drive | A writable test Team Folder and an HTTPS origin reachable from the container with a trusted certificate |
| Storage | Writable inbox and state volumes for UID 1048, GID 100. Keep a verified [backup](#backup) before upgrading. |

> [!NOTE]
> On a Synology NAS with an older Linux kernel, the non-root receiver may fail to bind TCP 139 or 445 even with `NET_BIND_SERVICE`. Prefer the default non-root setup when it works. If binding fails and the kernel has no `net.ipv4.ip_unprivileged_port_start` setting, a deployment-specific alternative is `user: "0:100"` with only `NET_BIND_SERVICE`, `cap_drop: [ALL]`, `no-new-privileges` and a read-only container filesystem. Restrict its writable mounts to the bridge inbox and state, and make the password file readable only by the container user. This runs as root inside the container; never use privileged mode or enable SMB1 on DSM.

## Choose an install path

Use the Compose file and exact image tag from the same [release](https://github.com/solarssk/drive-scanner-bridge/releases).
Use a separate project, spare address and disposable destination for a rehearsal.

1. Copy [.env.example](../.env.example) to `.env` in a fresh checkout. Set `SMB1_STATIC_IP` (receiver),
   `SMB1_SCANNER_IP` (printer) and `SYNOLOGY_HOST` (DSM). Adjust the Drive user and folder if needed.
2. Create two UTF-8 files under `secrets/`, with different passwords by default. Put one password per file.
   Use `smb1_password` for the scanner (no colon) and `synology_password` for DSM.
   Allow UID 1048 to read the files and traverse the directory. Restrict other users.
3. Pull the published image from the repository root and check the external network.

   ```bash
   docker compose pull
   docker network inspect smb1_network
   ```

Choose one of the following installation methods.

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

1. In **Images**, pull `ghcr.io/solarssk/drive-scanner-bridge:1.0.0` for the target engine.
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

The check signs in and reads the destination. Keep the output private. In Portainer, use the same Python module from the [container console](troubleshooting.md#there-is-no-shell-in-the-container).

If you see a login or folder error, [diagnose it](troubleshooting.md#symptoms)
before scanning.

<details>
<summary>Optional write test in a disposable Team Folder</summary>

Use a disposable destination for the optional write check. Replace the example
path with a test folder you control. The check uploads one uniquely named file, verifies its identity and requests removal. It waits for the Drive cleanup task and checks the folder again. This can move the probe to the NAS recycle bin. If it exits with an error, inspect the test folder before retrying.

```bash
docker compose exec -e SYNOLOGY_DESTINATION=/team-folders/printer/bridge-test \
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
| Protocol | SMB1 / NT1 with NTLMv2 (extended or classic setup) |

For a single path field, use `\\192.0.2.20\printshare` with your receiver address.
The Drive path `/team-folders/printer` belongs in the uploader settings. For Canon MAXIFY, see [multipart settings](compatibility.md#canon-maxify-setup).

## Update to a new release

Follow the [migration guide](migration.md#update-to-a-new-release). Preserve both named volumes,
the previous stack definition and exact image versions. Stop the current receiver before starting its replacement.

## Roll back

Follow the [rollback guide](migration.md#roll-back). Restore the old database from a consistent
backup, reconcile deliveries and use fresh volumes. Never run the older binary on an upgraded ledger.

## Backup

Pause intake and wait for open writes. Run `docker compose stop drive-uploader`. Confirm all writers have stopped. Save these together under one
backup ID with restricted access.

- The entire `scanner_incoming` volume, including hidden files.
- The complete stopped `uploader_state` volume, including any SQLite WAL and
  sidecar files. Copying only the database can miss committed work.
- The stack definition, pinned image versions, network settings,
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
