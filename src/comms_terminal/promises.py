"""Promises (ADR 0024, 0027; .agents/prd/2026-11-18-promises.md): what specific People expect Jeremy to do by a
time. Only an agent changes them, through the CLI, and every change cites an Origin (FR-PR-3, FR-PR-4): an
Activity, a Customer request, a Tana node, Jeremy's own recorded words, an Event revision, or, for the work log,
a saved Draft revision. Slack-time, Urgent, At risk and Overdue are worked
out from the time, the work and the travel (FR-PR-7), never stored.

A Promise is Tentative, Open, Fulfilled or Cancelled. Cancelled needs an Origin showing the Person knows, or, for a
Tentative promise, evidence it was never owed (FR-PR-5; GLOSSARY). Linking an Enrollment lets the Promise's time set
that Enrollment's start (FR-PR-14).

The "captured up to" mark (FR-PR-10) is the last Activity whose Promise changes the capture agent has written; it
only moves forward, in Activity insertion order, so a late Call transcript (an EDIT Activity) is still read.

A Tentative promise that reaches its At risk point unsettled Becomes real: from then on it shows and alerts as an
owed Promise (Jeremy, 2026-12-20). This is worked out, like At risk, so the Service never writes a change without an
Origin; an agent's `become_real` with evidence still records it.

When an owed Promise first goes At risk, and again when it first goes Urgent or Overdue, the Service sends Jeremy one SMS (FR-PR-18, ADR 0026), and only
once Jeremy's own mobile is set.

Interface: record, become_real, change, fulfil, cancel, link, advance_capture, capture_draft_progress, set_alert_mobile
reply_to_notes (writers); find, promise, view, kept, slack_time, capture_mark, pending, alert_mobile (readers); alert and
send_note_reply (the Service's wake pass).
"""

import json
import logging
import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

from . import calendar, clock, commands, inbox
from .writers import writer

STATES = ("TENTATIVE", "OPEN", "FULFILLED", "CANCELLED")
OPEN_STATES = ("TENTATIVE", "OPEN")
ORIGINS = ("activity", "customer_request", "tana", "words", "calendar", "draft")
ORIGIN_HELP = "activity:ID, customer_request:ID, tana:ID, words:TEXT, calendar:REVISION, or draft:ID@REVISION (work log only)"
LINKS = ("thread", "case", "issue", "draft", "enrollment", "tana", "url")
DUE_TIME = time(17)  # a Promise given only a day is due at 17:00 Jeremy's time
NO_UNDO = "Promises change only by an agent with an Origin (ADR 0024); record a new change instead"
SECTIONS = ("overdue", "urgent", "at_risk", "today", "this_week", "later", "tentative")


class Refused(ValueError):
    """A Promise change the rules do not allow; the message says why."""


def _local():
    from .sequences import LOCAL
    return LOCAL


def due_from(text: str) -> datetime:
    """A time as an agent writes it: YYYY-MM-DD (17:00 Jeremy's time), YYYY-MM-DD HH:MM (his time), or ISO with an
    offset."""
    text = text.strip()
    try:
        day = date.fromisoformat(text)
    except ValueError:
        when = datetime.fromisoformat(text.replace(" ", "T"))
        return (when if when.tzinfo else when.replace(tzinfo=_local())).astimezone(timezone.utc)
    return datetime.combine(day, DUE_TIME, _local()).astimezone(timezone.utc)


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat()


def origin_from(text: str) -> dict:
    """Parse a typed Origin; Calendar and Draft refer to exact revisions."""
    kind, sep, value = (text or "").partition(":")
    if not sep or kind not in ORIGINS or not value.strip():
        raise Refused(f"an Origin is {ORIGIN_HELP}")
    return {"kind": kind, "words": value.strip()} if kind == "words" else {"kind": kind, "ref": value.strip()}


def _agent_only() -> None:
    """Jeremy reads Promises in the Console and the App; only an agent's CLI or the Service changes them (ADR 0024)."""
    if commands.current_source() in ("console", "app"):
        raise Refused("only an agent changes Promises; tell an agent what to change (ADR 0024)")


def _origin(db, origin: dict | None, *, draft_work_log: bool = False, current_activity: bool = False) -> tuple:
    _agent_only()
    if not origin or origin.get("kind") not in ORIGINS:
        raise Refused("every change to a Promise cites its Origin (ADR 0024)")
    kind = origin["kind"]
    if kind == "words":
        words = (origin.get("words") or "").strip()
        if not words:
            raise Refused("an Origin of Jeremy's words needs the words")
        return kind, None, words, None
    ref = (origin.get("ref") or "").strip()
    if not ref:
        raise Refused(f"a {kind} Origin needs its id")
    if kind == "activity":
        activity = db.execute("SELECT thread_id, id, target_id FROM activities WHERE id = ?", (ref,)).fetchone()
        if activity is None:
            raise Refused(f"no Activity {ref}")
        if current_activity:
            _, _, messages = inbox.thread_text(db, activity["thread_id"],
                                               message_ids=[activity["target_id"] or activity["id"]])
            if not any(m["revision"] == ref and not m["deleted"] for m in messages):
                raise Refused("the Activity Origin is not the current visible revision; reread the Thread")
    evidence = None
    if kind == "calendar":
        if not (evidence := calendar.promise_evidence(db, ref)):
            raise Refused("the Calendar Origin must cite one current Event revision from events --evidence")
    elif kind == "draft":
        if not draft_work_log:
            raise Refused("a Draft Origin is only evidence of work for the Work log, not sending")
        parts = re.fullmatch(r"([a-zA-Z0-9_-]+)@([1-9][0-9]*)", ref)
        saved = db.execute("SELECT revision, updated_at FROM composition_drafts WHERE id = ? AND sending_at IS NULL",
                           (parts[1],)).fetchone() if parts else None
        if not saved or str(saved["revision"]) != parts[2]:
            raise Refused("the Draft Origin must cite the exact current unsent Draft as draft:ID@REVISION")
        evidence = {"revision": saved["revision"], "saved_at": saved["updated_at"]}
    return kind, ref, None, evidence


def _log(db, promise_id: str, change: str, origin: tuple, now: datetime, **detail) -> None:
    kind, ref, words, evidence = origin
    if evidence is not None:
        detail[kind] = evidence
    db.execute("INSERT INTO promise_changes (promise_id, at, change, detail, origin_kind, origin_ref, words)"
               " VALUES (?, ?, ?, ?, ?, ?, ?)", (promise_id, _iso(now), change, json.dumps(detail, default=str),
                                                 kind, ref, words))


def find(db, promise_id: str):
    row = db.execute("SELECT * FROM promises WHERE id = ?", (promise_id,)).fetchone()
    if row is None:
        raise KeyError(f"no Promise {promise_id}")
    return row


def _set_people(db, promise_id: str, people: list[str]) -> None:
    if not people:
        raise Refused("a Promise is owed to one or more People")
    for person_id in people:
        if not db.execute("SELECT 1 FROM persons WHERE id = ?", (person_id,)).fetchone():
            raise Refused(f"no Person {person_id}")
    db.execute("DELETE FROM promise_people WHERE promise_id = ?", (promise_id,))
    db.executemany("INSERT INTO promise_people (promise_id, person_id) VALUES (?, ?)",
                   [(promise_id, p) for p in dict.fromkeys(people)])


def _starts(db, promise_id: str, due_at: str, now: datetime) -> None:
    """Each linked Enrollment starts on the Promise's day (FR-PR-14)."""
    from . import sequences
    day = datetime.fromisoformat(due_at).astimezone(_local()).date()
    for (eid,) in db.execute("SELECT target FROM promise_links WHERE promise_id = ? AND kind = 'enrollment'",
                             (promise_id,)).fetchall():
        sequences.reschedule(db, eid, day, now=now)


def _label(row, words: str) -> None:
    commands.label(f"Promise {words}: {row['what']}")
    commands.target("promises", row["id"])
    commands.not_undoable(NO_UNDO)


@writer("write")
def record(db, what: str, people: list[str], due_at: datetime, origin: dict, *, inferred: bool = False,
           work_minutes: int = 0, travel_minutes: int = 0, tentative: bool = False,
           work_log: str = "", now: datetime | None = None) -> str:
    """A new Promise (FR-PR-1); Tentative when the agent is not yet sure it is owed."""
    now = now or clock.now()
    o = _origin(db, origin)
    if not (what or "").strip():
        raise Refused("a Promise says what is owed")
    if work_minutes < 0 or travel_minutes < 0:
        raise Refused("work and travel are minutes, 0 or more")
    pid = db.execute("INSERT INTO promises (what, due_at, due_inferred, work_minutes, travel_minutes, state,"
                     " created_at, work_log) VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                     (what.strip(), _iso(due_at), int(inferred), work_minutes, travel_minutes,
                      "TENTATIVE" if tentative else "OPEN", _iso(now), work_log)).fetchone()[0]
    _set_people(db, pid, people)
    _log(db, pid, "recorded", o, now, due_at=_iso(due_at), tentative=tentative,
         **({"work_log": work_log} if work_log else {}))
    _label(find(db, pid), "recorded")
    return pid


def _open(db, promise_id: str):
    row = find(db, promise_id)
    if row["state"] not in OPEN_STATES:
        raise Refused(f"the Promise is already {row['state'].title()}")
    return row


@writer("write")
def become_real(db, promise_id: str, origin: dict, *, now: datetime | None = None) -> None:
    """A Tentative promise is owed after all (Become real)."""
    now = now or clock.now()
    o = _origin(db, origin)
    row = find(db, promise_id)
    if row["state"] != "TENTATIVE":
        raise Refused("only a Tentative promise becomes real")
    db.execute("UPDATE promises SET state = 'OPEN' WHERE id = ?", (promise_id,))
    _log(db, promise_id, "firmed", o, now)  # stored name kept from before "Become real" (Jeremy, 2026-12-20)
    _label(row, "became real")


def _keep_work_log(previous: str, updated: str | None) -> None:
    """The first line is editable; do not let a stale full-text write lose another agent's notes."""
    if updated is None:
        return
    entries = previous.partition("\n")[2].rstrip("\n")
    notes = updated.partition("\n")[2].rstrip("\n")
    if entries.strip() and notes != entries and not notes.startswith(entries + "\n"):
        raise Refused("keep the existing Work log entries; reread the Promise before updating")


def _review_changes(db, promise_id, limit=1):
    return db.execute(
        "SELECT id, change, detail, origin_kind, origin_ref, words FROM promise_changes"
        " WHERE promise_id = ? ORDER BY rowid DESC LIMIT ?", (promise_id, limit)).fetchall()


def _check_review(db, promise_id, expected, origin, *, retry=None, after=None):
    """Compare inside the writer. Only the immediate, exact committed retry may use the previous revision."""
    if expected is None:
        return
    changes = _review_changes(db, promise_id, 2)
    if changes:
        latest, *previous = changes
        if latest["id"] == expected:
            return
        if (previous and previous[0]["id"] == expected and latest["change"] == retry
                and (latest["origin_kind"], latest["origin_ref"], latest["words"]) == origin[:3]
                and (after is None or json.loads(latest["detail"]).get("after") == after)):
            return
    raise Refused("the reviewed revision changed; reread the Promise before updating")


@writer("write")
def change(db, promise_id: str, origin: dict, *, what: str | None = None, due_at: datetime | None = None,
           inferred: bool | None = None, work_minutes: int | None = None, travel_minutes: int | None = None,
           people: list[str] | None = None, work_log: str | None = None, if_current: str | None = None,
           now: datetime | None = None) -> None:
    """Changes an owed Promise or records work progress; the history keeps the old values."""
    now = now or clock.now()
    work_log_only = work_log is not None and all(
        v is None for v in (what, due_at, inferred, work_minutes, travel_minutes, people))
    o = _origin(db, origin, draft_work_log=work_log_only, current_activity=if_current is not None)
    row = _open(db, promise_id)
    _keep_work_log(row["work_log"], work_log)
    fields, before = {}, {}
    for name, value in (("what", what), ("due_at", _iso(due_at) if due_at else None),
                        ("due_inferred", None if inferred is None else int(inferred)),
                        ("work_minutes", work_minutes), ("travel_minutes", travel_minutes), ("work_log", work_log)):
        if value is not None and value != row[name]:
            if name.endswith("_minutes") and value < 0:
                raise Refused("work and travel are minutes, 0 or more")
            fields[name], before[name] = value, row[name]
    retry = "changed" if work_log_only and not fields else None
    _check_review(db, promise_id, if_current, o, retry=retry, after={"work_log": work_log} if retry else None)
    if fields:
        db.execute(f"UPDATE promises SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                   (*fields.values(), promise_id))
    if people is not None:
        before["people"] = [r[0] for r in db.execute("SELECT person_id FROM promise_people WHERE promise_id = ?",
                                                     (promise_id,))]
        _set_people(db, promise_id, people)
        fields["people"] = people
    if not fields:
        if work_log is not None:
            return  # retry of the same work log is not another change or Command
        raise Refused("nothing to change")
    _log(db, promise_id, "changed", o, now, before=before, after=fields)
    if "due_at" in fields:
        _starts(db, promise_id, fields["due_at"], now)
    _label(row, "changed")


@writer("write")
def fulfil(db, promise_id: str, origin: dict, *, at: datetime | None = None, actual_minutes: int | None = None,
           work_log: str | None = None, if_current: str | None = None, now: datetime | None = None) -> None:
    """The Promise was kept, as its Origin shows; late when after its time. actual_minutes is the work it took,
    when the evidence shows it (FR-PR-21)."""
    now = now or clock.now()
    o = _origin(db, origin, current_activity=if_current is not None)
    row = find(db, promise_id)
    if row["state"] not in OPEN_STATES:
        if (row["state"] == "FULFILLED" and work_log is not None and work_log == row["work_log"]
                and row["actual_minutes"] == actual_minutes and (at is None or row["closed_at"] == _iso(at))
                and db.execute("SELECT 1 FROM promise_changes WHERE promise_id = ? AND change = 'fulfilled'"
                               " AND origin_kind = ? AND origin_ref IS ? AND words IS ?",
                               (promise_id, *o[:3])).fetchone()):
            _check_review(db, promise_id, if_current, o, retry="fulfilled")
            return  # exact retry of a combined Work log and Fulfil command
        _check_review(db, promise_id, if_current, o)
        raise Refused(f"the Promise is already {row['state'].title()}")
    _check_review(db, promise_id, if_current, o)
    _keep_work_log(row["work_log"], work_log)
    if actual_minutes is not None and actual_minutes < 0:
        raise Refused("actual is minutes, 0 or more")
    kept = _iso(at or now)
    db.execute("UPDATE promises SET state = 'FULFILLED', closed_at = ?, actual_minutes = ?,"
               " work_log = coalesce(?, work_log) WHERE id = ?", (kept, actual_minutes, work_log, promise_id))
    changed = {"before": {"work_log": row["work_log"]}, "after": {"work_log": work_log}} if (
        work_log is not None and row["work_log"] != work_log) else {}
    _log(db, promise_id, "fulfilled", o, now, at=kept, late=kept > row["due_at"], actual_minutes=actual_minutes, **changed)
    _label(row, "fulfilled")


@writer("write")
def cancel(db, promise_id: str, origin: dict, *, now: datetime | None = None) -> None:
    """No longer owed: the Person knows, or a Tentative promise was never owed. Never silent (FR-PR-5)."""
    now = now or clock.now()
    o = _origin(db, origin)
    row = _open(db, promise_id)
    db.execute("UPDATE promises SET state = 'CANCELLED', closed_at = ? WHERE id = ?", (_iso(now), promise_id))
    _log(db, promise_id, "cancelled", o, now)
    _label(row, "cancelled")


@writer("write")
def link(db, promise_id: str, kind: str, target: str, origin: dict, *, now: datetime | None = None) -> None:
    """Adds context (FR-PR-6). An Enrollment link starts that Enrollment on the Promise's day (FR-PR-14)."""
    now = now or clock.now()
    o = _origin(db, origin)
    row = find(db, promise_id)
    if kind not in LINKS:
        raise Refused(f"a link is one of {', '.join(LINKS)}")
    if not (target or "").strip():
        raise Refused("a link needs its target")
    db.execute("INSERT OR IGNORE INTO promise_links (promise_id, kind, target) VALUES (?, ?, ?)",
               (promise_id, kind, target.strip()))
    _log(db, promise_id, "linked", o, now, kind=kind, target=target.strip())
    if kind == "enrollment" and row["state"] in OPEN_STATES:
        _starts(db, promise_id, row["due_at"], now)
    _label(row, f"linked to {kind}")


_DRAFT_READY = "Reply Draft ready to send (not sent)."
_DRAFT_READY_LINE = re.compile(
    r"(?:[-*] )?(?:\d{4}-\d{2}-\d{2}(?:: | [–—-] ))?(?:(?:reply )?draft (?:is )?)?"
    r"ready(?: to send)?(?:[ (;,.\-]+(?:but )?(?:not sent|unsent)\)?)?\.?", re.IGNORECASE)


def _draft_progress_logged(db, promise_id: str, draft_id: str) -> bool:
    # A full Work log carries earlier entries forward; only the lines added by a Draft Origin count for that Draft.
    for (raw,) in db.execute(
            "SELECT detail FROM promise_changes WHERE promise_id = ? AND change = 'changed'"
            " AND origin_kind = 'draft' AND instr(origin_ref, ?) = 1", (promise_id, f"{draft_id}@")):
        detail = json.loads(raw)
        before = Counter(detail.get("before", {}).get("work_log", "").splitlines())
        after = Counter(detail.get("after", {}).get("work_log", "").splitlines())
        if any(_DRAFT_READY_LINE.fullmatch(line.strip()) for line in after - before):
            return True
    return False


@writer("write")
def capture_draft_progress(db, *, now: datetime | None = None) -> int:
    """Record the newest ready, explicitly linked Reply Draft for each Open Promise, without sending or closing."""
    _agent_only()
    now = now or clock.now()
    # The outer writer holds the transaction: link, Draft revision, send locks and Promise revision cannot race.
    candidates = db.execute(
        "SELECT p.id AS promise_id, p.work_log, COALESCE(dt.merged_into, dt.id) AS reply_thread, d.* FROM promises p"
        " JOIN promise_links l ON l.promise_id = p.id AND l.kind = 'draft'"
        " JOIN composition_drafts d ON d.id = l.target JOIN threads dt ON dt.id = d.thread_id"
        " WHERE p.state = 'OPEN' AND d.sending_at IS NULL AND d.send_at IS NULL AND d.needs_edit = 0"
        " AND NOT EXISTS (SELECT 1 FROM actions a WHERE a.target = d.id AND a.kind = 'send'"
        " AND a.state IN ('scheduled', 'running'))"
        " ORDER BY p.id, d.updated_at DESC, d.id DESC").fetchall()
    seen = set()
    count = 0
    for row in candidates:
        pid, did = row["promise_id"], row["id"]
        if pid in seen or row["reply_thread"] not in _evidence_threads(db, pid):
            continue
        try:
            staged = inbox.staged_files(db, draft_id=did)
            # As in inbox._claim_send, constructing the Reply steps with no Sender performs only local checks.
            inbox._reply_send(db, dict(row), staged, None, now)
        except ValueError:
            continue
        if row["kind"] == "email" and not row["to"].strip():
            continue
        seen.add(pid)  # don't fall back to an older Draft once the newest eligible one is known
        if _draft_progress_logged(db, pid, did):
            continue
        try:
            day = clock.local(datetime.fromisoformat(row["updated_at"])).date()
        except (ValueError, OverflowError):
            raise Refused("Draft has an invalid saved time") from None
        entry = f"{day}: {_DRAFT_READY}"
        log = row["work_log"]
        status, newline, notes = log.partition("\n")
        if not status.strip():
            log = _DRAFT_READY + newline + notes
        if not log.endswith("\n"):
            log += "\n"
        changes = _review_changes(db, pid)
        if not changes:
            raise Refused("Open Promise has no review revision")
        change(db, pid, origin_from(f"draft:{did}@{row['revision']}"), work_log=log + entry,
               if_current=changes[0]["id"], now=now)
        count += 1
    if count:
        commands.label("Reply Draft progress recorded")
    return count


def capture_mark(db) -> dict | None:
    """Where capture is: the Activity (`activity_id`, its `occurred_at`) and when the mark moved (`at`)."""
    row = db.execute("SELECT c.*, a.occurred_at FROM promise_capture c LEFT JOIN activities a ON a.id = c.activity_id"
                     " WHERE c.id = 1").fetchone()
    return dict(row) if row else None


@writer("write")
def advance_capture(db, activity_id: str, *, now: datetime | None = None) -> None:
    """Moves "captured up to" to this Activity, once its Promise changes are written; never backwards."""
    now = now or clock.now()
    _agent_only()
    found = db.execute("SELECT rowid FROM activities WHERE id = ?", (activity_id,)).fetchone()
    if found is None:
        raise Refused(f"no Activity {activity_id}")
    mark = capture_mark(db)
    if mark and found[0] <= mark["activity_rowid"]:
        raise Refused("captured up to is already at or past that Activity")
    db.execute("INSERT INTO promise_capture (id, activity_rowid, activity_id, at) VALUES (1, ?, ?, ?)"
               " ON CONFLICT (id) DO UPDATE SET activity_rowid = excluded.activity_rowid,"
               " activity_id = excluded.activity_id, at = excluded.at", (found[0], activity_id, _iso(now)))
    commands.label("Promises captured up to a new Activity")
    commands.not_undoable(NO_UNDO)


def pending(db, limit: int = 50) -> list[dict]:
    """The Activities after "captured up to", oldest first, with who wrote each (None = Jeremy) and whether it is
    a Note to self: from Jeremy's own mobile, the alerts mobile, to the Work number (ADR 0028). A Call transcript
    is an EDIT from Jeremy, so it counts when the call it belongs to came from that mobile."""
    mark = capture_mark(db)
    rows = db.execute(
        "SELECT a.rowid AS seq, a.id, a.kind, a.occurred_at, a.thread_id, t.title, a.identity_id, a.target_id,"
        " p.display_name AS author, a.content, COALESCE(ci.kind = 'phone' AND ci.value ="
        " (SELECT value FROM service_settings WHERE name = 'alert_mobile'), 0) AS note_to_self"
        " FROM activities a JOIN threads t ON t.id = a.thread_id"
        " LEFT JOIN activities ta ON a.kind = 'EDIT' AND ta.id = a.target_id"
        " LEFT JOIN identities ci ON ci.id = COALESCE(a.identity_id, ta.identity_id)"
        " LEFT JOIN identities i ON i.id = a.identity_id LEFT JOIN persons p ON p.id = i.person_id"
        " WHERE a.rowid > ? ORDER BY a.rowid LIMIT ?", (mark["activity_rowid"] if mark else 0, limit)).fetchall()
    return [dict(r) | {"note_to_self": bool(r["note_to_self"])} for r in rows]


def slack_time(row, now: datetime) -> int:
    """Minutes left before its time, less its work and travel (FR-PR-7); negative when it can no longer fit."""
    left = (datetime.fromisoformat(row["due_at"]) - now).total_seconds() // 60
    return int(left) - row["work_minutes"] - row["travel_minutes"]


URGENT_TIMES, AT_RISK_TIMES = 2, 12  # time left under 2x / 12x the work and travel (FR-PR-7; Jeremy, 2026-11-20)


def risk(row, now: datetime) -> str | None:
    """'overdue' past its time; 'urgent' when the time left is under twice its work and travel, 'at_risk' under
    twelve times (a 2-hour task: Urgent 4 hours before, At risk 24 hours before) (FR-PR-7); else None."""
    if row["state"] not in OPEN_STATES:
        return None
    if datetime.fromisoformat(row["due_at"]) <= now:
        return "overdue"
    left, need = slack_time(row, now) + row["work_minutes"] + row["travel_minutes"], row["work_minutes"] + row["travel_minutes"]
    return "urgent" if left < URGENT_TIMES * need else "at_risk" if left < AT_RISK_TIMES * need else None


def kept(db, limit: int = 100) -> list[dict]:
    """Fulfilled Promises, newest first, with their estimated work and travel and the work they actually took:
    what the capture agent estimates a new Promise from (FR-PR-21)."""
    return [dict(r) for r in db.execute(
        "SELECT id, what, due_at, closed_at, work_minutes, travel_minutes, actual_minutes FROM promises"
        " WHERE state = 'FULFILLED' ORDER BY closed_at DESC LIMIT ?", (limit,))]


def promise(db, promise_id: str, now: datetime | None = None) -> dict:
    """One Promise with its People, links, Slack-time, risk, whether a Draft is ready, and its history."""
    now = now or clock.now()
    row = find(db, promise_id)
    people = db.execute("SELECT p.id, p.display_name FROM promise_people pp JOIN persons p ON p.id = pp.person_id"
                        " WHERE pp.promise_id = ? ORDER BY p.display_name", (promise_id,)).fetchall()
    links = db.execute("SELECT kind, target FROM promise_links WHERE promise_id = ? ORDER BY kind, target",
                       (promise_id,)).fetchall()
    history = db.execute("SELECT at, change, detail, origin_kind, origin_ref, words FROM promise_changes"
                         " WHERE promise_id = ? ORDER BY at, rowid", (promise_id,)).fetchall()
    threads = [l["target"] for l in links if l["kind"] == "thread"]
    drafts = [l["target"] for l in links if l["kind"] == "draft"]
    ready = bool(db.execute(
        f"SELECT 1 FROM composition_drafts WHERE thread_id IN ({','.join('?' * len(threads)) or 'NULL'})"
        f" OR id IN ({','.join('?' * len(drafts)) or 'NULL'}) LIMIT 1", (*threads, *drafts)).fetchone())
    return dict(row) | {"people": [dict(p) for p in people], "links": [dict(l) | {"label": _link_label(db, l)} for l in links],
                        "history": [dict(h) | {"detail": json.loads(h["detail"]), "origin": origin_label(db, h),
                                               "origin_via": origin_via(db, h)} for h in history],
                        "slack_time": slack_time(row, now), "risk": risk(row, now), "draft_ready": ready}


def _evidence_threads(db, promise_id: str) -> list[str]:
    return [tid for (tid,) in db.execute(
        "SELECT COALESCE(t.merged_into, t.id) FROM promise_links l JOIN threads t ON t.id = l.target"
        " WHERE l.promise_id = ? AND l.kind = 'thread'"
        " UNION SELECT a.thread_id FROM promise_changes h JOIN thread_activities a ON a.id = h.origin_ref"
        " WHERE h.promise_id = ? AND h.origin_kind = 'activity' ORDER BY 1", (promise_id, promise_id),
    )]


def review(db, promise_id: str, now: datetime) -> dict:
    """What capture reviews, and a revision from the very same snapshot for its conditional write."""
    with inbox._read_snapshot(db):
        p = promise(db, promise_id, now)
        changes = _review_changes(db, promise_id)
        return p | {"review_revision": changes[0]["id"] if changes else None,
                    "evidence_threads": _evidence_threads(db, promise_id)}


def _linked_threads(db, promise_id):
    """Resolve only typed Promise links; canonical ids deduplicate merged Threads."""
    find(db, promise_id)
    threads = {}
    for (target,) in db.execute(
            "SELECT target FROM promise_links WHERE promise_id = ? AND kind = 'thread' ORDER BY target",
            (promise_id,)):
        try:
            thread = inbox.get_thread(db, target)
        except KeyError:
            threads[target] = None
        else:
            threads[thread.id] = thread
    return threads


def thread_context(db, promise_id):
    """Cards with visible wording from exact recorded Activity Origins, not newer revisions."""
    with inbox._read_snapshot(db):
        cards = []
        for thread_id, thread in _linked_threads(db, promise_id).items():
            card = {"id": thread_id, "title": thread.title if thread else "Thread unavailable",
                    "origin": "no_match" if thread else "unavailable", "passages": []}
            cards.append(card)
            if not thread:
                continue
            origins = db.execute(
                "SELECT DISTINCT a.id, COALESCE(a.target_id, a.id) AS message_id"
                " FROM promise_changes h JOIN thread_activities a ON a.id = h.origin_ref"
                " WHERE h.promise_id = ? AND h.origin_kind = 'activity' AND a.thread_id = ?",
                (promise_id, thread_id)).fetchall()
            if not origins:
                continue
            refs = {o["id"] for o in origins}
            platform, acts, messages = inbox.thread_text(db, thread_id, message_ids=[o["message_id"] for o in origins])
            visible = {m["revision"]: m for m in messages if m["content"] and not m["deleted"]}
            for a in acts:
                m = visible.get(a["id"])
                if a["id"] not in refs or not m or not a["content"]:
                    continue
                shown = inbox.visible_message_text(platform, m["content"])
                if a["kind"] == "EDIT" and "call" in m["data"]:
                    # The Call summary can change trimming. Quote only the transcript portion visible after it.
                    text = shown.partition("\n\n")[2]
                    who = m["who"]  # the provider's transcript EDIT has no speaker identity
                else:
                    text = shown
                    who, _ = inbox._sender(db, a["identity_id"])
                if text.strip():
                    card["passages"].append({"who": who, "at": a["occurred_at"], "text": text})
            card["origin"] = "ready" if len(card["passages"]) == len(refs) else "unavailable"
        return cards


def linked_thread_text(db, promise_id, thread_id):
    """Read a linked Thread's currently visible Activity, or refuse an unlinked target."""
    with inbox._read_snapshot(db):
        threads = _linked_threads(db, promise_id)
        try:
            canonical = inbox.get_thread(db, thread_id).id
        except KeyError:
            canonical = thread_id
        if canonical not in threads:
            raise Refused("Thread is not linked to this Promise")
        if threads[canonical] is None:
            return {"status": "unavailable", "messages": []}
        platform, _, messages = inbox.thread_text(db, canonical)
        return {"status": "ready", "messages": [
            {"who": m["who"], "at": m["at"], "text": inbox.visible_message_text(platform, m["content"])}
            for m in messages if not m["deleted"] and m["content"]
        ]}


def _link_label(db, link) -> str:
    """What a link points at, as Jeremy reads it: a Thread's or Case's title, a Draft's subject; else the target."""
    sql = {"thread": "SELECT title FROM threads WHERE id = ?", "case": "SELECT title FROM cases WHERE id = ?",
           "draft": "SELECT coalesce(subject, body) FROM composition_drafts WHERE id = ?"}.get(link["kind"])
    found = db.execute(sql, (link["target"],)).fetchone() if sql else None
    return (found[0] or link["target"]) if found else link["target"]


def origin_label(db, h) -> str:
    """An Origin as Jeremy reads it: who wrote what, in which Thread; his own words quoted."""
    if h["origin_kind"] == "words":
        return f'Jeremy: "{h["words"]}"'
    if h["origin_kind"] == "calendar":
        event = json.loads(h["detail"])["calendar"]
        return f"Calendar · {event['title']} · {event['start']} → {event['end']} (changed {event['changed_at']})"
    if h["origin_kind"] == "draft":
        saved = json.loads(h["detail"])["draft"]
        return f"Draft revision {saved['revision']} (saved {saved['saved_at']})"
    if h["origin_kind"] == "activity":
        a = db.execute("SELECT a.occurred_at, t.title, p.display_name FROM activities a JOIN threads t ON t.id = a.thread_id"
                       " LEFT JOIN identities i ON i.id = a.identity_id LEFT JOIN persons p ON p.id = i.person_id"
                       " WHERE a.id = ?", (h["origin_ref"],)).fetchone()
        if a:
            day = datetime.fromisoformat(a["occurred_at"]).astimezone(_local()).strftime("%d %b")
            return f"{a['display_name'] or 'Jeremy'} in “{a['title']}”, {day}"
    return f"{h['origin_kind'].replace('_', ' ')} {h['origin_ref']}"


VIA = {"gmail": "email", "fastmail": "email", "slack": "slack", "quo": "sms", "gcal": "meeting"}


def origin_via(db, h) -> str:
    """How an Origin reached Jeremy, as a Thread's messages show it: email, slack, sms, call, meeting, words,
    customer_request or tana."""
    if h["origin_kind"] != "activity":
        return h["origin_kind"]
    a = db.execute("SELECT c.platform, a.data FROM activities a JOIN threads t ON t.id = a.thread_id"
                   " JOIN channels ch ON ch.id = t.channel_id JOIN connections c ON c.id = ch.connection_id"
                   " WHERE a.id = ?", (h["origin_ref"],)).fetchone()
    if a is None:
        return "activity"
    sync = (json.loads(a["data"] or "{}") or {}).get("synchronous")
    return sync if sync in ("call", "meeting") else VIA.get(a["platform"], "email")


STATUSES = ("overdue", "urgent", "at_risk", "on_track", "tentative")


def status(row) -> str:
    """A row's status, the bullet every list shows: Tentative, Overdue, Urgent, At risk, else On track. A Prepped Meeting
    is On track too (Jeremy, 2026-11-18); its tick only stops its Prep minutes counting toward At risk."""
    if row["state"] == "TENTATIVE" and not row.get("risk"):
        return "tentative"  # past its At risk point it Became real
    return row.get("risk") or "on_track"


def section(row, now: datetime) -> str:
    r = risk(row, now)
    if row["state"] == "TENTATIVE" and not r:
        return "tentative"
    if r:
        return r
    day = datetime.fromisoformat(row["due_at"]).astimezone(_local()).date()
    today = now.astimezone(_local()).date()
    return "today" if day <= today else "this_week" if day < today + timedelta(days=7) else "later"


def view(db, now: datetime | None = None) -> dict:
    """The Promises page (FR-PR-8): owed Promises by section, soonest first, and "captured up to"."""
    now = now or clock.now()
    out = {s: [] for s in SECTIONS}
    for (pid,) in db.execute("SELECT id FROM promises WHERE state IN ('TENTATIVE', 'OPEN') ORDER BY due_at, id"):
        p = promise(db, pid, now)
        out[section(p, now)].append(p | {"kind": "promise"})
    from . import prep  # prep reads promises: imported here, not at the top
    for m in prep.rows(db, now):  # Prep beside Promises, marked as Prep (FR-PR-17)
        out[m["section"]].append(prep_row(m))
    for rows in out.values():
        rows.sort(key=lambda r: r["due_at"])
        for r in rows:
            r["status"] = status(r)
    return {"sections": out, "captured": capture_mark(db), "count": sum(len(v) for v in out.values())}


def for_today(view: dict) -> dict:
    """Today hides the entire Later section, including Prep (FR-PR-9)."""
    sections = view["sections"] | {"later": []}
    return view | {"sections": sections, "count": sum(map(len, sections.values()))}


def prep_row(m: dict) -> dict:
    """A Meeting's Prep shaped as a Promise row, so every list shows it the same way: "Prep" stands where the
    People owed stand, the Meeting's title is what, its start is the time. `kind` tells them apart."""
    # ponytail: "Prep" as a People name keeps every list unchanged; give lists a `who` field if it confuses agents
    return {"kind": "prep", "id": m["event_uri"], "what": m["title"], "due_at": m["start_at"], "due_inferred": 0,
            "work_minutes": 0 if m["prepared"] else (m["prep_minutes"] or 0),
            "travel_minutes": m["travel_minutes"] or 0, "state": "OPEN", "people": [{"id": None, "display_name": "Prep"}],
            "links": [{"kind": "tana", "target": m["brief"], "label": "Brief"}] if m["brief"] else [],
            "history": [], "draft_ready": False, "slack_time": m["slack_time"], "risk": m["risk"],
            "prepared": m["prepared"], "has_prep": bool(m["has_prep"]), "unread": m["unread"],
            "location": m["location"], "leave_at": m["leave_at"], "end_at": m["end_at"],
            "attendees": json.loads(m["attendees"])}


ALERT_MOBILE = "alert_mobile"  # service_settings: where the At-risk SMS goes; absent = no SMS


def alert_mobile(db) -> str | None:
    row = db.execute("SELECT value FROM service_settings WHERE name = ?", (ALERT_MOBILE,)).fetchone()
    return row[0] if row else None


@writer("write")
def set_alert_mobile(db, number: str | None, *, now: datetime | None = None) -> None:
    """Jeremy's own mobile for the At-risk SMS (ADR 0026), or None to stop them. Only ever his own number."""
    if number is None:
        db.execute("DELETE FROM service_settings WHERE name = ?", (ALERT_MOBILE,))
        commands.label("At-risk SMS off")
    else:
        if not re.fullmatch(r"\+[1-9]\d{7,14}", number):
            raise Refused("a mobile number is written +15065550100")
        db.execute("INSERT INTO service_settings (name, value) VALUES (?, ?)"
                   " ON CONFLICT (name) DO UPDATE SET value = excluded.value", (ALERT_MOBILE, number))
        commands.label("At-risk SMS on")
    commands.not_undoable("set it again with comms-terminal alerts")


NOTE_REPLY = "note_reply"  # service_settings: the reply to Notes to self waiting for the wake pass (ADR 0028)
SMS_LIMIT = 1600  # Quo's longest text


@writer("write")
def reply_to_notes(db, text: str, *, now: datetime | None = None) -> None:
    """Queues the capture run's reply to Jeremy's Notes to self (ADR 0028). The wake pass sends it to the alerts
    mobile and nowhere else; a second reply queued before that pass goes below the first."""
    _agent_only()
    text = text.strip()
    if not text:
        raise Refused("the reply is empty")
    if alert_mobile(db) is None:
        raise Refused("no mobile set: comms-terminal alerts --mobile")
    old = db.execute("SELECT value FROM service_settings WHERE name = ?", (NOTE_REPLY,)).fetchone()
    text = f"{old[0]}\n\n{text}" if old else text
    if len(text) > SMS_LIMIT:
        raise Refused(f"the reply is over {SMS_LIMIT} characters")
    db.execute("INSERT INTO service_settings (name, value) VALUES (?, ?)"
               " ON CONFLICT (name) DO UPDATE SET value = excluded.value", (NOTE_REPLY, text))
    commands.label("Reply to Notes to self queued")
    commands.not_undoable("ADR 0028")


def send_note_reply(db, send) -> int:
    """The wake pass: the queued reply to Notes to self, to the alerts mobile only, at most once (it is taken off
    the queue before the send). `send(to, text)` is the Quo sender; None or no mobile set leaves it queued."""
    to = alert_mobile(db)
    row = db.execute("SELECT value FROM service_settings WHERE name = ?", (NOTE_REPLY,)).fetchone()
    if to is None or send is None or row is None:
        return 0
    with db:
        db.execute("DELETE FROM service_settings WHERE name = ?", (NOTE_REPLY,))
    return _send(send, to, row[0], "Notes to self")


RISK_NAMES = {"overdue": "Overdue", "urgent": "Urgent", "at_risk": "At risk"}


def alert_text(p: dict, now: datetime) -> str:
    """One line: what, for whom, by when, and how to open it."""
    due = datetime.fromisoformat(p["due_at"]).astimezone(_local()).strftime("%a %d %b %H:%M")
    who = ", ".join(x["display_name"] for x in p["people"]) or "someone"
    head = "Overdue" if p["risk"] == "overdue" else f"{RISK_NAMES[p['risk']]} ({p['slack_time']} min Slack-time)"
    return f"{head}: {p['what']} for {who}, due {due}. comms-terminal promise {p['id']}"


ALERT_LEVEL = {"at_risk": "at_risk", "urgent": "urgent", "overdue": "urgent"}  # one SMS per level (FR-PR-18)


def alert(db, send, now: datetime | None = None) -> int:
    """The wake pass (FR-PR-18): one SMS to Jeremy's mobile per owed Promise (Open, or Tentative past its At risk point) and per Meeting's Prep the first time
    it is At risk, and one more the first time it is Urgent or Overdue (Jeremy, 2026-11-20). The alert is recorded before the send, so a lost send is never repeated (at most once).
    `send(to, text)` is the Quo sender; None or no mobile set means no SMS."""
    to = alert_mobile(db)
    if to is None or send is None:
        return 0
    now, n = now or clock.now(), 0
    sent: dict[tuple, set] = {}
    for kind, item, level in db.execute("SELECT kind, item_id, level FROM promise_alerts"):
        sent.setdefault((kind, item), set()).add(level)

    def due(kind: str, item: str, risk: str | None) -> bool:
        """Records and says yes to a level not yet texted, nor any above it (Urgent covers Overdue)."""
        level = ALERT_LEVEL.get(risk)
        done = sent.get((kind, item), set())
        if level is None or level in done or (level == "at_risk" and "urgent" in done):
            return False
        with db:
            db.execute("INSERT INTO promise_alerts (kind, item_id, level, sent_at) VALUES (?, ?, ?, ?)",
                       (kind, item, level, _iso(now)))
        return True

    for (pid,) in db.execute("SELECT id FROM promises WHERE state IN ('TENTATIVE', 'OPEN') ORDER BY due_at").fetchall():
        p = promise(db, pid, now)
        if due("promise", pid, p["risk"]):
            n += _send(send, to, alert_text(p, now), pid)
    from . import prep  # prep reads promises: imported here, not at the top
    for m in prep.rows(db, now):
        if due("prep", m["event_uri"], m["risk"]):
            n += _send(send, to, prep_alert_text(m), m["event_uri"])
    return n


def _send(send, to: str, text: str, item: str) -> int:
    try:
        send(to, text)
        return 1
    except Exception as e:  # noqa: BLE001 - at most once: a failed SMS is logged, not retried
        logging.getLogger("comms_terminal.promises").info("SMS for %s failed: %s", item, e)
        return 0


def prep_alert_text(m: dict) -> str:
    start = datetime.fromisoformat(m["start_at"]).astimezone(_local()).strftime("%a %d %b %H:%M")
    need = "not prepared" if not m["prepared"] else "leave soon"
    leave = datetime.fromisoformat(m["leave_at"]).astimezone(_local()).strftime("%H:%M")
    return f"Prep {RISK_NAMES[m['risk']].lower()} ({need}): {m['title']} at {start}, leave by {leave}. {m['brief'] or 'No Brief yet'}"
