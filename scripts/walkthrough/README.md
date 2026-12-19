# The walkthrough videos

Two films play side by side on the welcome page, one per market:

- `web/public/walkthrough.mp4`: India (v7, filmed 18 Dec 2026, 1 min 58 s)
- `web/public/walkthrough-us.mp4`: United States (v7, filmed 18 Dec 2026, 2 min 2 s)

Each is a screen recording of the app itself, filmed in one take, not an animation. Both end with the same three
design choices, each shown on a screen of this app, and then a still that says where the product stands: a working
prototype, on synthetic data only, not clinically validated, with no hospital system connected. The films make no
accuracy claim and compare with no product, named or unnamed: there is no evidence on the same independently
adjudicated cases to compare with.

On 19 Dec 2026 the ending was changed without filming again. It used to open with "Many tools promise to code charts
with no one involved. Before you trust one, ask three things", which pointed at other products; it now describes this
one. The line about a sending system's key no longer says the key "can do one thing", because since that day a key
can also ask what became of the messages it sent. Five lines were spoken again, three captions changed, and the
closing still was added. The screens are as they were on 18 Dec: the Connections page in the films still says that
MLLP and reading results back are not built, which was true then.

| India | United States |
|---|---|
| Cases: documents filed with the right patient, Hindi included | Build a flow and test it on the canvas |
| Bill and policy: every deduction worked out | Run a note: codes linked to their evidence |
| Cashless claims: IRDAI limits, eligibility, payment | US claims: the 837P, answers, a denial and its appeal |
| Your systems: the hospital's system sends a note with its own key | Your systems: the practice's EHR sends a note with its own key |
| A coder approves; the claim goes to the billing system, signed | The same |
| Checks: blind QA sample, auto-coded claims checked again | The same |
| Three design choices: every code shows why, a person decides when unsure, the rules are yours | The same |
| Where this stands: prototype, synthetic data, not validated, no hospital system connected | The same |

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
2. The closing still, when its words changed: `python3 scripts/walkthrough/card7.py` draws `closing_card.html` into
   `closing_card.png` with the app's own fonts (`npm ci` in `web/` first). Its words, the "close" line in
   `narration7.json` and the "close" caption in `assemble7.py` say the same thing; change them together.
3. For each market (India shown; use `US`, `work-us`, `us` and `walkthrough-us.mp4` for the other):
   - `PY=<python with the backend's packages> scripts/walkthrough/prepare7.sh /tmp/film7/work-in IN build`
   - `python3 scripts/walkthrough/record7.py /tmp/film7/in /tmp/film7/voice/durations.json IN /tmp/film7/work-in/key.txt`
   - `python3 scripts/walkthrough/assemble7.py /tmp/film7/in /tmp/film7/voice IN web/public/walkthrough.mp4`

`REHEARSE=1` in front of `record7.py` walks through every scene quickly with no camera and saves a still at each cut.
A take, or a rehearsal, changes the workspace (a document is sent, a review is approved, a QA sample is drawn), so run
`prepare7.sh` again before the next one.

Each scene lasts at least as long as its narration. Waits inside a scene (a page loading, the billing system
answering) are left out of the film; `assemble7.py` joins the parts under one caption, speeds a slow take up by at most
1.75 times, and adds the sound without touching the picture.

To change a line or a caption without filming again, change it, run the voice step, and run `assemble7.py` for each
market on the same folders: only the scenes that changed are encoded again. The take itself (`raw/` and `marks.json`
under `/tmp/film7/in` and `/tmp/film7/us`) is not kept in this repository, so once those folders are gone a change
needs a new take.

`record.py` to `record5.py` are earlier films, kept for reference.
