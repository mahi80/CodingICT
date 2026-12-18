# Information security policy (DRAFT 0.1)

**Owner:** the company's security lead (until appointed: the founder). **Applies to:** everyone with access to
CodingICT systems, code or data, and every subprocessor.

## Commitments

1. Patient and customer data is used only to provide the service the customer contracted for.
2. Real patient data (PHI) is handled only in environments that meet the HIPAA blockers in
   [../ENTERPRISE_COMPLIANCE_ROADMAP.md](../ENTERPRISE_COMPLIANCE_ROADMAP.md). The public demo uses synthetic data only.
3. The AI never approves, pays, submits or denies on its own; a person with the right role does
   ([../SECURITY_AND_GOVERNANCE.md](../SECURITY_AND_GOVERNANCE.md)).
4. Every security-relevant action is attributable to a person or service account and recorded.
5. Risks are assessed at least yearly and on major change ([hipaa-risk-analysis.md](hipaa-risk-analysis.md)).

## Roles

| Role | Responsibility |
|---|---|
| Security lead | Owns these policies, the risk register, incident response, vendor reviews |
| Engineering | Builds and operates the controls; follows change management |
| Platform admin | Approves users and roles, verifies organisations, restores paused automation |
| Everyone | Completes security training on joining and yearly; reports incidents at once |

## Controls in place (evidence)

Startup identity guard, sign-in approval and roles, tenant isolation with PostgreSQL row-level security, access
log of patient-record reads, PHI-safe logging, encrypted backups, signed model artifacts with two-person promotion,
Intelligence Assurance, alerting, CI with tests, dependency and secret scanning, branch protection. See
[../ENTERPRISE_COMPLIANCE_ROADMAP.md](../ENTERPRISE_COMPLIANCE_ROADMAP.md) for files and tests.

## Gaps

Security lead not appointed; workforce training not in place; no yearly policy review yet.
