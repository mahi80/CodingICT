# Business continuity and disaster recovery policy (DRAFT 0.1)

## Targets (proposed; the owner sets them in contracts)

| Service | RPO (data loss) | RTO (time to restore) |
|---|---|---|
| Pilot | 24 hours | 8 hours |
| Production | 1 hour | 4 hours |

## How

1. **Backups.** `scripts/state_backup.sh` covers the artifacts and the database. With `BACKUP_ENCRYPT=required`
   every backup is age-encrypted, and backups are stored outside the hosting provider. The database can be backed up
   with the application's own login, which is the only one some managed databases give (see the runbook, section 5).
   *Gap: not yet scheduled; no off-platform store chosen.*
2. **Restore drill.** `scripts/backup_restore_drill.sh` runs every quarter and after major changes, and the result
   is recorded. It covers tamper rejection, encrypted restore, wrong-key refusal and, with a throwaway database, the
   database restore. *Last run with the database leg: 19 Dec 2026, on a development machine with synthetic data.
   Gap: no drill on the production host yet, and no restore time measured against the targets above.*
3. **Rebuild.** Code and models are in git. A new host is built from the repository and `render.yaml` (or the
   Azure/Kubernetes steps in the runbook), then the latest backup is restored.
4. **Dependencies.**
   - If the LLM provider is unavailable, the router keeps claims for a person; nothing auto-codes without its check.
   - If the clearinghouse is down, the outbox holds messages and retries.
   - If the alert channel is down, alerts stay in the log.
5. **People.** Two people must be able to deploy and restore. *Gap: currently one.*

## Gaps

- No multi-region or standby.
- No schedule for backups or drills.
- One operator.
