# Data retention and disposal policy (DRAFT 0.1)

The defaults below are what the code enforces today. A customer's contract may set different periods; they are
configured per deployment.

| Data | Default | Where enforced |
|---|---|---|
| Uploaded originals | 365 days | `privacy.py purge` (`DEFAULT_RETENTION_DAYS`) |
| Training jobs | 30 days | same |
| End-to-end runs | 30 days | same |
| Uploaded datasets | 180 days | same |
| Document readings (extractions) | Kept until `CODINGICT_EXTRACTION_RETENTION_DAYS` is set; erasure on request with a tombstone | `ingest/extractions.py` |
| Encounters, claims, event logs | Life of the contract plus the customer's legal hold. US: HIPAA documentation 6 years; payer contracts often longer | Not purged automatically |
| Audit, access, assurance and alert logs | At least 6 years (HIPAA documentation retention); never edited | Hash-chained; not purged |
| Backups | Encrypted (age); kept per the backup schedule; destroyed with the key when expired | `scripts/state_backup.sh` |

**Disposal:**
- Run the purge with `--confirm` on schedule.
- On contract end, export the customer's data if they ask, then delete the tenant's folder and schema, and record
  the deletion.
- Deleting an encrypted backup's key makes that backup unreadable.

**Gaps:** purge not scheduled; no record of deletions yet; logs have no automated archive.
