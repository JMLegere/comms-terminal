"""Calendar page steps (features/calendar.feature, AS-CAL-*): the month the core lays out (calendar.month) and
the console's CalendarPage driven by Textual's test driver on a copy of the database. Halifax time; now is
2 December 2026, 12:30."""

import asyncio
import contextlib
import json
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pytest_bdd import given, parsers, then, when

from comms_terminal import calendar as cal, clock

HFX = ZoneInfo("America/Halifax")
NOW = datetime(2026, 12, 2, 12, 30, tzinfo=HFX)
ME = "jeremy@agentmaple.com"


def halifax(ctx, monkeypatch):
    if not getattr(ctx, "cal_events", None):
        monkeypatch.setenv("TZ", "America/Halifax")
        time.tzset()
        monkeypatch.setattr(clock, "now", lambda: NOW.astimezone(timezone.utc))
        ctx.cal_events = []


def stamp(dt):
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def add_event(ctx, monkeypatch, uid, title, start, end, organizer=ME, guests=(), state="ACCEPTED", weekly=False):
    halifax(ctx, monkeypatch)
    lines = [f"UID:{uid}", f"SUMMARY:{title}", f"DTSTART:{stamp(start)}", f"DTEND:{stamp(end)}", f"ORGANIZER:mailto:{organizer}"]
    if guests:
        lines += [f"ATTENDEE;PARTSTAT={state}:mailto:{ME}"] + [f"ATTENDEE;PARTSTAT=ACCEPTED:mailto:{g}" for g in guests]
    if weekly:
        lines.append("RRULE:FREQ=WEEKLY")
    ctx.cal_events.append("BEGIN:VEVENT\r\nDTSTAMP:20261201T000000Z\r\n" + "\r\n".join(lines) + "\r\nEND:VEVENT\r\n")
    cal.sync(ctx.db, "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nX-WR-CALNAME:jeremy@agentmaple.com\r\n"
             + "".join(ctx.cal_events) + "END:VCALENDAR\r\n")


def at(hour, minute=0, day=2):
    return datetime(2026, 12, day, hour, minute, tzinfo=HFX)


@given("the Events of 2 December")
def events_of_2_december(ctx, monkeypatch):
    add_event(ctx, monkeypatch, "standup", "Agent Maple Standup", at(10), at(10, 30), organizer="logan@agentmaple.com",
              guests=("logan@agentmaple.com",), weekly=True)
    add_event(ctx, monkeypatch, "valley", "Valley View <> Agent Maple Bi-Weekly", at(11), at(12), guests=("pat@valleyview.ca",))
    add_event(ctx, monkeypatch, "gcloud", "Workbox gcloud", at(13), at(14))


@given(parsers.parse('Jeremy declined the weekly Event "{title}" on Wednesdays at {hh:d}:{mm:d}'))
def declined_series(ctx, monkeypatch, title, hh, mm):
    add_event(ctx, monkeypatch, "declined", title, at(hh, mm), at(hh, mm, 2) + timedelta(minutes=10),
              guests=("sam@agentmaple.com",), state="DECLINED", weekly=True)


@given(parsers.parse('the Event "{title}" from "{start}" to "{end}"'))
def one_event(ctx, monkeypatch, title, start, end):
    add_event(ctx, monkeypatch, "one", title, datetime.fromisoformat(start.replace("Z", "+00:00")),
              datetime.fromisoformat(end.replace("Z", "+00:00")))


@given(parsers.parse('{n:d} Events on "{day}" and none in the week of "{quiet}"'))
def busy_day(ctx, monkeypatch, n, day, quiet):
    d = date.fromisoformat(day)
    for k in range(n):
        start = datetime(d.year, d.month, d.day, 8 + k, tzinfo=HFX)
        add_event(ctx, monkeypatch, f"busy{k}", f"Busy {k}", start, start + timedelta(minutes=30))


@given(parsers.parse('an open Promise "{what}" due "{day}" at {hh:d}:{mm:d}'))
def open_promise(ctx, monkeypatch, what, day, hh, mm):
    halifax(ctx, monkeypatch)
    d = date.fromisoformat(day)
    with ctx.db:
        ctx.db.execute("INSERT INTO promises (what, due_at, state, created_at) VALUES (?, ?, 'OPEN', ?)",
                       (what, clock.iso(datetime(d.year, d.month, d.day, hh, mm, tzinfo=HFX)), clock.iso(NOW)))


def prep_row(ctx, monkeypatch, title, hh, travel, prepped):
    halifax(ctx, monkeypatch)
    with ctx.db:
        ctx.db.execute("INSERT INTO preps (event_uri, title, start_at, end_at, has_prep, travel_minutes, prepped)"
                       " VALUES (?, ?, ?, ?, 1, ?, ?)", (f"tana:{title}", title, clock.iso(at(hh)), clock.iso(at(hh + 1)),
                                                          travel, prepped))


@given(parsers.parse('an unprepared Meeting "{title}" at {hh:d}:00 with {travel:d} travel minutes'))
def unprepared(ctx, monkeypatch, title, hh, travel):
    prep_row(ctx, monkeypatch, title, hh, travel, 0)


@given(parsers.parse('a prepared Meeting "{title}" at {hh:d}:00'))
def prepared(ctx, monkeypatch, title, hh):
    prep_row(ctx, monkeypatch, title, hh, 0, 1)


@given("the Calendar feed is broken")
def feed_broken(ctx, monkeypatch):
    halifax(ctx, monkeypatch)
    for _ in range(cal.FAILED):
        cal.record_failure(ctx.db, "timed out", None)


@when("the Calendar lays out December 2026")
def lay_out(ctx, monkeypatch):
    halifax(ctx, monkeypatch)
    ctx.weeks = cal.month(ctx.db, date(2026, 12, 1))


def cell(ctx, day):
    return next(c for w in ctx.weeks for c in w if c["date"] == day)


@then(parsers.parse('"{day}" shows these chips:'))
def shows_chips(ctx, day, datatable):
    header, *rows = datatable
    got = [[c["time"] or "", c["kind"], c["title"], "yes" if c["faded"] else "no"] for c in cell(ctx, day)["chips"] + cell(ctx, day)["todos"]]
    assert got == [[r[header.index(k)] for k in ("time", "kind", "title", "faded")] for r in rows]


@then(parsers.parse('the chip "{title}" on "{day}" is declined'))
def chip_declined(ctx, title, day):
    assert next(c for c in cell(ctx, day)["chips"] if c["title"] == title)["declined"]


@then(parsers.parse('the next Event is "{title}"'))
def next_event(ctx, title):
    assert cal.now_and_next(ctx.db, NOW)[1]["title"] == title


@then(parsers.parse('"{day}" shows all {n:d} chips'))
def shows_all(ctx, day, n):
    assert len(cell(ctx, day)["chips"]) == n
    from comms_terminal.tui import cal_week
    busy = next(w for w in ctx.weeks if any(c["date"] == day for c in w))
    quiet = next(w for w in ctx.weeks if any(c["date"] == "2026-12-14" for c in w))
    rows = lambda w: cal_week(w, [18] * 7, date(2026, 12, 2), None).count("\n")  # noqa: E731
    assert rows(busy) > rows(quiet)


# --- the console ---

def console(ctx, tmp_path, monkeypatch, steps):
    """Run the real console on a copy of the database: open the Calendar, select ctx.cal_select, run `steps`."""
    from comms_terminal.tui import Console, MonthGrid
    halifax(ctx, monkeypatch)
    path = str(tmp_path / f"calendar-{len(list(tmp_path.iterdir()))}.db")
    with contextlib.closing(sqlite3.connect(path)) as copy:
        ctx.db.backup(copy)
    app = Console(path)

    async def go():
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            app.main.go("calendar")
            await pilot.pause(0.2)
            grid = app.main.query_one(MonthGrid)
            if getattr(ctx, "cal_select", None):
                grid.set_cursor(ctx.cal_select)
            grid.focus()
            await pilot.pause()
            for step in steps:
                await step(app, pilot, grid)
                await pilot.pause(0.1)
            page = app.main.page
            ctx.cal_seen = {"first": grid.first, "cursor": grid.cursor, "item": grid.item, "weeks": grid.weeks,
                            "side": getattr(page, "SIDE", None), "page": type(page).__name__,
                            "event": getattr(page, "event", {}).get("title") if hasattr(page, "event") else None,
                            "banner": str(page.query_one("#calbanner").render()) if page.query("#calbanner") else "",
                            "chosen": (grid.chosen() or {}).get("title")}
    asyncio.run(go())


@given(parsers.parse('the Calendar is open with "{day}" selected'))
def open_with(ctx, monkeypatch, day):
    halifax(ctx, monkeypatch)
    ctx.cal_select = date.fromisoformat(day)


@when("Jeremy opens the Calendar")
def opens_calendar(ctx, tmp_path, monkeypatch):
    console(ctx, tmp_path, monkeypatch, [])


@when(parsers.re(r'Jeremy presses "(?P<key>[^"]+)" on the Calendar'))
def presses(ctx, tmp_path, monkeypatch, key):
    async def press(app, pilot, grid):
        await pilot.press(key)
    console(ctx, tmp_path, monkeypatch, [press])


@when(parsers.parse('Jeremy presses "{a}", "{b}" and "{c}" on the Calendar'))
def presses_three(ctx, tmp_path, monkeypatch, a, b, c):
    async def press(app, pilot, grid):
        await pilot.press(a, b, c)
        await pilot.pause(0.2)
    console(ctx, tmp_path, monkeypatch, [press])


def clicker(title, day, times):
    from comms_terminal.tui import CalWeek, cal_hit

    async def click(app, pilot, grid):
        week = next(n for n, w in enumerate(grid.weeks) if any(c["date"] == day for c in w))
        col = next(n for n, c in enumerate(grid.weeks[week]) if c["date"] == day)
        cell, width = grid.weeks[week][col], grid.widths()[col]
        row = next(y for y in range(1, 60) if cal_hit(cell, width, y) is not None
                   and cell["chips"][cal_hit(cell, width, y)]["title"] == title)
        target = grid.query(CalWeek)[week]
        grid.scroll_to_widget(target, animate=False)
        await pilot.pause(0.1)
        await pilot.click(target, offset=(1 + sum(grid.widths()[:col]) + 3, row), times=times)
        await pilot.pause(0.2)
    return click


@when(parsers.parse('Jeremy clicks the chip "{title}" on "{day}"'))
def clicks(ctx, tmp_path, monkeypatch, title, day):
    console(ctx, tmp_path, monkeypatch, [clicker(title, day, 1)])


@when(parsers.parse('Jeremy double-clicks the chip "{title}" on "{day}"'))
def double_clicks(ctx, tmp_path, monkeypatch, title, day):
    console(ctx, tmp_path, monkeypatch, [clicker(title, day, 2)])


@then(parsers.parse('the Calendar shows "{month}" in weeks from "{first}" to "{last}"'))
def shows_month(ctx, month, first, last):
    s = ctx.cal_seen
    assert f"{s['first']:%B %Y}" == month and s["weeks"][0][0]["date"] == first and s["weeks"][-1][-1]["date"] == last


@then(parsers.parse('"{day}" is marked today and selected'))
def today_selected(ctx, day):
    s = ctx.cal_seen
    assert [c["date"] for w in s["weeks"] for c in w if c["today"]] == [day] and s["cursor"].isoformat() == day


@then("the Calendar has no day pane")
def no_day_pane(ctx):
    assert ctx.cal_seen["side"] == ""


@then(parsers.parse('"{day}" is selected and the Calendar shows "{month}"'))
def selected_and_month(ctx, day, month):
    assert ctx.cal_seen["cursor"].isoformat() == day and f"{ctx.cal_seen['first']:%B %Y}" == month


@then(parsers.parse('"{day}" is selected with no item chosen'))
def no_item(ctx, day):
    assert ctx.cal_seen["cursor"].isoformat() == day and ctx.cal_seen["item"] is None


@then(parsers.parse('"{day}" is selected with the item "{title}" chosen'))
def item_chosen(ctx, day, title):
    assert ctx.cal_seen["cursor"].isoformat() == day and ctx.cal_seen["chosen"] == title


@then(parsers.parse('the Event page for "{title}" is open'))
def event_page_open(ctx, title):
    assert ctx.cal_seen["page"] == "EventPage" and ctx.cal_seen["event"] == title


@then(parsers.parse('the Calendar shows the banner "{text}"'))
def banner(ctx, text):
    assert text in ctx.cal_seen["banner"]


@then(parsers.parse('"{day}" shows the chip "{title}"'))
def shows_chip(ctx, day, title):
    assert title in [chip["title"] for w in ctx.cal_seen["weeks"] for c in w if c["date"] == day for chip in c["chips"]]


@then(parsers.parse('the Event "{title}" starts at "{start}"'))
def event_starts(ctx, title, start):
    rows = [json.loads(line) for line in ctx.printed.splitlines() if line.strip()]
    assert next(r for r in rows if r["title"] == title)["start"] == start
