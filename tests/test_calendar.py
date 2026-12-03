"""The Calendar's store (ADR 0005): Events kept as Google gives them, Deleted Events kept, repeats expanded on read."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from comms_terminal import calendar as cal, inbox

HFX = ZoneInfo("America/Halifax")


@pytest.fixture(autouse=True)
def local_time(monkeypatch):
    monkeypatch.setenv("TZ", "America/Halifax")
    import time
    time.tzset()


@pytest.fixture
def db():
    d = inbox.connect()
    inbox.migrate(d)
    return d


def feed(*events: str) -> str:
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nX-WR-CALNAME:jeremy@agentmaple.com\r\n"
            + "".join(f"BEGIN:VEVENT\r\nDTSTAMP:20261020T150000Z\r\n{e.strip()}\r\nEND:VEVENT\r\n" for e in events)
            + "END:VCALENDAR\r\n").replace("\n", "\r\n").replace("\r\r", "\r")


STANDUP = """UID:standup
SUMMARY:Agent Maple Standup
DTSTART;TZID=America/Halifax:20261019T100000
DTEND;TZID=America/Halifax:20261019T103000
RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR
ORGANIZER;CN=Logan:mailto:logan@agentmaple.com
ATTENDEE;PARTSTAT=ACCEPTED:mailto:jeremy@agentmaple.com
ATTENDEE;PARTSTAT=ACCEPTED:mailto:logan@agentmaple.com"""
DINNER = """UID:dinner
SUMMARY:Dinner with mom
DTSTART:20261020T210000Z
DTEND:20261020T220000Z
ORGANIZER:mailto:jeremy@agentmaple.com"""
INVITE = """UID:invite
SUMMARY:Canadian Tire Appointment
DTSTART:20261021T170000Z
DTEND:20261021T180000Z
ORGANIZER:mailto:alyssa@example.com
ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:jeremy@agentmaple.com
X-GOOGLE-CONFERENCE:https://meet.google.com/abc-defg-hij"""
OFF = """UID:off
SUMMARY:Thanksgiving
DTSTART;VALUE=DATE:20261012
DTEND;VALUE=DATE:20261013"""


def titles(db, start, end, deleted=True):
    return [(e["start"].isoformat(), e["title"], bool(e["deleted_at"])) for e in cal.expand(db, start, end, deleted)]


def test_sync_stores_events_and_writes_nothing_when_unchanged(db):
    assert cal.sync(db, feed(STANDUP, DINNER), "2026-10-20T15:00:00+00:00")
    before = db.execute("PRAGMA data_version").fetchone()[0], db.total_changes
    assert not cal.sync(db, feed(STANDUP, DINNER).replace("150000Z", "150030Z"))  # only DTSTAMP moved
    assert db.total_changes == before[1]
    assert cal.provider(db)["owner"] == "jeremy@agentmaple.com"


def test_kinds_states_and_join_links(db):
    cal.sync(db, feed(STANDUP, DINNER, INVITE, OFF))
    by = {e["title"]: e for e in cal.expand(db, date(2026, 10, 12), date(2026, 10, 22))}
    assert by["Agent Maple Standup"]["kind"] == "meeting" and by["Agent Maple Standup"]["repeats"]
    assert by["Dinner with mom"]["kind"] == "block" and by["Dinner with mom"]["state"] == "ACCEPTED"
    assert by["Canadian Tire Appointment"]["state"] == "NEEDS-ACTION"
    assert by["Canadian Tire Appointment"]["join_url"] == "https://meet.google.com/abc-defg-hij"
    assert by["Thanksgiving"]["kind"] == "all-day" and by["Thanksgiving"]["all_day"]


def test_repeating_event_expands_with_no_horizon_and_across_daylight_saving(db):
    cal.sync(db, feed(STANDUP))
    far = cal.expand(db, date(2031, 3, 3), date(2031, 3, 4))
    assert [e["start"] for e in far] == [datetime(2031, 3, 3, 10, tzinfo=HFX)]
    after_dst = cal.expand(db, date(2026, 11, 2), date(2026, 11, 3))  # clocks change 2026-11-01
    assert after_dst[0]["start"].astimezone(HFX).hour == 10


def test_event_gone_from_feed_is_kept_as_deleted_and_comes_back(db):
    cal.sync(db, feed(STANDUP, DINNER), "2026-10-20T15:00:00+00:00")
    cal.sync(db, feed(STANDUP), "2026-10-20T15:01:00+00:00")
    gone = [e for e in cal.expand(db, date(2026, 10, 20), date(2026, 10, 21)) if e["title"] == "Dinner with mom"]
    assert gone[0]["deleted_at"] == "2026-10-20T15:01:00+00:00"
    assert "Dinner with mom" not in [t for _, t, _ in titles(db, date(2026, 10, 20), date(2026, 10, 21), False)]
    cal.sync(db, feed(STANDUP, DINNER))
    assert [d for _, t, d in titles(db, date(2026, 10, 20), date(2026, 10, 21)) if t == "Dinner with mom"] == [False]


def test_one_removed_occurrence_of_a_series_is_a_deleted_event(db):
    cal.sync(db, feed(STANDUP))
    cal.sync(db, feed(STANDUP + "\nEXDATE;TZID=America/Halifax:20261021T100000"), "2026-10-20T16:00:00+00:00")
    wed = titles(db, date(2026, 10, 21), date(2026, 10, 22))
    assert wed == [("2026-10-21T10:00:00-03:00", "Agent Maple Standup", True)]
    assert titles(db, date(2026, 10, 22), date(2026, 10, 23)) == [("2026-10-22T10:00:00-03:00", "Agent Maple Standup", False)]
    cal.sync(db, feed(STANDUP))  # put back in Google: one live occurrence, no struck copy
    assert titles(db, date(2026, 10, 21), date(2026, 10, 22)) == [("2026-10-21T10:00:00-03:00", "Agent Maple Standup", False)]


def test_now_and_next_skip_declined_all_day_and_deleted(db):
    declined = INVITE.replace("UID:invite", "UID:no").replace("NEEDS-ACTION", "DECLINED").replace("20261021T17", "20261020T14")
    cal.sync(db, feed(STANDUP, DINNER, declined, OFF))
    now = datetime(2026, 10, 20, 10, 10, tzinfo=HFX)
    current, nxt = cal.now_and_next(db, now)
    assert current["title"] == "Agent Maple Standup" and nxt["title"] == "Dinner with mom"
    current, nxt = cal.now_and_next(db, datetime(2026, 10, 20, 19, tzinfo=HFX))
    assert current is None and nxt["start"] == datetime(2026, 10, 21, 10, tzinfo=HFX)  # next day counts


def test_health_needs_three_failures_and_a_good_fetch_clears_it(db):
    cal.sync(db, feed(DINNER))
    for _ in range(2):
        cal.record_failure(db, "HTTP Error 404: Not Found", "2026-10-20T15:00:00+00:00")
    assert cal.broken(db) is None
    cal.record_failure(db, "HTTP Error 404: Not Found", None)
    assert cal.broken(db) == "HTTP Error 404: Not Found"
    assert cal.provider(db)["ok_at"] == "2026-10-20T15:00:00+00:00"
    cal.record_ok(db)
    assert cal.broken(db) is None and cal.provider(db)["failures"] == 0


def test_items_place_scheduled_drafts_beside_events(db):
    cal.sync(db, feed(DINNER))
    db.execute("""INSERT INTO composition_drafts (revision, kind, sender, "to", cc, subject, body, created_at, updated_at,
                  send_at) VALUES (1, 'email', 'jeremy@agentmaple.com', 'a@b.c', '', 'Proposal', '', 'x', 'x',
                  '2026-10-20T13:00:00+00:00')""")
    got = [(i["kind"], i["title"], i["at"].astimezone(HFX).hour) for i in cal.items(db, date(2026, 10, 20), date(2026, 10, 21))]
    assert got == [("draft", "Proposal", 10), ("event", "Dinner with mom", 18)]


def test_current_follows_a_standalone_event_to_its_new_day(db):
    cal.sync(db, feed(INVITE), "2026-10-20T15:00:00+00:00")
    (opened,) = cal.expand(db, date(2026, 10, 21), date(2026, 10, 22))
    moved = INVITE.replace("20261021T", "20261103T").replace("NEEDS-ACTION", "ACCEPTED")
    cal.sync(db, feed(moved), "2026-10-20T15:01:00+00:00")
    current = cal.current(db, opened)
    assert current["uid"] == opened["uid"] and current["state"] == "ACCEPTED"
    assert current["start"] == datetime(2026, 11, 3, 17, tzinfo=ZoneInfo("UTC"))


def test_current_follows_the_same_moved_recurring_exception(db):
    cal.sync(db, feed(STANDUP), "2026-10-20T15:00:00+00:00")
    (opened,) = cal.expand(db, date(2026, 10, 21), date(2026, 10, 22))
    moved = """UID:standup
SUMMARY:Moved standup
RECURRENCE-ID;TZID=America/Halifax:20261021T100000
DTSTART;TZID=America/Halifax:20261104T160000
DTEND;TZID=America/Halifax:20261104T163000
ORGANIZER:mailto:logan@agentmaple.com
ATTENDEE;PARTSTAT=ACCEPTED:mailto:jeremy@agentmaple.com"""
    cal.sync(db, feed(STANDUP, moved), "2026-10-20T15:01:00+00:00")
    current = cal.current(db, opened)
    assert current["id"] == opened["id"] and current["title"] == "Moved standup"
    assert current["start"] == datetime(2026, 11, 4, 16, tzinfo=HFX)
    assert len(cal.expand(db, date(2026, 11, 4), date(2026, 11, 5))) == 2
    cal.sync(db, feed(STANDUP), "2026-10-20T15:02:00+00:00")
    restored = cal.current(db, current)  # the open moved occurrence returns to its original slot
    assert restored["id"] == opened["id"] and not restored["deleted_at"]
    assert restored["start"] == opened["start"]
    (reopened,) = cal.expand(db, date(2026, 10, 21), date(2026, 10, 22))
    assert cal.current(db, reopened) == restored
    cal.sync(db, feed(STANDUP + "\nEXDATE;TZID=America/Halifax:20261021T100000"), "2026-10-20T15:03:00+00:00")
    assert cal.current(db, restored)["deleted_at"]  # the retained tombstone remains the fallback


def test_current_needs_only_the_uid_and_id(db):
    """The App's Event page names an Event by {uid, id} alone (core `event.page`)."""
    cal.sync(db, feed(INVITE, STANDUP), "2026-10-20T15:00:00+00:00")
    invite, standup = sorted(cal.expand(db, date(2026, 10, 21), date(2026, 10, 22)), key=lambda e: e["uid"])
    for opened in (invite, standup):
        assert cal.current(db, {"uid": opened["uid"], "id": opened["id"]})["id"] == opened["id"]


def test_current_never_substitutes_another_recurrence(db):
    cal.sync(db, feed(STANDUP), "2026-10-20T15:00:00+00:00")
    (opened,) = cal.expand(db, date(2026, 10, 21), date(2026, 10, 22))
    shifted = STANDUP.replace("T100000", "T110000").replace("T103000", "T113000")
    cal.sync(db, feed(shifted), "2026-10-20T15:01:00+00:00")
    assert cal.current(db, opened) is None
    with db:
        db.execute("DELETE FROM events")
    assert cal.current(db, opened) is None


def test_rdate_events_disclose_repeating_scope(db):
    rdate = STANDUP.replace("RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
                            "RDATE;TZID=America/Halifax:20261021T100000,20261104T100000")
    cal.sync(db, feed(rdate))
    occurrences = cal.expand(db, date(2026, 10, 19), date(2026, 11, 5))
    assert len(occurrences) == 3 and all(e["repeats"] for e in occurrences)


def test_an_expansion_is_kept_until_the_events_change(db, monkeypatch):
    """Today and the status bar ask for the same year on every refresh (NFR-APP-1): expand it once per change."""
    cal.sync(db, feed(STANDUP), "2026-10-20T15:00:00+00:00")
    expanded = []
    real = cal.recurring_ical_events.of
    monkeypatch.setattr(cal.recurring_ical_events, "of", lambda c: expanded.append(1) or real(c))
    week = (date(2026, 10, 19), date(2026, 10, 24))
    first = titles(db, *week, False)
    assert titles(db, *week, False) == first and len(expanded) == 1
    cal.sync(db, feed(STANDUP.replace("Agent Maple Standup", "Standup")), "2026-10-20T15:01:00+00:00")
    assert {t for _, t, _ in titles(db, *week, False)} == {"Standup"} and len(expanded) == 2


VALLEY = """UID:valley
SUMMARY:Valley View <> Agent Maple Bi-Weekly
DTSTART:20261202T150000Z
DTEND:20261202T160000Z
ORGANIZER:mailto:jeremy@agentmaple.com
ATTENDEE;PARTSTAT=ACCEPTED:mailto:jeremy@agentmaple.com
ATTENDEE;PARTSTAT=ACCEPTED:mailto:pat@valleyview.ca"""
GCLOUD = """UID:gcloud
SUMMARY:Workbox gcloud
DTSTART:20261202T170000Z
DTEND:20261202T180000Z
ORGANIZER:mailto:jeremy@agentmaple.com"""
OVERLAP = """UID:overlap
SUMMARY:Overlap call
DTSTART:20261202T173000Z
DTEND:20261202T190000Z
ORGANIZER:mailto:jeremy@agentmaple.com
ATTENDEE;PARTSTAT=DECLINED:mailto:jeremy@agentmaple.com
ATTENDEE;PARTSTAT=ACCEPTED:mailto:sam@agentmaple.com"""


def test_outside_is_anyone_beyond_jeremys_own_domains(db):
    cal.sync(db, feed(STANDUP, DINNER, VALLEY))
    by = {e["uid"]: e for e in cal.expand(db, date(2026, 12, 2), date(2026, 12, 3))}
    assert (by["standup"]["outside"], by["valley"]["outside"]) == (False, True)
    assert not cal.expand(db, date(2026, 10, 20), date(2026, 10, 21))[-1]["outside"]  # Dinner: a Block


def test_short_title_drops_agent_maple():
    assert cal.short_title("Valley View <> Agent Maple Bi-Weekly") == "Valley View <> Bi-Weekly"
    assert cal.short_title("AGENT MAPLE: Standup") == "Standup"
    assert cal.short_title("Standup - agent  maple") == "Standup"
    assert cal.short_title("Sync (weekly)") == "Sync (weekly)"
    assert cal.short_title("Agent Maple") == "Agent Maple"  # nothing would be left


def test_month_cells_hold_chips_by_kind_in_order(db, monkeypatch):
    from comms_terminal import clock
    now = datetime(2026, 12, 2, 12, 30, tzinfo=HFX)
    monkeypatch.setattr(clock, "now", lambda: now)
    cal.sync(db, feed(STANDUP, VALLEY, GCLOUD, OVERLAP))
    weeks = cal.month(db, date(2026, 12, 1), now)
    assert weeks[0][0]["date"] == "2026-11-30" and not weeks[0][0]["in_month"]
    assert weeks[-1][-1]["date"] == "2027-01-03" and len(weeks) == 5
    cell = weeks[0][2]
    assert cell["today"] and cell["date"] == "2026-12-02"
    got = [(c["time"], c["kind"], c["title"], c["faded"], c["declined"], c["past"]) for c in cell["chips"]]
    assert got == [("10:00", "internal", "Standup", True, False, True),
                   ("11:00", "outside", "Valley View <> Bi-Weekly", False, False, True),
                   ("13:00", "block", "Workbox gcloud", False, False, False),
                   ("13:30", "internal", "Overlap call", False, True, False)]


def test_promise_due_and_unprepared_prep_are_items(db, monkeypatch):
    from datetime import timezone
    from comms_terminal import clock, promises
    now = datetime(2026, 12, 2, 12, 0, tzinfo=HFX)
    monkeypatch.setattr(clock, "now", lambda: now.astimezone(timezone.utc))
    with db:
        db.execute("INSERT INTO promises (what, due_at, state, created_at) VALUES ('Send the deck', ?, 'OPEN', ?)",
                   (clock.iso(datetime(2026, 12, 2, 16, 0, tzinfo=HFX)), clock.iso(now)))
        db.execute("INSERT INTO promises (what, due_at, state, created_at, closed_at) VALUES ('Old', ?, 'FULFILLED', ?, ?)",
                   (clock.iso(datetime(2026, 12, 2, 15, 0, tzinfo=HFX)), clock.iso(now), clock.iso(now)))
        for uri, prepped in (("tana:a", 0), ("tana:b", 1)):
            db.execute("INSERT INTO preps (event_uri, title, start_at, end_at, has_prep, travel_minutes, prepped)"
                       " VALUES (?, ?, ?, ?, 1, 30, ?)", (uri, f"Meeting {uri}", clock.iso(datetime(2026, 12, 2, 14, tzinfo=HFX)),
                                                         clock.iso(datetime(2026, 12, 2, 15, tzinfo=HFX)), prepped))
    got = [(i["kind"], i["title"], f"{i['at']:%H:%M}") for i in cal.items(db, date(2026, 12, 2), date(2026, 12, 3))]
    assert got == [("prep", "Prep · Meeting tana:a", "13:30"), ("promise", "Send the deck", "16:00")]
    labels = [c["label"] for c in cal.month(db, date(2026, 12, 1), now)[0][2]["todos"]]
    assert labels == ["prep", "due"]


def test_day_layout_packs_overlaps_into_lanes(db):
    now = datetime(2026, 12, 2, 12, 30, tzinfo=HFX)
    cal.sync(db, feed(VALLEY, GCLOUD, OVERLAP, OFF.replace("20261012", "20261202").replace("20261013", "20261203")))
    d = cal.day_layout(db, date(2026, 12, 2), now)
    assert [c["title"] for c in d["strip"]] == ["Thanksgiving"] and d["now_min"] == 750
    got = [(b["title"], b["start_min"], b["end_min"], b["lane"], b["lanes"]) for b in d["blocks"]]
    assert got == [("Valley View <> Bi-Weekly", 660, 720, 0, 1), ("Workbox gcloud", 780, 840, 0, 2),
                   ("Overlap call", 810, 900, 1, 2)]
