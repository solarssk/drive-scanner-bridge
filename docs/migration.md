# Migration and rollback

**In short:** replace the two-container 0.1.7 stack only after a successful rehearsal on copied volumes.

| Before starting | Confirm |
|---|---|
| Backup | An isolated copy of the inbox, SQLite state and old stack is restorable. |
| Access | The new receiver accepts the printer; a second client cannot use it. |
| Destination | A disposable folder is available for synthetic scans. |
| Recovery | The old image and Samba configuration are available. |

## Contents

[Upgrade](#update-to-a-new-release) · [Rollback](#roll-back) · [Backup](deployment.md#backup)

## Update to a new release

For a rehearsal, restore isolated copies of both volumes and use a spare address.
Keep the original project and secrets available for rollback.

The cutover uses the same scanner address and preserves the two data volumes. Only one receiver owns the address at a time.

```mermaid
flowchart TD
    O["0.1.7 · Samba + uploader"] --> B["Stop both and back up"]
    B --> N["1.0.0 · one receiver"]
    N --> V{"Control scan passes?"}
    V -->|"Yes"| A["Keep new stack"]
    V -->|"No"| R["Reconcile scans and restore"]
```

1. Pause scanning. Check open writes, pending jobs and the actual mounts. Save the old Compose
   file, stack settings and exact image versions. In the **old** project stop `smb1`, then
   `drive-uploader`. [Back up the stopped stack](deployment.md#backup).
2. Keep the existing project name and volume mappings for an in-place migration.
   For a copy, map only the restored volumes. Check that no other worker owns them.
   Confirm that the old receiver released its address.
3. Follow [image and password setup](deployment.md#choose-an-install-path). Move the share password out of
   `SMB_PRT01_PASSWORD` and into its file. If it matched the DSM password, choose a different
   scanner password and update the printer profile, or explicitly enable the
   [legacy credential exception](security.md#secrets-and-credentials). Keep the old settings in the encrypted backup.
4. Replace the stack definition. In Compose, run the [preflight](deployment.md#install-with-docker-compose)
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
   images, configuration and a verified pre-upgrade [backup](deployment.md#backup) are available.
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

## Acceptance

- Verify the original queue, a new scan and its remote digest.
- Stop after any unexpected result. Keep both backups and the previous images.
- Never run two upload workers against the same inbox or state database.

---

[All guides](README.md) · [Back to top](#migration-and-rollback)
