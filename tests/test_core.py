"""The Local core (core.py, ADR 0013): the laptop copy and its write queue served as the Local API, against the
Service's real socket through the same relay SSH runs (test_remote's harness)."""

import json
import os
import socket
import stat
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import seed_demo  # noqa: E402

from comms_terminal import core, files, inbox, remote, serve  # noqa: E402
from test_remote import LocalLink, service  # noqa: E402,F401 (fixture)


def call(c, method, origin="view", **params):
    return c.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": {"origin": origin, **params}})


@pytest.fixture
def laptop_core(service, tmp_path, monkeypatch):
    """A Local core on a laptop copy of the test Service; the Syncer is driven by hand, not by its thread."""
    _, _, sock, _ = service
    monkeypatch.setattr(files, "file_url", files.file_url)
    rem, caps = remote.Remote(LocalLink(sock), remote.post), {}
    files.file_url = remote.signed_urls(caps)
    (tmp_path / "laptop").mkdir()
    copy = str(tmp_path / "laptop" / "inbox.db")
    syncer = remote.Syncer(rem, copy, caps)
    c = core.Core(copy, None, rem, syncer)
    assert c.call_from_thread(syncer.apply, c.db, syncer.once())
    rem.online = True
    yield c, rem, syncer


@pytest.fixture
def demo_core(tmp_path):
    path = str(tmp_path / "demo.db")
    seed_demo.seed(inbox.connect(path))
    return core.Core(path)


def test_event_page_opens_a_one_off_event(demo_core):
    from comms_terminal import calendar
    db = inbox.connect(demo_core.db_path)
    calendar.sync(db, "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nX-WR-CALNAME:jeremy@agentmaple.com\r\nBEGIN:VEVENT\r\n"
                  "UID:one-off\r\nSUMMARY:Site visit\r\nDTSTAMP:20261020T150000Z\r\nDTSTART:20261021T170000Z\r\n"
                  "DTEND:20261021T180000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    (opened,) = [e for e in calendar.expand(db, datetime(2026, 10, 21).date(), datetime(2026, 10, 22).date())
                 if e["uid"] == "one-off"]
    answer = call(demo_core, "event.page", uid="one-off", id=opened["id"])  # the App sends only these two
    assert "error" not in answer, answer
    assert answer["result"]["available"] and answer["result"]["repeats"] is False


def test_every_query_answers_on_the_demo_data(demo_core):
    db = inbox.connect(demo_core.db_path)
    inbox.create_case(db, "Demo case")
    inbox.save_reply_draft(db, db.execute("SELECT id FROM threads").fetchone()[0], "A reply")  # demo data has no Drafts

    def first(sql):
        row = db.execute(sql).fetchone()
        return None if row is None else str(row[0])

    from comms_terminal import commands, promises
    with commands.source("cli"):
        promise_id = promises.record(db, "Send the checklist", [first("SELECT id FROM persons")],
                                     promises.due_from("2026-11-24"), {"kind": "words", "words": "I will send it."})
        promises.link(db, promise_id, "thread", first("SELECT id FROM threads"), {"kind": "words", "words": "I will send it."})
        db.commit()

    values = {"view": "Todo", "thread_id": first("SELECT id FROM threads"), "case_id": first("SELECT id FROM cases"),
              "draft_id": first("SELECT id FROM composition_drafts"), "sequence_id": first("SELECT id FROM sequences"),
              "person_id": first("SELECT id FROM persons"), "domain": first("SELECT domain FROM organizations"),
              "name": "revenue", "text": "a", "commands": [], "recent": [], "connection_id": first("SELECT id FROM connections"),
              "start": "2026-01-01", "end": "2026-12-31", "month": "2026-12", "day": "2026-12-02", "mode": "all", "organization_id": "", "org_id": first("SELECT id FROM organizations"),
              "task_id": first("SELECT id FROM tasks WHERE state = 'DUE'"), "since": "2000-01-01", "service": True,
              "enrollment_id": first("SELECT id FROM enrollments"),
              "promise_id": promise_id,
              "keep": first("SELECT id FROM persons"), "value": "a", "kind": "email", "drop": first("SELECT id FROM persons ORDER BY id DESC"),
              "id": first("SELECT id FROM organizations"), "uid": "no-such-event", "step_id": first("SELECT id FROM sequence_steps"), "fields": {}, "body": "", "voicemail": "", "source": "tana", "state": "ok", "checked": "2026-11-07T00:00:00+00:00",
              "options": {}, "today": False, "issue_id": first("SELECT id FROM issues"),  # today.side: kind "email" reads as an Organization row
              "values": {"connection_id": None, "kind": "email", "sender": "", "to": "", "cc": "", "subject": "", "body": ""}}
    answered = 0
    for name, (_, spec, summary) in core.QUERIES.items():
        assert summary, name
        if any(values[p] is None for p in spec):  # the demo data has none to show
            continue
        origin = "view" if name in core.PROMISE_TEXT_QUERIES else "panel"
        answer = call(demo_core, name, origin=origin, **{p: values[p] for p in spec})
        assert "result" in answer, (name, answer)
        json.dumps(answer)  # plain JSON all the way down
        answered += 1
    assert answered >= len(core.QUERIES) - 6  # the demo data has no Sequence Steps, Enrollments or due Tasks


def test_promise_text_reads_are_scoped_fresh_and_view_only(demo_core):
    from comms_terminal import commands, promises

    with inbox.connect(demo_core.db_path) as db, commands.source("cli"):
        thread_id, activity_id = db.execute(
            "SELECT thread_id, id FROM activities WHERE kind = 'MESSAGE' AND length(content) > 0 LIMIT 1"
        ).fetchone()
        foreign = db.execute("SELECT id FROM threads WHERE id != ? LIMIT 1", (thread_id,)).fetchone()[0]
        person = db.execute("SELECT id FROM persons LIMIT 1").fetchone()[0]
        origin = {"kind": "activity", "ref": activity_id}
        pid = promises.record(db, "Send update", [person], promises.due_from("2026-11-26"), origin)
        promises.link(db, pid, "thread", thread_id, origin)
    params = {"promise_id": pid, "thread_id": thread_id}
    assert call(demo_core, "today.promise_thread", origin="panel", **params)["error"]["code"] == -32012
    assert call(demo_core, "today.promise_thread", **(params | {"thread_id": foreign}))["error"]["code"] == -32602
    assert call(demo_core, "today.promise_context", promise_id=[])["error"]["code"] == -32602
    assert call(demo_core, "today.promise_context", promise_id=pid)["result"][0]["passages"]
    assert call(demo_core, "today.promise_thread", **params)["result"]["messages"]
    with db:
        db.execute("DELETE FROM promise_links WHERE promise_id = ?", (pid,))
    db.close()
    assert call(demo_core, "today.promise_context", promise_id=pid)["result"] == []
    assert call(demo_core, "today.promise_thread", **params)["error"]["code"] == -32602


def test_a_pipeline_with_a_target_answers_with_its_dates_as_text(demo_core):
    from datetime import date
    from comms_terminal import pipeline
    db = inbox.connect(demo_core.db_path)
    org = db.execute("SELECT id FROM organizations").fetchone()[0]
    pipeline.set_stage(db, org, pipeline.REVENUE, pipeline.STAGES[pipeline.REVENUE][1])
    pipeline.set_target(db, pipeline.REVENUE, 100000, date(2027, 6, 1))
    answer = call(demo_core, "pipeline.page", name="revenue")
    assert answer["result"]["math"]["summary"]["target"]["due"] == "2027-06-01", answer
    board = call(demo_core, "pipeline.board", name="revenue")["result"]
    assert "last 90 days · Benchmark: the same rate over the last 2 years" in board["legend"], board


def test_a_write_applies_to_the_copy_at_once_and_reaches_the_service(service, laptop_core):
    _, sdb, _, tid = service
    c, rem, _ = laptop_core
    answer = call(c, "command.inbox.act", thread_id=tid, action=remote.encode(inbox.Done()))
    assert answer["result"]["$dc"] == "Thread"
    assert c.call_from_thread(inbox.get_thread, c.db, tid).status == "DONE"  # before the Service answered
    assert rem.drain(10)
    assert inbox.get_thread(sdb, tid).status == "DONE"


def test_a_create_mints_the_same_id_on_the_service(service, laptop_core):
    _, sdb, _, _ = service
    c, rem, _ = laptop_core
    case_id = call(c, "command.inbox.create_case", title="Win Acme")["result"]
    assert rem.drain(10)
    assert [x["id"] for x in inbox.cases(sdb)] == [case_id]


@pytest.mark.parametrize("outcome", ["accepted", "stale-pin", "timeout"])
def test_app_pinned_reply_save_returns_the_service_outcome(service, laptop_core, tmp_path, monkeypatch, outcome):
    _, sdb, _, tid = service
    c, rem, syncer = laptop_core
    at = datetime.now(timezone.utc)
    pins = []
    for index in (1, 2):
        ts = f"{int(at.timestamp())}.{index:06d}"
        native_id = f"D0ANA:{ts}"
        inbox.ingest(sdb, inbox.Incoming("2", "D0ANA", "im", "MESSAGE", native_id,
                                         inbox.Identity("slack_user", "U0ANA"), at, "Pin this",
                                         data={"channel": "D0ANA", "ts": ts}))
        pins.append(sdb.execute("SELECT id FROM activities WHERE native_id = ?", (native_id,)).fetchone()[0])
    pin, replacement = pins
    original = inbox.save_reply_draft(sdb, tid, "Original draft", reply_to_activity_id=pin)
    snapshot = syncer.once(timeout=8)
    assert snapshot is not None
    c.call_from_thread(c.apply_snapshot, syncer, snapshot)
    if outcome == "stale-pin":
        inbox.delete_draft(sdb, original["id"])
        service_draft = inbox.save_reply_draft(sdb, tid, "Different target", reply_to_activity_id=replacement)
    else:
        service_draft = inbox.save_reply_draft(sdb, tid, "More recent draft", expected_reply_to_activity_id=pin)

    entered, release, post = threading.Event(), threading.Event(), rem.post

    def hold_call(target, path, payload, timeout):
        if path == "/call":
            entered.set()
            assert release.wait(5)
        return post(target, path, payload, timeout)

    monkeypatch.setattr(rem, "post", hold_call)
    if outcome == "timeout":
        monkeypatch.setattr(core, "REPLY_SAVE_TIMEOUT", 0)
    with local_rpc(c, tmp_path) as rpc:
        send = {"jsonrpc": "2.0", "id": 1, "method": "command.inbox.save_reply_draft",
                "params": {"origin": "view", "thread_id": tid, "body": "Desktop edit",
                           "expected_reply_to_activity_id": pin, "expected_revision": original["revision"]}}
        rpc.write(json.dumps(send).encode() + b"\n")
        rpc.flush()
        try:
            assert entered.wait(3)
            assert c.call_from_thread(inbox.reply_draft, c.db, tid)["body"] == "Desktop edit"
            assert inbox.reply_draft(sdb, tid) == service_draft
            assert rem.busy == 1
            if outcome == "timeout":
                answer = json.loads(rpc.readline())
                assert "result" not in answer and "may still be applied" in answer["error"]["message"]
        finally:
            release.set()
        if outcome != "timeout":
            answer = json.loads(rpc.readline())
    assert rem.drain(3) and rem.fresh.is_set()
    if outcome == "stale-pin":
        assert "error" in answer and "result" not in answer, answer
        assert answer["error"]["data"] == {"type": "inbox.DraftConflict"}
        assert answer["error"]["code"] == -32010 and "Slack target changed" in answer["error"]["message"]
        assert rem.unconfirmed == []
        assert inbox.reply_draft(sdb, tid) == service_draft
        rem.fresh.clear()
        snapshot = syncer.once(timeout=8)
        assert snapshot is not None
        c.call_from_thread(c.apply_snapshot, syncer, snapshot)
        assert c.call_from_thread(inbox.reply_draft, c.db, tid) == service_draft
    else:
        saved = inbox.reply_draft(sdb, tid)
        assert saved["body"] == "Desktop edit" and saved["reply_to_activity_id"] == pin
        assert saved["revision"] == service_draft["revision"] + 1
        if outcome == "accepted":
            assert answer["result"] == saved


def test_a_restarted_core_keeps_syncing_from_its_saved_base(service, laptop_core, tmp_path):
    """A second start finds base.db: the Syncer loads it on the main thread; the core must still apply on its own."""
    _, sdb, sock, tid = service
    first, _, _ = laptop_core
    copy = first.db_path
    rem, caps = remote.Remote(LocalLink(sock), remote.post), {}
    syncer = remote.Syncer(rem, copy, caps)
    assert syncer.base is not None  # read from base.db, on this thread
    c = core.Core(copy, None, rem, syncer)
    inbox.act(sdb, tid, inbox.Done())
    body = syncer.once(timeout=6)  # unconfirmed: asks with no wait, which may come before the Service notices
    body = body or syncer.once(timeout=6)
    c.call_from_thread(c.apply_snapshot, syncer, body)
    assert c.call_from_thread(inbox.get_thread, c.db, tid).status == "DONE"


def test_panels_cannot_send_schedule_or_undo(laptop_core):
    c, _, _ = laptop_core
    tomorrow = remote.encode(datetime.now(timezone.utc) + timedelta(days=1))
    refused = call(c, "command.inbox.schedule_draft", origin="panel", draft_id="x", send_at=tomorrow)
    assert refused["error"]["code"] == -32012 and "views" in refused["error"]["message"]
    assert call(c, "send.draft", origin="panel", draft_id="x", revision=1)["error"]["code"] == -32012
    no_origin = c.handle({"jsonrpc": "2.0", "id": 2, "method": "send.reply", "params": {"thread_id": "t", "text": "x"}})
    assert no_origin["error"]["code"] == -32012  # least privilege: an unnamed Origin is a Panel
    assert "result" in call(c, "cases.list", origin="panel")  # Panels still read


def test_prep_brief_rejects_panel_and_implicit_origin(laptop_core, monkeypatch):
    c, _, _ = laptop_core
    monkeypatch.setattr(remote, "post", lambda *a, **k: pytest.fail("Panel reached the Service"))
    meeting = {"meeting_id": "tana:event:site-visit"}
    assert call(c, "prep.brief", origin="panel", **meeting)["error"]["code"] == -32012
    no_origin = c.handle({"jsonrpc": "2.0", "id": 1, "method": "prep.brief", "params": meeting})
    assert no_origin["error"]["code"] == -32012


@pytest.mark.parametrize("params", [
    {},
    {"meeting_id": 2},
    {"meeting_id": "tana:text:brief"},
    {"meeting_id": "tana:event:site-visit", "brief": "https://example.test/other"},
])
def test_prep_brief_rejects_invalid_view_params_before_transport(laptop_core, monkeypatch, params):
    c, _, _ = laptop_core
    monkeypatch.setattr(remote, "post", lambda *a, **k: pytest.fail("invalid params reached the Service"))
    assert call(c, "prep.brief", **params)["error"]["code"] == -32602


def test_prep_brief_view_reads_fresh_without_writes_or_offline_replay(laptop_core, monkeypatch):
    c, rem, _ = laptop_core
    meeting = {"meeting_id": "tana:event:site-visit"}
    asked = []
    answers = iter([
        {"status": "ready", "text": "First visit Brief"},
        {"status": "missing"},
        {"status": "ready", "text": "Brief after reconnect"},
    ])

    def post(target, path, payload, timeout, **options):
        asked.append((path, payload))
        return 200, next(answers)

    monkeypatch.setattr(remote, "post", post)
    before = c.call_from_thread(lambda: c.db.total_changes)
    assert call(c, "prep.brief", **meeting)["result"] == {"status": "ready", "text": "First visit Brief"}
    assert call(c, "prep.brief", **meeting)["result"] == {"status": "missing"}
    rem.online = False
    assert call(c, "prep.brief", **meeting)["result"] == {"status": "unavailable"}
    assert asked == [("/prep/brief", meeting)] * 2
    rem.online = True
    rem.link.up = False
    assert call(c, "prep.brief", **meeting)["result"] == {"status": "unavailable"}
    assert asked == [("/prep/brief", meeting)] * 2
    rem.link.up = True
    assert call(c, "prep.brief", **meeting)["result"] == {"status": "ready", "text": "Brief after reconnect"}
    assert asked == [("/prep/brief", meeting)] * 3
    assert rem.pending.empty() and rem.unconfirmed == []
    assert c.call_from_thread(lambda: c.db.total_changes) == before


def test_prep_brief_does_not_block_local_api_queries(laptop_core, tmp_path, monkeypatch):
    c, _, _ = laptop_core
    release = threading.Event()

    def post(target, path, payload, timeout, **options):
        assert release.wait(5)
        return 200, {"status": "missing"}

    monkeypatch.setattr(remote, "post", post)
    path = tmp_path / "core.sock"
    server = core.serve(c, path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(3)
            conn.connect(str(path))
            with conn.makefile("rwb") as rpc:
                for id_, method, params in [
                    (1, "prep.brief", {"origin": "view", "meeting_id": "tana:event:site-visit"}),
                    (2, "cases.list", {}),
                ]:
                    rpc.write(json.dumps({"jsonrpc": "2.0", "id": id_, "method": method, "params": params}).encode() + b"\n")
                rpc.flush()
                assert json.loads(rpc.readline()) == {"jsonrpc": "2.0", "id": 2, "result": []}
                release.set()
                assert json.loads(rpc.readline()) == {"jsonrpc": "2.0", "id": 1, "result": {"status": "missing"}}
    finally:
        release.set()
        server.shutdown()
        server.server_close()


@contextmanager
def local_rpc(c, tmp_path):
    path = tmp_path / "core.sock"
    server = core.serve(c, path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(3)
            conn.connect(str(path))
            with conn.makefile("rwb") as rpc:
                yield rpc
    finally:
        server.shutdown()
        server.server_close()


def test_prep_brief_rejects_duplicate_meeting_id_on_local_socket(laptop_core, tmp_path, monkeypatch):
    c, _, _ = laptop_core
    looked_up = []

    def post(target, path, payload, timeout, **options):
        looked_up.append(payload)
        return 200, {"status": "missing"}

    monkeypatch.setattr(remote, "post", post)
    with local_rpc(c, tmp_path) as rpc:
        rpc.write(b'{"jsonrpc":"2.0","id":1,"method":"prep.brief","params":{"origin":"view",'
                  b'"meeting_id":"tana:event:site-visit","meeting_id":"tana:event:other"}}\n')
        rpc.flush()
        answer = json.loads(rpc.readline())
        assert answer["id"] == 1 and "error" in answer and "result" not in answer
        assert not looked_up
        rpc.write(b'{"jsonrpc":"2.0","id":2,"method":"cases.list"}\n')
        rpc.flush()
        assert json.loads(rpc.readline()) == {"jsonrpc": "2.0", "id": 2, "result": []}


@pytest.mark.parametrize("waited, status, relay_timeouts", [
    (None, "missing", [7]), (3, "missing", [4]), (8, "timeout", []),
], ids=["direct", "queued-partial-budget", "queued-expired"])
def test_prep_brief_deadline_includes_queue_wait(
    laptop_core, tmp_path, monkeypatch, waited, status, relay_timeouts,
):
    c, _, _ = laptop_core
    ticks, timeouts, jobs = [100.0], [], []
    submitted = threading.Event()
    monkeypatch.setattr(core.time, "monotonic", lambda: ticks[0])

    def submit(fn, *args, **kwargs):
        jobs.append((fn, args, kwargs))
        submitted.set()

    def post(target, path, payload, timeout, **options):
        timeouts.append(timeout)
        return 200, {"status": "missing"}

    monkeypatch.setattr(core, "ThreadPoolExecutor", lambda **options: SimpleNamespace(submit=submit))
    monkeypatch.setattr(remote, "post", post)
    if waited is None:
        answer = call(c, "prep.brief", meeting_id="tana:event:site-visit")
    else:
        with local_rpc(c, tmp_path) as rpc:
            rpc.write(b'{"jsonrpc":"2.0","id":1,"method":"prep.brief",'
                      b'"params":{"origin":"view","meeting_id":"tana:event:site-visit"}}\n')
            rpc.flush()
            assert submitted.wait(3)
            ticks[0] += waited
            fn, args, kwargs = jobs.pop()
            fn(*args, **kwargs)
            answer = json.loads(rpc.readline())
    assert answer["result"] == {"status": status}
    assert timeouts == relay_timeouts


def test_errors_are_json_rpc_errors(laptop_core):
    c, _, _ = laptop_core
    assert call(c, "no.such")["error"]["code"] == -32601
    assert call(c, "threads.queue", view="Nope")["error"]["code"] == -32602
    assert call(c, "threads.queue")["error"]["code"] == -32602
    assert call(c, "command.inbox.create_case", heading="x")["error"]["code"] == -32602
    assert call(c, "message.body", raw="../../etc/passwd")["error"]["code"] == -32602
    domain = call(c, "pipeline.page", name="nope")["error"]
    assert domain["code"] == -32010 and domain["data"] == {"type": "pipeline.Refused"}


def test_offline_reads_work_and_writes_are_refused(service, laptop_core):
    _, _, _, tid = service
    c, rem, _ = laptop_core
    rem.online, rem.problem = False, "Offline · read-only"
    assert "result" in call(c, "thread.view", thread_id=tid)
    refused = call(c, "command.inbox.act", thread_id=tid, action=remote.encode(inbox.Done()))
    assert refused["error"] == {"code": -32011, "message": "Offline · read-only"}


def test_a_change_on_the_service_arrives_as_a_rows_event(service, laptop_core):
    _, sdb, _, tid = service
    c, _, syncer = laptop_core
    got = []
    assert c.subscribe(got.append)["status"]["online"] is True
    inbox.act(sdb, tid, inbox.Wait())
    c.call_from_thread(c.apply_snapshot, syncer, syncer.once())
    for _ in range(100):
        if any(m["params"]["kind"] == "rows" for m in got):
            break
        threading.Event().wait(0.02)
    rows = [m["params"] for m in got if m["params"]["kind"] == "rows"]
    assert rows and rows[0]["data"]["changed"] and ["threads", tid] in rows[0]["data"]["changed"]
    assert c.call_from_thread(inbox.get_thread, c.db, tid).status == inbox.get_thread(sdb, tid).status == "SNOOZED"


def test_another_service_build_makes_the_core_read_only(laptop_core, monkeypatch):
    c, rem, syncer = laptop_core
    got = []
    c.subscribe(got.append)
    monkeypatch.setattr(core, "build", lambda: "aaaaaaa")
    syncer.service_build = "bbbbbbb"
    c.call_from_thread(c.check_copy)
    assert rem.online is False and "Update ready" in rem.problem
    for _ in range(100):
        if any(m["params"]["kind"] == "update" for m in got):
            break
        threading.Event().wait(0.02)
    assert [m["params"]["data"] for m in got if m["params"]["kind"] == "update"] == [
        {"service_build": "bbbbbbb", "build": "aaaaaaa"}]


def test_a_slow_subscriber_gets_missed():
    sent, gate = [], threading.Event()
    s = core.Subscriber(lambda m: (gate.wait(), sent.append(m)))
    for n in range(core.BACKLOG + 5):
        s.push({"jsonrpc": "2.0", "method": "event", "params": {"seq": n, "kind": "rows", "data": None}})
    gate.set()
    for _ in range(100):
        if any(m["params"]["kind"] == "missed" for m in sent):
            break
        threading.Event().wait(0.02)
    assert any(m["params"]["kind"] == "missed" for m in sent)


def test_message_body_strips_remote_fetches_and_load_images_fetches_on_request(laptop_core, monkeypatch):
    c, _, _ = laptop_core
    raw = (b"Content-Type: text/html\r\n\r\n<p>Deals</p><img src=\"https://t.example/p.gif\" alt=\"Weekly\">"
           b"<link rel=stylesheet href=\"https://t.example/s.css\">")
    sha = c.call_from_thread(files.store_raw, c.db, raw)
    body = call(c, "message.body", origin="panel", raw=sha)["result"]
    assert "t.example" not in body["html"] and "Weekly" in body["html"] and body["remote"] == 2
    monkeypatch.setattr(core, "fetch_image", lambda url: "data:image/gif;base64,R0lG")
    loaded = call(c, "message.load_images", raw=sha)["result"]
    assert 'src="data:image/gif;base64,R0lG"' in loaded["html"] and "s.css" not in loaded["html"]


def test_message_body_offers_compact_reply_but_keeps_original_html(laptop_core):
    c, _, _ = laptop_core
    raw = (b"Content-Type: text/html\r\nSubject: Re: Plans\r\n\r\n"
           b"<p>New answer.</p><div>-----Original Message-----</div><p>Earlier history.</p>")
    for message, compact in ((raw, "New answer."), (raw.replace(b"Re:", b"Fwd:"), None),
                             (raw.replace(b"<p>New answer.</p>", b""), None)):
        sha = c.call_from_thread(files.store_raw, c.db, message)
        body = call(c, "message.body", raw=sha)["result"]
        assert body.get("compact") == compact
        assert "Earlier history." in body["html"]


@pytest.mark.parametrize("subject,markup,compact", [
    ("Re: Outlook", '<p>New answer.</p><div id="divRplyFwdMsg">From: Alex</div><p>Earlier history.</p>', "New answer."),
    ("Re: Outlook inline reply", '<p>New answer.</p><blockquote><div id="divRplyFwdMsg">From: Alex</div>'
     '<p>Earlier history.</p></blockquote><p>Follow-up answer.</p>', "New answer.\n\nFollow-up answer."),
    ("Re: Gmail reply to forward", '<p>New answer.</p><div class="gmail_quote gmail_quote_container">'
     '<div class="gmail_attr">Am Dienstag schrieb Alex:</div>'
     '<blockquote class="gmail_quote"><div class="gmail_attr">---------- Forwarded message ---------</div>'
     '<p>Earlier history.</p></blockquote></div>', "New answer."),
    ("Re: Divider only", '<hr><div>-----Original Message-----</div><p>Earlier history.</p>', None),
    ("Updated subject", '<p>New answer.</p><blockquote class="gmail_quote">Earlier history.</blockquote>', "New answer."),
    ("Re: Renamed forward", '<p>My note.</p><div class="gmail_quote"><div class="gmail_attr">---------- Forwarded message ---------</div>'
     '<p>Forwarded body.</p><div class="gmail_quote">Earlier history.</div></div>', None),
    ("Re: Invalid link", '<p>New answer. <a href="https://[example.test">Link</a></p>'
     '<div>-----Original Message-----</div><p>Earlier history.</p>', None),
])
def test_message_body_only_compacts_reliable_reply_text(laptop_core, subject, markup, compact):
    c, _, _ = laptop_core
    raw = f"Content-Type: text/html\r\nSubject: {subject}\r\nIn-Reply-To: <old@example.test>\r\n\r\n{markup}".encode()
    sha = c.call_from_thread(files.store_raw, c.db, raw)
    body = call(c, "message.body", raw=sha)["result"]
    assert "Earlier history." in body["html"]
    assert body.get("compact") == compact


@pytest.mark.parametrize("subject", ["Weekly newsletter", "Re: Weekly newsletter"])
def test_message_body_keeps_newsletter_rich(laptop_core, subject):
    c, _, _ = laptop_core
    raw = (f"Content-Type: text/html\r\nSubject: {subject}\r\n\r\n"
           "<p>Weekly update.</p><img src='https://t.example/photo.png'><p>Unsubscribe.</p>").encode()
    sha = c.call_from_thread(files.store_raw, c.db, raw)
    body = call(c, "message.body", raw=sha)["result"]
    assert body.get("compact") is None
    assert "Unsubscribe." in body["html"] and body["remote"] == 1


def test_upload_stages_a_file_through_the_service_upload_page(service, laptop_core, tmp_path, monkeypatch):
    path, sdb, _, tid = service
    c, _, _ = laptop_core
    server = serve.files_server(path, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(core, "FILES", ("127.0.0.1", server.server_address[1]))
    (tmp_path / "contract.pdf").write_bytes(b"%PDF-1.4 test")
    try:
        out = call(c, "upload", owner_kind="thread", owner_id=tid, path=str(tmp_path / "contract.pdf"))["result"]
    finally:
        server.shutdown()
        server.server_close()
    assert [f["name"] for f in out] == ["contract.pdf"]
    assert [s["name"] for s in inbox.staged(sdb, thread_id=tid)] == ["contract.pdf"]


def test_the_socket_is_private_and_carries_calls_and_events(demo_core, tmp_path):
    path = tmp_path / "run" / "comms-terminal" / "core.sock"
    server = core.serve(demo_core, path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        s = socket.socket(socket.AF_UNIX)
        s.connect(str(path))
        f = s.makefile("rwb")

        def send(req):
            f.write(json.dumps(req).encode() + b"\n")
            f.flush()
        send({"jsonrpc": "2.0", "id": 1, "method": "events.subscribe"})
        assert json.loads(f.readline())["result"]["status"]["online"] is True
        send({"jsonrpc": "2.0", "id": 2, "method": "command.inbox.create_case",
              "params": {"origin": "view", "title": "From the App"}})
        lines = [json.loads(f.readline()) for _ in range(2)]
        assert {m.get("id") for m in lines} == {2, None}
        assert next(m for m in lines if m.get("method") == "event")["params"]["kind"] == "rows"
        f.write(b"not json\n")
        f.flush()
        assert json.loads(f.readline())["error"]["code"] == -32700
        s.close()
    finally:
        server.shutdown()
        server.server_close()


def test_context_asks_the_service_and_says_why_a_source_failed(monkeypatch):
    """AS-CONF-11: the App's Context sources come through the Service, as the Console's ContextSection."""
    from types import SimpleNamespace

    from comms_terminal import remote
    asked = []

    def stub(socket, source):
        def fetch(emails, domains):
            asked.append((socket, source, emails, domains))
            if source == "linear":
                raise remote.ReplyError("Linear refused")
            return None if source == "tana" else {"people": [], "companies": [], "tasks": []}
        return fetch
    monkeypatch.setattr(remote, "socket_context", stub)
    fake = SimpleNamespace(_socket=lambda: "/run/svc.sock")
    assert core.Core.context(fake, "attio", ["a@x.test"], ["x.test"]) == {"answer": {"people": [], "companies": [], "tasks": []}, "error": None}
    assert core.Core.context(fake, "tana", ["a@x.test"], []) == {"answer": None, "error": None}
    assert core.Core.context(fake, "linear", [], ["x.test"]) == {"answer": None, "error": "Linear refused"}
    assert asked[0] == ("/run/svc.sock", "attio", ["a@x.test"], ["x.test"])
    assert core.Core.context(SimpleNamespace(_socket=lambda: None), "attio", [], []) == {"answer": None, "error": None}


def test_drafts_answer_with_names_problems_and_the_editor_details(demo_core):
    """Phase 4 (D67, D73, D75, D89): the Drafts list names recipients; draft.view carries the editor's labels and
    Captured history; draft.problem is the Console's pre-check; today.side fills a Paused row's pane."""
    db = inbox.connect(demo_core.db_path)
    conn = db.execute("SELECT id, self_id FROM connections WHERE platform IN ('gmail', 'fastmail')").fetchone()
    d = inbox.save_draft(db, dict(connection_id=conn[0], kind="email", sender=conn[1] or "", to="nobody@example.test",
                                  cc="", subject="", body="Hi"))
    row = next(r for r in call(demo_core, "drafts.list")["result"] if r["id"] == d["id"])
    assert row["recipient"] == "nobody@example.test"
    view = call(demo_core, "draft.view", draft_id=d["id"])["result"]
    assert view["connection"].endswith(conn[1] or "") and view["channel"] == "email" and view["new_title"] == "New email"
    assert view["history"] == [] and view["history_note"] == "No captured match · prior contact unknown."
    assert any(c["id"] == conn[0] for c in view["connections"])
    assert call(demo_core, "draft.problem", values=view["draft"])["result"] == "Add a subject"
    person = db.execute("SELECT id, display_name FROM persons").fetchone()
    lines = call(demo_core, "today.side", kind="paused", id=str(person[0]))["result"]
    assert lines[0] == [[person[1], None, True, None]]
    assert lines[-1][0][0] == "r resume · f finish · enter opens the Person"


@pytest.mark.parametrize("prep_minutes, travel_minutes, failed, prep_shown, travel_shown, leave_shown", [
    (None, None, True, "unknown", "unknown", "unknown"),
    (0, 0, True, "0m", "0m", "12:00"),
    (None, 7, True, "unknown", "7m", "11:53"),
    (17, 0, False, "17m", "0m", "12:00"),
])
def test_app_today_prep_keeps_missing_times_distinct_from_zero(
    demo_core, monkeypatch, prep_minutes, travel_minutes, failed, prep_shown, travel_shown, leave_shown,
):
    """P10: Today Detail reads raw Prep times, even after a failed refresh, without changing the old view."""
    import re

    from comms_terminal import clock

    now = datetime(2026, 11, 16, 14, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: now)
    event = "tana:event:walkthrough"
    brief = "https://example.test/walkthrough"
    with inbox.connect(demo_core.db_path) as db:
        db.execute(
            "INSERT INTO preps (event_uri, title, start_at, end_at, has_prep, brief, prep_minutes, travel_minutes, prepped)"
            " VALUES (?, 'Site walkthrough', ?, ?, 1, ?, ?, ?, 1)",
            (event, "2026-11-16T16:00:00+00:00", "2026-11-16T17:00:00+00:00", brief, prep_minutes, travel_minutes),
        )
        db.execute("INSERT INTO prep_read (id, at, error) VALUES (1, ?, ?)",
                   (now.isoformat(), "Tana unreadable" if failed else None))
    before = demo_core.call_from_thread(lambda: demo_core.db.total_changes)

    def detail(kind):
        answer = call(demo_core, "today.side", kind=kind, id=event)
        assert "result" in answer, answer
        lines = answer["result"]
        text = " ".join(" ".join(segment[0] for segment in line) for line in lines)
        return re.sub(r"\s+", " ", text).lower(), [seg[3] for line in lines for seg in line if seg[3]]

    text, links = detail("prep_today")
    assert "site walkthrough" in text
    assert ("not prepared" if failed else "prepped") in text, text
    assert bool(re.search(r"last[ -](known|synced)", text)) is failed, text
    for label, value in [("prep", prep_shown), ("travel", travel_shown), ("leave by", leave_shown)]:
        assert re.search(rf"\b{label}:? {value}\b", text), text
    assert links == [brief]

    legacy, legacy_links = detail("promise")
    legacy_work = (prep_minutes or 0) if failed else 0  # Prepped formerly showed remaining work, not raw Prep.
    assert f"prep {legacy_work}m" in legacy and f"travel {travel_minutes or 0}m" in legacy
    assert f"leave by {'11:53' if travel_minutes else '12:00'}" in legacy
    assert not re.search(r"last[ -](known|synced)", legacy) and legacy_links == [f"'{brief}'"]
    assert demo_core.call_from_thread(lambda: demo_core.db.total_changes) == before


def test_an_answer_that_only_confirms_a_laptop_write_reloads_nothing(service, laptop_core):
    """The Service's answer to the App's own write leaves the copy as it was: no second rows event, so the views do
    not reload again while the next Thread opens."""
    _, _, _, tid = service
    c, rem, syncer = laptop_core
    call(c, "command.inbox.act", thread_id=tid, action=remote.encode(inbox.Done()))
    assert rem.drain(10)
    got = []
    c.subscribe(got.append)
    body = syncer.once(timeout=6)
    body = body or syncer.once(timeout=6)  # the first may come before the Service notices
    assert body and body.get("changes")
    c.call_from_thread(c.apply_snapshot, syncer, body)
    threading.Event().wait(0.1)
    assert syncer.changed == [] and not [m for m in got if m["params"]["kind"] == "rows"]
    assert c.call_from_thread(inbox.get_thread, c.db, tid).status == "DONE"


def test_calendar_queries_print_local_times_and_lay_out_the_month_and_today(demo_core, monkeypatch):
    """AS-CAL-9 (local offsets), calendar.month cells and today.calendar's next matching the bottom bar."""
    from datetime import date
    from comms_terminal import calendar, clock
    monkeypatch.setenv("TZ", "America/Halifax")
    import time
    time.tzset()
    now = datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc)  # 12:00 Halifax
    monkeypatch.setattr(clock, "now", lambda: now)
    db = inbox.connect(demo_core.db_path)
    calendar.sync(db, "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nX-WR-CALNAME:jeremy@agentmaple.com\r\nBEGIN:VEVENT\r\n"
                      "DTSTAMP:20261020T150000Z\r\nUID:late\r\nSUMMARY:Agent Maple: Late call\r\nDTSTART:20261202T220000Z\r\n"
                      "DTEND:20261202T230000Z\r\nORGANIZER:mailto:jeremy@agentmaple.com\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    db.close()
    found = call(demo_core, "calendar.events", start="2026-12-02", end="2026-12-03")["result"]
    assert [e["start"] for e in found] == ["2026-12-02T18:00:00-04:00"]
    weeks = call(demo_core, "calendar.month", month="2026-12")["result"]["weeks"]
    cell = next(c for w in weeks for c in w if c["date"] == "2026-12-02")
    assert cell["today"] and [(c["time"], c["kind"], c["title"]) for c in cell["chips"]
                              if c["label"] is None] == [("18:00", "block", "Late call")]
    pane = call(demo_core, "today.calendar")["result"]
    assert pane["next"]["title"] == "Late call" and pane["next"]["left"] == 360
    assert [d["date"] for d in pane["days"]] == ["2026-12-02", "2026-12-03"] and pane["days"][0]["now_min"] == 720
    assert call(demo_core, "shell.summary")["result"]["next"]["title"] == "Agent Maple: Late call"
    assert date.fromisoformat(pane["days"][1]["date"]) - date.fromisoformat(pane["days"][0]["date"]) == timedelta(days=1)
