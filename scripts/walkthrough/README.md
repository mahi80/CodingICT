# The walkthrough video

`web/public/walkthrough.mp4` plays on the welcome page. It is a screen recording of the app itself, not an animation.
The current film (v6, 18 Dec 2026, 1 min 38 s) shows the app with the market set to India.

## What it is filmed against

- A production build of the web app (`next build`, `next start -p 3100`, `AUTH_DISABLED=1`).
- The backend on port 8000 with an empty, throw-away `CODINGICT_ARTIFACTS`, filled by `seed6.py`. Every note, bill,
  patient, hospital, insurer and person in it is fictional.
- The same coding flows the live demo has. `demo_flow.json` is the demo's "Autonomous coding with review" flow; the
  showcase adds its own copy with the AI second-opinion step, as it does on the demo.

## The AI second opinion in the film

The film does not call an AI provider. `replay_llm.py` stands in for it and returns only what the live deployment's AI
answered for the same synthetic note and the same proposed codes (three notes, read from the deployment on 18 Dec
2026). It matches a note by a hash of its text and refuses anything else, which the app treats as "AI unavailable: a
person decides". No answer was written by hand, and the showcase comes out locally exactly as it does on the demo.

## Making it again

1. `python3 scripts/walkthrough/replay_llm.py 8899 /tmp/film6/replay.log`
2. Start the backend on an empty artifacts folder with `CODINGICT_LLM_PROVIDER=openrouter`,
   `OPENROUTER_BASE_URL=http://127.0.0.1:8899/v1`, `OPENROUTER_MODEL=meta-llama/llama-3.3-70b-instruct`,
   `CODINGICT_LLM_OBJECTIONS=verified` and any non-empty `OPENROUTER_API_KEY` (it is never sent anywhere but port 8899).
3. `python scripts/walkthrough/seed6.py scripts/walkthrough/demo_flow.json`, then set the market to India
   (`POST /market`). Wait until `GET /stp/synthetic-v1` has figures.
4. Voice: copy `narration6.json` to `/tmp/film6/lines.json`, run `voice6.py` (kokoro-onnx). It writes one WAV per scene
   and their lengths.
5. Film: `python3 scripts/walkthrough/record6.py /tmp/film6 /tmp/film6/voice/durations.json`. Each scene lasts at least
   as long as its narration. The take changes the workspace (a review is approved, documents are filed, a QA sample is
   drawn), so seed a fresh one before another take.
6. Cut and join: `python3 scripts/walkthrough/assemble6.py /tmp/film6`. One encoded file per scene, joined without
   re-encoding; the sound is added without touching the picture.

Before a take, stop any older `next-server` process. An old one keeps serving its own build and the pages fail to load
their scripts after a rebuild.

`record.py` to `record5.py` are the earlier films, kept for reference.
