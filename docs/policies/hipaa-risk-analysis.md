# HIPAA security risk analysis (TEMPLATE, first pass, 18 Dec 2026)

Required by 45 CFR 164.308(a)(1)(ii)(A) before handling ePHI, and again on major change. This first pass is filled
from what is known about the system. It must be reviewed and completed by the security lead, with the hosting and
customer details, before any real patient data. Likelihood and impact: 1 (low) to 3 (high); risk = L × I.

## Scope

Where ePHI would be created, received, kept or sent:
- notes, scans and extractions;
- encounters and codes;
- claims (US 837/835, India TPA);
- feedback used for learning;
- backups;
- logs (designed to exclude note text);
- outbound billing messages.

## Threats and vulnerabilities

| # | Threat | Vulnerability | Existing controls | L | I | Risk | Treatment |
|---|---|---|---|---|---|---|---|
| 1 | Hosting provider exposure | No BAA with host; no encryption at rest confirmed | Tenant isolation, access log | 2 | 3 | 6 | Move to BAA-covered hosting with encryption at rest |
| 2 | PHI sent to an LLM provider without a BAA | LLM second opinion and planner use OpenRouter | Demo uses synthetic data; planner sends codes only | 3 | 3 | 9 | BAA-covered LLM, or self-hosted model, before PHI; block external LLM when a PHI flag is set |
| 3 | Account takeover | MFA not enforced by CodingICT | Admin approval of new users, roles | 2 | 3 | 6 | Enforce MFA at the IdP; check `amr` claims at sign-in |
| 4 | Insider misuse | Broad roles in a small team | Access log of reads, separation of duties | 2 | 3 | 6 | Quarterly access reviews; alert on unusual read volume |
| 5 | Lost or stolen backup | — | age encryption, refuse-plaintext switch | 1 | 3 | 3 | Off-platform store with access control; key custody procedure |
| 6 | Tampering with audit evidence | — | Hash-chained logs, integrity alerts | 1 | 3 | 3 | Ship logs to write-once storage |
| 7 | Wrong code billed automatically | Model error | Router gate, verifier, Intelligence Assurance, QA | 2 | 2 | 4 | Clinical validation (M11) before autonomy on real data |
| 8 | Vulnerable dependency | — | Dependency audit in CI | 1 | 2 | 2 | Keep; add container scanning |
| 9 | Credential leak in code | Public repository | Secret scan over full history in CI | 1 | 3 | 3 | Keep; rotate on any finding |
| 10 | Data loss | Single region; backups not scheduled | Backup scripts, drill | 2 | 2 | 4 | Schedule backups and drills; standby |
| 11 | Prompt injection through documents | — | Document text never sets intent or authority; tool allow-list | 1 | 2 | 2 | Keep; add red-team tests |

## Decision

Not ready for ePHI. The blockers are risks 1, 2 and 3, and the HIPAA items in
[../ENTERPRISE_COMPLIANCE_ROADMAP.md](../ENTERPRISE_COMPLIANCE_ROADMAP.md).

Reviewed by: ______  Date: ______
