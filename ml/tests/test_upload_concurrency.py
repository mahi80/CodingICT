"""Reading a document must not hold up the rest of the server (task list item 96).

A person's upload used to be read on the server's event loop: while a scan was being read, which can take a minute,
the single API worker answered nothing else. It is now read on a worker thread, as a file from another system
already was. What the event loop used to give for free is kept on purpose:

- only a few documents are read at the same time, for people and for other systems together;
- the same file arriving twice at once is read one after the other, so it is stored, recorded and filed once.

These tests hold a reading open and look at what the server does meanwhile. They use one client for every request,
so all requests share one event loop, as they do on a real server.
"""
from __future__ import annotations

import threading

import pytest
from codingict import api, inbound_api, ingest, ingest_api, integrations
from fastapi.testclient import TestClient

PROCESS = ingest.process
WAIT = 20          # seconds a held reading waits before it gives up: a failing test ends, it does not hang
SOON = 5           # seconds within which something that is not held up must have happened
NOT_YET = 0.6      # seconds to watch for something that must not happen


def note(n: int) -> bytes:
    return (f"SYNTHETIC DEMO DATA\nDemo Hospital (fictional)\nPatient Name: Person Number{n}\nUHID: DH-70000{n}\n"
            "Date of Admission: 11/11/2026\nAssessment: type 2 diabetes. Plan: continue metformin.").encode()


class Held:
    """Stands in for the slow part of reading a file: notes that a reading began, then waits to be let go."""

    def __init__(self):
        self.began: list[bytes] = []
        self.inside = self.most = 0
        self.requests: list[threading.Thread] = []
        self.one_more = threading.Semaphore(0)
        self.go = threading.Event()
        self._lock = threading.Lock()

    def __call__(self, data, filename, **kw):
        with self._lock:
            self.began.append(data)
            self.inside += 1
            self.most = max(self.most, self.inside)
        self.one_more.release()
        try:
            self.go.wait(WAIT)
            return PROCESS(data, filename, **kw)
        finally:
            with self._lock:
                self.inside -= 1

    def wait_for_one(self, seconds: float = SOON) -> bool:
        return self.one_more.acquire(timeout=seconds)


@pytest.fixture
def server(tmp_path, monkeypatch):
    """One workspace, no sign-in (local development), the basic reader, and a reading we can hold open."""
    for name in ("MULTI_TENANT", "BACKEND_TOKEN", "INBOUND_PER_MINUTE", "CODINGICT_MALWARE_SCANNER",
                 "CODINGICT_READERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODINGICT_OCR_DEFAULT", "basic")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(ingest_api, "_READERS", None, raising=False)     # the limit is read when first needed
    held = Held()
    monkeypatch.setattr(ingest, "process", held)             # a file from another system reads through this name
    monkeypatch.setattr(ingest_api, "process", held)         # a person's upload through this one
    (tmp_path / "models").mkdir()
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()
    with TestClient(api.app) as client:
        yield client, held
        held.go.set()                                        # never leave a reading waiting when a test ends,
        for t in held.requests:                              # nor a request in flight when the client closes
            t.join(WAIT + SOON)
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()


def start(held: Held, fn, *a, **kw) -> tuple[threading.Thread, dict]:
    """Run one request on a thread of its own; its response lands in the returned dict."""
    got: dict = {}

    def run():
        try:
            got["response"] = fn(*a, **kw)
        except Exception as e:  # noqa: BLE001 - reported by the test that looks at `got`
            got["error"] = e

    t = threading.Thread(target=run, daemon=True)
    held.requests.append(t)
    t.start()
    return t, got


def upload(server, data: bytes, name: str = "note.txt"):
    client, held = server
    return start(held, client.post, "/ingest/document?assemble=true", content=data, headers={"X-File-Name": name})


def send_file(server, key: str, data: bytes):
    client, held = server
    return start(held, client.post, "/inbound/files", content=data,
                 headers={"x-integration-key": key, "X-File-Name": "scan.txt"})


def answers(server) -> bool:
    """Does the server answer something else right now, without waiting for the reading that is held?"""
    client, held = server
    t, got = start(held, client.get, "/health")
    t.join(SOON)
    return not t.is_alive() and got["response"].status_code == 200


def finish(*threads) -> None:
    for t in threads:
        t.join(WAIT + SOON)
        assert not t.is_alive(), "a request did not finish"


def test_the_server_answers_other_requests_while_an_upload_is_being_read(server):
    client, held = server
    t, got = upload(server, note(1))
    assert held.wait_for_one(), "the upload never reached the reader"
    assert answers(server), "the server answered nothing else while a file was being read"
    assert t.is_alive()                                      # and the upload itself is still being read
    held.go.set()
    finish(t)
    assert got["response"].status_code == 200, got
    assert got["response"].json()["extraction"]["version"] == 1


def test_no_more_documents_are_read_at_once_than_the_setting_allows(server, monkeypatch):
    client, held = server
    monkeypatch.setenv("CODINGICT_READERS", "1")
    t1, a = upload(server, note(1))
    assert held.wait_for_one()
    t2, b = upload(server, note(2))
    assert not held.wait_for_one(NOT_YET), "a second file was being read while the first still was"
    assert answers(server)                                   # the one that waits holds nothing else up
    held.go.set()
    finish(t1, t2)
    assert a["response"].status_code == b["response"].status_code == 200
    assert held.most == 1 and len(held.began) == 2


def test_two_documents_are_read_side_by_side_by_default(server):
    client, held = server
    t1, a = upload(server, note(1))
    t2, b = upload(server, note(2))
    assert held.wait_for_one() and held.wait_for_one(), "by default two different files are read at the same time"
    t3, c = upload(server, note(3))
    assert not held.wait_for_one(NOT_YET), "a third file was being read beside the two"
    held.go.set()
    finish(t1, t2, t3)
    assert [x["response"].status_code for x in (a, b, c)] == [200, 200, 200]
    assert held.most == 2


def test_the_same_file_arriving_twice_at_once_is_read_one_after_the_other_and_filed_once(server):
    client, held = server
    t1, a = upload(server, note(1))
    assert held.wait_for_one()
    t2, b = upload(server, note(1), name="again.txt")
    assert not held.wait_for_one(NOT_YET), "the same bytes were being read twice at the same time"
    held.go.set()
    finish(t1, t2)
    first, second = a["response"], b["response"]
    assert first.status_code == second.status_code == 200, (a, b)
    assert first.json()["extraction"]["id"] == second.json()["extraction"]["id"]      # one reading recorded
    cases = client.get("/ingest/cases").json()
    assert len(cases) == 1 and cases[0]["documents"] == 1                             # filed once
    dup = [r.json()["assembly"]["segments"][0]["duplicate"] for r in (first, second)]
    assert sorted(dup) == [False, True]                                               # the other was told so


def test_a_file_from_another_system_waits_its_turn_with_peoples_uploads(server, monkeypatch):
    client, held = server
    monkeypatch.setenv("CODINGICT_READERS", "1")
    key = client.post("/connections/keys", json={"name": "Sunrise HIS (Mirth)"}).json()["key"]
    t1, a = upload(server, note(1))
    assert held.wait_for_one()
    t2, b = send_file(server, key, note(2))
    assert not held.wait_for_one(NOT_YET), "a system's file was being read beside a person's, over the limit"
    assert answers(server)
    held.go.set()
    finish(t1, t2)
    assert a["response"].status_code == 200 and b["response"].status_code == 200, (a, b)
    assert b["response"].json()["status"] in ("filed", "route_to_person")
    assert held.most == 1


def test_the_same_bytes_from_a_person_and_from_a_system_are_not_read_at_the_same_time(server):
    client, held = server
    key = client.post("/connections/keys", json={"name": "Sunrise HIS (Mirth)"}).json()["key"]
    t1, a = upload(server, note(1))
    assert held.wait_for_one()
    t2, b = send_file(server, key, note(1))
    assert not held.wait_for_one(NOT_YET), "the same bytes were being read twice at the same time"
    held.go.set()
    finish(t1, t2)
    assert a["response"].status_code == 200 and b["response"].status_code == 200, (a, b)
    cases = client.get("/ingest/cases").json()
    assert len(cases) == 1 and cases[0]["documents"] == 1


def test_what_the_reader_refuses_is_still_told_to_the_person_who_uploaded(server):
    """The reading moved to a worker thread; its refusals must come back as before, not as a server error."""
    client, held = server
    held.go.set()
    assert client.post("/ingest/document", content=b"\x89PNG\r\n\x1a\n" + b"\0" * 64,
                       headers={"X-File-Name": "broken.png"}).status_code == 422
    ok = client.post("/ingest/document", content=note(4), headers={"X-File-Name": "n.txt"})
    assert ok.status_code == 200
    sha = ok.json()["extraction"]["sha256"]
    assert client.post(f"/ingest/extractions/{sha}/erase",
                       json={"reason": "patient request", "confirm": True}).status_code == 200
    again = client.post("/ingest/document", content=note(4), headers={"X-File-Name": "n.txt"})
    assert again.status_code == 409 and "erased" in again.json()["detail"]


def test_the_reading_is_recorded_under_the_name_of_the_person_who_uploaded(server):
    client, held = server
    held.go.set()
    up = client.post("/ingest/document", content=note(5),
                     headers={"X-File-Name": "n.txt", "x-user-email": "Coder@A.example"})
    assert up.status_code == 200
    seen = client.get(f"/ingest/extractions/{up.json()['extraction']['sha256']}").json()
    assert seen["versions"][0]["actor"] == "coder@a.example"
    assert [(e["kind"], e["actor"]) for e in seen["events"]] == [("extracted", "coder@a.example")]


def test_nothing_is_kept_about_a_file_once_it_has_been_taken_in(server):
    """The guard for the same file arriving twice keeps a lock while a file is being taken in, and drops it after:
    a server that takes in files for months must not keep one for each."""
    client, held = server
    t1, a = upload(server, note(1))
    assert held.wait_for_one()
    assert len(ingest_api._SAME) == 1                        # kept for the file in hand
    t2, b = upload(server, note(1))                          # the same again, which waits for the first
    held.go.set()
    finish(t1, t2)
    assert a["response"].status_code == b["response"].status_code == 200
    assert ingest_api._SAME == {}


def test_the_number_of_readers_is_kept_within_sensible_bounds(monkeypatch):
    for given, used in (("", 2), ("1", 1), ("4", 4), ("0", 1), ("-3", 1), ("99", 8), ("many", 2)):
        monkeypatch.setenv("CODINGICT_READERS", given)
        assert ingest_api.readers() == used, given
    monkeypatch.delenv("CODINGICT_READERS")
    assert ingest_api.readers() == 2
