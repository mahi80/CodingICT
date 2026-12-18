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
| In | Scans and files (bills, lab reports, identity documents) | A person uploads them on the Cases page | Built for people; a system cannot post files yet |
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

- It can post documents to that one address. It cannot read, approve, change a flow, or reach any other path.
- It belongs to one workspace. Documents it sends land there and nowhere else.
- Each document runs through the workspace's own coding flow, with the same checks and the same review queue as a note
  a person runs. The audit trail records the sending system as the actor.
- It is limited to 60 messages a minute (`INBOUND_PER_MINUTE`), and a workspace holds at most 20 keys in use.
- Revoking it on the Connections page stops it at once.

What is recorded: for each message, the key, the time, the size and SHA-256 of the body, the format, the message's own
identifier (for example MSH-10), and what happened. The note text is kept with its encounter, as for any note, not in
this log.

Send test messages only until the deployment is cleared for patient data. The demo deployment is not.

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
