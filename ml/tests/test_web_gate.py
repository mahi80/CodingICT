"""The web gate and the addresses outside it (task list item 97).

Whenever the gate (web/proxy.ts) runs for a request, Next.js takes the request's body into memory and waits for it
to end before any code can answer. So the addresses that take uploads, /api and /inbound, are outside the gate and
answer for themselves before they read anything. That is safe only while three things stay true, and these tests
read the web service's source to keep them true. What the built app really does is checked by
scripts/smoke_uploads.py and scripts/smoke_web.py in the web-smoke job.
"""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
MATCHER = ["/((?!_next/static|_next/image|favicon.ico|api/|inbound/).*)", "/api/auth/:path*"]


def gate_runs_for(path: str) -> bool:
    """The matcher as Next.js reads it: each entry is a pattern for the whole path."""
    first = re.fullmatch(r"/((?!_next/static|_next/image|favicon.ico|api/|inbound/).*)", path)
    second = re.fullmatch(r"/api/auth(?:/.*)?", path)
    return bool(first or second)


def test_the_gate_runs_for_every_page_and_for_sign_in_and_not_where_uploads_arrive():
    source = (WEB / "proxy.ts").read_text()
    assert f"matcher: {MATCHER!r}".replace("'", '"') in source, "the matcher in web/proxy.ts changed: go through this file"
    for page in ("/", "/queue", "/admin/connections", "/welcome", "/pending", "/cases", "/api", "/inbound", "/apiary",
                 "/inbounds/x", "/api/auth/session", "/api/auth/signin/google", "/api/auth/callback/google", "/api/auth"):
        assert gate_runs_for(page), page
    for outside in ("/api/encounters", "/api/ingest/document", "/api/admin/users", "/inbound/files", "/inbound/documents",
                    "/inbound/messages/in-0000000000000000", "/_next/static/chunks/x.js", "/favicon.ico"):
        assert not gate_runs_for(outside), outside
    # Sign-in's own addresses are read whole by the sign-in library, with no limit of its own: they must stay behind
    # the gate, where at most GATE_BODY_LIMIT of a body is kept.
    assert gate_runs_for("/api/auth/signin/google") and not gate_runs_for("/api/authx/y")


def test_nothing_but_route_handlers_lives_outside_the_gate():
    """A page under app/api or app/inbound would be served to anyone: the gate that checks sign-in for pages does
    not run there."""
    for folder in ("api", "inbound"):
        files = sorted(p.relative_to(WEB / "app").as_posix() for p in (WEB / "app" / folder).rglob("*") if p.is_file())
        assert files and all(f.endswith("/route.ts") for f in files), files
    assert sorted(p.relative_to(WEB / "app").as_posix() for p in (WEB / "app").rglob("route.ts")) == [
        "api/[...path]/route.ts", "api/auth/[...nextauth]/route.ts", "inbound/documents/route.ts",
        "inbound/files/route.ts", "inbound/messages/[id]/route.ts", "inbound/messages/route.ts"], \
        "a route was added or moved: say in this test how it decides who may call it before it reads a body"


def test_each_address_outside_the_gate_decides_who_is_calling_before_it_reads_a_body():
    api = (WEB / "app" / "api" / "[...path]" / "route.ts").read_text()
    # The session comes from the sign-in library's wrapper, and the refusals come before the body is read.
    assert "auth((req, ctx) => forward(req, ctx as Ctx, req.auth))" in api
    assert api.index('"sign in required"') < api.index('"awaiting approval"') < api.index("readBody(")
    assert api.count("readBody(") == 1 and "req.body" not in api and ".arrayBuffer()" not in api and ".formData()" not in api
    for door in ("documents", "files"):
        src = (WEB / "app" / "inbound" / door / "route.ts").read_text()
        handler = src[src.index("export async function POST"):]
        assert handler.index("KEY.exec") < handler.index("keyKnown(key)") < handler.index("readBody("), door
        assert handler.index('known === "unknown"') < handler.index("readBody(") and handler.count("readBody(") == 1, door
    for reader in ("messages/route.ts", "messages/[id]/route.ts"):          # these take no body at all
        src = (WEB / "app" / "inbound" / reader).read_text()
        assert "readBody" not in src and "export async function POST" not in src and "readResults(" in src, reader


def test_little_of_a_body_is_kept_for_what_is_behind_the_gate():
    limits = (WEB / "lib" / "limits.ts").read_text()
    kept = re.search(r"export const GATE_BODY_LIMIT = (\d+) \* 1024;", limits)
    assert kept and int(kept.group(1)) <= 256, "pages and sign-in take no uploads: keep this small"
    config = (WEB / "next.config.ts").read_text()
    assert "proxyClientMaxBodySize: GATE_BODY_LIMIT" in config
    # No server-side form behind the gate carries a file: the forms there are sign in and sign out.
    for page in (WEB / "app").rglob("*.tsx"):
        text = page.read_text()
        if '"use server"' in text:
            assert 'type="file"' not in text and "formData" not in text, page.name


def test_an_older_api_without_the_question_about_a_key_is_not_taken_for_a_refusal():
    """The web service may be deployed before the API. Then the API has no /inbound/key yet and answers 404: the web
    service goes on and lets the API decide when the body arrives, as it always did."""
    src = (WEB / "lib" / "inbound.ts").read_text()
    fn = src[src.index("export async function keyKnown"):src.index("/** A sending system's GET")]
    assert 'if (r.status === 401) return "unknown";' in fn
    assert 'return r.status >= 500 ? "unreachable" : "known";' in fn
    assert "/inbound/key" in fn and "x-integration-key" in fn and ".cancel(" not in fn
