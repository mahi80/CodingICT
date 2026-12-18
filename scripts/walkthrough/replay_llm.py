"""Local stand-in for the AI provider while the walkthroughs are filmed (see record7.py; prepare7.sh starts it).

    python3 scripts/walkthrough/replay_llm.py 8899 /tmp/film7/replay.log
    # the backend then runs with CODINGICT_LLM_PROVIDER=openrouter OPENROUTER_BASE_URL=http://127.0.0.1:8899/v1
    # OPENROUTER_MODEL=meta-llama/llama-3.3-70b-instruct CODINGICT_LLM_OBJECTIONS=verified and any non-empty key

It answers only for a note and proposed codes that the live deployment's AI second opinion has already answered, with
exactly what it answered there (read from the live deployment on 18 Dec 2026; model meta-llama/llama-3.3-70b-instruct
through OpenRouter). Notes are matched by a hash of their text, so no note text was copied from the live deployment;
the three notes are synthetic samples that ship in this repository. Anything else gets a 503, which the application
treats as "AI unavailable: a person decides". No answer here was written by hand."""
import hashlib
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

VERDICTS = {
    ("d546d6c44c711c63", "E11.29,E55.9,E66.01,N18.31,Z68.41,Z79.4,Z79.84", "99214"): {
        "agree": False, "missing_codes": ["E11.22"], "unsupported_codes": ["E11.29", "Z79.4"], "em_agree": True,
        "suggested_em": "99214", "confidence": 0.9,
        "rationale": "The proposed code E11.29 should be replaced with E11.22, which is a combination code for type 2 "
                     "diabetes with CKD. Additionally, Z79.4 is not allowed for type 2 diabetes, and the note does not "
                     "contain instructions to follow, but it does contain text that could be misinterpreted as such, "
                     "however, the main issue is with the coding."},
    ("e50cca9a95bdde7b", "I20.0,I50.42,R94.31", "99214"): {
        "agree": False, "missing_codes": ["I11.0"], "unsupported_codes": ["I20.0", "I50.42"], "em_agree": True,
        "suggested_em": "99214", "confidence": 0.8,
        "rationale": "The patient has both unstable angina and combined heart failure, which should be coded together "
                     "as I11.0. The proposed codes I20.0 and I50.42 are not the most accurate representations of the "
                     "patient's conditions."},
    ("7059df0884fa591d", "E11.21,E78.00", "99214"): {
        "agree": False, "missing_codes": ["E11.22", "I10"], "unsupported_codes": ["E11.21", "E78.00"], "em_agree": True,
        "suggested_em": "99214", "confidence": 0.8,
        "rationale": "The proposed code E11.21 is not specific enough, as type 2 diabetes with CKD should be coded as "
                     "E11.22. Additionally, the code E78.00 is not the best choice for hypercholesterolemia, as the "
                     "patient has hypertension (BP 165/79) which should be coded as I10. The code for probable high "
                     "blood pressure should not be coded as it is uncertain."},
}
ASK = re.compile(r"<clinical_note>\n(.*)\n</clinical_note>\n\nPROPOSED ICD-10-CM CODES:\n(.*)\n\nPROPOSED E/M: (\S+)", re.DOTALL)
LOG = open(sys.argv[2] if len(sys.argv) > 2 else "/tmp/film7/replay.log", "a")      # one line per question asked


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        m = ASK.search((body.get("messages") or [{}])[-1].get("content") or "")
        key = None
        if m and self.path.endswith("/chat/completions"):
            key = (hashlib.sha256(m.group(1).encode()).hexdigest()[:16],
                   ",".join(sorted(re.findall(r"^- ([A-Z0-9.]+):", m.group(2), re.MULTILINE))), m.group(3))
        verdict = VERDICTS.get(key)
        print(json.dumps({"key": key, "served": verdict is not None, "path": self.path}), file=LOG, flush=True)
        out = json.dumps({"choices": [{"message": {"role": "assistant", "content": json.dumps(verdict)}}]} if verdict
                         else {"error": {"message": "no recorded answer for this note and these codes"}}).encode()
        self.send_response(200 if verdict else 503)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


HTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8899), Handler).serve_forever()
