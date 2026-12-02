"""The Calendar page (ADR 0005, FR-CAL-1..11) through Textual's test driver."""

import asyncio
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import seed_demo  # noqa: E402

from comms_terminal import calendar as cal, inbox  # noqa: E402
from comms_terminal.tui import CalendarPage, CalWeek, Console, EventPage, MonthGrid, StatusLine  # noqa: E402


def stamp(dt):
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def seeded(tmp_path, *events):
    path = str(tmp_path / "inbox.db")
    seed_demo.seed(inbox.connect(path))
    db = inbox.connect(path)
    cal.sync(db, "BEGIN:VCALENDAR\r\nX-WR-CALNAME:jeremy@agentmaple.com\r\n" + "".join(
        f"BEGIN:VEVENT\r\nUID:{uid}\r\nSUMMARY:{title}\r\nDTSTART:{stamp(start)}\r\nDTEND:{stamp(start + timedelta(hours=1))}\r\n"
        f"ORGANIZER:mailto:logan@agentmaple.com\r\nATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:jeremy@agentmaple.com\r\n"
        f"X-GOOGLE-CONFERENCE:https://meet.google.com/abc-defg-hij\r\nEND:VEVENT\r\n" for uid, title, start in events)
        + "END:VCALENDAR\r\n")
    return path


def run(app, steps, size=(200, 50)):
    async def go():
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            for step in steps:
                await (step(app, pilot) if callable(step) else pilot.press(step))
                await pilot.pause()
    asyncio.run(go())


def titles(grid, day=None):
    return [c["title"] for c in grid.items()] if day is None else [c["title"] for c in grid.cell(day)["chips"]]


def test_calendar_opens_on_this_month_and_moves_and_opens_with_keys(tmp_path):
    """AS-CAL-1, AS-CAL-5: the month at full width with today marked; day moves; enter, down, enter opens."""
    soon = datetime.now().astimezone().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    tomorrow = soon + timedelta(days=1)
    path = seeded(tmp_path, ("a", "Pipeline review", tomorrow), ("b", "Agent Maple: Design crit", tomorrow + timedelta(hours=1)))
    seen = {}

    async def open_calendar(app, pilot):
        app.main.go("calendar")
        await pilot.pause(0.2)
        grid = app.main.query_one(MonthGrid)
        seen["page"], seen["focus"], seen["side"] = type(app.main.page), type(app.focused), app.main.page.SIDE
        seen["month"], seen["today"] = grid.first, [c["date"] for w in grid.weeks for c in w if c["today"]]
        seen["bar"] = app.main.query_one(StatusLine).shown

    async def moved(app, pilot):
        grid = app.main.query_one(MonthGrid)
        seen["cursor"], seen["next day"] = grid.cursor, titles(grid)
        await pilot.press("enter", *["down"] * seen["next day"].index("Design crit"), "enter")

    async def opened(app, pilot):
        seen["opened"] = type(app.main.page)
        seen["event"] = app.main.page.event["title"]

    run(Console(path), [open_calendar, "right", moved, opened])
    today = date.today()
    assert seen["page"] is CalendarPage and seen["focus"] is MonthGrid and seen["side"] == ""
    assert seen["month"] == today.replace(day=1) and seen["today"] == [today.isoformat()]
    assert "Pipeline review" in seen["bar"] or "Design crit" in seen["bar"]
    assert seen["cursor"] == today + timedelta(days=1)
    mine = [t for t in seen["next day"] if t in ("Pipeline review", "Design crit")]
    assert mine == ["Pipeline review", "Design crit"]  # "Agent Maple" dropped (FR-CAL-17)
    assert seen["opened"] is EventPage and seen["event"] == "Agent Maple: Design crit"


def test_moving_past_the_month_shows_the_next_and_escape_leaves_the_day(tmp_path):
    """AS-CAL-4: from the month's last day, right shows the next month; escape steps out of a day first."""
    path = seeded(tmp_path)
    seen = {}

    async def last_day(app, pilot):
        app.main.go("calendar")
        await pilot.pause(0.2)
        grid = app.main.query_one(MonthGrid)
        nxt = (grid.first + timedelta(days=32)).replace(day=1)
        grid.set_cursor(nxt - timedelta(days=1))
        seen["expect"] = nxt

    async def after(app, pilot):
        grid = app.main.query_one(MonthGrid)
        seen["cursor"], seen["month"], seen["page"] = grid.cursor, grid.first, type(app.main.page)

    run(Console(path), [last_day, "right", after])
    assert seen["cursor"] == seen["expect"] and seen["month"] == seen["expect"] and seen["page"] is CalendarPage


def test_a_click_selects_a_chip_and_a_double_click_opens_it(tmp_path):
    """AS-CAL-6."""
    soon = datetime.now().astimezone().replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
    path = seeded(tmp_path, ("a", "Pipeline review", soon))
    seen = {}

    async def click(app, pilot):
        app.main.go("calendar")
        await pilot.pause(0.2)
        grid = app.main.query_one(MonthGrid)
        week = next(n for n, w in enumerate(grid.weeks) if any(c["date"] == soon.date().isoformat() for c in w))
        col = next(n for n, c in enumerate(grid.weeks[week]) if c["date"] == soon.date().isoformat())
        target = grid.query(CalWeek)[week]
        await pilot.pause(0.1)
        grid.scroll_to_widget(target, animate=False)
        await pilot.pause(0.1)
        from comms_terminal.tui import cal_hit
        cell, width = grid.weeks[week][col], grid.widths()[col]
        y = next(y for y in range(1, 40) if (n := cal_hit(cell, width, y)) is not None and n >= len(cell["todos"])
                 and cell["chips"][n - len(cell["todos"])]["title"] == "Pipeline review")
        at = (1 + sum(grid.widths()[:col]) + 3, y)
        await pilot.click(target, offset=at)
        seen["cursor"], seen["item"] = grid.cursor, grid.item
        await pilot.click(target, offset=at, times=2)
        await pilot.pause(0.2)
        seen["page"] = type(app.main.page)

    run(Console(path), [click])
    assert seen["cursor"] == soon.date() and seen["item"] is not None and seen["page"] is EventPage
