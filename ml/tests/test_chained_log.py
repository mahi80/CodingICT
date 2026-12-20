"""The hash-chained logs under many writers and at length (task list item 98).

Three logs are chained: the assurance log, the read-access log and the alert log (`assurance/store.py`). Every
caller makes its own store object for a write, so a lock kept on the object guarded nothing: two threads writing one
log at the same moment both read the same last entry, both wrote an entry that follows it, and the chain was broken
without anyone having altered anything. The alert log has several writers (the workers and the request threads).
And every write read the whole file to find the last entry.
"""
from __future__ import annotations

import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from codingict import access_log, ops_alerts
from codingict.assurance import store as chained
from codingict.assurance.store import GENESIS, AssuranceStore, TamperedError


@pytest.fixture(autouse=True)
def files_not_postgres(monkeypatch):
    monkeypatch.delenv("ASSURANCE_DATABASE_URL", raising=False)


def slow_between_reading_and_writing(monkeypatch, seconds: float = 0.004) -> None:
    """Two writers must meet between one reading the last entry and writing the next. Make that moment long."""
    read_last = AssuranceStore._last_hash

    def slow(self):
        last = read_last(self)
        time.sleep(seconds)
        return last

    monkeypatch.setattr(AssuranceStore, "_last_hash", slow)


def test_many_threads_writing_one_log_keep_its_chain_whole(tmp_path, monkeypatch):
    slow_between_reading_and_writing(monkeypatch)
    together = threading.Barrier(8)

    def writer(n):
        together.wait(10)
        for i in range(6):
            AssuranceStore(tmp_path, "alerts", "log.jsonl").append("raised", {"key": f"k{n}-{i}"})   # as callers do

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(writer, range(8)))
    log = AssuranceStore(tmp_path, "alerts", "log.jsonl")
    assert log.verify()["entries"] == 48                  # nothing lost, and each entry follows the one before
    assert len({e["key"] for e in log.entries()}) == 48


def test_alerts_raised_from_several_threads_do_not_look_like_tampering(tmp_path, monkeypatch):
    """What it looked like from outside: the integrity check reported the alert log as altered."""
    slow_between_reading_and_writing(monkeypatch)
    together = threading.Barrier(6)

    def raise_one(n):
        together.wait(10)
        return ops_alerts.raise_alert(tmp_path, f"worker.w{n}", "warning", "worker failing", "detail", "test",
                                      post=lambda *a, **k: None, mailer=lambda *a, **k: None)

    with ThreadPoolExecutor(6) as pool:
        raised = list(pool.map(raise_one, range(6)))
    assert all("error" not in r for r in raised)
    assert ops_alerts.check_integrity(tmp_path, post=lambda *a, **k: None, mailer=lambda *a, **k: None) == []
    assert AssuranceStore(tmp_path, "alerts", "log.jsonl").verify()["entries"] == 6


def test_two_logs_do_not_wait_for_each_other(tmp_path):
    """One lock for each file, not one for all: a slow write to one workspace's log must not hold up another's."""
    a, b = AssuranceStore(tmp_path / "a"), AssuranceStore(tmp_path / "b")
    again = AssuranceStore(tmp_path / "a")
    assert a._lock is again._lock and a._lock is not b._lock
    assert AssuranceStore(tmp_path / "a", "alerts")._lock is not a._lock
    with a._lock:                                         # someone is in the middle of writing log a
        done = threading.Event()
        t = threading.Thread(target=lambda: (b.append("x", {}), done.set()), daemon=True)
        t.start()
        assert done.wait(5), "a write to another log waited for this one"


def test_the_last_entry_is_read_from_the_end_of_the_file(tmp_path):
    log = AssuranceStore(tmp_path)
    assert log._last_hash() == GENESIS                    # no file yet
    entries = [log.append("reverified", {"encounter_id": f"enc-{i}", "note": "x" * (i * 37 % 900)}) for i in range(300)]
    assert log._last_hash() == entries[-1]["hash"]
    size = log.path.stat().st_size
    assert size > 100_000

    class Counting(io.FileIO):
        read_bytes = 0

        def read(self, n=-1):
            data = super().read(n)
            Counting.read_bytes += len(data)
            return data

    with Counting(str(log.path), "r") as f:
        line = chained._last_line(f)
    assert json.loads(line)["hash"] == entries[-1]["hash"]
    assert Counting.read_bytes < size / 10, "finding the last entry read most of the file"


@pytest.mark.parametrize("text, last", [
    (b"", ""),
    (b"\n\n", ""),
    (b"one", "one"),
    (b"one\n", "one"),
    (b"one\ntwo", "two"),
    (b"one\ntwo\n", "two"),
    (b"one\ntwo\n\n  \n", "two"),
    (b"one\r\ntwo\r\n", "two"),
    (b"one\n" + b"t" * 20_000 + b"\n", "t" * 20_000),                 # a last line far longer than one block
    (b"x" * 4095 + b"\n" + b"y" * 4096 + b"\n", "y" * 4096),         # lines that end where blocks do
    (b"x" * 4096 + b"\n" + b"y" * 4095 + b"\n", "y" * 4095),
    (b"z" * 9000, "z" * 9000),                                        # one long line and no line end at all
])
def test_the_last_line_of_a_file(text, last):
    assert chained._last_line(io.BytesIO(text)) == last


def test_the_last_line_is_found_when_the_file_gives_less_than_it_is_asked_for():
    class Dribble(io.BytesIO):
        def read(self, n=-1):
            return super().read(min(n, 7) if n and n > 0 else 7)

    text = b"one\n" + b"t" * 5000 + b"\n\n"
    assert chained._last_line(Dribble(text)) == "t" * 5000


def test_reading_a_log_waits_for_a_write_that_is_under_way(tmp_path):
    """A reader that saw half of a line being written would call the log damaged."""
    log = AssuranceStore(tmp_path)
    log.append("reverified", {"encounter_id": "enc-1"})
    done = threading.Event()
    with log._lock:                                       # a writer is in the middle of a line
        t = threading.Thread(target=lambda: (AssuranceStore(tmp_path).verify(), done.set()), daemon=True)
        t.start()
        assert not done.wait(0.3), "the log was read while a line was being written"
    assert done.wait(5)


def test_one_log_has_one_lock_however_its_path_is_spelled(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    assert AssuranceStore(tmp_path / "real")._lock is AssuranceStore(tmp_path / "link")._lock
    assert AssuranceStore(tmp_path / "real")._lock is AssuranceStore(tmp_path / "real" / ".." / "real")._lock


@pytest.mark.parametrize("already_there", ["", "\n", "  \n\n"])
def test_a_log_file_that_is_there_and_holds_nothing_starts_at_the_beginning(tmp_path, already_there):
    log = AssuranceStore(tmp_path)
    log.path.write_text(already_there)
    assert log.append("reverified", {"encounter_id": "enc-1"})["prev"] == GENESIS
    assert log.verify()["entries"] == 1


def test_a_log_whose_last_line_is_damaged_is_not_written_past(tmp_path):
    """A line cut short (a crash in the middle of a write) must not be chained onto as if it were an entry."""
    log = AssuranceStore(tmp_path)
    log.append("reverified", {"encounter_id": "enc-1"})
    with log.path.open("a") as f:
        f.write('{"kind": "reverified", "encounter_id": "enc-2", "prev"')
    with pytest.raises(ValueError):
        log.append("reverified", {"encounter_id": "enc-3"})
    assert log.path.read_text().count("enc-3") == 0


def test_the_access_log_still_chains_and_verifies(tmp_path):
    for i in range(5):
        access_log.record(tmp_path, "GET", f"/encounters/enc-{i}", "coder@a.example", 200)
    seen = access_log.log(tmp_path)
    assert seen.verify()["entries"] == 5
    lines = seen.path.read_text().splitlines()
    lines[2] = lines[2].replace("enc-2", "enc-9")
    seen.path.write_text("\n".join(lines) + "\n")
    with pytest.raises(TamperedError):
        access_log.log(tmp_path).verify()


def test_a_log_moved_aside_is_kept_and_a_new_chain_starts(tmp_path):
    """What the runbook tells an operator to do with a log whose chain is broken: nothing is edited or lost."""
    log = AssuranceStore(tmp_path, "alerts", "log.jsonl")
    for i in range(3):
        log.append("raised", {"key": f"k{i}"})
    lines = log.path.read_text().splitlines()
    log.path.write_text("\n".join([lines[0], lines[2]]) + "\n")           # an entry is gone: the chain is broken
    with pytest.raises(TamperedError):
        AssuranceStore(tmp_path, "alerts", "log.jsonl").verify()
    kept = log.path.rename(log.path.with_name("log-2026-12-20.jsonl"))
    fresh = AssuranceStore(tmp_path, "alerts", "log.jsonl")
    assert fresh.append("raised", {"key": "after"})["prev"] == GENESIS
    assert fresh.verify()["entries"] == 1 and len(kept.read_text().splitlines()) == 2
    assert ops_alerts.check_integrity(tmp_path, post=lambda *a, **k: None, mailer=lambda *a, **k: None) == []
