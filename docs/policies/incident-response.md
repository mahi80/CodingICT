# Incident response policy (DRAFT 0.1)

## What counts as an incident

- Unauthorised access to, or disclosure of, customer or patient data.
- An altered audit, assurance or alert log (`integrity.*` alerts).
- A leaked credential.
- Ransomware or malware.
- An outage that breaks an agreed SLA.
- An AI decision that went out wrong because a control failed.

## Steps

1. **Detect and report.** Alerts (`ops_alerts.py`), an Intelligence Assurance finding, a user report, or a
   provider notice. Anyone who suspects an incident tells the security lead at once.
2. **Triage** within 1 hour of report: severity (S1 data exposure or integrity, S2 service down, S3 degraded,
   S4 suspicious); open an incident record.
3. **Contain.** Revoke tokens and sessions, rotate secrets (runbook section 2), pause automation (assurance
   controls), take affected services offline if needed. Preserve logs: copy the hash-chained logs before any change.
4. **Investigate.** Use the access log, the assurance log, encounter event logs, deploy history and provider logs.
   Establish what data, which tenants, and when.
5. **Notify.**
   - Customers under the agreed terms.
   - For PHI under HIPAA, the covered entity without unreasonable delay and no later than the contract says. The
     breach notification rule sets 60 days as the outer limit for covered entities.
   - Counsel decides on regulator and individual notification.
   - India: CERT-In reporting within 6 hours for reportable incidents; DPDP Act duties as counsel advises.
6. **Recover.** Restore from encrypted backups if needed (runbook section 5), then verify integrity.
7. **Learn.** A written review within 5 working days, with actions tracked to closure.

**Gaps:** no incident record template or tool yet; contact list and counsel not named; no tabletop exercise held.
