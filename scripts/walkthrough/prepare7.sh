#!/bin/bash
# Local filming set-up for the walkthroughs (README.md beside this file): a clean synthetic workspace behind a
# production build of the web app, the AI replay, and a stand-in billing system. Everything runs on this machine.
#
#   scripts/walkthrough/prepare7.sh <work folder> <IN|US> [build]
#   PY=/path/to/venv/bin/python scripts/walkthrough/prepare7.sh /tmp/film7/work-in IN build
#
# PY is a Python that has the backend's packages (default python3). "build" rebuilds the web app first.
# It stops what an earlier run of this script started, and nothing else.
set -e
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
WORK=${1:?give a work folder, for example /tmp/film7/work-in}
MARKET=${2:?IN or US}
PY=${PY:-python3}
PIDS=/tmp/codingict-walkthrough.pids
if [ -f "$PIDS" ]; then while read -r p; do kill -TERM -- "-$p" 2>/dev/null || true; done < "$PIDS"; rm -f "$PIDS"; sleep 1; fi
start() { local log=$1; shift; setsid nohup "$@" > "$log" 2>&1 & echo $! >> "$PIDS"; }

rm -rf "$WORK" && mkdir -p "$WORK/art" && cp -r "$ROOT/artifacts/models" "$WORK/art/models"
if [ "$3" = build ]; then (cd "$ROOT/web" && npm run build > "$WORK/build.log" 2>&1) || { echo "BUILD FAILED"; tail -5 "$WORK/build.log"; exit 1; }; fi

# The AI second opinion is replayed, never asked again; the billing system is a stand-in on this machine. The signing
# secret is made for this run only and is not written anywhere.
SECRET=$("$PY" -c "import secrets; print(secrets.token_hex(16))")
start "$WORK/replay.out" python3 "$HERE/replay_llm.py" 8899 "$WORK/replay.log"
start "$WORK/receiver.log" env OUTBOX_SIGNING_SECRET="$SECRET" python3 "$ROOT/scripts/integration/receive_claims.py" 8787
cd "$ROOT/ml"
start "$WORK/api.log" env -u DATABASE_URL -u DATABASE_ADMIN_URL -u BACKEND_TOKEN CODINGICT_ARTIFACTS="$WORK/art" JOBLIB_MULTIPROCESSING=0 \
  CODINGICT_LLM_PROVIDER=openrouter OPENROUTER_BASE_URL=http://127.0.0.1:8899/v1 OPENROUTER_API_KEY=local-replay-not-a-key \
  OPENROUTER_MODEL=meta-llama/llama-3.3-70b-instruct CODINGICT_LLM_OBJECTIONS=verified \
  BILLING_WEBHOOK_URL=http://localhost:8787/claims OUTBOX_SIGNING_SECRET="$SECRET" OUTBOX_WORKER_SECONDS=2 \
  "$PY" -m uvicorn codingict.api:app --port 8000
cd "$ROOT/web"
start "$WORK/web.log" env AUTH_DISABLED=1 AUTH_SECRET=local npx next start -p 3100
for i in $(seq 1 60); do curl -s -m 3 localhost:8000/health > /dev/null && break; sleep 1; done
curl -s -X POST localhost:8000/market -H 'content-type: application/json' -d "{\"market\":\"$MARKET\"}" > /dev/null
"$PY" "$HERE/seed7.py" "$HERE/demo_flow.json" "$MARKET" "$WORK" | tail -3
for i in $(seq 1 60); do s=$(curl -s -m 10 localhost:8000/stp/synthetic-v1 | python3 -c "import json,sys; d=json.load(sys.stdin); print('ready' if d.get('stp') else 'running')"); [ "$s" = ready ] && break; sleep 3; done
touch "$WORK/replay.log"
echo "market: $MARKET | figures: $s | AI answers replayed: $(grep -c '"served": true' "$WORK/replay.log"), refused: $(grep -c '"served": false' "$WORK/replay.log") | web: $(curl -s -o /dev/null -w '%{http_code}' localhost:3100/welcome) | key for the sending system: $WORK/key.txt"
