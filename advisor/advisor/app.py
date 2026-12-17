"""HTTP API and page for Mediclaim Check. Run: uvicorn advisor.app:app --port 8100 (from the advisor folder)."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import extract, report, scenarios

app = FastAPI(title="Mediclaim Check", docs_url=None, redoc_url=None)
STATIC = Path(__file__).resolve().parents[1] / "static"
MAX = 15 * 1024 * 1024
DISCLAIMER = ("Mediclaim Check explains a policy wording you supply. It is not insurance advice, does not recommend a product, "
              "and is not a claim decision: the insurer's policy wording, schedule and endorsements decide. Your file is read in "
              "memory and not stored.")


@app.get("/")
def page():
    return FileResponse(STATIC / "index.html")


@app.get("/api/sample")
def sample():
    return {"text": (Path(__file__).resolve().parents[1] / "tests" / "sample_wording.txt").read_text()}


@app.get("/api/scenarios")
def scenario_list():
    return {"scenarios": {k: v["name"] for k, v in scenarios.SCENARIOS.items()},
            "rooms": {k: v[0] for k, v in scenarios.ROOMS.items()}, "disclaimer": DISCLAIMER}


@app.post("/api/analyse")
async def analyse(file: UploadFile | None = File(default=None), text: str = Form(default=""), age: int | None = Form(default=None)):
    if file is not None and file.filename:
        data = await file.read(MAX + 1)
        if len(data) > MAX:
            raise HTTPException(413, "The file is over 15 MB.")
        if not data.startswith(b"%PDF"):
            raise HTTPException(415, "Upload the policy wording as a PDF, or paste its text.")
        try:
            pages = extract.pages_from_pdf(data)
        except Exception:
            raise HTTPException(422, "This PDF could not be read. If it is a scan, paste the text instead.")
    elif text.strip():
        pages = [p for p in text.split("\f")] if "\f" in text else [text]
    else:
        raise HTTPException(422, "Upload a PDF or paste the policy wording.")
    if sum(len(p) for p in pages) < 200:
        raise HTTPException(422, "Almost no text was found. A scanned PDF needs its text pasted in for now.")
    terms = extract.extract(pages)
    found = [k for k in terms if k != "sub_limits"] + [f"sub_limit:{k}" for k in terms["sub_limits"]]
    return {"pages": len(pages), "terms": terms, "found": found, "flags": report.flags(terms, age),
            "disclaimer": DISCLAIMER}


class Scenario(BaseModel):
    terms: dict
    scenario: str
    room: str = "single"
    city: str = "metro"
    sum_insured: float | None = Field(default=None, gt=0, lt=1e9)
    age: int | None = Field(default=None, ge=0, le=110)
    months_held: int = Field(default=12, ge=0, le=600)
    existing_condition: bool = False
    zone_copay: bool = False
    non_network: bool = False


@app.post("/api/scenario")
def scenario(body: Scenario):
    try:
        return scenarios.run(body.terms, body.scenario, room=body.room, city=body.city, sum_insured=body.sum_insured, age=body.age,
                             months_held=body.months_held, existing_condition=body.existing_condition,
                             zone_copay=body.zone_copay, non_network=body.non_network)
    except ValueError as e:
        raise HTTPException(422, str(e))
