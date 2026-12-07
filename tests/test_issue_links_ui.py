"""Issue links in the Console (FR-IS-14, FR-IS-15): l on an Issue links it to an Organization or a Person, the Issue
pane shows its links, the Organization's page lists the Issue, and z undoes the link. Demo data only."""

import html
import os
import re
from datetime import datetime, timezone

import pytest

from test_console import run, seeded
from comms_terminal import clock as comms_clock, inbox, issues
from comms_terminal.tui import Console, IssuesPage, OrganizationPage

MONDAY = datetime(2026, 11, 9, 14, 0, tzinfo=timezone.utc)
SHOTS = os.environ.get("ISSUE_LINK_SHOTS")  # a folder: save the Console's screens there for review


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(comms_clock, "now", lambda: MONDAY)


def screen_text(app) -> str:
    """The text on screen, from the Console's own SVG export."""
    return html.unescape(re.sub(r"<[^>]+>", "", app.export_screenshot())).replace("\xa0", " ")


def links(path, issue_id):
    return [(l["kind"], l["target"]) for l in issues.links(inbox.connect(path), issue_id)]


def test_l_links_an_issue_to_an_organization_its_page_lists_it_and_z_undoes(tmp_path):
    path, _ = seeded(tmp_path)
    seen = {}

    async def go(app, pilot):
        app.main.go("issues")
        await pilot.pause()
        page = app.main.current
        assert isinstance(page, IssuesPage)
        i = page.selected()
        seen["issue"] = i
        await pilot.press("l")
        await pilot.pause()
        await pilot.press("enter")  # + link an Organization or Person…
        await pilot.pause()
        await pilot.press(*"acme.com", "enter")
        await pilot.pause()
        if app.screen.__class__.__name__ == "Pick":  # more than one match: the Organization is listed first
            await pilot.press("enter")
            await pilot.pause()
        seen["linked"] = links(path, i["id"])
        seen["pane"] = screen_text(app)
        if SHOTS:
            app.save_screenshot("issue-pane.svg", SHOTS)
        app.action_open_org("acme.com")
        await pilot.pause()
        org = app.main.current
        assert isinstance(org, OrganizationPage)
        seen["org_page"] = screen_text(app)
        if SHOTS:
            app.save_screenshot("organization-page.svg", SHOTS)
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("z")
        await pilot.pause()
        seen["undone"] = links(path, i["id"])

    run(Console(path), [go])
    i = seen["issue"]
    assert seen["linked"] == [("organization", "acme.com")]
    assert "Linkedacme.com" in seen["pane"].replace(" ", "") and "l link" in seen["pane"]
    assert i["identifier"] in seen["org_page"] and "issues" in seen["org_page"]
    assert seen["undone"] == []
