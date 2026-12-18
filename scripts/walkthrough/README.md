# The walkthrough videos

Two films play side by side on the welcome page, one per market:

- `web/public/walkthrough.mp4`: India (v7, 18 Dec 2026, 1 min 54 s)
- `web/public/walkthrough-us.mp4`: United States (v7, 18 Dec 2026, 1 min 58 s)

Each is a screen recording of the app itself, filmed in one take, not an animation. Both end with the same three
questions to ask of any tool that codes charts without people, each answered on a screen of this app. The films make
no accuracy claim and compare with no named product: there is no evidence on the same independently adjudicated cases
to compare with.

| India | United States |
|---|---|
| Cases: documents filed with the right patient, Hindi included | Build a flow and test it on the canvas |
| Bill and policy: every deduction worked out | Run a note: codes linked to their evidence |
| Cashless claims: IRDAI limits, eligibility, payment | US claims: the 837P, answers, a denial and its appeal |
| Your systems: the hospital's system sends a note with its own key | Your systems: the practice's EHR sends a note with its own key |
| A coder approves; the claim goes to the billing system, signed | The same |
| Checks: blind QA sample, auto-coded claims checked again | The same |
| Three questions: can you see why, who decides, can you change the rules | The same |

## What they are filmed against

- A production build of the web app (`next build`, `next start -p 3100`, `AUTH_DISABLED=1`).
- The backend on port 8000 with an empty, throw-away `CODINGICT_ARTIFACTS` and the market set, filled by `seed7.py`.
  Every note, bill, patient, hospital, insurer, system and person in it is fictional.
- The same coding flows the live demo has. `demo_flow.json` is the demo's "Autonomous coding with review" flow; the
  showcase adds its own copy with the AI second-opinion step, as it does on the demo.
- A stand-in billing system on the same machine, `scripts/integration/receive_claims.py`, which checks the signature
  of every claim it is sent. The signing secret is made for the run and written nowhere.

`prepare7.sh` starts all of it and stops what an earlier run of it started.

## The "your systems" scenes are real exchanges

Nothing in those scenes is typed into the page. During the take, `record7.py` plays the sending system: it posts a
synthetic HL7 v2 message (`data/demo/interop/`) to the public door, `POST /inbound/documents`, with the key an admin
made for that system, exactly as `scripts/integration/send_document.py` does. The page then shows the message arrive.
When the coder presses "Send to the billing system", the app delivers the claim, signed, to the stand-in billing
system, and the scene waits until that system has confirmed it.

The films show what this software does on one machine. They do not show a customer's system connected to the demo
deployment; none is.

## The AI second opinion in the films

The films do not call an AI provider. `replay_llm.py` stands in for it and returns only what the live deployment's AI
answered for the same synthetic note and the same proposed codes (three notes, read from the deployment on 18 Dec
2026). It matches a note by a hash of its text and refuses anything else, which the app treats as "AI unavailable: a
person decides". No answer was written by hand, and the showcase comes out locally exactly as it does on the demo.

## Making them again

1. Voice (kokoro-onnx, model files under `/tmp/tts`):
   `mkdir -p /tmp/film7/voice && cp scripts/walkthrough/narration7.json /tmp/film7/lines.json`, then
   `python3 scripts/walkthrough/voice7.py /tmp/film7`. It writes one WAV per line and their lengths.
2. For each market (India shown; use `US`, `work-us`, `us` and `walkthrough-us.mp4` for the other):
   - `PY=<python with the backend's packages> scripts/walkthrough/prepare7.sh /tmp/film7/work-in IN build`
   - `python3 scripts/walkthrough/record7.py /tmp/film7/in /tmp/film7/voice/durations.json IN /tmp/film7/work-in/key.txt`
   - `python3 scripts/walkthrough/assemble7.py /tmp/film7/in /tmp/film7/voice IN web/public/walkthrough.mp4`

`REHEARSE=1` in front of `record7.py` walks through every scene quickly with no camera and saves a still at each cut.
A take, or a rehearsal, changes the workspace (a document is sent, a review is approved, a QA sample is drawn), so run
`prepare7.sh` again before the next one.

Each scene lasts at least as long as its narration. Waits inside a scene (a page loading, the billing system
answering) are left out of the film; `assemble7.py` joins the parts under one caption, speeds a slow take up by at most
1.75 times, and adds the sound without touching the picture.

`record.py` to `record5.py` are earlier films, kept for reference.
