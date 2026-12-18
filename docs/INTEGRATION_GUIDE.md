# Connecting other systems

How a hospital information system, an EHR or a billing system exchanges data with a CodingICT server. Everything here
is built and tested with synthetic messages. No customer system has been connected to the demo deployment; a system is
connected when its owner points it at the server.

The Connections page (`/admin/connections`, admins) shows the same things for a running server: what works there, what
waits for a setting, and what is not built.

## What goes in and out

| Direction | What | How | State |
|---|---|---|---|
| In | Clinical notes, discharge summaries, reports | HL7 v2 (MDM, ORU), FHIR R4 (Composition, DocumentReference, Bundle) or C-CDA, posted over HTTPS with the system's own key | Built |
| In | Scans and files (bills, discharge summaries, lab reports, identity documents) | PDF, image, Word or text, posted over HTTPS with the system's own key; or a person uploads them on the Cases page | Built |
| In (India) | Bank statement, to confirm payments | CSV pasted or uploaded on the cashless desk | Built |
| In (US) | 999, 277CA, 835, 271, 277 | Read from a labelled sandbox | Reading is built; no real clearinghouse adapter |
| Out | A finished claim | HTTPS POST of JSON to your billing system, signed, tried again if the receiver is down | Built; a person sends each claim |
| Out | Claim files | FHIR R4 Claim, X12 837P segments (US), downloaded from the claim | Built |
| Out (US) | Coded claim written back to the EHR | FHIR R4 transaction Bundle to `EHR_FHIR_URL` | Built; needs the address |
| Out (India) | Payment instructions to a bank | none | Not built: finance pays and confirms with the bank reference |
| Both (India) | NHCX claim exchange, ABHA | NHCX FHIR profiles | Not built |
| In | HL7 v2 over MLLP (TCP) | none | Not built: an interface engine forwards the message over HTTPS |
| In | A program reading results or queues | none | Not built: results come back in the reply and as signed claims |

## Sending documents in

1. An admin opens **Connections**, names the sending system ("Sunrise HIS (Mirth)") and presses **Make a key**. The
   key is shown once. Only its SHA-256 is kept, so nobody can read it back later; if it is lost, revoke it and make
   another.
2. The key goes to the owner of the sending system, over a channel fit for a password.
3. The system posts each document:

```
POST https://<your site>/inbound/documents
Authorization: Bearer cik_...
Content-Type: application/octet-stream

<the HL7 v2 message, FHIR resource or C-CDA document, exactly as it is>
```

`scripts/integration/send_document.py` does exactly this with the Python standard library, and is the thing to copy:

```
export CODINGICT_KEY='cik_...'
python3 scripts/integration/send_document.py https://<your site> data/demo/interop/in_opd_note_hl7v2.hl7
```

In an interface engine (Mirth Connect, Rhapsody, Cloverleaf, Iguana) this is an HTTP sender: method POST, the address
above, the `Authorization` header, and the message as the body. The engine keeps listening on MLLP inside the hospital
network; only the outgoing leg is HTTPS.

What the reply means (the full table is in `docs/API_CONTRACTS.md`, section 10a):

- `200` with `status: "coded"`: read and coded. `encounter.status` says whether it was finalized or waits for a coder.
- `200` with `status: "route_to_person"`: received, but not coded (inpatient, emergency, or no note text).
- `200` with `duplicate: true`: these exact bytes came from this key before; the first answer is repeated.
- `401`: the key is missing, revoked, or not this server's. `422`: not a document this server reads. Do not resend.
- `409`, `429`, `500`, `503`: send it again later; `Retry-After` says when.

What a key can and cannot do:

- It can post documents to that address and files to the one below. It cannot read, approve, change a flow, or
  reach any other path.
- It belongs to one workspace. Documents it sends land there and nowhere else.
- Each document runs through the workspace's own coding flow, with the same checks and the same review queue as a note
  a person runs. The audit trail records the sending system as the actor.
- It is limited to 60 messages a minute (`INBOUND_PER_MINUTE`), and a workspace holds at most 20 keys in use.
- Revoking it on the Connections page stops it at once.

What is recorded: for each message, the key, the time, the size and SHA-256 of the body, the format, the message's own
identifier (for example MSH-10), and what happened. The note text is kept with its encounter, as for any note, not in
this log.

Send test messages only until the deployment is cleared for patient data. The demo deployment is not.

## Sending scans and files in

The same key sends files to a second address. A file is not coded. It is checked, read and filed with its patient,
exactly as when a person uploads it on the Cases page, and a person sees it there.

```
POST https://<your site>/inbound/files
Authorization: Bearer cik_...
X-File-Name: discharge-summary.pdf
Content-Type: application/octet-stream

<the file itself>
```

`scripts/integration/send_file.py` does exactly this with the Python standard library:

```
export CODINGICT_KEY='cik_...'
python3 scripts/integration/send_file.py https://<your site> discharge-summary.pdf
```

- **What may be sent:** PDF, PNG, JPEG, TIFF, Word (`.docx`) or plain text, up to 12 MB, one file per request. The
  type is taken from the content. A name whose ending disagrees with the content is refused.
- **The name** goes in `X-File-Name` and is optional. Percent-encode anything outside ASCII. Only the last part of a
  path is kept, at most 200 characters. It is shown to people and recorded; it is never used as a path.
- **What happens:** type and size checks, the malware scan when a scanner is configured (the reply says
  `malware_scan: "not_scanned"` when none is), the original kept unchanged, the text read (OCR for scans), the kind
  of document worked out, and the pages filed in the patient's case by hospital ID, ABHA number, or name and
  admission date. A scan that holds several patients is split by page.

What the reply means:

- `200` with `status: "filed"`: filed. `cases` lists the case of each part: `case_id`, `pages`, `matched_by`, and
  whether the case is `new`.
- `200` with `status: "route_to_person"`: filed, and a person must check it. `reasons` says why: the kind of document
  is unclear, the scan reads poorly, no name or ID was found, an ID matches but the name does not, the file holds
  several patients, or it is already in a case.
- `200` with `duplicate: true`: these exact bytes came from this key before; the first answer is repeated and nothing
  is filed twice. The bytes decide, not the name, and not which of the two addresses they were sent to.
- `422` with `status: "rejected"`: not taken, with the `reason`: a type that is not accepted, a name that disagrees
  with the content, a damaged or password-protected file, more than 30 pages, a Word file that unpacks to more than
  48 MB or holds more than 12 MB of text, a file the malware scan flagged, a document that was erased from the
  workspace, or a message (HL7 v2, FHIR, C-CDA) that belongs at the other address.
  Nothing is stored. Sending the same thing again gets the same answer; send the corrected file.
- `401`, `409`, `429`: as for documents. The limit of 60 a minute counts documents and files together. `413`: larger
  than 12 MB.
- `500`, `503` with `status: "failed"`: the server could not read it this time (no scan reader, reading ran out of
  time). Send it again later.

The reply never carries text from the file or the patient's name. What is recorded is the same as for a message,
with the file's name as its identifier and the cases it went to. The file itself is kept with its case, as for an
upload. File names often carry a patient's name or number, so the record of arrivals is patient data like the rest of
the workspace.

## Getting claims out

Set two things on the API service, then restart it:

- `BILLING_WEBHOOK_URL`: the https address of your billing system's receiver.
- `OUTBOX_SIGNING_SECRET`: a long random secret, shared with the receiver.

A coder opens a finished claim and presses **Send to the billing system**; the end-to-end run does the same. The claim
is queued once and sent by a worker. Claims are not sent by themselves.

What the receiver must do (`scripts/integration/receive_claims.py` is a working example, and a stand-in to test with):

- check `X-CodingICT-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<body>">` with the shared secret;
- refuse a timestamp more than five minutes off, and a signature it has already seen;
- treat `Idempotency-Key` as the claim's identity: the same key again is the same claim, to be kept once;
- answer 2xx only when the claim is safely kept. The server tries again on 408, 425, 429, 5xx and on no answer, with
  growing gaps, eight times; after that the message is set aside for a person, with an alert.

To try it on one machine:

```
export OUTBOX_SIGNING_SECRET='<a secret for this test>'
python3 scripts/integration/receive_claims.py 8787
# on the server: BILLING_WEBHOOK_URL=http://localhost:8787/claims and the same secret
```

## Trying it without a system

The Connections page has **Try a message here first**: synthetic HL7 v2 and FHIR messages for the workspace's market,
which a signed-in admin can read or code through the same readers. `data/demo/interop/` holds the same messages.
For files, upload one on the Cases page: a system's file goes through the same steps. `data/demo/bills/` and
`data/demo/showcase/scanned_bill.png` are synthetic files to try.
