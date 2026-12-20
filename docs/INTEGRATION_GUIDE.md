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
| In | HL7 v2 over MLLP (TCP) | A relay the hospital runs in its own network (`scripts/integration/mllp_relay.py`): MLLP in, HTTPS out, an HL7 acknowledgement back | Built as a script; the server itself does not listen for MLLP. Tested on synthetic messages, with no hospital system |
| Out | What became of a message a system sent | `GET /inbound/messages` with the key it was sent with | Built: that key's own messages only. Reading a queue or anything else as a program is not built |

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
network; only the outgoing leg is HTTPS. Turn off following redirects in the sender, or give it the site's own
address: a client that follows a redirect can carry the key to the address it is sent to. The sample scripts do not
follow one.

What the reply means (the full table is in `docs/API_CONTRACTS.md`, section 10a):

- `200` with `status: "coded"`: read and coded. `encounter.status` says whether it was finalized or waits for a coder.
- `200` with `status: "route_to_person"`: received, but not coded (inpatient, emergency, or no note text).
- `200` with `duplicate: true`: these exact bytes came from this key before; the first answer is repeated.
- `401`: the key is missing, revoked, or not this server's. `422`: not a document this server reads. Do not resend.
- `409`, `429`, `500`, `503`: send it again later; `Retry-After` says when.

What a key can and cannot do:

- It can post documents to that address and files to the one below, and ask what became of the messages it sent
  itself ("Reading results back"). It cannot read anything else, approve, change a flow, or reach any other path.
- It belongs to one workspace. Documents it sends land there and nowhere else.
- Each document runs through the workspace's own coding flow, with the same checks and the same review queue as a note
  a person runs. The audit trail records the sending system as the actor.
- It is limited to 60 messages a minute (`INBOUND_PER_MINUTE`), and a workspace holds at most 20 keys in use.
- Revoking it on the Connections page stops it at once.

What is recorded: for each message, the key, the time, the size and SHA-256 of the body, the format, the message's own
identifier (for example MSH-10), and what happened. The note text is kept with its encounter, as for any note, not in
this log.

Send test messages only until the deployment is cleared for patient data. The demo deployment is not.

## Reading results back

The reply to a message says what happened when it arrived. A coder may approve or change the codes later. The system
that sent the message asks how it stands now, with the same key:

```
GET https://<your site>/inbound/messages                 the messages this key sent, newest first (?limit=1..100, ?before=<received>)
GET https://<your site>/inbound/messages/<id>            one message; <id> is the "id" of the reply when it was sent
Authorization: Bearer cik_...
```

`scripts/integration/read_results.py` does this with the Python standard library.

- **One message** answers with `status` (as on arrival), `encounter: {encounter_id, status, finalized}` as it is now,
  and, only once the claim is final, `claim: {icd10, em, source, finalized_at}`. Before that there is no `claim`:
  what was proposed on arrival is not a result. For a file, `cases` lists where it was filed.
- **A key reads its own messages.** Another key's message, or a person's note, answers `404`, exactly as an id that
  never existed does. The note text, the reviewer's words and patient details are never in the answer.
- Asking counts towards the same 60 a minute as sending. Ask every few minutes, not every second; there is no push.
- A message that failed when it arrived says so, with no detail: send it again. An admin sees what went wrong on the
  Connections page.
- When your system is first given a claim's codes, the workspace's read-access log records it under the key's name.
- Tested on synthetic messages only.

## Sending HL7 v2 over MLLP

A hospital system that cannot post over HTTPS, and has no interface engine to do it, sends through
`scripts/integration/mllp_relay.py`. The hospital runs it inside its own network, next to the sending system. It
listens for MLLP, posts each message to `/inbound/documents` with the hospital's key, and answers the sender with an
HL7 acknowledgement. It needs Python 3.8 or later and nothing else.

```
export CODINGICT_KEY='cik_...'
python3 scripts/integration/mllp_relay.py https://<your site>                                        # this machine only, port 2575
python3 scripts/integration/mllp_relay.py https://<your site> --listen 10.1.2.3:2575 --allow 10.1.2.40
python3 scripts/integration/mllp_relay.py --send note.hl7 --to 127.0.0.1:2575                        # try it, as a sender would
```

At the start it tests the key against the server without sending a message, and stops if the key is refused.

| MSA-1 | What it means | What the sender does |
|---|---|---|
| `AA` | The server has the message. MSA-3 says `coded`, or `not coded:` and the reason (an inpatient or emergency note, or no note text) | Nothing. Do not send it again. A message that was not coded needs a person: it is listed on the Connections page with the reason, and it is not in any coder's queue |
| `AR` | The message was refused for what it is: not MDM T02/T04/T06/T08/T10 or ORU R01, not HL7 v2, or over 2 MB | Do not send it again; the answer will be the same |
| `AE` | Not delivered this time: the server is busy or unreachable, or the key was refused | Send it again later, the same bytes. It is only ever coded once |

Before pointing a feed at it:

- **Send only the message types above.** Every other type (ADT, for example) is answered `AR`, and some sending
  systems stop their queue at a refused message.
- **A message sent again must be the same bytes.** The server recognises a repeat by its bytes. A sender that builds
  the message anew for each attempt, with a new time or control id, gets it coded again.
- **Set the sender's wait for an acknowledgement to a minute or more.** The server codes the note before it answers.
- **MLLP has no password and no encryption.** Between the sender and the relay the message travels as on any MLLP
  link. Run the relay on the sender's own machine (the default listens on that machine only), or on the same
  protected network, and name the machines that may send with `--allow`; the relay does not start on a network
  address without it. TLS on the MLLP side is not built. From the relay to the server it is HTTPS.
- **The relay keeps nothing.** A message is in memory until the server answers. The log has one line a message: time,
  sender's address, control id (MSH-10), size, answer. It never has the message or a reason that could quote it.
- **Keep it running** with the machine's service manager, with the key in a file only that service's user can read.
  Stopping it while a message is on its way is safe: the sender gets no acknowledgement and sends again.
- Acknowledgements are in HL7's original mode only. Batches (FHS/BHS) are not read. `--idle` (300 seconds) is how
  long a silent connection stays open, `--connections` (8) how many senders at once, and an outgoing proxy is taken
  from `HTTPS_PROXY`.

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

The server reads only a few files at the same time (two unless the operator has set another number), counting
people's uploads and files from every system together. A file that arrives while those places are taken waits its
turn, so the answer can take longer than the reading itself: give the request a generous timeout (the sample script
waits 300 seconds). The same file sent again while it is being read gets `409` and a `Retry-After`, as a document
does.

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
