# Access control policy (DRAFT 0.1)

## Rules

1. **Least privilege.** Each person gets the lowest role that lets them do their job.

   | Role | Can |
   |---|---|
   | coder | read, code, review encounters, edit flows |
   | auditor | read only |
   | supervisor | read, review |
   | tenant_admin | administer one tenant, approve its users |
   | platform_admin | administer the platform, assign roles |

   (`ml/codingict/users.py`)
2. **Sign-in.** Only through Google or Microsoft accounts. New users wait for an admin's approval (`/auth/*`).
   MFA must be enforced in the identity provider for every workforce account. *Gap: not yet enforced or checked by
   CodingICT.*
3. **Authorisation comes from the sign-in and verified membership only,** never from text in a request or a
   document (`intelligence/context.py`, `memberships.py`).
4. **Tenants are isolated.** A user sees only their tenant's data (`tenant.py`, row-level security in PostgreSQL).
5. **Separation of duties.** Money is approved or settled by someone other than the requester. A model is promoted
   by someone other than its nominator. Organisations are verified by someone other than their creator. Hospital
   staff cannot approve or pay.
6. **Service accounts** get tokens shown once and stored only as hashes (`orgs.py`).
7. **Every read of patient data is recorded** (`access_log.py`, `GET /audit/access`).
8. **Access reviews:** tenant admins review their users and roles every quarter; leavers are removed the same day.
   *Gap: no review has been run; no leaver process yet.*
9. **Production secrets** live only in the hosting provider's secret settings, never in the repository (secret scan
   in CI).
