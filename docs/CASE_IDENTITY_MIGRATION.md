# Case identity migration

One canonical case id now ties together a patient episode's records: the encounter, the claims made from it and their
corrections. This page says what is linked today, what is not yet, and how existing data gets its case.

## What a case is

A case is one episode of care in one market: the market and country, payer, product (plan or policy), service date,
care setting, the organisation that provided the care, and an optional patient reference (a member or hospital id, not
a name). The typed model is `ml/codingict/case_schema.py`. The store is `ml/codingict/case_registry.py`, one per tenant,
kept in the tenant's own folder (`case_registry.sqlite`, or the shared PostgreSQL database when `DATABASE_URL` is set).

Each record belongs to at most one case. A case may hold several records of one kind (a claim and its corrected
claim). Every creation and link is an event; nothing is deleted.

The organisation on a case is a reference, not an identity. When a pre-authorisation comes from a verified hospital
account (a member of a verified hospital organisation, or its service account), the case names that organisation and
`metadata.organisation_verified` is true. When the TPA desk keys in a hospital's request, the typed name is recorded and
`metadata.organisation_verified` is false. A case link never grants
access to anything; access still comes from the signed-in user's tenant and role.

## What is linked

| Record | Linked when | How |
|---|---|---|
| US claim | Created (`POST /rcm/claims`) | To the case of its encounter when the claim was billed from one; else a new US case |
| Corrected US claim | Created (`POST /rcm/claims/{id}/corrected`) | To the case of the claim it replaces |
| India cashless claim | Pre-authorisation raised (`POST /tpa/claims`) | To the case of its encounter when given; else a new India case |
| Encounter | When it is coded (`POST /encounters`, end-to-end runs, the showcase), since 18 Dec 2026 | A new case in the workspace's market with the encounter's date of service and payer; organisation is the coding workspace, unverified; product and organisation listed in `metadata.pending`. With no market chosen it is left unlinked. A claim billed from it then joins this case |
| Follow-up encounter (provider's reply to a query) | When the reply is attached | To the case of the encounter it follows |
| Cases page file (`intake`) | Documents are filed on the Cases page | A new case in the organisation's chosen market, with payer, product and organisation recorded as unknown and listed in `metadata.pending`. With no market chosen the file is left unlinked |
| Outbox message | A finalized claim is queued for billing | To its encounter's case, when the encounter has one; no case is created for a hand-off |

A US claim and an India claim billed from the same encounter therefore share a case. If linking fails, the claim is
still made and its `case_id` is empty; the failure is logged.

## Not linked yet

| Record | Why | Next step |
|---|---|---|
| A Cases file and the encounter coded from it | No shared key yet: documents and encounters are created separately | Carry the Cases id when an encounter is started from a file |
| Reimbursement claims, appeals, letters, payments | They live inside the claim record, so they already follow it | None needed |
| Claim exports | Built on request and not stored | Link if exports become stored records |

## Endpoints

| Method and path | Who | What |
|---|---|---|
| `GET /case` | Any signed-in role | This tenant's cases, newest first |
| `GET /case/{case_id}` | Any signed-in role | The case, its links and its events |
| `GET /case/lookup?source=us_claim&source_id=...` | Any signed-in role | The case a record belongs to |
| `POST /case/{case_id}/link` | Coders and up | Link another record by hand |
| `POST /case/backfill` | Tenant admins | Give existing encounters, then existing claims, their case (safe to repeat) |

## Migrating existing data

1. Deploy. New claims get a case from then on.
2. As a tenant admin, call `POST /case/backfill` once per tenant. Encounters are linked first, oldest first, so a
   follow-up joins its original's case; then claims billed from an encounter join that encounter's case, and others
   get their own. Backfilled claim cases carry `metadata.backfilled = true`.
3. Run it again at any time; records that already have a case are skipped.

Nothing is rewritten in the claim stores, so rolling back is removing the registry file; the claims are untouched.
