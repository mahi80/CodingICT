# Security and governance

The plan asks for this document by name. The content lives in these documents:

- [SECURITY_AND_DATA_PROTECTION.md](SECURITY_AND_DATA_PROTECTION.md): sign-in, tokens, tenant isolation, data retention, extraction erasure.
- [CASE_IDENTITY_MIGRATION.md](CASE_IDENTITY_MIGRATION.md): canonical case identity and tenant scoping.
- [INTELLIGENCE_ARCHITECTURE.md](INTELLIGENCE_ARCHITECTURE.md): tool permissions, approval for commit tools, verifier rules, traces.

- [policies/](policies/README.md): draft security policies (information security, access control, change
  management, incident response, vendors, retention, continuity) and the first-pass HIPAA risk analysis, awaiting
  the owner's approval.

Governance rules that hold across the product:

- The AI never approves, pays or submits on its own. A tool with side effect `commit` needs an idempotency key and approval from someone other than the requester.
- Money in India TPA flows is approved or settled by a person, never the requester, within an approval limit. Hospital staff cannot approve, deny, settle or instruct payment.
- A US write-off is asked for by one signed-in person and approved by another. The approver is whoever makes the approval call, not a name typed by the requester.
- Policy rules need an author, a reviewer and an approver; each is the signed-in admin who made that call. A name sent in the request cannot stand in for another person.
- The Intelligence Assurance log is append-only and hash-chained. On PostgreSQL it can be kept behind database roles: the application's login reads it and cannot change it, and the server is asked to confirm that (QA audit page). This is off by default; the default is a file the application process could write.
- Customer setup records (providers, payers, coding conventions) follow the same rule, and a published record never changes. A convention or an assurance pause holds a claim on every coding flow, whatever steps the flow has.
- Production refuses to start without `BACKEND_TOKEN` or with `AUTH_DISABLED=1`.
- Only synthetic data may go to OpenRouter.
