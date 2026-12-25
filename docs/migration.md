# Upgrade and rollback

**In short:** update the single-container bridge without losing scans or replaying confirmed deliveries.

| Before starting | Confirm |
|---|---|
| Backup | The inbox, SQLite state and stack definition can be restored. |
| Access | The receiver has a reserved address and the printer has a fixed source IP. |
| Destination | A disposable folder is available for a synthetic scan. |
| Recovery | The previous image and configuration are available. |

## Contents

[Upgrade](#update-to-a-new-release) · [Rollback](#roll-back) · [Backup](deployment.md#backup)

## Update to a new release

1. Pause scanning. Wait for writes to finish and inspect the queue. Record the current image, settings, network and volume mappings.
2. Stop `drive-uploader`. [Back up the stopped installation](deployment.md#backup).
3. Use the matching Compose file and exact image tag from the [release notes](https://github.com/solarssk/drive-scanner-bridge/releases). Preserve both data volumes and the receiver address.
4. Check the mounts and run the [preflight](deployment.md#install-with-docker-compose). Start the updated stack with Compose or Portainer. Only one receiver may own the address.
5. [Verify Drive access](deployment.md#check-that-it-works) and send a control scan. Compare the delivered file by digest. Keep the backup until the queue and delivery are verified.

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
| Compose | Run `docker compose stop drive-uploader`, restore the saved definition and settings, verify mounts and address, then run `docker compose up -d`. Never use `down -v`. |
| Portainer | Stop the stack, restore the saved definition and settings with restored volumes, then update the stack. |

## Acceptance

- Verify the original queue, a new scan and its remote digest.
- Stop after any unexpected result. Keep both backups and the previous images.
- Never run two upload workers against the same inbox or state database.

---

[All guides](README.md) · [Back to top](#upgrade-and-rollback)
