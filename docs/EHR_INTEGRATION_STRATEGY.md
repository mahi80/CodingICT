# EHR integration strategy

Priority 3 of the addendum: real-world integrations. This document covers how CodingICT gets notes and context in, and
how it puts codes and claims back, for each interface type. No EHR has been connected yet, and nothing here claims
live interoperability. An adapter that exists in code is not an integration until it has passed against a real system.

## Principles

- **One inbound contract.** Every source becomes the same internal encounter: note text with pages and provenance,
  patient and encounter identifiers, provider, date of service, payer and coverage. It is linked to a canonical case
  (`case_registry.py`). Adapters translate; they never code.
- **Write back through the EHR's own billing path**, never around it, so the EHR stays the system of record.
- **Every outbound message goes through the outbox** (`outbox/`): durable row, signed request, idempotency key,
  retries, dead letter for a person.
- **No credential or PHI in the public repo or the demo deployment.**
- **RPA only as a controlled last resort**, where a customer's system offers no interface. Each bot is scoped to read
  or write named screens, is recorded, and is disabled when an API becomes available.

## Interface inventory

| Interface | Direction | Existing code | Maturity | Missing | Acceptance criteria | Tests |
|---|---|---|---|---|---|---|
| File upload (PDF, DOCX, TXT, images, OCR) | In | `intake.py`, `ingest/` (classification, layout, OCR, versioned extractions) | L3 | Real-world scan quality study | Field accuracy measured on partner documents | `test_intake.py`, `test_ingest*.py`, `test_extractions.py` |
| Batch CSV | In | `intake.py` `parse_csv`, dataset upload | L3 | Scheduled drop, SFTP pickup | Nightly batch of N notes processed with a reconciliation report | `test_intake.py` |
| SAS datasets and programs | In | `sas_connector.py` | L2 | Customer validation | Matches the customer's own extract | `test_sas_connector.py` |
| REST API | In/out | `api.py` and routers; `/encounters`, `/intelligence/*`, `/rcm/*`, `/tpa/*`. For another system: one door with two addresses, `POST /inbound/documents` (messages) and `POST /inbound/files` (scans and files), with a key per sending system and a rate limit per key (`integrations.py`, `inbound_api.py`); everything else is reached only by a signed-in person | L3 for people; L2 for systems (door tested on synthetic messages and files, no customer system connected) | Public API versioning, keys for reading results back, OpenAPI published per version | Contract tests per version; breaking change needs a new version | `API_CONTRACTS.md`, router tests |
| FHIR R4 out (claim) | Out | `claimout.py` `to_fhir`; `rcm/fhir.py` transaction Bundle; `rcm/adapters.py` `FhirEhrAdapter` | L2 | Real EHR sandbox; US Core profile validation; auth | Bundle accepted by a target EHR's sandbox; profile validation passes | `test_rcm.py` (bundle and queue) |
| FHIR R4 in (DocumentReference, Composition, DiagnosticReport, Encounter, Coverage) | In | `interop/fhir_in.py`; `POST /interop/read`, `/interop/code` | L2 (parser on synthetic samples; no client) | Client, SMART Backend Services auth, Bulk Data export; fetching URL-only attachments | Pull a day's encounters from a sandbox and code them | `test_interop.py` |
| SMART on FHIR app launch | In/UI | None | L0 | Launch context, scopes | Launch from an EHR sandbox into the review screen with patient context | none |
| HL7 v2 (ADT, ORU, MDM^T02 documents, DFT out) | In/out | `interop/hl7v2.py` reads MDM T02/T04/T06/T08/T10 and ORU^R01 text OBX, PV1, TXA, OBR, IN1 | L2 (parser, and an interface engine can post the message over HTTPS with the system's key; the reply carries the outcome) | MLLP and HL7 ACK only through the relay script a hospital runs (`scripts/integration/mllp_relay.py`), not in the server; ADT context, DFT out | Receive MDM^T02 with a note and ADT context; return DFT charges; ACK/NAK handling | `test_interop.py` |
| C-CDA (CCD, Progress Note) | In | `interop/ccda.py`: section narratives or nonXMLBody, encounter date and class, payer; DTDs and entities refused (defusedxml) | L2 (parser on synthetic samples) | Run on the HL7 C-CDA example set; structured entries (problems, meds) as evidence | Parse sample C-CDAs from the HL7 example set; code from the progress-note section | `test_interop.py` |
| X12 837P | Out | `rcm/x12.py` | L3 (own simulator only) | Clearinghouse conformance; 837I | See [US_SANDBOX_VALIDATION.md](US_SANDBOX_VALIDATION.md) | `test_rcm.py` |
| X12 999, 277CA, 835 | In | `rcm/responses.py`, `rcm/claims.py` `receive` (replay-safe) | L3 (own simulator) | Real clearinghouse variants | Same | `test_rcm.py` |
| X12 270/271, 276/277 | Out/in | `rcm/claims.py` `check_eligibility`, `status_inquiry` | L2 (simulator) | Real clearinghouse | Same | `test_rcm.py` |
| Signed webhooks | Out | `outbox/`; a coder sends a finished claim from its page, or the end-to-end run does; `scripts/integration/receive_claims.py` is a stand-in receiver that checks the signature | L3 | Customer endpoint registration UI; sending without a person is an owner decision | Exactly-once booking proved with a receiver that honours Idempotency-Key | `test_outbox.py` |
| NHCX (India) | In/out | None; `market.py` lists it as not built | L0 | Specification, participant registration | See [INDIA_TPA_VALIDATION.md](INDIA_TPA_VALIDATION.md) | none |
| Controlled RPA | In/out | None | L0 | Bot framework choice, credential vault, session recording, kill switch | One scoped bot, recorded, with a human approval for every write | none |

## Order of work (M13)

1. **FHIR R4 in, plus SMART Backend Services, against a public EHR sandbox.** Epic, Oracle Health and athenahealth all
   offer developer sandboxes. Pick the one a design partner uses. This gives notes, encounters and coverage without
   PHI in the sandbox.
2. **HL7 v2 MDM^T02 and ADT in, DFT out**, through an interface-engine feed (Mirth/NextGen Connect or the partner's
   engine). Many hospitals deliver notes this way.
3. **C-CDA parsing**, for document exchange and for practices without FHIR document access.
4. **FHIR write-back** of codes and claims, validated against the same sandbox.
5. **Clearinghouse** (paid; see US sandbox document).
6. **Controlled RPA** only for a named customer system with no interface.

## Per-capability record

| | |
|---|---|
| Existing code and integration path | Inbound: `intake.py` and `ingest/` produce note text, then `ws.submit` runs the flow, and `case_registry.attach_intake` links the case. Outbound: `claimout.py`, `rcm/fhir.py`, `rcm/x12.py`, delivered through `outbox/` or `rcm/adapters.py` |
| Maturity | L2 overall: files, API and outbound formats exist; no live EHR |
| Built 18 Dec 2026 | Readers for FHIR R4, HL7 v2 and C-CDA into one shape (`interop/`): note text, date of service, setting, payer, source ids. No demographics are copied, no URL is fetched, and inpatient or emergency documents go to a person. A payer name is matched exactly against the payer master's names and aliases (`customer_config`), then against the built-in payer ids; otherwise it is reported as not in the master |
| Also built 18 Dec 2026 | A way in for another system: `POST /inbound/documents` on the web service, opened by a key an admin makes per sending system (shown once, kept as a hash, revoked at once, one workspace, 60 messages a minute). The same bytes are coded once. The Connections page lists what arrived and the true state of every link. Since 19 Dec 2026 the same key also posts scans and files to `POST /inbound/files`: they get the checks and the filing of an upload on the Cases page and are not coded. Guide: [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) |
| Missing | FHIR client and SMART auth, an MLLP listener in the server (a relay script exists), DFT out, SMART launch, RPA, real sandboxes, a program reading queues (a key reads back its own messages) |
| Dependencies | A design partner's EHR and interface team; developer sandbox accounts (free for most vendors, but registration is the owner's); BAA before any PHI |
| Acceptance criteria (M13 exit) | One EHR sandbox round trip: notes in via FHIR or HL7, coded, reviewed, codes back via FHIR or DFT, with the EHR accepting the write. Plus one live pilot under a BAA |
| Tests | As listed per interface; new adapters each get parser and contract tests with public example messages |
| Production blockers | No partner EHR; PHI-capable hosting (M14) |
| Milestone | M13 |
