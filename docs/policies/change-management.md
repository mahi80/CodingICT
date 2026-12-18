# Change management policy (DRAFT 0.1)

1. Every change to code, configuration-as-code or documentation goes through a pull request into the default
   branch.
2. **Branch protection** (on since 18 Dec 2026) requires six passing checks before merge, with no bypass for admins
   and no force pushes or deletion:
   - tests on SQLite and PostgreSQL;
   - web type-check and build;
   - a browser smoke test;
   - dependency audit;
   - secret scan.
3. Commits are authored by the named engineer; automated assistants do not author commits.
4. A pull request says what changed, why, and how it was tested. Behaviour changes need tests.
5. Deploys are manual and logged by the hosting provider. After each deploy the live checks in
   [../OPERATIONS_RUNBOOK.md](../OPERATIONS_RUNBOOK.md) are run.
6. Model releases follow the governed release process: shadow comparison, nomination, approval by a second admin,
   ledger with fingerprints, and rollback (`releases.py`).
7. Rule and policy content follows the registry lifecycle: draft, review, approve, effective dates; published
   versions are immutable.
8. **Emergency changes** may be merged with the minimum checks only by the security lead, and get a retrospective
   pull request within two working days.

**Gap:** required code review by a second person. It needs a second engineer; until then, pull requests are
self-reviewed and fully tested.
