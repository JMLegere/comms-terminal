"""The console: a Textual terminal app run over SSH (docs/design/console.md).

It reads and writes the SQLite file through `inbox`; replies go through the service's local socket.
"""

import asyncio
import fcntl
import hashlib
import json
import mimetypes
import os
import re
import signal
import sqlite3
import stat
import textwrap
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import MutableMapping
from datetime import date, datetime, timedelta
from functools import cache, partial
from importlib import resources
from itertools import accumulate
from pathlib import Path

from rich.cells import cell_len, set_cell_size
from rich.markup import escape
from rich.style import Style
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, HorizontalScroll, Vertical, VerticalScroll
from textual.content import Content
from textual.coordinate import Coordinate
from textual.geometry import Offset
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.suggester import Suggester
from textual.widgets import DataTable, DirectoryTree, Input, OptionList, Static, TextArea
from textual.widgets.option_list import Option
from textual.worker import WorkerCancelled, get_current_worker

from . import actions, calendar as cal, clock, commands, files, gcal, inbox, issues, pipeline, promises, render, sequences
from .health import problem
from .icons import ICON
from .platforms import FORMATS, PLATFORMS, kind_of
from .remote import ReplyError

DETAIL_COLOR = {  # Status detail -> color; the label is inbox.DETAIL_LABEL, the glyph icons.ICON
    "CREATED": "#45707a", "NEW_REPLY": "#b47109", "IN_PROGRESS": "#945e80", "REPLY_DRAFT": "#4c7a5d",
    "WAITING_FOR_CUSTOMER": "#928374", "WAITING_FOR_DURATION": "#928374", "WAITING_INDEFINITELY": "#928374",
    "DONE_MANUALLY_SET": "#6c782e", "IGNORED": "#a89984",
}
GLYPH = {d: (ICON[d], color, inbox.DETAIL_LABEL[d]) for d, color in DETAIL_COLOR.items()}
VIEW_NAMES = list(inbox.VIEWS)  # Todo, Snoozed, Done, Ignored, All
VIEW_ICON = {"Todo": ("TODO", "#45707a"), "Snoozed": ("SNOOZED", "#928374"), "Done": ("DONE", "#6c782e"),
             "Ignored": ("IGNORED_VIEW", "#a89984"), "All": ("threads", "#654735")}
LEGEND = {
    name: "  ".join(dict.fromkeys(
        f"[{GLYPH[d][1]}]{GLYPH[d][0]}[/] {GLYPH[d][2].lower()}" for d in details
    ))
    for name, details in inbox.VIEWS.items()
}


PALETTE = {  # gruvbox-material light, hard background (sainnhe/gruvbox-material); decision #88
    "bg0": "#f9f5d7", "bg1": "#f5edca", "bg2": "#f3eac7", "bg3": "#f2e5bc", "bg4": "#eee0b7", "bg5": "#ebdbb2",
    "fg0": "#654735", "fg1": "#4f3829", "grey0": "#a89984", "grey1": "#928374", "grey2": "#7c6f64",
    "red": "#c14a4a", "orange": "#c35e0a", "yellow": "#b47109", "green": "#6c782e", "aqua": "#4c7a5d",
    "blue": "#45707a", "purple": "#945e80",
    # Calendar chip tints, each kind's colour at 20 % over bg0 (NFR-CAL-2)
    "blue_bg": "#d5dac4", "purple_bg": "#e5d7c6", "yellow_bg": "#ebdbae", "green_bg": "#dddcb5",
}


def pill(text: str, color: str = "blue") -> str:
    """Panel title: bg0 text on a solid accent block."""
    return f"[b {PALETTE['bg0']} on {PALETTE[color]}] {text} [/]"


CSS = """
* { scrollbar-color: #ebdbb2; scrollbar-color-hover: #a89984; scrollbar-color-active: #928374;
    scrollbar-background: #f5edca; scrollbar-background-hover: #f5edca; scrollbar-background-active: #f5edca; }
Screen { background: #f9f5d7; color: #654735; }
ModalScreen { background: #7c6f64 25%; align: center middle; }
#rail { width: 30; height: 1fr; background: #f5edca; border: round #a89984; border-title-align: center;
        padding: 1 1; scrollbar-size-vertical: 0; }
#rail > .option-list--option { color: #654735; }
#rail > .option-list--option-highlighted { background: #f5edca; text-style: none; }
#rail:focus > .option-list--option-highlighted { background: #eee0b7; color: #4f3829; text-style: bold; }
#rail > .option-list--option-hover { background: #eee0b7; }
#rail > .option-list--option-disabled { color: #928374; }
#main, #thread { height: 1fr; border: round #a89984; border-title-align: center; padding: 0 1; }
#rail:focus, #main:focus-within, #thread:focus-within { border: round #45707a; }
#main { width: 1fr; }
#main.split { width: 2fr; }
#main.split.wide { width: 5fr; }
#monthgrid { height: 1fr; scrollbar-size-horizontal: 0; scrollbar-size-vertical: 1; }
.calweek { height: auto; }
#calbanner { height: auto; }
#calhead { height: 1; margin-bottom: 1; link-color: #4f3829; link-background: #f2e5bc; link-style: none; link-color-hover: #f9f5d7; link-background-hover: #45707a; link-style-hover: bold; }
#calweekdays { height: 2; }
#eventscroll { height: 1fr; padding: 1 1; }
#plscroll { height: 1fr; padding: 1 0 0 0; }
.plbox { height: auto; border: round #a89984; border-title-align: left; border-title-color: #45707a;
         padding: 0 1; margin: 0 0 1 0; }
.plred { border: round #c14a4a; border-title-color: #c14a4a; }
#pltop { height: auto; }
#plweekbox { width: 3fr; margin: 0 1 1 0; }
#plprogressbox { width: 2fr; }
#pltop.-stacked #plweekbox, #pltop.-stacked #plprogressbox { width: 1fr; margin: 0 0 1 0; }
#plweek, #plprogress, #plconstraint { height: auto; }
#plboard { height: auto; max-height: 20; }
.plcol { width: 18; height: auto; margin: 0 1 0 0; }
.plcolhead { height: 3; border-bottom: solid #ebdbb2; }
.plcards { height: auto; max-height: 16; background: #f9f5d7; border: none; padding: 0; }
.plcards > .option-list--option-highlighted { background: #f9f5d7; text-style: none; }
.plcards:focus > .option-list--option-highlighted { background: #eee0b7; color: #4f3829; }
#plweekly { height: auto; }
#pllegend { height: auto; margin: 1 0 0 0; }
#thread { display: none; }
#thread.open { display: block; width: 3fr; }
.threadempty, .sidetext { padding: 1 1; }
Page { height: 1fr; }
#legend { color: #a89984; height: auto; }
/* Today (FR-T6): each list fits its rows, Threads up to half the height and Tasks and Drafts a third; the bottom
   list shown takes the rest (.fill, TodayPage.list_changed) */
.todaypane, .todaypane Page { height: auto; }
.todaypane DataTable { height: auto; max-height: 30vh; }
#todaythreads DataTable { max-height: 50vh; }
.todaypane.fill, .todaypane.fill Page { height: 1fr; }
#todaypromises.fill DataTable, #todaythreads.fill DataTable, #todaytasks.fill DataTable, #todayissues.fill DataTable, #todaydrafts.fill DataTable, #todaypaused.fill DataTable, #todayorgs.fill DataTable {
    height: 1fr; max-height: 100%; }
.todaypane #legend, .todaypane #below { display: none; }
.todaypane #table { margin-top: 0; }
#allclear { display: none; height: 1fr; padding: 1 2; }
#table { margin-top: 1; }
DataTable { background: #f9f5d7; color: #654735; height: 1fr; scrollbar-size-horizontal: 0; }
#ids { height: auto; }
DataTable > .datatable--cursor { background: #eee0b7; color: #4f3829; text-style: bold; }
DataTable > .datatable--hover { background: #f5edca; }
DataTable > .datatable--header { background: #f9f5d7; color: #928374; }
#intro { color: #928374; height: auto; padding: 1 0 0 0; }
#below { height: auto; }
.threadview, .caseview { height: 1fr; }
.convo { width: 1fr; }
.timeline { height: 1fr; padding: 1 1; }
.props { width: 34; height: 1fr; padding: 1 2; background: #f3eac7; border-left: solid #ebdbb2; }
.props Static { text-wrap: nowrap; text-overflow: ellipsis; }  /* one line per entry, cut with … */
.activity { width: 1fr; height: 1fr; padding: 1 1; }
.casehead, .cards, .activityhead, .feedline { height: auto; }
.sectionhead { height: auto; padding: 1 0 0 0; }
.card { height: auto; border: round #ebdbb2; border-title-align: left; border-subtitle-align: right;
        padding: 1 1 0 1; margin: 1 0 0 0; }
.card.sel { border: round #a89984; }
.card { border-title-color: #654735; border-subtitle-color: #654735; }
.threadview.narrow .props { display: none; }
.cardbody { height: auto; }
/* Messages (#105-#109): open ones are cards at a readable width; older ones are faded rows. */
.msgs { height: auto; max-width: 104; }
.msg { width: 1fr; height: auto; background: #f5edca; padding: 1 2; }
.mrow.open { margin: 0 0 1 0; }
.mhead, .mbody, .mtoggle, .mtrim, .mchips, .mlines, .mline, .mrow { height: auto; }
.gutter { width: 6; height: auto; }  /* initials badges: scan who said what down the left */
.mrow.open .gutter { margin: 1 0 0 0; }
.mbody { color: #4f3829; margin: 1 0 0 0; }
.mtoggle { width: auto; margin: 1 0 0 0; }
.mtrim { color: #7c6f64; border-left: outer #ebdbb2; padding: 0 0 0 1; margin: 1 0 0 0; }
.mchips { margin: 1 0 0 0; }
.mlines { margin: 0 0 1 0; }
.mline { width: 1fr; text-wrap: nowrap; text-overflow: ellipsis; }
.card .msg { background: #f9f5d7; }
.msg.react-selected { border-left: outer #45707a; background: #eee0b7; padding: 1 2 1 1; }  /* full shorthand: Textual resets the other sides of a lone padding-left */
.reaction-chips, .reaction-choices, .reaction-feedback { height: auto; }
.reaction-chips, .reaction-feedback { margin-top: 1; }
.composer { height: auto; border: round #a89984; background: #f9f5d7; padding: 0 1; margin: 1 2 1 0; }
.composer > .idle { height: auto; color: #928374; }
.composer.open > .idle { display: none; }
.composer > .fields, .composer > TextArea, .composer > .replyhint { display: none; }
.composer.open > .fields, .composer.open > TextArea, .composer.open > .replyhint { display: block; }
.fields { height: auto; }
.field { height: 1; }
.flabel { width: 9; color: #928374; }
.fvalue { width: 1fr; }
.mode { width: auto; }
.field Input { height: 1; width: 1fr; border: none; padding: 0 0; background: #f9f5d7; color: #654735; }
.field Input:focus { background: #f3eac7; }
.card .composer { border: none; border-top: solid #ebdbb2; background: transparent; margin: 1 0 0 0; padding: 0 0 1 0; }
.composer TextArea { height: 8; margin: 1 0 0 0; background: #f9f5d7; color: #654735; border: none; }
.replytarget { height: auto; color: #654735; }
.replyhint { color: #928374; height: 1; }
.composer > .staged { height: auto; max-height: 6; border: none; padding: 0; background: #f9f5d7; color: #654735; }
.mimage { width: auto; margin: 1 0 0 0; }
.box.files { height: 24; }
.box DirectoryTree { height: 1fr; background: #f5edca; color: #654735; }
.replyhint.error { color: #c14a4a; }
.draftview { height: 1fr; }
.draftview.narrow .props { display: none; }
.draftnotice, .drafthead, .history { height: auto; }
.draftnotice { color: #928374; }
.draftnotice.error { color: #c14a4a; }
.draftconnection { color: #45707a; text-wrap: nowrap; text-overflow: ellipsis; }
.draftconnection:focus { background: #f3eac7; text-style: bold; }
#conn { padding: 1 1; }
.box { width: 64; height: auto; max-height: 24; background: #f5edca; border: round #a89984;
       border-title-align: center; padding: 1 2; }
.box.help { width: 78; max-height: 90%; }
.box OptionList { background: #f5edca; color: #654735; height: auto; max-height: 16; border: none; }
.box OptionList > .option-list--option-highlighted { background: #eee0b7; color: #4f3829; text-style: bold; }
.box .label { display: none; }
.box .body { height: auto; margin: 0 1 1 1; color: #654735; }
.box Input { background: #f9f5d7; color: #654735; border: tall #ebdbb2; }
#statusline { height: 1; background: #f3eac7; color: #654735; link-style: none; link-background: #f3eac7;
              link-style-hover: none; link-background-hover: #eee0b7; }
.descbox { margin: 0 2 1 0; }
.descbox TextArea { margin: 0; }
MainScreen > Horizontal { height: 1fr; }
/* each Context source in its own box, apart from Comms Terminal's own details (FR-13a, FR-13b) */
ContextSection { height: auto; margin: 1 0 0 0; padding: 0 1; border: round #d5c4a1; border-title-align: left;
                 border-title-color: #654735; }
.props ContextSection { text-wrap: wrap; }  /* Tana and Attio titles are long; wrap them, unlike the one-line entries above */
.sidescroll ContextSection { margin: 1 1 1 1; }
/* Sequences: the Sequences page stacks two bordered panes in the main column (Jeremy, 2026-10-16) */
#main.stacked, #main.stacked:focus-within { border: none; padding: 0; }
.stackpane { border: round #a89984; border-title-align: center; border-subtitle-align: right; padding: 0 1; }
.stackpane:focus-within { border: round #45707a; }
#seqpane { height: auto; }
#seqpane DataTable { height: auto; max-height: 9; }
#steppane { height: 1fr; }
.stepeditor { height: 1fr; }
.stepeditor > .timeline { height: auto; max-height: 12; }
.stepeditor .composer { margin: 0 1 1 1; }
"""


class _PageOverlap:
    """Keep one visible row when paging app-owned text widgets."""

    @property
    def _page_stride(self) -> int:
        return max(1, self.scrollable_content_region.height - 1)

    def scroll_page_down(self, **kwargs) -> None:
        self.scroll_to(y=self.scroll_y + self._page_stride, **kwargs)

    def scroll_page_up(self, **kwargs) -> None:
        self.scroll_to(y=self.scroll_y - self._page_stride, **kwargs)


class TextScroll(_PageOverlap, VerticalScroll):
    """A native vertical text pane with one-row page overlap."""
    pinned = False  # held at the end while late layout grows it, until the reader scrolls

    def pin_end(self):
        """Show the end, and keep showing it as layout settles (Textual's anchor bottom-aligns short content)."""
        self.pinned = True
        self.scroll_end(animate=False, immediate=True)  # a deferred scroll could land mid-repaint, past the last resize

    def release_anchor(self):  # every reader scroll (keys, wheel, scrollbar) comes through here
        self.pinned = False
        super().release_anchor()

    def _size_updated(self, *args, **kwargs) -> bool:  # Resize is not posted for every late layout change
        changed = super()._size_updated(*args, **kwargs)
        if changed and self.pinned:
            self.scroll_end(animate=False, immediate=True)
        return changed


class PagedTextArea(_PageOverlap, TextArea):
    """A native editor that pages its cursor by rendered rows with overlap."""

    def _cursor_page(self, direction: int) -> None:
        if not self.show_cursor:
            self.scroll_page_down() if direction > 0 else self.scroll_page_up()
            return
        offset = direction * self._page_stride
        _, cursor_location = self.selection
        target = self.navigator.get_location_at_y_offset(cursor_location, offset)
        self.scroll_relative(y=offset, animate=False)
        self.move_cursor(target)

    def scroll_cursor_visible(self, center: bool = False, animate: bool = False) -> Offset:
        # Textual's undo/redo resizes (scrollbar watcher scrolls here) before it moves the cursor into the
        # shorter document; the stale row would raise. The cursor move that follows scrolls instead.
        if self.cursor_location[0] >= self.document.line_count:
            return Offset(0, 0)
        return super().scroll_cursor_visible(center, animate)

    def action_cursor_page_down(self) -> None:
        self._cursor_page(1)

    def action_cursor_page_up(self) -> None:
        self._cursor_page(-1)


REPLY_UNKNOWN = "Send outcome unknown: check the Thread before sending again."


def when(iso: str | None, now: datetime | None = None) -> str:
    """Compact age for lists: now, 5m, 3h, 2d, then a date (how long something has waited)."""
    if not iso:
        return ""
    t = datetime.fromisoformat(iso).astimezone()
    now = now or clock.local()
    secs = (now - t).total_seconds()
    if secs < 60:
        return "now"
    if secs < 3600:
        return f"{int(secs // 60)}m"
    if secs < 86400:
        return f"{int(secs // 3600)}h"
    if secs < 7 * 86400:
        return f"{int(secs // 86400)}d"
    return t.strftime("%b %-d")


def left(iso: str | None, now: datetime | None = None) -> str:
    """Time left until a snooze ends, to the second: 5m24s, 3h32m12s, 2d4h0m9s; now when due; — with no end."""
    if not iso:
        return "—"
    secs = int((datetime.fromisoformat(iso).astimezone() - (now or clock.local())).total_seconds())
    if secs <= 0:
        return "now"
    days, secs = divmod(secs, 86400)
    hours, secs = divmod(secs, 3600)
    minutes, secs = divmod(secs, 60)
    parts = [(days, "d"), (hours, "h"), (minutes, "m"), (secs, "s")]
    while parts[0][0] == 0:  # leading zero units drop; inner ones stay (3h0m5s)
        parts.pop(0)
    return "".join(f"{n}{u}" for n, u in parts)


def status_markup(t) -> str:
    """A Thread's status label; a Snoozed one also counts down to when it returns (5m24s)."""
    g, color, label = GLYPH[t.status_detail]
    end = t.follow_up_at or t.snoozed_until
    countdown = f" [#928374]· {left(end)}[/]" if t.status == "SNOOZED" and end else ""
    return f"[{color}]{g} {label}[/]{countdown}"


def thread_time(r: dict) -> str:
    """A list row's time: a snooze's time left, else the age of its last message."""
    return left(r["until"]) if r["status"] == "SNOOZED" else when(r["last_at"])


def ago(iso: str | None) -> str:
    age = when(iso)
    return "just now" if age == "now" else f"{age} ago"


def stamp(iso: str | None) -> str:
    """Exact time for the timeline: Mon Oct 12, 10:02."""
    return datetime.fromisoformat(iso).astimezone().strftime("%a %b %-d, %H:%M") if iso else ""


def slack_reply_target_text(db, activity_id, thread_id) -> str:
    """Describe the selected message, not the Slack parent it may share with other replies."""
    try:
        _, message, _ = inbox.slack_reply_target(db, activity_id, thread_id=thread_id)
    except (KeyError, ValueError):
        return "Selected Slack message unavailable"
    snippet = render.from_slack(message["content"]).snippet
    if len(snippet) > 80:
        snippet = snippet[:79] + "…"
    return f"{message['who']} · {stamp(message['at'])}" + (f" · {snippet}" if snippet else "")


def send_menu(draft: dict | None) -> tuple[list[tuple[str, str]], dict]:
    """ctrl+enter's choices: send now, or later at a random minute from 7 to 9 am tomorrow or next Monday.
    Returns the options and each later choice's time."""
    now = clock.now()
    later = {k: inbox.send_time(k, now) for k in ("tomorrow", "monday")}
    options = [("send", "Send now"), ("tomorrow", f"Send tomorrow · {stamp(later['tomorrow'].isoformat())}"),
               ("monday", f"Send next Monday · {stamp(later['monday'].isoformat())}")]
    if draft and draft.get("send_at"):
        options.append(("unschedule", f"Unschedule · keep the draft (now sends {stamp(draft['send_at'])})"))
    return options + [("keep", "Keep editing")], later | {"unschedule": None}


def scheduled_note(draft: dict | None) -> str:
    """A Draft's send-later state for its editor or reply box; empty when it is not scheduled."""
    if draft and draft.get("send_error"):
        return f"Scheduled send failed · {draft['send_error']}"
    if draft and draft.get("send_at"):
        return f"{ICON['time']} Sends {stamp(draft['send_at'])}"
    return ""


def glyph(detail: str) -> str:
    g, color, _ = GLYPH[detail]
    return f"[{color}]{g}[/]"


def conn_name(c) -> str:
    """Address or number, else Platform name; an unsupported Connection keeps its stored label."""
    p = PLATFORMS.get(c["platform"])
    if p is None:
        return c["label"] or c["platform"]
    return c["external_id"] if p.by_address else p.title


IDENTITY_ICON = {"email": "email", "slack_user": "slack", "phone": "phone"}


def conn_icon(c) -> str:
    p = PLATFORMS.get(c["platform"])
    return ICON[p.icon if p else "connection"]


def is_email(view: dict) -> bool:
    return PLATFORMS[view["channel"]["platform"]].format == "email"


def native_link(view: dict) -> str | None:
    """Opens the Thread in its service: the newest message that has a link."""
    return view["link"]


# --- small modal screens ---------------------------------------------------

class Pick(ModalScreen):
    """A labelled menu, optionally under a body of text; dismisses with the chosen option id, or None."""
    BINDINGS = [Binding("escape", "dismiss(None)", "cancel")]

    def __init__(self, label: str, options: list[tuple[str, str]], body: str = ""):
        super().__init__()
        self.label, self.options, self.body = label, options, body

    def compose(self) -> ComposeResult:
        box = Vertical(classes="box")
        box.border_title = pill(self.label, "red")
        box.border_subtitle = "[#928374]enter choose · esc cancel[/]"
        with box:
            yield Static(self.label, classes="label")
            if self.body:
                yield Static(self.body, classes="body")
            yield OptionList(*[Option(text, id=oid) for oid, text in self.options])

    def on_option_list_option_selected(self, event):
        self.dismiss(event.option.id)


class Ask(ModalScreen):
    """A one-line prompt; dismisses with the text, or None."""
    BINDINGS = [Binding("escape", "dismiss(None)", "cancel")]

    def __init__(self, label: str, placeholder: str = ""):
        super().__init__()
        self.label, self.placeholder = label, placeholder

    def compose(self) -> ComposeResult:
        box = Vertical(classes="box")
        box.border_title = pill(self.label, "red")
        box.border_subtitle = "[#928374]enter save · esc cancel[/]"
        with box:
            yield Static(self.label, classes="label")
            yield Input(placeholder=self.placeholder)

    def on_input_submitted(self, event):
        self.dismiss(event.value.strip() or None)


HELP = [  # (group, [(keys, what it does)]) — the full key map; Gmail-style where Gmail has one (#93)
    ("Move around", [("j / k", "main page: move down / up (↑/↓ also work; or click a row)"),
                     ("space", "scroll the thread (pgup / pgdn)"),
                     ("← / →", "focus previous / next pane (no item opens)"),
                     ("enter", "sidebar: open the item · list row: move into it (a case header opens the case)"),
                     ("1", "Today: Todo threads, due tasks, and drafts (tab: the next list)"),
                     ("2 – 6", "Todo, Snoozed, Done, Ignored, Drafts"),
                     ("7 – 0", "People, Organizations, Cases (Todo), Channels"), ("u", "back (esc also works)")]),
    ("Thread", [("r", "reply to the sender   ctrl+enter sends now or later · esc keeps the draft"), ("a", "reply all"),
                ("e", "done: it returns if they write again"), ("g", "snooze until a time (it also returns when they write)"),
                ("b", "block or unblock the sender (one sender: also ignores the thread)"),
("m", "ignore: it stays out of Todo (m again un-ignores)"), ("x", "ignore, as m does"),
                ("l", "add to a case"), ("s", "change status: investigating, needs a response"),
                ("p", "open the person"), ("o", "open in Gmail, Fastmail, or Slack"), ("z", "undo the last change"),
                ("v", "React: j/k or arrows select an open Slack message; 1/2/3 choose; esc exits"),
                ("f5", "refresh reaction snapshots for the current Thread or selected Case card"),
                ("i", "Respond to an invite: y yes · m maybe · n no; esc cancels (Google tells the organizer)"),
                ("y", "copy the thread, its people, and Attio/Tana context as Markdown for an agent (file paths too)"),
                ("f", "forward the newest message as a new email draft, its files attached"),
                ("ctrl+s", "in a reply: save it now (it also saves 2 seconds after you stop typing); ctrl+enter sends"),
                ("ctrl+o", "in a reply: attach a file on Workbox, or upload one from Mani (not SMS or Fastmail)"),
                ("paste", "in a reply: pasting an image's path (Herdr's ctrl+v) attaches the image"),
                ("delete", "in the reply's file list: remove the highlighted file"),
                ("; / :", "expand / collapse every message (click a message or ••• to toggle one)"),
                ("ctrl+shift+click", "open a link in your browser (shift lets Ghostty take the click)")]),
    ("Pipeline", [("enter", "open the Organization under the cursor"), ("← / →", "the next Stage on the board"),
                  ("s", "set an Organization's Stage (z undoes)"), ("v", "set its Revenue Value or Fundraising Value"),
                  ("p", "Organization page: add or remove its People (z undoes)"),
                  ("y", "copy the Pipeline's math as Markdown for an agent")]),
    ("Drafts", [("n", "start a blank draft"), ("enter", "edit the selected draft"), ("x", "delete the selected draft (z undoes)"),
                ("y", "copy the draft and its recipients' threads as Markdown for an agent"),
                ("ctrl+s", "save exact fields and body"), ("esc", "save and return to the list"),
                ("ctrl+o", "attach a file on Workbox, or upload one from Mani; paste an image path to attach it"),
                ("delete", "in the draft's file list: remove the highlighted file"),
                ("Connection", "choose email or SMS; sending unavailable")]),
    ("Tasks", [("e", "done: the next Step's Task comes due by its gap (email Tasks are done when their Draft sends)"),
               ("x", "skip: the next Step counts from today (z undoes)"), ("/", "filter by kind or Sequence"),
               ("n", "a reply Task whose email was skipped: start a new Thread instead"),
               ("enter", "an email Task: edit its Draft, or open its Thread's reply box"),
               ("p", "open the person"), ("y", "copy the Task and its person as Markdown for an agent"),
               ("1 / 2", "an If that asks you (also on a Person page): take its first or second path")]),
    ("Issues", [("p", "plan for a day: today, tomorrow, mon…sun, YYYY-MM-DD or none (stays here; never sent)"),
                ("s / i", "status / priority (to Linear through the Action Queue)"),
                ("e / d / t", "estimate in points (1 point = 30 minutes) / due date / title"),
                ("n", "new Issue in a team"), ("o", "open in Linear"), ("v", "display: group, order, completed, properties"),
                ("z", "undo the last change here (the old value goes back to Linear)")]),
    ("Action Queue", [("enter", "open what an Action changes; rows show scheduled, running, refused or unknown")]),
    ("Sequences", [("enter", "move from a Sequence to its Steps (esc back)"), ("n", "new Sequence; in Steps, a Step after the selected one, or on the selected heading's path (✓ ✗ On start On completion)"),
                   ("a", "archive a Sequence (asks about its live Enrollments), or restore an archived one"),
                   ("x", "delete an unused Sequence, or a Step (Enrollments on it move on; z undoes)"),
                   ("J / K", "move a Step down / up"), ("R", "rename a Sequence"), ("ctrl+s", "save the Step being edited")]),
    ("Enroll", [("s", "People or a Person page: enroll in a Sequence, starting today or on a later date"), ("r", "Person page: resume a Paused Enrollment"),
                ("f", "Person page or Today's Paused list: finish an Enrollment (Goal met, Not Right Now, Lost run its On completion; Canceled, Unsubscribed)")]),
    ("Case", [("n", "Cases views: start a case (a goal) with no threads yet"),
              ("enter", "Cases views or a case header row: open the case"),
              ("j / k", "select a thread card (↑/↓ also work)"), ("enter", "show or hide a done thread"),
              ("d", "edit the description   ctrl+enter saves · esc cancels"),
              ("r / a", "reply in the selected thread")]),
    ("People", [("drag", "drop one person on another to merge them: preview, then Accept or Cancel"),
                ("g", "merge the selected person into another (same preview)")]),
    ("Person", [("n", "rename the person"), ("b", "block or unblock the identity"), ("a", "add an identity"),
                ("x", "remove the identity"), ("o", "add to or remove from an Organization (z undoes)")]),
    ("Channels", [("a", "add a rule"), ("x", "delete the selected rule")]),
    ("General", [("?", "this help"), ("q", "quit")]),
]


class Help(ModalScreen):
    """Every key, grouped by task (discoverability without crowding the footer)."""
    BINDINGS = [Binding("escape", "dismiss(None)", "close"), Binding("question_mark", "dismiss(None)", show=False)]

    def compose(self) -> ComposeResult:
        lines = []
        for group, keys in HELP:
            lines.append(f"[b #45707a]{group}[/]")
            lines += [f"  [b #4f3829]{k:<8}[/] {escape(what)}" for k, what in keys]
            lines.append("")
        lines.append("[#928374]Status: " + "  ".join(f"[{c}]{g}[/] {label.lower()}" for g, c, label in GLYPH.values()) + "[/]")
        box = TextScroll(classes="box help")
        box.border_title = pill("? keys", "red")
        box.border_subtitle = "[#928374]esc close[/]"
        with box:
            yield Static("\n".join(lines))

    def on_click(self, event):
        if event.widget is self:  # click outside the box closes
            self.dismiss(None)


def snooze_options(now: datetime) -> list[tuple[str, str]]:
    tomorrow = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    monday = (now + timedelta(days=7 - now.weekday())).replace(hour=9, minute=0, second=0, microsecond=0)
    hour = now + timedelta(hours=1)
    options = [(hour.isoformat(), f"1 hour ({hour:%H:%M})"), (tomorrow.isoformat(), "Tomorrow 9:00")]
    if monday != tomorrow:  # Sunday: tomorrow already is next Monday; Pick requires unique destination IDs.
        options.append((monday.isoformat(), "Next Monday 9:00"))
    return options + [("typed", "Pick a time…")]


def parse_time(text: str, now: datetime) -> datetime | None:
    for fmt in ("%Y-%m-%d %H:%M", "%H:%M"):
        try:
            t = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            t = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
            return t if t > now else t + timedelta(days=1)
        return t.replace(tzinfo=now.tzinfo)
    return None


# --- actions shared by the queue and the Thread screen ----------------------

class ThreadActions:
    """Key actions on `self.current_thread_id()`; the host screen refreshes itself afterwards."""

    def next_thread_id(self):
        return None

    def action_react(self):
        self.app.enter_react()

    def action_respond(self):
        tid = self.current_thread_id()
        if tid is not None:
            self.app.enter_respond(tid)

    def action_refresh_reactions(self):
        self.app.schedule_reaction_snapshot(self.current_thread_id(), force=True)

    def _act(self, action, message):
        tid = self.current_thread_id()
        if tid is None:
            return
        inbox.act(self.app.db, tid, action)
        self.app.offer_undo(message)
        self.after_change()

    def action_done(self):
        self._act(inbox.Done(), "Done. It returns to Todo if they write again.")

    def action_ignore(self):
        tid = self.current_thread_id()
        if tid is None:
            return
        if inbox.get_thread(self.app.db, tid).status_detail == "IGNORED":
            self._act(inbox.Unignore(), "Un-ignored: back in Todo.")
        else:
            self._act(inbox.Ignore(), "Ignored. New messages will not bring it back.")

    def action_block_sender(self):
        """Block (or unblock) whoever wrote: the only sender at once, else a pick, latest sender first (#138)."""
        tid = self.current_thread_id()
        if tid is None:
            return
        senders = inbox.thread_senders(self.app.db, tid)
        if not senders:
            self.app.notify("Nobody else wrote in this thread: nothing to block.")
        elif len(senders) == 1:
            self._block_sender(tid, senders[0], ignore=True)
        else:
            def chosen(n):
                if n is not None:
                    self._block_sender(tid, senders[int(n)], ignore=False)
            opts = [(str(n), f"{escape(s['label'])} · {escape(s['value'])}" + (" (blocked)" if s["blocked"] else ""))
                    for n, s in enumerate(senders)]
            self.app.push_screen(Pick("Block or unblock a sender", opts), chosen)

    def _block_sender(self, tid, s, ignore):
        """Block also Ignores the Thread when the sender is its only one; a block alone changes only new Threads."""
        ignored = inbox.block_sender(self.app.db, tid, s["kind"], s["value"], not s["blocked"], ignore)  # one Command
        if s["blocked"]:
            message = f"Unblocked {s['value']}: new messages reach Todo again."
        elif ignored:
            message = f"Blocked {s['value']} and ignored this thread: new threads from them go straight to Ignored."
        else:
            message = f"Blocked {s['value']}: new threads from them go straight to Ignored."
        self.app.offer_undo(message)
        self.after_change()

    def action_status(self):
        tid = self.current_thread_id()
        if tid is None:
            return
        current = inbox.get_thread(self.app.db, tid).status_detail
        opts = [(d, f"[{GLYPH[d][1]}]{GLYPH[d][0]}[/] {GLYPH[d][2]}")
                for d in sorted(inbox.VIEWS["Todo"], key=lambda d: d != "IN_PROGRESS")
                if d not in (current, inbox.REPLY_DRAFT)]  # Reply Draft is shown, never set
        if current == "IGNORED":
            opts.append(("UNIGNORE", f"{ICON['TODO']} Un-ignore"))

        def chosen(detail):
            if detail == "UNIGNORE":
                self._act(inbox.Unignore(), "Un-ignored: back in Todo.")
            elif detail:
                self.app.main.pending_select = self.next_thread_id()  # the queue moves on, as after Done
                self._act(inbox.MarkTodo(detail), f"Marked {GLYPH[detail][2]}.")
        self.app.push_screen(Pick("Change status", opts), chosen)

    def action_pause(self):
        if self.current_thread_id() is None:
            return
        now = clock.local()

        def typed(text):
            t = parse_time(text or "", now)
            if t is None:
                self.app.notify("Not paused: type a time like 14:30 or 2026-10-20 09:00.", severity="error")
            else:
                self._act(inbox.Snooze(t), f"Paused until {t:%a %H:%M}. It returns to Todo then, or when they write.")

        def chosen(choice):
            if choice == "typed":
                self.app.push_screen(Ask("Pause until", "14:30 or 2026-10-20 09:00"), typed)
            elif choice:
                t = datetime.fromisoformat(choice)
                self._act(inbox.Snooze(t), f"Paused until {t:%a %H:%M}. It returns to Todo then, or when they write.")
        self.app.push_screen(Pick("Pause for later", snooze_options(now)), chosen)

    def action_case(self):
        if self.current_thread_id() is None:
            return
        opts = [("new", f"{ICON['add']} New case…")]
        opts += [(str(c["id"]), f"{ICON['case']} {c['title']}  [#928374]{c['threads']} threads[/]") for c in inbox.cases(self.app.db)]
        if inbox.get_thread(self.app.db, self.current_thread_id()).case_id:
            opts.append(("none", f"{ICON['remove']} Remove from case"))

        def named(title):
            if title:
                self._act(inbox.SetCase(new_title=title), f"Added to new case “{title}”.")

        def chosen(choice):
            if choice == "new":
                self.app.push_screen(Ask("New case title", "What is this about?"), named)
            elif choice == "none":
                self._act(inbox.SetCase(), "Removed from its case.")
            elif choice:
                self._act(inbox.SetCase(case_id=choice), "Added to case.")
        self.app.push_screen(Pick("Case", opts), chosen)

    def action_copy(self):
        tid = self.current_thread_id()
        if tid is None:
            return
        pane = next((tv for tv in self.app.main.query(ThreadView)
                     if tv.thread_id == tid and getattr(tv, "view", None)), None)
        v = pane.view if pane else inbox.thread_view(self.app.db, tid)
        context = {s.source: s.answer for s in (pane or self).query(ContextSection)}
        text = thread_text(v, self.app.raw, context) + f"\nFresh copy: `comms-terminal thread {v['thread'].id}`\n"
        copy_for_agent(self.app, text, "the thread")

    def action_forward(self):
        """f (FR-A11): the Thread's newest message as a new email Draft with its stored files staged; opens it."""
        tid = self.current_thread_id()
        if tid is None:
            return
        db = self.app.db
        v = inbox.thread_view(db, tid)
        m = next((m for m in reversed(v["messages"]) if not m["deleted"]), None)
        if m is None:
            return
        draft = inbox.save_draft(db, forward_values(v, m, inbox.connections(db)))
        files = [a for a in m["attachments"] if not a["inline"]]
        for a in files:
            if a["sha"]:
                inbox.stage(db, sha=a["sha"], name=a["name"], type=a["type"], size=a["size"], draft_id=draft["id"])
        missing = sum(1 for a in files if not a["sha"])
        self.app.selected_draft = draft["id"]
        self.app.main.go("drafts")
        self.app.edit_draft = draft["id"]
        self.app.notify("Forward draft ready: add a recipient." + (f" {len(files) - missing} files attached." if files else "")
                        + (f" {missing} not copied: open them from the message." if missing else ""))

    def action_person(self):
        tid = self.current_thread_id()
        if tid is None:
            return
        person = inbox.thread_view(self.app.db, tid)["person"]
        if person:
            self.app.main.open_person(person["id"])
        else:
            self.app.notify("No other person in this thread yet: only your own messages.")


# --- layout: side rail + main panel -----------------------------------------

def health_ok(connection) -> bool:
    return connection["platform"] in PLATFORMS and problem(connection) is None


def rail_share(db, p: str) -> str:
    """The on-track verdict for the rail (FR-PL-20); — without a Target. Talent has no math: its open count."""
    if p not in pipeline.MATH:
        return str(sum(1 for st in pipeline.states(db, p in pipeline.PEOPLE).values()
                       if st.get(p, {}).get("stage") in pipeline.OPEN[p]))
    verdict = pipeline.on_track(pipeline.math(db, p, orgs=False))
    return {"Behind pace": "behind", "Off track": "late", "Pace unknown": "—"}.get(
        verdict[0], verdict[0].lower()) if verdict else "—"


RAIL_KINDS = ("email", "sms", "slack", "calendar", "issue", "other")  # the rail's Connection groups, in order


def rail_kind(c) -> str:
    """A Connection's rail group: its kind, or "other" for a newer Service's Platform this Console doesn't know."""
    kind = kind_of(c)
    return kind if kind in RAIL_KINDS else "other"


class Rail(OptionList):
    """Side rail (herdr/Plain style): threads and cases sections with their Status views, browse, and connections."""
    can_focus = True

    def refresh_rail(self):
        db, main = self.app.db, self.app.main
        counts = inbox.view_counts(db)

        def item(oid, icon_name, label, count="", color="#654735"):
            on = main.section == oid
            name = f"[b #4f3829]{label}[/]" if on else label
            mark = "[#45707a]▌[/]" if on else " "
            return Option(f"{mark}[{color}]{ICON[icon_name]}[/] {name}{' ' * max(1, 16 - len(label))}"
                          f"[#928374]{count:>3}[/]", id=oid)

        def header(icon_name, text):
            return Option(f"[#928374]{ICON[icon_name]} {text}[/]", disabled=True)

        gap = Option("", disabled=True)
        try:
            today = inbox.today(db)
            waiting = (len(today["threads"]) + len(today["tasks"]) + len(today["drafts"]) + len(today["paused"])
                       + len(today["unattended"]))
        except Exception:  # a failed Draft read must not take the rail down; the Drafts list says why
            waiting = ""
        try:
            v = promises.view(db)
            owed, today_owed = v["count"], promises.for_today(v)["count"]
        except Exception:  # a laptop copy from before migration 47
            owed, today_owed = "", 0
        if isinstance(waiting, int):
            waiting += today_owed
        opts = [item("today", "today", "Today", waiting), item("calendar", "calendar", "Calendar"), gap,
                header("threads", "threads")]
        for i, name in enumerate(VIEW_NAMES):
            if name == "All":
                opts.append(item("drafts", "edited", "Drafts", db.execute("SELECT count(*) FROM composition_drafts").fetchone()[0]))
            else:
                icon_name, color = VIEW_ICON[name]
                opts.append(item(f"view:{i}", icon_name, name, counts[name], color))
        on = self.app.modules  # an off Module has no rail rows (ADR 0017)
        if "cases" in on:
            opts += [gap, header("cases", "cases")]
            case_counts = Counter(c["status"] for c in inbox.case_queue(db))
            for i, name in enumerate(inbox.CASE_VIEWS):
                icon_name, color = VIEW_ICON[name]
                opts.append(item(f"cases:{i}", icon_name, name, case_counts[name], color))
        open_issues = db.execute("SELECT count(*) FROM issues WHERE completed_at IS NULL AND canceled_at IS NULL").fetchone()[0]
        upcoming, in_flight = actions.badge(actions.queue(db))  # the rail's two numbers (FR-AQT-13)
        opts += [gap, header("issues", "work")] + ([item("issues", "issues", "Issues", open_issues or "")]
                                                    if "issues" in on else []) + [
                 item("actions", "actions", "Action Queue",
                      f"{upcoming} · {in_flight}" if in_flight else (upcoming or "")),
                 item("promises", "promise", "Promises", owed or "")]
        if "sequences" in on:
            due = len(sequences.tasks_due(db))
            opts += [gap, header("sequence", "playbook"), item("tasks", "tasks", "Tasks", due or ""),
                     item("sequences", "sequence", "Sequences", sum(1 for q in sequences.sequences(db) if not q["archived_at"]))]
        if "pipelines" in on:
            opts += [gap, header("pipeline", "pipeline")] + [
                item(f"pipeline:{p.lower()}", p.lower(), pipeline.NAMES[p], rail_share(db, p)) for p in pipeline.PIPELINES]
        opts += [gap, header("inbox", "browse"),
                 item("people", "people", "People", inbox.people_count(db)),
                 item("organizations", "organizations", "Organizations",
                      db.execute("SELECT COUNT(*) FROM organizations").fetchone()[0]),
                 item("channels", "channels", "Channels",
                      db.execute("SELECT count(*) FROM channels WHERE kind != 'mailbox'").fetchone()[0])]
        # Connections grouped by kind (ADR 0018), Context connections apart under context (FR-MOD-16)
        conns = sorted((c for c in inbox.connections(db) if kind_of(c) != "context"),
                       key=lambda c: RAIL_KINDS.index(rail_kind(c)))
        kind = None
        for c in conns:
            if rail_kind(c) != kind:
                kind = rail_kind(c)
                opts += [gap, header({"issue": "issues", "other": "connections"}.get(kind, kind), kind)]
            ok = health_ok(c)
            state = f"[#6c782e]{ICON['ok']}[/]" if ok else f"[#c14a4a]{ICON['broken']}[/]"
            mark = "[#45707a]▌[/]" if main.section == f"conn:{c['id']}" else " "
            name = conn_name(c)
            name = name if len(name) <= 21 else name[:20] + "…"
            label = escape(name) if ok else f"[#c14a4a]{escape(name)}[/]"
            opts.append(Option(f"{mark}{conn_icon(c)} {label}{' ' * max(1, 22 - len(name))}{state}", id=f"conn:{c['id']}"))
        sources = [(k, v) for k, v in getattr(self.app, "source_state", {}).items() if v]
        if sources:  # Context sources (FR-13a, FR-13b) sit apart from Connections: they hold no Threads
            opts += [gap, header("tana", "context")]
        for key, st in sources:
            title, icon = CONTEXT_SOURCES[key][:2]
            state = {"ok": f"[#6c782e]{ICON['ok']}[/]", "checking": "[#928374]…[/]"}.get(st, f"[#c14a4a]{ICON['broken']}[/]")
            label = title if st in ("ok", "checking") else f"[#c14a4a]{title}[/]"
            opts.append(Option(f" [#654735]{ICON[icon]}[/] {label}{' ' * (22 - len(title))}{state}", id=f"context:{key}"))
        opts += [gap, item("settings", "settings", "Settings")]
        shown = [(o.prompt, o.id, o.disabled) for o in opts]
        if shown != getattr(self, "shown", None):  # unchanged rows: no rebuild, so no redraw (the 60 s flash)
            self.shown = shown
            self.clear_options()
            self.add_options(opts)
        self.highlighted = self.get_option_index(main.section) if self.has_focus else None

    def on_focus(self):
        if self.option_count:
            self.highlighted = self.get_option_index(self.app.main.section)

    def on_blur(self):  # as refresh_rail does; left set, the next chrome refresh cleared it with a redraw
        self.highlighted = None

    def on_option_list_option_selected(self, event):
        self.app.main.go(event.option.id)  # a Context source opens its own page (FR-MOD-16)


class ClickTable(DataTable):
    """Mouse: a click on a row selects it; a click on the selected row, or a double click, opens it.
    Keys: in a list Today stacks, moving past the last (or first) row runs on into the next (or previous) list."""

    def action_cursor_down(self):
        if not self._run_on(1):
            super().action_cursor_down()

    def action_cursor_up(self):
        if not self._run_on(-1):
            super().action_cursor_up()

    def _run_on(self, step) -> bool:
        page = next((a for a in self.ancestors if isinstance(a, Page)), None)
        return page is not None and page.host is not None and page.at_edge(step) and page.host.run_on(page, step)

    async def _on_click(self, event) -> None:
        # Textual also calls DataTable._on_click (base handlers run too); prevent it and decide here.
        event.prevent_default()
        row = event.style.meta.get("row")
        if row is None or row < 0 or self.cursor_type != "row":
            return
        event.stop()
        if row != self.cursor_row:
            self.move_cursor(row=row)
        else:
            self.clicked = True  # the page may treat a click unlike enter (a Thread row keeps list focus)
            self._post_selected_message()


class DragTable(ClickTable):
    """A ClickTable that also reports a drag from one row onto another; the row under the pointer is
    selected while dragging, so the drop target shows."""

    class Dropped(Message):
        def __init__(self, source: int, target: int):
            super().__init__()
            self.source, self.target = source, target

    drag_from, dragging = None, False

    def _row_at(self, event):
        row = self.screen.get_style_at(event.screen_x, event.screen_y).meta.get("row")
        return row if row is not None and row >= 0 else None

    def on_mouse_down(self, event):
        self.drag_from, self.dragging = self._row_at(event), False

    def on_mouse_move(self, event):
        row = self._row_at(event) if self.drag_from is not None and event.button else None
        if row is not None and row != self.drag_from:
            self.dragging = True
            self.move_cursor(row=row)

    def on_mouse_up(self, event):
        start, self.drag_from = self.drag_from, None
        end = self._row_at(event)
        if start is not None and end is not None and end != start:  # pressed on one row, released on another
            self.dragging = True
            self.post_message(self.Dropped(start, end))

    async def _on_click(self, event) -> None:
        if self.dragging:  # the drop already happened; this click must not open the row
            event.prevent_default()
            event.stop()


class Page(Vertical):
    """One view in the main panel. TITLE becomes the panel's border title; a page with SIDE also fills the
    right pane (the Threads list shows the selected Thread there; Channels shows the channels seen)."""
    TITLE = ""
    SIDE = ""
    RAIL = ""  # the rail item this page belongs to; the rail and statusline read it from the current page
    MODULE = None  # the Module this page belongs to (ADR 0017): it does not open while that Module is off
    host = None  # the page that stacks this one as one of its lists (Today); None when it is the page itself

    def _on_mount(self):  # runs alongside subclasses' on_mount: focus once this page's widgets exist
        if self.host is None:
            self.call_after_refresh(self.focus_first)

    @property
    def lists(self) -> list:
        """The lists this page shows: itself, or for a page that stacks lists (Today), each of them."""
        return [self]

    @property
    def active_list(self):
        """The list in use: this page, or for a page that stacks lists, the one holding the cursor."""
        return self

    @property
    def on_screen(self) -> bool:
        """The current page, or one of the lists it stacks: it may refresh."""
        current = self.app.main.current
        return current is self or (self.host is not None and current is self.host)

    @property
    def active(self) -> bool:
        """On screen and the list in use: only it fills the right pane."""
        return self.on_screen and self.app.main.current.active_list is self

    KIND = ""  # what a list holds, for Today's statusline (threads, tasks, drafts)

    def selectable_rows(self) -> list[int]:
        """Rows the cursor may rest on (group headers excluded where the list skips them)."""
        return list(range(len(getattr(self, "items", []))))

    def at_edge(self, step) -> bool:
        rows = self.selectable_rows()
        row = self.query_one(DataTable).cursor_row
        return not rows or (row >= rows[-1] if step > 0 else row <= rows[0])

    def show_current(self):
        """Fill the right pane with the selected item (a list becoming the one in use)."""
        getattr(self, "show_selected", lambda: None)()

    def check_action(self, action, parameters):
        if MODULE_ACTIONS.get(action, "") and MODULE_ACTIONS[action] not in self.app.modules:
            return False  # an off Module's key is hidden and does nothing (ADR 0017)
        if action == "back":
            return len(self.app.main.stack) > 1
        return True

    def refresh_data(self):
        pass

    def focus_first(self):
        focusable = self.query("DataTable")
        if focusable:
            focusable.first().focus()
        else:
            self.focus()


# The Console actions that belong to a Module (ADR 0017): Page.check_action hides them while it is off.
MODULE_ACTIONS = {"case": "cases", "new_case": "cases", "enroll": "sequences", "resume": "sequences",
                  "finish": "sequences", "stage": "pipelines", "value": "pipelines"}


def target_module(target: str) -> str | None:
    """The Module a rail target opens, if any."""
    if target.startswith("cases:"):
        return "cases"
    if target in ("tasks", "sequences"):
        return "sequences"
    if target == "issues":
        return "issues"
    return "pipelines" if target.startswith("pipeline:") else None


THREAD_KEYS = [  # Thread actions, Gmail-style (decision #93); shared by the Threads list and a Case
    Binding("r", "reply('sender')", "reply"), Binding("a", "reply('all')", "reply all"),
    Binding("e", "done", "done"), Binding("g", "pause", "snooze"), Binding("b", "block_sender", "block sender"),
    Binding("m", "ignore", "ignore"), Binding("l", "case", "case"), Binding("s", "status", "status"),
    Binding("p", "person", show=False), Binding("o", "link", show=False), Binding("y", "copy", "copy for agent"),
    Binding("f", "forward", show=False), Binding("x", "ignore", show=False),  # x drops: Ignore, as m does
    Binding("v", "react", "react"), Binding("f5", "refresh_reactions", "refresh"), Binding("i", "respond", "respond"),
]

RESPOND_KEYS = {"y": "accept", "m": "maybe", "n": "decline"}  # the key after i (FR-IR-1)
ANSWER_WORDS = {"accept": "Accepted", "maybe": "Maybe", "decline": "Declined"}


PREVIEW_GAP = 0.08  # seconds: moves closer together than this (key repeat) skip the rows passed
AUTOSAVE_GAP = 2.0  # seconds after the last keystroke before a reply or Draft saves to the store


class ThreadsPage(Page, ThreadActions):
    """The Status view's list. The selected Thread shows beside it; arrows move focus between panes."""

    fixed_view = None  # a Status view index that stays put (Today's Todo list); else the app's current view
    today = False  # Today's list: a Thread whose Reply Draft is ready shows through that Draft (decision #144)
    KIND = "threads"

    def selectable_rows(self):
        return [i for i, r in enumerate(getattr(self, "rows", [])) if not r.get("header")]

    def show_current(self):
        self.app.main.show_thread(self.current_thread_id())
        self.app.schedule_reaction_snapshot(self.current_thread_id(), force=True)

    @property
    def view_index(self) -> int:
        return self.app.view if self.fixed_view is None else self.fixed_view

    @property
    def RAIL(self):
        return f"view:{self.view_index}"

    BINDINGS = [
        Binding("j", "down", "move", key_display="j/k"), Binding("k", "up", show=False),
        *THREAD_KEYS,
        Binding("space", "scroll_thread(1)", show=False), Binding("pagedown", "scroll_thread(1)", show=False),
        Binding("pageup", "scroll_thread(-1)", show=False),
    ]
    EMPTY = {
        "Todo": "All caught up: nothing needs a reply.",
        "Snoozed": "Nothing snoozed or waiting. Press g on a thread to snooze it.",
        "Done": "Nothing done yet. Press e on a thread when it needs nothing more.",
        "Ignored": "Nothing ignored. Press m on a thread to stop it coming back.",
        "All": "No threads yet. They arrive with your next email or Slack message.",
    }

    SIDE = f"{ICON['thread']} thread"

    @property
    def TITLE(self):
        name = VIEW_NAMES[self.view_index]
        return f"{ICON[VIEW_ICON[name][0]]} threads · {name.lower()}"

    def compose(self) -> ComposeResult:
        yield ClickTable(id="table", cursor_type="row", show_header=False)
        yield Static(LEGEND[VIEW_NAMES[self.view_index]], id="legend")

    def on_mount(self):
        self.rows = []
        self.refresh_data()
        if self.active:
            self.app.schedule_reaction_snapshot(self.current_thread_id())

    def tick(self):
        """Snoozed rows count down (Console.tick_countdowns, every second); only their time cells change."""
        if not self.on_screen or not self.query(DataTable):
            return
        table = self.query_one(DataTable)
        for i, r in enumerate(getattr(self, "rows", ())):  # a page still mounting has none yet
            if r.get("status") == "SNOOZED" and i < table.row_count:
                table.update_cell_at(Coordinate(i, 3), f"[#928374]{thread_time(r)}[/]", update_width=True)

    def on_resize(self, _):
        self.call_after_refresh(self.refresh_data)

    def after_change(self):
        before = self.current_thread_id()
        self.refresh_data()
        self.app.main.refresh_chrome()
        self.focus_first()
        if self.active and self.current_thread_id() != before:
            self.app.schedule_reaction_snapshot(self.current_thread_id())

    def refresh_data(self):
        # Table rebuilds post RowHighlighted too; user-driven opens are scheduled explicitly.
        with self.prevent(DataTable.RowHighlighted):
            self._refresh_data()

    def _refresh_data(self):
        if not self.query(DataTable) or not self.on_screen:  # not composed yet, or being replaced
            return
        db, view = self.app.db, self.view_index
        keep = self.current_thread_id()  # selection follows the Thread, not the row number
        old_id = self.rows[min(self.query_one(DataTable).cursor_row, len(self.rows) - 1)]["id"] if self.rows else None
        tv = self.app.main.thread_view
        members = inbox.snapshot(db, keep)["_members"] if keep is not None else None
        membership_changed = tv is not None and keep is not None and inbox.get_thread(db, tv.thread_id).id == keep and tv.members != members
        if self.fixed_view is None and keep is not None and (old_id != keep or membership_changed):
            detail = inbox.get_thread(db, keep).status_detail
            if detail not in inbox.VIEWS[VIEW_NAMES[view]]:
                view = self.app.view = next(i for i, name in enumerate(VIEW_NAMES) if detail in inbox.VIEWS[name])
                self.app.main.query_one("#main").border_title = pill(self.TITLE, "blue")
                self.app.main.refresh_chrome()
        self.query_one("#legend", Static).update(LEGEND[VIEW_NAMES[view]])
        rows = inbox.queue(db, VIEW_NAMES[view])
        if self.today:  # the selected Thread keeps its place until the selection leaves it (FR-UD-9)
            rows = [r for r in rows if r["detail"] != inbox.REPLY_DRAFT or r["id"] == keep]
        self.rows = self.grouped(rows)
        threads = [r for r in self.rows if not r.get("header")]
        table = self.query_one(DataTable)
        first = next((i for i, r in enumerate(self.rows) if not r.get("header")), 0)
        row = self.app.cursor.get(view, first)  # past the headers above the first Thread
        # Fit the row to the panel so the time column stays visible: the title keeps 12 columns, then
        # "· where" drops, then the name shortens. 10 = glyph and cell padding; then the widest time.
        deepest = max((r["depth"] for r in threads), default=0)  # Threads sit under their Status and Case headers
        times = {r["id"]: thread_time(r) for r in threads}
        room = self.size.width - 3 - 10 - max(5, *map(len, times.values()), 0) - 4 * deepest
        with_where = max((len(r["who"]) + len(r["where"]) + 3 for r in threads), default=0)
        show_where = with_where <= room - 12
        who_w = with_where if show_where else min(max((len(r["who"]) for r in threads), default=0), max(6, room - 12))
        title_w = max(6, room - who_w)
        cut = lambda text, n: text if len(text) <= n else text[:n - 1] + "…"  # noqa: E731
        shown = repr((self.size.width, view, self.rows, times))
        rebuild = shown != getattr(self, "_shown", None)  # the same rows: no rebuild, no flicker (ADR 0012)
        add = table.add_row if rebuild else (lambda *cells: None)
        if rebuild:
            self._shown = shown
            table.clear(columns=True)  # columns too: clear() keeps old widths, which pushed the age column off-screen
            table.add_columns("s", "from", "title", "time")
        for r in self.rows:
            indent = "  " * r["depth"]
            if r.get("header") and r.get("detail"):  # a Status header: its words run on into the title column
                color, head = GLYPH[r["detail"]][1], ""
                for word in r["title"].split():
                    if len(head) + bool(head) + len(word) > who_w + 2 * deepest:
                        break
                    head += " " * bool(head) + word
                rest = cut(r["title"][len(head):].strip(), title_w)
                add(glyph(r["detail"]), f"[b {color}]{escape(head)}[/]", f"[b {color}]{escape(rest)}[/]",
                              f"[#928374]{r['count']}[/]")
                continue
            if r.get("header"):
                icon = f"{indent}[#654735]{ICON['case']}[/]" if r["case_id"] else indent
                name = f"{indent}[b #45707a]{escape(cut(r['title'], who_w + 2 * deepest))}[/]" if r["case_id"] else f"{indent}[b #928374]No case[/]"
                add(icon, name, f"[#928374]{escape(cut(r['summary'], title_w))}[/]", "")
                continue
            who = f"{indent}[b]{escape(cut(r['who'], who_w))}[/]" + (f" [#928374]· {escape(r['where'])}[/]" if show_where else "")
            # A saved reply Draft on the Thread (or a merged alias) shows as a pencil before the title
            title = (f"[#b47109]{ICON['edited']}[/] " + escape(cut(r["title"], title_w - 2)) if r["drafted"]
                     else escape(cut(r["title"], title_w)))
            add(indent + glyph(r["detail"]), who, title, f"[#928374]{times[r['id']]}[/]")
        table.show_cursor = bool(self.rows)
        if not self.rows:
            add("", f"[#928374]{self.EMPTY[VIEW_NAMES[view]]}[/]", "", "")
        elif rebuild:
            table.move_cursor(row=min(row, len(self.rows) - 1))
        main, ids = self.app.main, [r["id"] for r in self.rows]
        if keep is not None and keep in ids:
            table.move_cursor(row=ids.index(keep))
        if main.pending_select is not None:
            if main.pending_select in ids:
                table.move_cursor(row=ids.index(main.pending_select))
            main.pending_select = None
        self.app.cursor[view] = table.cursor_row  # RowHighlighted is suppressed during this internal rebuild.
        if self.host is not None:
            self.host.list_changed(self)
        if not self.active:  # another of Today's lists fills the right pane
            return
        selected = self.current_thread_id()
        main.show_thread(selected)
        tv = main.thread_view
        if tv is not None and getattr(tv, "view", None) is not None and tv.view["thread"].id == selected:
            tv.members = tv.view["members"]

    def grouped(self, rows) -> list[dict]:
        """Status header rows in the legend's order, when the view holds more than one Status; inside each, Case
        header rows (#120). Every header row has a `depth`; each Thread row's depth is its headers' count."""
        details = inbox.VIEWS[VIEW_NAMES[self.view_index]]
        labels = list(dict.fromkeys(GLYPH[d][2] for d in details))
        if len(labels) == 1:
            return self.by_case(rows, 0)
        out = []
        for label in labels:
            group = [r for r in rows if GLYPH[r["detail"]][2] == label]
            if group:
                detail = next(d for d in details if GLYPH[d][2] == label)
                out += [{"header": True, "id": None, "case_id": None, "detail": detail, "title": label,
                         "count": len(group), "depth": 0},
                        *self.by_case(group, 1)]
        return out

    def by_case(self, rows, depth) -> list[dict]:
        """Case header rows (#120): "No case" first, then each Case by its oldest listed Thread; the view's own
        order inside each group. No Case headers when none of these Threads is in a Case."""
        if not any(r["case_id"] for r in rows):
            return [r | {"depth": depth} for r in rows]
        cases = {c["id"]: c for c in inbox.case_queue(self.app.db)}
        groups = {}
        for r in rows:
            groups.setdefault(r["case_id"], []).append(r)
        out = []
        for cid in sorted(groups, key=lambda c: (c is not None, min(r["waiting_since"] for r in groups[c]))):
            n = len(groups[cid])
            summary = case_counts(cases[cid]["counts"]) if cid else f"{n} thread{'s' * (n != 1)}"
            out += [{"header": True, "id": None, "case_id": cid, "title": cases[cid]["title"] if cid else "",
                     "summary": summary, "depth": depth}, *[r | {"depth": depth + 1} for r in groups[cid]]]
        return out

    def current_thread_id(self):
        if not getattr(self, "rows", None):
            return None
        tid = self.rows[min(self.query_one(DataTable).cursor_row, len(self.rows) - 1)]["id"]
        return inbox.get_thread(self.app.db, tid).id if tid is not None else None

    def next_thread_id(self):
        """The Thread below the cursor, else the one above: where the cursor lands once this one moves."""
        if not getattr(self, "rows", None):
            return None
        i = min(self.query_one(DataTable).cursor_row, len(self.rows) - 1)
        ids = [r["id"] for r in self.rows]
        return next((t for t in ids[i + 1:] if t is not None), None) or next((t for t in reversed(ids[:i]) if t is not None), None)

    def on_data_table_row_selected(self, event):
        """Enter (or a second click) selects: a Case header row opens the Case; a Thread row moves focus into
        the Thread beside it."""
        r = self.rows[event.cursor_row] if self.rows and event.cursor_row < len(self.rows) else None
        if r is not None and r.get("header") and r["case_id"]:
            self.app.main.open(lambda: CasePage(r["case_id"], r["title"]))
        elif r is not None and not r.get("header"):
            if not getattr(event.data_table, "clicked", False):
                self.app.main.action_focus_pane(1)
            self.app.schedule_reaction_snapshot(self.current_thread_id(), force=True)
        event.data_table.clicked = False

    def on_data_table_row_highlighted(self, event):
        """The highlighted Thread shows beside the list. Held j/k shows where it lands: a move paints at once
        unless the last one painted under PREVIEW_GAP ago; then only the row it stops on paints."""
        if not self.active:  # a page being replaced, or another of Today's lists, must not repaint the thread pane
            return
        self.app.cursor[self.view_index] = event.cursor_row
        if getattr(self, "_preview_timer", None) is not None:
            self._preview_timer.stop()
            self._preview_timer = None
        if time.monotonic() - getattr(self, "_previewed", 0) >= PREVIEW_GAP:
            self._preview()
        else:
            self._preview_timer = self.set_timer(PREVIEW_GAP, self._preview)

    def _preview(self):
        self._preview_timer, self._previewed = None, time.monotonic()
        if self.active and self.is_attached:
            self.app.main.show_thread(self.current_thread_id())
            self.app.schedule_reaction_snapshot(self.current_thread_id())
            row, ids = self.query_one(DataTable).cursor_row, [None if r.get("header") else r["id"] for r in self.rows]
            below = next((i for i in ids[row + 1:] if i is not None), None)  # the nearest Threads, past any header
            above = next((i for i in reversed(ids[:max(row, 0)]) if i is not None), None)
            self.app.prefetch([i for i in (below, above) if i is not None])

    def action_down(self):
        self.query_one(DataTable).action_cursor_down()

    def action_up(self):
        self.query_one(DataTable).action_cursor_up()

    def action_reply(self, mode="all"):
        tid = self.current_thread_id()
        if tid is None:
            return
        self.app.main.show_thread(tid)  # the pane always shows the selected Thread before writing to it
        tv = self.app.main.thread_view
        if tv is not None and tv.thread_id == tid:
            tv.reply(mode)

    def action_link(self):
        tv = self.app.main.thread_view
        link = tv and native_link(tv.view)
        self.app.notify(f"[link='{render.target(link)}']{escape(link)}[/link]" if link else "No link for this thread.")

    def action_scroll_thread(self, direction):
        tv = self.app.main.thread_view
        if tv is not None:
            tv.scroll_page(direction)


# --- reply composer -----------------------------------------------------------

def address_values(value, kind):
    """Usable addresses only; envelope display names never become suggestions."""
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    for text in values:
        if not isinstance(text, str) or not text.isprintable():
            continue
        if kind in FORMATS and FORMATS[kind].addresses:
            yield from FORMATS[kind].addresses(text)


def local_addresses(db, kind):
    """Read captured local envelopes, never bodies or providers."""
    formats = tuple(name for name, platform in PLATFORMS.items() if platform.format == kind)
    if not formats:
        return []
    slots = ",".join("?" * len(formats))
    values = [value for row in db.execute(
        f"SELECT self_id, external_id FROM connections WHERE platform IN ({slots})", formats) for value in row]
    for draft in db.execute('SELECT "to", cc FROM composition_drafts WHERE kind = ?', (kind,)):
        values.extend(draft)
    values.extend(row[0] for row in db.execute(
        "SELECT value FROM identities WHERE kind = ?", (FORMATS[kind].identity,)))
    # ponytail: scan local envelopes; index destinations if captured history makes typing slow.
    for row in db.execute(
            "SELECT a.data, ch.native_id, ch.kind FROM thread_activities a"
            " JOIN threads t ON t.id = a.thread_id JOIN channels ch ON ch.id = t.channel_id"
            " JOIN connections c ON c.id = ch.connection_id"
            f" WHERE a.kind = 'MESSAGE' AND c.platform IN ({slots})", formats):
        if kind == "sms" and row["kind"] == "im":
            values.append(row["native_id"])
        try:
            data = json.loads(row["data"])
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            values.extend(data.get(key) for key in FORMATS[kind].envelope)
    return sorted({address for value in values for address in address_values(value, kind)}, key=str.casefold)


def slack_completion(value, conversations):
    """Ghost text and accepted value for a Slack Draft's one conversation: "#eng <C0123>"."""
    if not conversations or re.search(r"<[A-Z0-9]+>", value):
        return None
    prefix = value.strip().lstrip("#").casefold()
    if not prefix:
        return None
    starts = [lambda bare: 0 if bare.casefold().startswith(prefix) else None,  # the whole name first
              lambda bare: next((m.start() for m in re.finditer(r"[^\s,-]+", bare)  # then any word in it
                                 if bare[m.start():].casefold().startswith(prefix)), None)]
    for start_of in starts:
        for c in conversations:
            bare = c["label"].lstrip("#")
            start = start_of(bare)
            if start is not None:
                return value + bare[start + len(prefix):] + f" <{c['id']}>", f"{c['label']} <{c['id']}>"
    return None


class LocalAddressSuggester(Suggester):
    def __init__(self, field):
        super().__init__(use_cache=False, case_sensitive=True)
        self.field = field

    def resolve(self, value):
        """Return native ghost text and the bare envelope value accepted from it."""
        if not value or not value.isprintable():
            return None
        _, comma, token = value.rpartition(",")
        prefix = token.lstrip()
        if not prefix:
            return None
        try:
            kind = self.field.address_kind()
            if kind == "slack":
                return slack_completion(value, self.field.conversations())
            if comma and kind == "sms":
                return None
            candidates = local_addresses(self.field.app.db, kind)
            if any(address.casefold() == prefix.casefold() for address in candidates):
                return None
            for address in candidates:
                if len(address) > len(prefix) and address[:len(prefix)].casefold() == prefix.casefold():
                    completed = value + address[len(prefix):]
                    return completed, completed
            if FORMATS[kind].identity is None:
                return None
            named = self.field.app.db.execute(
                "SELECT p.display_name, i.value FROM persons p"
                " JOIN identities i ON i.person_id = p.id WHERE i.kind = ?"
                " ORDER BY p.display_name, i.value", (FORMATS[kind].identity,))
            matches = {}
            for name, text in named:
                if not isinstance(name, str) or not name.isprintable():
                    continue
                name = name.strip()
                start = next((m.start() for m in re.finditer(r"\S+", name)
                              if name[m.start():].casefold().startswith(prefix.casefold())), None)
                if start is not None:
                    for address in address_values(text, kind):
                        matches.setdefault(address.casefold(), (name, address, start))
            if len(matches) == 1:
                name, address, start = next(iter(matches.values()))
                ghost = value + name[start + len(prefix):] + f" <{address}>"
                return ghost, value[:-len(prefix)] + address
        except Exception:  # storage failure must leave ordinary editing and focus traversal usable
            return None
        return None

    def complete(self, value):
        completion = self.resolve(value)
        return completion[0] if completion else None

    async def get_suggestion(self, value):
        return self.complete(value)


class AddressInput(Input):
    """Native inline ghost text; Tab accepts only a current, unselected end completion."""
    BINDINGS = [Binding("tab", "accept_completion", show=False)]

    def __init__(self, kind, conversations=lambda: None, **kwargs):
        self.address_kind, self.conversations = kind, conversations
        super().__init__(suggester=LocalAddressSuggester(self), **kwargs)

    def refresh_suggestion(self):
        self._suggestion = ""
        if self.value:
            self.run_worker(self.suggester._get_suggestion(self, self.value))

    def on_focus(self, event):
        self.call_after_refresh(self.refresh_suggestion)

    async def _on_suggestion_ready(self, event):
        if event.value == self.value and event.suggestion != self.suggester.complete(self.value):
            self._suggestion = ""
            event.prevent_default()

    def current_completion(self):
        if not (self.has_focus and self.cursor_at_end and self.selection.is_empty and
                len(self._suggestion) > len(self.value) and self._suggestion.startswith(self.value)):
            return None
        completion = self.suggester.resolve(self.value)
        if not completion or self._suggestion != completion[0]:
            self._suggestion = ""
            return None
        return completion

    def check_action(self, action, parameters):
        if action == "accept_completion":
            return self.current_completion() is not None
        return super().check_action(action, parameters)

    def action_accept_completion(self):
        self.action_cursor_right()

    def action_cursor_right(self, select=False):
        if not select and self.cursor_at_end and self._suggestion:
            completion = self.current_completion()
            if completion:
                self.value = completion[1]
                self.cursor_position = len(self.value)
                return
            self._suggestion = ""
        super().action_cursor_right(select)


class ReplyMode(Static):
    """Reply / Reply all switch for email (clickable)."""

    def action_set(self, mode):
        next(a for a in self.ancestors if isinstance(a, ReplyBox)).set_mode(mode)


def attachable(platform: str | None) -> bool:
    """FR-A16: SMS and Fastmail send no files; a Draft with no Connection yet is email."""
    return platform is None or PLATFORMS[platform].sends_files


def staged_files(db, owner) -> list[dict]:
    """The files staged on ("draft", id) or ("thread", id) (FR-A8), each with its stored copy's path."""
    return [r | {"path": str(files.attachment_path(db, r["sha"]))}
            for r in inbox.staged(db, **{f"{owner[0]}_id": owner[1]})]


def stage_file(host, owner, path) -> None:
    """Copy one file into the store and stage it on `owner`; the host's staged list shows it."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        host.app.notify(f"Not attached · {e.strerror or e}", severity="error")
        return
    inbox.stage(host.app.db, sha=files.store_file(host.app.db, data), name=p.name, size=len(data),
                type=mimetypes.guess_type(p.name)[0] or "application/octet-stream", **{f"{owner[0]}_id": owner[1]})
    for staged in host.query(StagedList):
        staged.refresh_staged()
    host.app.notify(f"Attached {escape(p.name)}.")


def attach(host, owner) -> None:
    """ctrl+o (FR-A9): a file on Workbox, or a 1-hour upload page for Mani's browser whose files land here."""
    if owner is None:
        return
    app = host.app

    def chosen(choice):
        if choice == "workbox":
            app.push_screen(PickFile(), lambda path: stage_file(host, owner, path) if path and host.is_attached else None)
        elif choice == "upload":
            url = files.upload_url(app.db, owner, *app.files)
            app.notify(f"Upload from Mani (ctrl+shift+click; works for 1 hour): [link='{render.target(url)}']{escape(url)}[/link]", timeout=60)
    app.push_screen(Pick("Attach", [("workbox", f"{ICON['attachment']} File on Workbox…"),
                                    ("upload", f"{ICON['open']} Upload from Mani")]), chosen)


class HomeTree(DirectoryTree):
    def filter_paths(self, paths):
        return [p for p in paths if not p.name.startswith(".")]


class PickFile(ModalScreen):
    """A file on Workbox, browsed from ~; dismisses with its path, or None."""
    BINDINGS = [Binding("escape", "dismiss(None)", "cancel")]

    def compose(self) -> ComposeResult:
        box = Vertical(classes="box files")
        box.border_title = pill("File on Workbox", "red")
        box.border_subtitle = "[#928374]enter attach · esc cancel[/]"
        with box:
            yield HomeTree(Path.home())

    def on_directory_tree_file_selected(self, event):
        self.dismiss(str(event.path))


class StagedList(OptionList):
    """A reply's or Draft's staged files (FR-A8, FR-A12): each links to its stored copy as a received Attachment's
    chip does (FR-A5); delete removes the highlighted one. Uploads from Mani arrive through the service, so it
    re-reads them every 2 s while it has an owner."""
    BINDINGS = [Binding("delete", "unstage", "remove file")]

    def __init__(self, owner=None):
        super().__init__(classes="staged")
        self.owner = owner  # ("draft", id) or ("thread", id); None while the reply is closed

    def on_mount(self):
        self.refresh_staged()
        self.set_interval(2, self.refresh_staged)

    def on_focus(self):
        self.refresh_staged()
        if self.highlighted is None and self.option_count:
            self.highlighted = 0

    def show(self, owner):
        self.owner = owner
        self.refresh_staged()

    def refresh_staged(self):
        rows = inbox.staged(self.app.db, **{f"{self.owner[0]}_id": self.owner[1]},
                            lan=self.app.files) if self.owner else []
        if [str(r["id"]) for r in rows] != [self.get_option_at_index(i).id for i in range(self.option_count)]:
            keep = self.highlighted
            chip = lambda r: f"{ICON['attachment']} {render.chip(r['name'], r['type'], r['size'])}"  # noqa: E731
            self.set_options([Option(f"[link='{render.target(r['url'])}']{chip(r)}[/link]" if r.get("url") else chip(r),
                                     id=str(r["id"])) for r in rows])
            if rows and keep is not None:
                self.highlighted = min(keep, len(rows) - 1)
        self.display = bool(rows)

    def action_unstage(self):
        if self.highlighted is not None:
            inbox.unstage(self.app.db, self.get_option_at_index(self.highlighted).id)
            self.refresh_staged()


class Composer:
    """What a reply (ReplyBox) and a Draft (DraftView) share: ctrl+o attach, the .replyhint line, and the send
    worker. A host supplies attach_owner(), not_sent(error, status), and its own sent() calling this one;
    ReplyBox overrides send to keep the worker for its cancelled-send rule."""

    def check_action(self, action, parameters):
        return action != "attach" or self.attach_owner() is not None

    def schedule_autosave(self):
        """Save typed text AUTOSAVE_GAP seconds after the last change; each change restarts the wait."""
        self.cancel_autosave()
        self._autosave_timer = self.set_timer(AUTOSAVE_GAP, self.autosave)

    def cancel_autosave(self):
        timer = getattr(self, "_autosave_timer", None)
        if timer is not None:
            timer.stop()

    def action_attach(self):
        attach(self, self.attach_owner())

    def hint(self, text, error=False):
        h = self.query_one(".replyhint")
        h.update(escape(text))
        h.set_class(error, "error")

    @work(thread=True, exclusive=True)
    def send(self, deliver):
        """`deliver()` off the UI thread; on a ReplyError the text and staged files stay for not_sent."""
        try:
            deliver()
        except ReplyError as e:
            self.app.call_from_thread(self.not_sent, str(e), e.status)
            return
        self.app.call_from_thread(self.sent)

    def sent(self):
        self.app.notify("Sent · Waiting for them: back to Todo when they reply, or in 4 days to follow up.")


class ComposeArea(PagedTextArea):
    """A reply or Draft body. Pasting one path to an image file, which is what Herdr's Ctrl+V sends, stages a
    copy of the image instead of inserting the path (FR-A10)."""

    async def _on_paste(self, event):
        text = event.text.strip()
        host = next((a for a in self.ancestors if isinstance(a, Composer)), None)
        owner = host.attach_owner() if host is not None else None
        if owner and "\n" not in text and text.startswith("/") and Path(text).is_file() \
                and (mimetypes.guess_type(text)[0] or "").startswith("image/"):
            event.prevent_default()  # TextArea's own paste handler would insert the path
            event.stop()
            stage_file(host, owner, text)


class ReplyBox(Composer, Vertical):
    """Inline reply for one Thread, laid out like an email composer.

    Email (Plain's composer): From, To, Cc, and Subject; To and Cc are editable, and Reply / Reply all
    refill them. Slack: the destination (the channel or DM, in thread) is shown the same way, read-only.
    """
    BINDINGS = [Binding("ctrl+enter", "send", "send", key_display="ctrl+enter"),
                Binding("ctrl+s", "save", show=False), Binding("escape", "close", "keep draft"),
                Binding("ctrl+o", "attach", "attach")]

    def __init__(self, thread_id):
        super().__init__(classes="replybox composer")
        self.thread_id, self.view, self.mode = thread_id, None, "sender"
        self.draft_key = thread_id  # keep the original saved-text key when this Thread becomes an alias
        self.reply_to_activity_id = None
        self.reply_target = ""
        self.pending_confirmation = False

    def compose(self) -> ComposeResult:
        yield Static(classes="idle")
        with Vertical(classes="fields"):
            with Horizontal(classes="field from"):
                yield Static("From", classes="flabel")
                yield Static(classes="fvalue fromvalue")
                yield ReplyMode(classes="mode")
            with Horizontal(classes="field to"):
                yield Static("To", classes="flabel")
                yield AddressInput(lambda: "email" if self.view and self.email else None,
                                   classes="toinput", placeholder="recipients, comma-separated")
            with Horizontal(classes="field cc"):
                yield Static("Cc", classes="flabel")
                yield AddressInput(lambda: "email" if self.view and self.email else None,
                                   classes="ccinput", placeholder="optional")
            with Horizontal(classes="field subject"):
                yield Static("Subject", classes="flabel")
                yield Static(classes="fvalue subjectvalue")
            yield Static(classes="replytarget")
        yield ComposeArea(classes="reply")
        yield StagedList()
        yield Static("", classes="replyhint")

    @property
    def email(self) -> bool:
        return is_email(self.view)

    def attach_owner(self):
        """Where an attached file goes: this Thread's open reply (FR-A8); None where files cannot be sent (FR-A16)."""
        if self.view is None or not self.has_class("open") or not attachable(self.view["channel"]["platform"]):
            return None
        return ("thread", self.draft_key)

    def parent_confirmed(self):
        return bool(self.view and PLATFORMS[self.view["channel"]["platform"]].receipts and self.view["messages"]
                    and self.view["messages"][-1].get("wire_id"))

    def ready_hint(self):
        note = scheduled_note(inbox.reply_draft(self.app.db, self.draft_key))
        return (f"{note} · " if note else "") + "ctrl+enter send · " + (
            "ctrl+o attach · " if self.attach_owner() else "") + "esc close (keeps draft)"

    def set_view(self, view):
        """Refresh conversation state while preserving an open reply's selected draft and fields."""
        self.view, self.thread_id = view, view["thread"].id
        self.display = PLATFORMS[view["channel"]["platform"]].takes_replies  # a Meeting Thread takes none
        if not self.has_class("open"):
            self.show_idle(view)
        elif self.pending_confirmation and self.parent_confirmed():
            self.hint(self.ready_hint())

    def show_idle(self, view):
        """Closed state: the saved draft, or where a reply would go."""
        self.view, self.thread_id = view, view["thread"].id
        drafts = self.app.thread_drafts(self.thread_id)
        draft = drafts[0][1].strip() if drafts else ""
        keys = "[#a89984]r reply · a reply all[/]"
        if len(drafts) > 1:
            text = f"[#b47109]{ICON['edited']} {len(drafts)} saved drafts[/]  {keys}"
        elif draft:
            first = draft.splitlines()[0]
            note = scheduled_note(inbox.reply_draft(self.app.db, drafts[0][0]))
            note = f" [{'#c14a4a' if note.startswith('Scheduled send failed') else '#45707a'}]{escape(note)}[/]" if note else ""
            text = f"[#b47109]{ICON['edited']} Draft[/]{note}  [#654735]{escape(first[:80])}{'…' if len(draft) > len(first[:80]) else ''}[/]  {keys}"
        else:
            text = f"{ICON['reply']} Leave a reply…  {keys}"
        self.query_one(".idle").update(text)

    def on_click(self, event):
        if not self.has_class("open") and self.view is not None:
            event.stop()
            self.open(self.view, self.mode)

    def open(self, view, mode="all"):
        if not PLATFORMS[view["channel"]["platform"]].takes_replies:  # a Meeting Thread (ADR 0007)
            self.app.notify(inbox.NO_REPLY, severity="warning")
            return
        self.view, self.thread_id = view, view["thread"].id
        if self.has_class("open"):
            self.query_one(TextArea).focus()
            return
        for key in self.app.drafts.held:
            if key[0] in view["members"] and self.app.drafts.offer_recovery(key):
                return
        drafts = self.app.thread_drafts(self.thread_id)
        if len({text for _, text in drafts}) > 1:
            options = [(str(key), f"[#928374]Thread {key}[/] · {escape(text.strip().splitlines()[0][:80])}")
                       for key, text in drafts]

            def chosen(key):
                if key is not None and self.is_attached:
                    self._open_draft(inbox.thread_view(self.app.db, self.thread_id), mode, key)

            self.app.push_screen(Pick("Choose draft", options), chosen)
            return
        self._open_draft(view, mode, drafts[0][0] if drafts else self.draft_key)

    def _open_draft(self, view, mode, draft_key):
        self.view, self.thread_id, self.draft_key = view, view["thread"].id, draft_key
        draft = inbox.reply_draft(self.app.db, draft_key)
        self.reply_to_activity_id = (draft or {}).get("reply_to_activity_id")
        self.reply_target = (
            f"Replying to: {slack_reply_target_text(self.app.db, self.reply_to_activity_id, draft_key)}"
            if self.reply_to_activity_id else "")
        target = self.query_one(".replytarget")
        target.display = bool(self.reply_target)
        target.update(escape(self.reply_target))
        email_thread = self.email
        for row in self.query(".field.to, .field.cc, .field.subject"):
            row.display = email_thread
        self.query_one(".mode").display = email_thread
        if email_thread:
            self.query_one(".fromvalue").update(escape(view["channel"]["external_id"]))
            title = view["thread"].title
            self.query_one(".subjectvalue").update(escape(title if title.lower().startswith("re:") else f"Re: {title}"))
            self.set_mode(mode)
            if self.app._managed_console and draft is not None:
                self.query_one(".toinput", Input).value = draft["to"]
                self.query_one(".ccinput", Input).value = draft["cc"]
        else:
            self.query_one(".flabel").update("To")
            place = escape(view["where"])
            self.query_one(".fromvalue").update(place if self.reply_to_activity_id else f"{place} [#928374]· in thread[/]")
        area = self.query_one(TextArea)
        area.text = self.app.drafts.body(draft_key, draft)
        area.move_cursor(area.document.end)
        self.add_class("open")
        owner = self.attach_owner()
        self.hint(self.ready_hint())
        self.query_one(StagedList).show(owner)
        self.query_one(TextArea).focus()

    def set_mode(self, mode):
        from .email import reply_all, reply_sender
        self.mode = mode
        history = [{"native_id": m["native_id"], "data": m["data"]} for m in self.view["messages"]]
        to, cc = (reply_all if mode == "all" else reply_sender)(history, self.view["channel"]["external_id"])
        self.query_one(".toinput", Input).value = ", ".join(to)
        self.query_one(".ccinput", Input).value = ", ".join(cc)
        on, off = "[b #4f3829 on #eee0b7] {} [/]", "[#928374] {} [/]"
        self.query_one(ReplyMode).update(
            f"[@click=set('sender')]{(on if mode == 'sender' else off).format(ICON['reply'] + ' reply')}[/]"
            f"[@click=set('all')]{(on if mode == 'all' else off).format(ICON['people'] + ' reply all')}[/]")

    def hint(self, text, error=False, pending_confirmation=False):
        h = self.query_one(".replyhint")
        if error and pending_confirmation and self.parent_confirmed():
            if h.has_class("error") and not self.pending_confirmation:
                return
            text, error, pending_confirmation = self.ready_hint(), False, False
        self.pending_confirmation = error and pending_confirmation
        h.update(escape(text))
        h.set_class(error, "error")

    def _target_matches(self, draft, activity_id):
        if (draft or {}).get("reply_to_activity_id") == activity_id:
            return True
        self.hint("Reply target changed · esc to copy or discard your edits.", error=True)
        return False

    def keep_draft(self, *, only_changed=False):
        if getattr(self.app, "_console_editors_saved", False):
            return
        if self.has_class("open") and self.query(TextArea):
            text = self.query_one(TextArea).text
            if only_changed:
                held = self.app.drafts.held.get((self.draft_key, self.reply_to_activity_id))
                if held is not None:
                    if text == held[0]:
                        return True
                else:
                    draft = inbox.reply_draft(self.app.db, self.draft_key) or {}
                    if draft.get("reply_to_activity_id") == self.reply_to_activity_id and text == draft.get("body", ""):
                        return True
            try:
                return self.app.drafts.save(self.draft_key, text,
                                            expected_reply_to_activity_id=self.reply_to_activity_id)
            except inbox.DraftConflict:
                self.hint("Reply edits not saved · esc to copy or discard.", error=True)
                return False
        return True

    def on_text_area_changed(self, event):
        self.schedule_autosave()

    def autosave(self):
        if self.is_attached:
            self.keep_draft()

    def action_save(self):
        self.cancel_autosave()
        if self.keep_draft():
            self.hint("Save queued." if self.app.remote is not None else "Saved.")

    def on_unmount(self):
        if self.keep_draft() is False:
            self.app.notify("Reply edits not saved.", severity="warning")

    def action_close(self):
        self.cancel_autosave()
        if self.keep_draft():
            self._close()
        else:
            def close():
                if self.is_attached and not self._pruning and self.has_class("open"):
                    self._close()

            self.app.drafts.offer_recovery((self.draft_key, self.reply_to_activity_id), close)

    def _close(self):
        self.cancel_autosave()
        self.remove_class("open")
        self.query_one(StagedList).show(None)  # staged files stay with the Thread for the next reply
        self.show_idle(self.view)
        self.app.main.focus_list()

    def action_send(self):
        self.cancel_autosave()  # a pending autosave must not bring back a reply that went out
        draft_key = self.draft_key
        draft = inbox.reply_draft(self.app.db, draft_key)
        activity_id = self.reply_to_activity_id  # the target shown with this body, not the current saved pin
        if not self._target_matches(draft, activity_id):
            return
        confirmation = escape(self.reply_target)

        def still_current():
            return (self.is_attached and self.has_class("open") and self.draft_key == draft_key
                    and self._target_matches(inbox.reply_draft(self.app.db, draft_key), activity_id))

        if draft and draft["sending_at"]:  # the Reply Draft is locked, as any Draft is (decision #144)
            body = "This reply may already have gone out. Check the Thread and the provider's Sent folder first."
            self.app.push_screen(Pick("Send outcome unknown", [
                ("keep", "Keep locked"), ("again", "Send again anyway"), ("sent", "Mark as sent · remove Draft")],
                f"{body}\n\n{confirmation}" if confirmation else body),
                lambda choice: self.resolve_unknown(choice, draft)
                if choice in ("again", "sent") and still_current() else None)
            return
        text = self.query_one(TextArea).text.strip()
        if not text and not inbox.staged(self.app.db, thread_id=draft_key):
            self.hint("Nothing to send.", error=True)
            return
        split = lambda s: [a.strip() for a in s.split(",") if a.strip()]  # noqa: E731
        to, cc = (split(self.query_one(".toinput", Input).value), split(self.query_one(".ccinput", Input).value)) \
            if self.email else ([], [])
        if self.email and not to:
            self.hint("Not sent: add at least one recipient in To.", error=True)
            return
        options, later = send_menu(draft)
        expected = {"expected_reply_to_activity_id": activity_id} if activity_id else {}

        def chosen(choice):
            if choice in (None, "keep") or not still_current():
                return
            if choice == "send" and not (window := inbox.undo_window(self.app.db)):
                self.hint("sending…")
                self.send(text, to, cc, **expected)
                return
            at = clock.now()
            when = at + timedelta(seconds=window) if choice == "send" else later[choice]
            try:
                inbox.schedule_reply(self.app.db, draft_key, text, to, cc, when,
                                     expected_reply_to_activity_id=activity_id, now=at)
            except (ValueError, inbox.SendUnknown) as e:
                self.hint(f"Not scheduled: {e}", True)
                return
            self.app.drafts.track_save((draft_key, activity_id), text, at)
            if choice == "send":  # it waits out the Undo window on the Service (ADR 0021)
                self.app.offer_undo(f"Sending in {window} s.")
                self.app.main.pending_select = getattr(self.app.main.list, "next_thread_id", lambda: None)()
            else:
                self.app.notify(f"Sends {stamp(later[choice].isoformat())}." if later[choice] else "Unscheduled · kept as a draft.")
            self._close()
            if choice == "send" and (page := self.app.main.page) is not None:
                page.after_change()  # the queue moves on, as after a send at once

        self.app.push_screen(Pick("Send", options, confirmation), chosen)

    def resolve_unknown(self, choice, draft):
        if choice == "again" and self.app.send_draft is None:
            self.app.notify(SENDING_UNAVAILABLE)
        elif choice == "again":
            self.hint("sending…")
            self.send(again=draft)
        elif choice == "sent":
            try:
                inbox.delete_draft(self.app.db, draft["id"])
            except Exception:
                self.app.notify("Draft not removed · delete failed.", severity="error")
                return
            self.sent()

    @work(thread=True, exclusive=True)
    def send(self, text="", to=(), cc=(), again=None, *, expected_reply_to_activity_id=None):
        worker = get_current_worker()
        try:
            if again is not None:  # Jeremy's choice: the locked Reply Draft once more, as saved
                self.app.send_draft(again["id"], again["revision"], True)
            else:
                expected = {"expected_reply_to_activity_id": expected_reply_to_activity_id} if expected_reply_to_activity_id else {}
                self.app.send_reply(self.draft_key, text, to, cc, **expected)
        except ReplyError as e:  # the text and staged files stay either way
            self.app.call_from_thread(self.send_result, worker, REPLY_UNKNOWN if e.status == 504 else str(e))
            return
        self.app.call_from_thread(self.send_result, worker, None)

    def send_result(self, worker, error):
        # Cancellation cannot undo provider sends; only this pre-dispatch error is safe to discard.
        if worker.is_cancelled and error == inbox.EMAIL_CONFIRMATION_PENDING:
            return
        if error == REPLY_UNKNOWN:
            self.hint(error, True)
        elif error is not None:
            self.hint(f"Send error: {error}", True, error == inbox.EMAIL_CONFIRMATION_PENDING)
        else:
            self.sent()

    def sent(self):
        super().sent()
        held = self.app.drafts.held.get((self.draft_key, None))
        if self.reply_to_activity_id is None and (held is None or held[2] != "refused"):
            self.app.drafts.pop(self.draft_key, None)
        self.remove_class("open")
        self.query_one(StagedList).show(None)
        self.show_idle(self.view)
        page = self.app.main.page
        if page is not None:
            page.after_change()


# --- one Thread: conversation + properties (Linear issue layout) -------------

class MessageText(Static):
    """Message markup whose clickable spans keep their own colours (Textual paints [@click] spans in
    link-color); hovering underlines them."""

    @property
    def link_style(self) -> Style:
        return Style()

    @property
    def link_style_hover(self) -> Style:
        return Style(underline=True)


REACTION_CHOICES = (("+1", "👍", "Like"), ("pray", "🙏", "Thanks"), ("eyes", "👀", "Looking"))
REACTION_GLYPHS = {name: emoji for name, emoji, _ in REACTION_CHOICES}
# ponytail: per-console passive ceiling; use a shared provider budget if multiple clients become routine.
REACTION_SNAPSHOT_LIMIT, REACTION_PASSIVE_LIMIT, REACTION_PASSIVE_SECONDS = 20, 20, 60


class ReactionLine(MessageText):
    """Wrap whole keyboard choices/chips, never an emoji away from its textual name."""

    def __init__(self, items, *, classes, separator=" "):
        self.items, self.separator = tuple(items), separator
        super().__init__(separator.join(self.items), classes=classes)

    def on_resize(self, _):
        rows, row, used = [], [], 0
        for item in self.items:
            width = cell_len(render.plain(item))
            gap = cell_len(self.separator) if row else 0
            if row and used + gap + width > self.content_size.width:
                rows.append(self.separator.join(row))
                row, used, gap = [], 0, 0
            row.append(item)
            used += gap + width
        self.update("\n".join(rows + ([self.separator.join(row)] if row else [])))


def reaction_widgets(state, selected=False):
    """Counts, own membership and write outcome are independent; all provider text is data."""
    state = state or {}
    out, own = [], state.get("own", {})
    if state.get("totals") == "ready":
        groups = state.get("groups", [])
        chips = []
        for group in groups:
            name, mine = group["name"], own.get(group["name"], group["mine"])
            label = escape(REACTION_GLYPHS.get(name, f":{name}:"))
            edge = "#45707a" if mine else "#a89984"
            chips.append(f"[{edge}]\\[[/][#7c6f64 on #eee0b7]{label} {group['count']}"
                         + (" ✓" if mine else "") + f"[/][{edge}]][/]")
        if chips:
            out.append(ReactionLine(chips, classes="reaction-chips"))
    elif state.get("write_outcome") == "confirmed":
        chips = [f"[#45707a]\\[[/]{escape(REACTION_GLYPHS.get(name, f':{name}:'))} ✓[#45707a]][/]"
                 for name, mine in own.items() if mine]
        if chips:
            out.append(ReactionLine(chips, classes="reaction-chips"))
        note = "Refreshing totals…" if state.get("totals") == "checking" else "Reaction totals unavailable"
        out.append(MessageText(f"[#928374]{note}[/]", classes="reaction-feedback"))
    if selected:
        color = "#45707a" if state.get("ready") else "#928374"
        choices = [f"[{color}]{i} {emoji} {'✓ ' if own.get(name) else ''}{label}[/]"
                   for i, (name, emoji, label) in enumerate(REACTION_CHOICES, 1)]
        out.append(ReactionLine(choices, classes="reaction-choices", separator=" · "))
    feedback = state.get("feedback", "")
    if feedback:
        out.append(MessageText(f"[#928374]{escape(feedback)}[/]", classes="reaction-feedback"))
    if selected and state.get("totals") == "checking" and feedback != "Checking reactions…" and not state.get("pending"):
        out.append(MessageText("[#928374]Checking reactions…[/]", classes="reaction-feedback"))
    if selected and not state.get("ready") and not state.get("pending"):
        if state.get("totals") != "checking":
            out.append(MessageText("[#45707a]c Check · o Source link[/]", classes="reaction-feedback"))
    return out


def message_body(m, raw, slack: bool = False) -> render.Body:
    """The rendered body: from the raw message when it was kept (decision #106), Slack mrkdwn for Slack
    (#114), else the stored text."""
    sha = m["raw"]
    if sha and raw is not None and not m["edited"]:
        body = render.load(str(raw / f"{sha}.eml"))
        if body is not None:
            return body
    return render.from_slack(m["content"]) if slack else render.from_text(m["content"])


def message_files(m, body, inline=False) -> list[dict]:
    """A message's Attachments (thread_view's shape): its stored or listed ones, else those its raw message
    names, which open the message in its service. Inline images only when asked."""
    if m["attachments"]:
        return [a for a in m["attachments"] if inline or not a["inline"]]
    return [{"name": n, "type": t, "size": s, "inline": False, "state": None, "sha": None, "path": None,
             "url": m["link"]} for n, t, s in body.attachments]


IMAGE_ROWS = 20  # an image's height cap in a message card (FR-A6)


def picture(a):
    """A stored image Attachment as a picture (FR-A6): Kitty graphics where the terminal paints it (probed in
    main.py before the app starts), else textual-image's own fallback. None when it does not open."""
    from PIL import Image as Picture
    from textual_image.widget import Image, get_cell_size
    if not (a and a["path"] and a["type"].startswith("image/")):
        return None
    try:
        with Picture.open(a["path"]) as p:
            height = p.size[1]
    except (OSError, ValueError, Picture.DecompressionBombError):
        return None
    # ponytail: width follows the height; a very wide image is squeezed to the card's width
    img = Image(a["path"], classes="mimage", on_error=lambda _: Static(""))
    img.styles.height = max(1, min(IMAGE_ROWS, round(height / get_cell_size().height)))
    return img


def message_images(m, placed=frozenset()) -> list:
    """Image Attachments as pictures below the body, except inline ones `placed` (by content_id) in it. One that
    does not open is left to its chip."""
    return [p for a in m["attachments"] if not (a["inline"] and a.get("content_id") in placed) and (p := picture(a))]


def inline_attachment(m, cid):
    return next((a for a in m["attachments"] if a["inline"] and a.get("content_id") == cid), None)


def image_label(a) -> str:
    return "\\[image" + (f": {escape(a['name'])}" if a else "") + "]"


AROUND_IMG = re.compile(r"\n*" + render.IMG.pattern + r"\n*")


def body_parts(markup: str, m, cls: str) -> list:
    """Body markup as text with each inline (cid) image painted where it sits; one not stored (pending,
    expired, or never copied) reads [image: name] there instead."""
    pics = []

    def place(x):
        a = inline_attachment(m, x[1])
        pic = picture(a)
        if pic is None:
            return f"[{render.DIM}]{image_label(a)}[/]"
        pics.append(pic)
        return x[0]
    content = Content.from_markup(render.IMG.sub(place, markup))  # split after parsing: markup stays balanced
    out, at = [], 0
    for x, pic in zip(AROUND_IMG.finditer(content.plain), pics):
        out += [MessageText(content[at:x.start()], classes=cls)] if x.start() > at else []
        out.append(pic)
        at = x.end()
    return out + ([MessageText(content[at:], classes=cls)] if at < len(content.plain) else [])


def default_open(msgs) -> set[int]:
    """Gmail's unread, approximated: everything after Jeremy's last message, and the newest (#107)."""
    last_you = max((i for i, m in enumerate(msgs) if m["who"] == "You"), default=-1)
    return set(range(last_you + 1, len(msgs))) | ({len(msgs) - 1} if msgs else set())


def new_message_state() -> dict:
    return {"open": set(), "closed": set(), "trim": set(), "to": set(), "lines": False}


def recipients(m, me: str, full: bool, at: str) -> str:
    to, cc = m["to"], m["cc"]
    if not to and not cc:
        return ""
    if full:
        rows = [("from", m["from"] or me)] if m["who"] != "You" or m["from"] else [("from", me)]
        rows += [("to", ", ".join(to))] if to else []
        rows += [("cc", ", ".join(cc))] if cc else []
        rows += [("date", datetime.fromisoformat(at).astimezone().strftime("%a %b %-d %Y, %H:%M"))]
        return "\n".join(f"{k:>4}  {escape(v)}" for k, v in rows)
    name = lambda a: "me" if a == me else a  # noqa: E731
    def short(addrs):
        return ", ".join(name(a) for a in addrs[:2]) + (f" +{len(addrs) - 2}" if len(addrs) > 2 else "")
    return escape("to " + short(to) + (", cc " + short(cc) if cc else ""))


GUTTER_COLORS = ("#4c7a5d", "#945e80", "#c35e0a", "#b47109", "#6c782e", "#c14a4a")


def badge(who: str, faded: bool = False) -> str:
    """The gutter's initials badge: one colour per person, blue for Jeremy, grey when faded."""
    words = [w for w in re.split(r"[\s@._-]+", who) if w]
    ini = "Me" if who == "You" else ("".join(w[0] for w in words[:2]) or "?").upper()
    color = "#a89984" if faded else "#45707a" if who == "You" else \
        GUTTER_COLORS[int(hashlib.md5(who.encode()).hexdigest(), 16) % len(GUTTER_COLORS)]
    return f"[b #f9f5d7 on {color}]{ini:^4}[/]"


def gutter_row(gutter: str, content, cls: str = ""):
    return Horizontal(MessageText(gutter, classes="gutter"), content, classes=f"mrow {cls}".strip())


AUDIT_CAUSE = {"action": "you", "reply": "you wrote", "message": "they wrote", "edit": "they edited",
               "delete": "they deleted a message", "call": "a call", "meeting": "a meeting", "reopen": "import", "blocked": "blocked sender",
               "undo": "undone"}


def audit_markup(e: dict) -> str:
    """One audit log entry as a timeline line: what changed, why, and when."""
    dim = "#a89984"
    if e["kind"] == "CASE":
        what = f"{ICON['case']} " + (f"Case · {escape(e['case_title'])}" if e["case_id"] else "Removed from its Case")
    else:
        glyph, color, label = GLYPH[e["new_detail"]]
        until = json.loads(e["data"]).get("until")
        what = f"[{color}]{glyph}[/] {label}" + (f" until {stamp(until)}" if until else "")
    why = AUDIT_CAUSE.get(e["cause"])
    if e["cause"] == "woke":
        why = "no reply in 4 days" if e["old_detail"] == "WAITING_FOR_CUSTOMER" else "snooze ended"
    return f"[{dim}]{when(e['occurred_at']):<5} {what} · {why}[/]"


def case_feed_markup(e: dict) -> str:
    """One line of a Case's Activity: created, a Thread added or removed, or a description edit."""
    what = {"created": "Case created", "description": "Description edited"}.get(e["kind"])
    if what is None:
        what = f"{'Added' if e['kind'] == 'added' else 'Removed'} {escape(e['title'])} · {AUDIT_CAUSE[e['cause']]}"
    return f"[#928374]{ICON['case']} {what} · {ago(e['at'])}[/]"


def message_action_id(native_id: str) -> str:
    """A Python string literal inside Rich markup: brackets must reach the action parser unchanged."""
    return repr(native_id).replace("[", r"\u005b").replace("]", r"\u005d")


def message_widgets(v, st: dict | None = None, raw=None, *, reactions=None, selected=None) -> list:
    """A Thread's messages, Gmail-style (#105-#109): each open message is a card (header, body, •••,
    Trimmed content under a rule, Attachment chips); older ones collapse to faded one-line rows."""
    msgs, tid = v["messages"], v["thread"].id
    st = st or new_message_state()
    me = (v["channel"].get("external_id") or "").lower()
    email = is_email(v)
    slack = PLATFORMS[v["channel"]["platform"]].format == "slack"
    dim = "#928374"
    opened = default_open(msgs)
    is_open = lambda i: msgs[i]["native_id"] in st["open"] or (i in opened and msgs[i]["native_id"] not in st["closed"])  # noqa: E731

    def collapsed(i, m):
        snippet = "message deleted" if m["deleted"] else message_body(m, raw, slack).snippet
        # Faded: older messages recede so the open ones read first (Jeremy, 2026-10-12).
        # The gutter badge says who; the row is just when and what (Jeremy, 2026-10-12).
        line = f"[@click=app.msg_toggle({tid!r},{message_action_id(m['native_id'])})][#a89984]{when(m['at']):<5} {escape(snippet)}[/][/]"
        return gutter_row(badge(m["who"], faded=True), MessageText(line, classes="mline"), "faded")

    def card(i, m):
        key = (tid, m["id"], v["channel"]["connection_id"])
        state = (reactions or {}).get(key)
        chosen = selected == key

        def finish():
            parts.extend(reaction_widgets(state, chosen) if slack else [])
            content = Vertical(*parts, classes="msg" + (" react-selected" if chosen else ""))
            row = gutter_row(badge(m["who"]), content, "open")
            row.reaction_key = key
            return row

        age = clock.local() - datetime.fromisoformat(m["at"]).astimezone()
        meta = stamp(m["at"]) + (f" · {ago(m['at'])}" if age.days < 7 else "")
        meta += f"  {ICON['edited']} edited" if m["edited"] else ""
        head = f"[@click=app.msg_toggle({tid!r},{message_action_id(m['native_id'])})][b #654735]{escape(m['who'])}[/][/]  [{dim}]{meta}[/]"
        rcpt = recipients(m, me, m["native_id"] in st["to"], m["at"]) if email else ""
        if rcpt:
            head += f"\n[@click=app.msg_to({tid!r},{message_action_id(m['native_id'])})][{dim}]{rcpt}[/][/]"
        parts = [MessageText(head, classes="mhead")]
        if m["deleted"]:
            parts.append(MessageText(f"[i {dim}]{ICON['deleted']} message deleted[/]", classes="mbody"))
            return finish()
        body = message_body(m, raw, slack)
        if body.invite:
            parts.append(MessageText(f"[{dim}]{ICON['calendar']} invitation · [b]i[/] respond[/]\n" + render.invite_card(body.invite),
                                     classes="mbody"))
        if body.text:
            parts += body_parts(body.text, m, "mbody")
        if body.trimmed:
            parts.append(MessageText(f"[@click=app.msg_trim({tid!r},{message_action_id(m['native_id'])})][{dim} on #ebdbb2] ••• [/][/]", classes="mtoggle"))
            if m["native_id"] in st["trim"]:
                parts += body_parts(body.trimmed, m, "mtrim")
        parts += message_images(m, set(render.IMG.findall(body.text + "\n" + body.trimmed)))
        files = message_files(m, body)
        if files:  # each chip opens its stored copy (FR-A5), or the message in its service
            chips = [f"[link='{render.target(a['url'] or '')}'][#45707a]{ICON['attachment']} "
                     f"{render.chip(a['name'], a['type'], a['size'])}[/][/link]"
                     + (f" [{dim}]· not copied[/]" if a["state"] in ("pending", "failed") else "") for a in files]
            parts.append(MessageText("\n".join(chips), classes="mchips"))
        return finish()

    # Audit log entries sit between messages by time; one after a message at the same instant follows it.
    log = [(datetime.fromisoformat(e["occurred_at"]), e) for e in v.get("audit", [])]
    at = [datetime.fromisoformat(m["at"]) for m in msgs]
    out, i, k = [], 0, 0
    while i < len(msgs) or k < len(log):
        if k < len(log) and (i == len(msgs) or log[k][0] < at[i]):
            out.append(gutter_row("", MessageText(audit_markup(log[k][1]), classes="mline"), "faded"))
            k += 1
            continue
        if is_open(i):
            out.append(card(i, msgs[i]))
            i += 1
            continue
        j = i
        while j < len(msgs) and not is_open(j) and (k == len(log) or log[k][0] >= at[j]):
            j += 1
        run = list(range(i, j))
        if len(run) >= 4 and not st["lines"]:
            more = MessageText(f"[@click=app.msg_lines({tid!r})][{dim} on #f2e5bc] {len(run) - 2} older messages [/][/]",
                               classes="mline")
            rows = [collapsed(run[0], msgs[run[0]]), gutter_row("", more, "faded"), collapsed(run[-1], msgs[run[-1]])]
        else:
            rows = [collapsed(k, msgs[k]) for k in run]
        out.append(Vertical(*rows, classes="mlines"))
        i = j
    return out


def widget_key(w) -> tuple:
    """What a not-yet-mounted widget tree shows: equal keys paint the same screen."""
    own = w.content if isinstance(w, Static) else getattr(w, "image", None)  # markup, or a picture's path
    return (type(w).__name__, tuple(sorted(w.classes)), str(w.styles.height),
            own if own is None or isinstance(own, (str, Content)) else id(own),  # anything else always repaints
            getattr(w, "reaction_key", None), tuple(widget_key(c) for c in w._pending_children))


def show_messages(container, widgets, scroller=None):
    """Swap a message container's children, keeping the scroll position (toggling must not jump). Unchanged
    widgets stay mounted: a remount paints the container empty for a frame, which read as the thread flashing
    on every refresh (.agents/issues/2026-10-20-thread-pane-flashes-on-no-change-refresh.md)."""
    key = tuple(widget_key(w) for w in widgets)
    if container.children and key == getattr(container, "shown_key", None):
        return
    container.shown_key = key
    y = scroller.scroll_y if scroller is not None else None
    with container.app.batch_update():
        container.remove_children()
        container.mount_all(widgets)
    if y and not scroller.pinned:  # pinned: the end is the place to keep
        container.call_after_refresh(lambda: scroller.scroll_to(y=y, animate=False))


def related_markup(db, v, limit: int = 6) -> list[str]:
    """Other Threads with this Thread's Person, then with its Organizations (not already listed)."""
    t, p = v["thread"], v["person"]
    if not p:
        return []
    head = lambda icon, text: f"[#928374]{ICON[icon]} {text}[/]"  # noqa: E731
    link = lambda o: f"{glyph(o.status_detail)} [@click=app.open_thread({o.id!r})][underline]{escape(o.title)}[/][/]"  # noqa: E731

    def section(title_icon, title, threads, more_action):
        rows = [link(o) for o in threads[:limit]]
        if len(threads) > limit:
            rows.append(f"[@click={more_action}][#928374 underline]{len(threads) - limit} more…[/][/]")
        return ["", head(title_icon, title), *(rows or ["[#928374]none[/]"])]

    seen = {t.id}
    mine = [o for o in reversed(p["threads"]) if o.id not in seen]
    seen |= {o.id for o in mine}
    out = section("person", f"other threads with {escape(p['name'])}", mine, f"app.open_person({p['id']!r})")
    every = inbox.person_thread_ids(db) if p["organizations"] else None  # once for all the Organizations below
    for domain in p["organizations"]:
        theirs = [o for o in reversed(inbox.organization_view(db, domain, every)["threads"]) if o.id not in seen]
        seen |= {o.id for o in theirs}
        out += section("organization", f"other threads with {escape(domain)}", theirs, f"app.open_org('{domain}')")
    return out


def details_markup(v, db, related=None) -> str:
    """The Thread's properties, Linear-style: Status, Person, Organization, Case, Channel; then the
    other Threads with the same Person and Organization."""
    t, p = v["thread"], v["person"]
    head = lambda icon, text: f"[#928374]{ICON[icon]} {text}[/]"  # noqa: E731
    end = t.follow_up_at or t.snoozed_until
    until = f"\n[#928374]until {stamp(end)}[/]" if t.status == "SNOOZED" and end else ""
    lines = [head("status", "status"), f"{status_markup(t)}{until}", ""]
    people, others = v.get("people") or ([p] if p else []), v.get("others") or []
    if people or others:  # everyone involved, not just who wrote first (Jeremy, 2026-10-12)
        lines.append(head("person", "people" if len(people) + len(others) > 1 else "person"))
        for q in people:
            ident = next((i for i in q["identities"] if i["kind"] == "email"), q["identities"][0] if q["identities"] else None)
            addr = f" [#928374]{escape(ident['value'])}[/]" if ident and ident["value"] != q["name"] else ""
            block = f"[#c14a4a]{ICON['blocked']}[/] " if any(i["blocked"] for i in q["identities"]) else ""
            lines.append(f"{block}[@click=app.open_person({q['id']!r})][b underline]{escape(q['name'])}[/][/]{addr}")
        lines += [f"[#928374]{ICON['email' if '@' in a else 'phone']} {escape(a)}[/]" for a in others]
        known = {o for q in people for o in q["organizations"]}
        orgs = [f"[@click=app.open_org('{o}')][underline]{escape(o)}[/][/]" if o in known else f"[#928374]{escape(o)}[/]"
                for o in v.get("organizations") or sorted(known)]
        lines += ["", head("organization", "organizations" if len(orgs) > 1 else "organization"),
                  "\n".join(orgs) or "[#928374]none[/]"]
    case = f"[@click=app.open_case({t.case_id!r})][underline]{escape(v['case'])}[/][/]" if t.case_id else (
        "[#928374]none · [/][@click=app.thread('case')][underline]add to a case[/][/] [#928374](l)[/]")
    kind = v["channel"]["kind"]
    if v.get("cases_on", True):
        lines += ["", head("case", "case"), case]
    lines += ["", f"[#928374]{ICON.get(kind, ICON['channel'])} channel[/]", escape(v["where"])]
    if p and (section := sequence_section(db, p["id"], keys=False)):  # FR-SEQ-19; its keys are on the Person page
        lines += ["", section]
    return "\n".join(lines + (related_markup(db, v) if related is None else related))


def thread_head(v) -> str:
    t = v["thread"]
    head = f"[b #45707a]{escape(t.title)}[/]   {status_markup(t)}"
    link, plat = native_link(v), v["channel"]["platform"]
    if link:
        p = PLATFORMS[plat]
        what = f"open in {p.title}" if p.takes_replies else "join the meeting"  # gcal: the Meeting's join link
        head += f"\n[#928374]{ICON[p.icon]} [link='{render.target(link)}']{what}[/link] {ICON['open']} (o)[/]"
    if v["channel"]["kind"] == "meeting":  # the bar has no room for it; the invitation card carries its own
        head += f"\n[#928374]{ICON['calendar']} [b]i[/] respond[/]"
    return head


TANA_RECORDS = (("people", "person", "people"), ("organizations", "organization", "organizations"),
                ("deals", "deal", "deals"), ("threats", "threat", "threats"),
                ("opportunities", "opportunity", "opportunities"), ("tasks", "task", "tasks"))


def box_head(icon, text) -> str:
    """A group heading inside a Context source's box: small capitals, a level below the column's own headings."""
    return f"[b #7c6f64]{text.upper()}[/]"


def tana_markup(ctx: dict | None, error: str | None = None, width: int = 26) -> str:
    """The Tana section (FR-13a): records, then Meetings with their summary and linked documents by type."""
    head = box_head
    link = lambda r, text=None: (f"[link='{render.target(r['url'])}'][underline]{escape(text or r['title'] or 'untitled')}[/]"  # noqa: E731
                                 "[/link]")
    lines = []
    if error:
        return f"[#c14a4a]{ICON['broken']} Tana unavailable: {escape(error)}[/]"
    if ctx is None:
        return "[#928374]loading…[/]"
    item = lambda r: f"[#928374]·[/] {link(r)}"  # noqa: E731  the section wraps, so each entry gets a mark
    for key, icon, label in TANA_RECORDS:
        if ctx[key]:
            lines += ["", head(icon, label), *(item(r) for r in ctx[key])]
    if ctx["meetings"]:
        lines += ["", head("meeting", "meetings")]
    for m in ctx["meetings"]:
        when_ = "[b #45707a]next[/] [#928374]·[/] " if m["upcoming"] else ""
        lines += [f"{when_}[#928374]{escape(stamp(m['start']))}[/]", f"[b]{link(m)}[/]"]
        if m["summary"]:
            text = m["summary"] if len(m["summary"]) <= 140 else m["summary"][:139].rstrip() + "…"
            text = f"[link='{render.target(m['summary_url'])}']{escape(text)}[/link]" if m["summary_url"] else escape(text)
            lines.append(f"[#928374]{ICON['summary']} {text}[/]")
        groups: dict[str, list] = {}
        for d in m["linked"]:
            groups.setdefault(d["type"], []).append(d)
        for kind, docs in groups.items():
            more = f" [#928374]+{len(docs) - 3}[/]" if len(docs) > 3 else ""
            lines += [f"[#928374]{escape(kind)}[/]{more}", *(item(d) for d in docs[:3])]
        lines.append("")
    return "\n".join(lines).strip("\n") or "[#928374]nothing in Tana[/]"


# Attio field names, shortened for the narrow column; the rest are lowercased
FIELD_LABELS = {"Description": "about", "Primary location": "location", "Foundation date": "founded",
                "Last interaction": "last contact", "Next interaction": "next contact", "Connection strength": "connection",
                "Strongest connection": "closest teammate", "Job title": "role"}


def wrapped(text: str, width: int, indent: int = 0, style: str = "", url: str | None = None) -> list[str]:
    """Plain text wrapped to `width` with a hanging indent, each line marked up (Textual's own wrapping
    starts continuation lines at the margin, which loses the indent)."""
    out = []
    for row in textwrap.wrap(text, max(8, width - indent)) or [""]:
        t = escape(row)
        t = f"[link='{render.target(url)}'][underline]{t}[/][/link]" if url else t
        out.append(" " * indent + (f"[{style}]{t}[/]" if style else t))
    return out


def attio_markup(ctx: dict | None, error: str | None = None, width: int = 26) -> str:
    """The Attio section (FR-13b): each Person and Company with its filled fields stacked as label then value
    (like the column's own entries), and open tasks."""
    cut = lambda text, n=140: text if len(text) <= n else text[:n - 1].rstrip() + "…"  # noqa: E731
    if error:
        return f"[#c14a4a]{ICON['broken']} Attio unavailable: {escape(error)}[/]"
    if ctx is None:
        return "[#928374]loading…[/]"
    lines = []
    for key, label in (("people", "people"), ("companies", "companies")):
        if ctx[key]:
            lines += ["", box_head("", label)]
        for i, r in enumerate(ctx[key]):
            lines += ([""] if i else []) + wrapped(r["title"] or "untitled", width, style="b", url=r.get("url"))
            for k, v in r["fields"]:
                url = v if v.startswith("http") else None
                v = re.sub(r"^https?://(www\.)?", "", v) if url else cut(v)
                lines += wrapped(FIELD_LABELS.get(k, k.lower()), width, 2, "#928374") + wrapped(v, width, 2, url=url)
    if ctx["tasks"]:
        lines += ["", box_head("", "open tasks")]
    for t in ctx["tasks"]:
        facts = [x for x in (f"due {t['due']}" if t["due"] else "", ", ".join(t["assignees"])) if x]
        lines += wrapped(t["title"], width, url=t.get("url")) + (wrapped(" · ".join(facts), width, 2, "#928374") if facts else [])
    return "\n".join(lines).strip("\n") or "[#928374]nothing in Attio[/]"


def linear_markup(ctx: dict | None, error: str | None = None, width: int = 26) -> str:
    """Matching open Linear issues, their match evidence, and Customer Request excerpts."""
    if error:
        return "\n".join(wrapped(f"{ICON['broken']} Linear unavailable: {error}", width, style="#c14a4a"))
    if ctx is None:
        return "[#928374]loading…[/]"
    lines = []
    for issue in ctx["issues"]:
        # Only literal, markup-safe Linear URLs become terminal links.
        url = issue["url"] if re.fullmatch(r"https://linear\.app/[A-Za-z0-9._~:/?#@!$&()*+,;=%-]+", issue["url"]) else None
        lines += ([""] if lines else []) + wrapped(
            " · ".join(x for x in (issue["identifier"], issue["title"]) if x) or "untitled",
            width, style="b", url=url)
        try:
            updated = when(issue["updated"])
        except ValueError:
            updated = issue["updated"]
        for label, value in (("state", issue["state"]), ("priority", issue["priority"]),
                             ("assignee", issue["assignee"]), ("project", issue["project"]), ("updated", updated)):
            if value:
                lines += wrapped(f"{label} · {value}", width, 2, "#928374")
        if issue["reasons"]:
            lines.append(box_head("", "why matched"))
            for reason in issue["reasons"]:
                lines += wrapped(reason, width, 2, "#928374")
        if issue["requests"]:
            lines.append(box_head("", "customer requests"))
            for request in issue["requests"]:
                if request["customer"]:
                    lines += wrapped(f"customer · {request['customer']}", width, 2, "#928374")
                lines += wrapped(request["text"], width, 2)
        if url:
            lines += wrapped("Open in Linear", width, url=url)
    return "\n".join(lines) or "[#928374]no matching open issues in Linear[/]"


# Context sources the console shows (FR-13a, FR-13b): key -> (title, icon, markup), in page order
CONTEXT_SOURCES = {"attio": ("Attio", "attio", attio_markup), "tana": ("Tana", "tana", tana_markup),
                   "linear": ("Linear", "task", linear_markup)}


class ContextSection(Static):
    """One Context source's answer for a page (FR-13a, FR-13b), fetched when the page's addresses or Linear's
    local name inputs change. Hidden when the console has no service or that source is not connected."""

    def __init__(self, source: str, **kwargs):
        super().__init__("", **kwargs)
        self.source, self.key, self.answer = source, None, (None, None)
        title, icon, self.markup = CONTEXT_SOURCES[source]
        self.border_title = f"{ICON[icon]} {title.lower()}"
        self.display = False

    def load(self, emails, domains):
        key = (tuple(sorted({e.lower() for e in emails})), tuple(sorted({d.lower() for d in domains})))
        if self.source == "linear":
            # ponytail: any DB write; narrow to name edits if local socket refetches become costly.
            key += ((self.app.db.total_changes, self.app.db.execute("PRAGMA data_version").fetchone()[0]),)
        if key == self.key:
            return
        self.key = key
        if self.source not in getattr(self.app, "sources", {}) or not (key[0] or key[1]):
            self.display = False
            return
        self.display = True
        self.answer = (None, None)
        self.paint()
        self.fetch(key)

    @work(thread=True, exclusive=True)
    def fetch(self, key):
        try:
            ctx, error = self.app.sources[self.source](list(key[0]), list(key[1])), None
        except ReplyError as e:
            ctx, error = None, str(e)
        self.app.call_from_thread(self.show, key, ctx, error)

    def show(self, key, ctx, error):
        if key != self.key:  # the page moved on while the source answered
            return
        connected = ctx is not None or error is not None
        self.app.source_state[self.source] = error or ("ok" if connected else None)
        self.app.source_checked[self.source] = clock.iso(clock.now())
        self.app.main.refresh_chrome()
        self.display = connected
        if connected:
            self.answer = (ctx, error)
            self.call_after_refresh(self.paint)  # once shown, so the width is known

    def paint(self):
        self.update(self.markup(*self.answer, width=self.content_region.width or 26))

    def on_resize(self):
        if self.display:
            self.paint()


def context_sections() -> list[ContextSection]:
    return [ContextSection(k) for k in CONTEXT_SOURCES]


def load_context(widget, emails, domains):
    for section in widget.query(ContextSection):
        section.load(emails, domains)


def thread_addresses(views) -> tuple[list[str], list[str]]:
    """Email addresses and Organization domains of the people on these Threads (for Tana)."""
    emails = {i["value"] for v in views for p in v.get("people") or ([v["person"]] if v["person"] else [])
              for i in p["identities"] if i["kind"] == "email"}
    emails |= {a for v in views for a in v.get("others") or [] if "@" in a}
    domains = {o for v in views for o in v.get("organizations") or []}
    domains |= {o for v in views for p in v.get("people") or ([v["person"]] if v["person"] else []) for o in p["organizations"]}
    return sorted(emails), sorted(domains)


class ThreadView(Horizontal):
    """One Thread in the thread pane: focusable conversation and reply on the left, properties on the right."""
    BINDINGS = [Binding(b.key, f"app.thread({b.action!r})", b.description, show=b.show)
                for b in ThreadsPage.BINDINGS if b.action not in ("down", "up")]

    def __init__(self, thread_id: int):
        super().__init__(classes="threadview")
        self.thread_id = thread_id
        self.members = None  # membership acknowledged by the queue, not by a message-only repaint

    def compose(self) -> ComposeResult:
        with Vertical(classes="convo"):
            with TextScroll(classes="timeline", can_focus=True):
                yield Static(classes="thead")
                yield Vertical(classes="msgs")
            yield ReplyBox(self.thread_id)
        with TextScroll(classes="props", can_focus=False):
            yield Static(classes="detailtext")
            yield from context_sections()

    reply_on_mount = False  # a Reply Draft shown from a list, with its Composer open on it (Tasks page)

    def on_mount(self):
        self.refresh_data(opened=True)
        if self.reply_on_mount:
            self.reply("all")

    def retarget(self, thread_id) -> bool:
        """Show another Thread in this pane without remounting it (opening a Thread stays fast); False when
        the reply box is open, so the pane is rebuilt and the reply kept."""
        box = self.query(ReplyBox)
        if not box or box.first().has_class("open") or not self.query(".thead"):
            return False
        box = box.first()
        box.thread_id = box.draft_key = thread_id
        box.view, box.pending_confirmation = None, False
        self.thread_id, self.members, self.related, self.view = thread_id, None, None, None
        for scroller in self.query(TextScroll):
            scroller.scroll_home(animate=False)
        self.refresh_data(opened=True)
        return True

    def refresh_data(self, opened=False):
        """Repaint; a Thread just opened scrolls to its newest messages, a repaint keeps its place."""
        if not self.query(".thead"):  # not composed yet; on_mount fills it
            return
        v = (opened and self.app.prefetched(self.thread_id)) or inbox.thread_view(self.app.db, self.thread_id, self.app.files)
        same = not opened and v == getattr(self, "view", None)  # a refresh that changed nothing in this Thread
        self.thread_id = v["thread"].id
        if self.members is None:
            self.members = v["members"]
        self.view = v
        if not same:  # its header, properties, related Threads and context stay as painted (ADR 0012)
            self.paint_status()
            load_context(self, *thread_addresses([v]))
        timeline = self.query_one(".timeline")
        show_messages(self.query_one(".msgs"),
                      message_widgets(v, self.app.message_state(self.thread_id), self.app.raw,
                                      reactions=self.app.reaction_view(v), selected=self.app.react_target),
                      timeline)
        if opened:
            timeline.pin_end()
        self.query_one(ReplyBox).set_view(v)

    def paint_status(self, details=True):
        """Header and properties: they carry the status, and a Snoozed Thread's countdown (each second,
        `details=False` reuses the other-Threads list instead of querying it again)."""
        if len(self.query(".thead, .detailtext")) != 2 or getattr(self, "view", None) is None:
            return  # countdown may tick while this pane is being removed
        v = self.view
        head = thread_head(v)
        if self.has_class("narrow"):  # properties column hidden: keep who, where, and case under the title
            p = v["person"]
            bits = [escape(p["name"]) if p else "", escape(v["where"]),
                    "" if not v.get("cases_on", True) else escape(v["case"]) if v["thread"].case_id else "no case (l)"]
            head += "\n[#928374]" + " · ".join(b for b in bits if b) + "[/]"
        self.query_one(".thead").update(head + "\n")
        if details or getattr(self, "related", None) is None:
            self.related = related_markup(self.app.db, v)
        self.query_one(".detailtext").update(details_markup(v, self.app.db, self.related))

    def on_resize(self, event):
        narrow = event.size.width < 84
        if narrow != self.has_class("narrow"):
            self.set_class(narrow, "narrow")
            self.paint_status(details=False)  # only the header follows the width

    def reply(self, mode="all"):
        self.query_one(ReplyBox).open(self.view, mode)

    def scroll_page(self, direction):
        tl = self.query_one(".timeline")
        tl.scroll_page_down() if direction > 0 else tl.scroll_page_up()


# --- y: a page as Markdown on the clipboard, to paste into a terminal agent ----

def agent_text(markup: str) -> str:
    """Rich markup -> plain text that keeps each link's URL."""
    def url(m):
        label = render.plain(m[2]).strip()
        return m[1] if not label or label.startswith("↗") else f"{label} <{m[1]}>"
    return render.plain(re.sub(r"\[link='([^']*)'\](.*?)\[/link\]", url, markup, flags=re.S)).strip()


def attachment_line(a) -> str:
    """`y`'s Attachment line, with the stored copy's path an agent can read (FR-A7)."""
    return f"Attachment: {a['name']} ({a['type']}, {a['size']} bytes)" + (f" — {a['path']}" if a.get("path") else "")


def thread_text(v, raw=None, context=None) -> str:
    """One Thread as Markdown: properties, every message in full (Trimmed content too), and the Context
    sources' answers (`context`: source -> (answer, error)) as JSON."""
    t, ch = v["thread"], v["channel"]
    slack = PLATFORMS[ch["platform"]].format == "slack"
    people = [f"{p['name']} ({', '.join(i['value'] for i in p['identities'])})" for p in v.get("people") or []]
    end = t.follow_up_at or t.snoozed_until
    lines = [f"# {t.title}", "",
             f"- Thread: {t.id} · {PLATFORMS[ch['platform']].title} · {v['where']}" + (f" · {v['link']}" if v["link"] else ""),
             f"- Status: {t.status} / {t.status_detail}" + (f" until {end}" if t.status == "SNOOZED" and end else ""),
             *([f"- Case: {v['case'] or 'none'}"] if v.get("cases_on", True) else []),
             f"- People: {'; '.join(people + (v.get('others') or [])) or 'none'}",
             f"- Organizations: {', '.join(v.get('organizations') or []) or 'none'}", "", "## Messages"]
    for m in v["messages"]:
        lines += ["", f"### {m['who']} · {m['at']}" + (" · edited" if m["edited"] else "")]
        if slack:
            lines.append(f"Activity: `activity:{m['id']}`")
        lines += [f"{k}: {', '.join(m[k]) if isinstance(m[k], list) else m[k]}" for k in ("from", "to", "cc") if m[k]]
        if m["deleted"]:
            lines.append("(message deleted)")
            continue
        body = message_body(m, raw, slack)
        named = lambda s: render.IMG.sub(lambda x: image_label(inline_attachment(m, x[1])), s)  # noqa: E731
        lines += ["", agent_text(named(body.text))]
        if body.trimmed:
            lines += ["", "Trimmed content:", agent_text(named(body.trimmed))]
        lines += [attachment_line(a) for a in message_files(m, body, inline=True)]
    for source, (answer, error) in (context or {}).items():
        if answer is not None or error:
            lines += ["", f"## {CONTEXT_SOURCES[source][0]}", "",
                      error or f"```json\n{json.dumps(answer, indent=1, ensure_ascii=False, default=str)}\n```"]
    return "\n".join(lines) + "\n"


DRAFT_HISTORY_THREADS, DRAFT_HISTORY_MESSAGES = 10, 20


def draft_history(db, kind, connection_id, destination, files=None) -> list | None:
    """Thread views of a Draft's Captured history, the newest Threads and their newest messages; None until the
    recipient is exact."""
    fmt = FORMATS[kind]
    addresses = fmt.destinations(destination)
    exact = bool(addresses) and (fmt.cc_subject or len(addresses) == 1) and \
        all(fmt.addresses is None or fmt.addresses(a) == [a] for a in addresses)
    if not exact:
        return None
    threads = {t.id: t for a in addresses for t in (
        inbox.channel_threads(db, connection_id, a) if fmt.identity is None else
        inbox.recipient_threads(db, fmt.identity, a.lower() if fmt.identity == "email" else a))}
    # A Slack channel's history is everything said in it (#dev: 175 Threads, 1,585 messages, one Thread of 377),
    # which the app cannot render (Jeremy, 2026-11-29): keep only the newest.
    newest = sorted(threads.values(), key=lambda t: t.id, reverse=True)[:DRAFT_HISTORY_THREADS]
    return [v | {"messages": v["messages"][-DRAFT_HISTORY_MESSAGES:]}
            for v in (inbox.thread_view(db, t.id, files) for t in newest)]


def connection_label(connection) -> str:
    return f"{PLATFORMS[connection['platform']].title} · {conn_name(connection)}" if connection else "none"


def draft_text(values, connection_label, history, raw=None, ref=None, staged=(), *, reply_target=None) -> str:
    """A Draft as Markdown: its envelope, body, and staged files, then each captured-history Thread in full.
    `ref` is the saved Draft's (id, revision), which the `comms-terminal draft` command needs to change it."""
    kind = "Reply Draft" if values.get("thread_id") else "New Thread Draft"
    lines = [f"# {kind}: {values['subject'] or 'no subject'}", ""]
    if ref:
        lines.append(f"- Draft: {ref[0]} · revision {ref[1]} · change it with "
                     f"`comms-terminal draft {ref[0]} --revision {ref[1]} --body -` (also --to, --cc, --bcc, --subject)")
    lines += [f"- Reply to: Thread {values['thread_id']} (its reply box sends it)"] if values.get("thread_id") else []
    if activity_id := values.get("reply_to_activity_id"):
        lines.append(f"- Reply to Slack message: `activity:{activity_id}`" + (f" · {reply_target}" if reply_target else ""))
    lines += [f"- Send outcome unknown: locked since {values['sending_at']}"] if values.get("sending_at") else []
    lines += [f"- Scheduled send failed: {values['send_error']}"] if values.get("send_error") else []
    lines += [f"- Scheduled: sends {values['send_at']}"] if values.get("send_at") else []
    lines += ["- Needs edit: it cannot send until its text is changed"] if values.get("needs_edit") else []
    lines += [f"- Connection: {connection_label}",
              f"- From: {values['sender'] or 'not selected'}", f"- To: {values['to'] or 'not selected'}"]
    lines += [f"- Cc: {values['cc']}"] if values["cc"] else []
    lines += [f"- Bcc: {values['bcc']}"] if values.get("bcc") else []
    lines += ["", "## Body", "", values["body"] or "(empty)"]
    lines += [""] + [attachment_line(a) for a in staged] if staged else []
    if history:
        lines += ["", "## Captured history with these recipients", ""] + [thread_text(v, raw) for v in history]
    return "\n".join(lines) + "\n"


def forward_values(v, m, connections) -> dict:
    """A forward of message `m` as Draft fields: Gmail's forwarded-message block, then the text. It sends from
    Gmail when connected, else the first email Connection."""
    c = next((c for c in sorted(connections, key=lambda c: c["platform"] != "gmail")
              if PLATFORMS[c["platform"]].format == "email"), None)
    title = v["thread"].title
    at = datetime.fromisoformat(m["at"]).astimezone()
    head = ["---------- Forwarded message ---------", f"From: {m['from'] or m['who']}",
            f"Date: {at:%a, %b %-d, %Y at %-I:%M %p}", f"Subject: {title}"]
    head += [f"To: {', '.join(m['to'])}"] if m["to"] else []
    head += [f"Cc: {', '.join(m['cc'])}"] if m["cc"] else []
    return dict(connection_id=c["id"] if c else None, kind="email", sender=(c["self_id"] or "") if c else "",
                to="", cc="", subject=title if re.match(r"(?i)\s*fwd?:", title) else f"Fwd: {title}",
                body="\n\n" + "\n".join(head) + "\n\n" + (m["content"] or ""))


def copy_for_agent(app, text: str, what: str):
    app.copy_to_clipboard(text)  # OSC 52: reaches the local clipboard over SSH (tmux needs set-clipboard on)
    app.notify(f"Copied {what} for an agent · {len(text):,} characters.")


# --- unsent drafts: independent envelopes, never recorded Threads ------------

DRAFT_FIELDS = ("connection_id", "kind", "sender", "to", "cc", "bcc", "subject", "body")
SENDING_UNAVAILABLE = "Sending unavailable · drafts only."
FILE_SERVER = ("127.0.0.1", 8789)  # the console's SSH forward to the service's file server (remote.FILES_FORWARD)
DRAFT_HINT = "ctrl+enter send · ctrl+s save · ctrl+o attach · esc close"
SEND_UNKNOWN = "Send outcome unknown · it may have gone out. Check Sent, then ctrl+enter."


class DraftConnection(Static):
    can_focus = True
    BINDINGS = [Binding("enter", "choose", "choose Connection"), Binding("space", "choose", show=False)]

    def action_choose(self):
        next(a for a in self.ancestors if isinstance(a, DraftView)).choose_connection()

    def on_click(self, event):
        event.stop()
        self.action_choose()


class DraftEditor(Vertical):
    """Native one-line envelope fields and eight-row, bottom-anchored plain-text body."""

    def __init__(self, draft):
        super().__init__(classes="drafteditor composer open")
        self.draft = draft

    def compose(self):
        with Vertical(classes="fields"):
            with Horizontal(classes="field connection"):
                yield Static("Conn.", classes="flabel")
                yield DraftConnection(classes="fvalue draftconnection")
            for name, label, placeholder in (("to", "To", "exact destination"), ("cc", "Cc", "optional"),
                                             ("bcc", "Bcc", "optional · not shown to recipients"),
                                             ("subject", "Subject", "required")):
                with Horizontal(classes=f"field {name}"):
                    yield Static(label, classes="flabel")
                    kwargs = dict(value=self.draft[name] or "", placeholder=placeholder, classes=f"{name}input")
                    if name == "subject":
                        yield Input(**kwargs)
                    else:
                        view = lambda: next(a for a in self.ancestors if isinstance(a, DraftView))  # noqa: E731
                        yield AddressInput(lambda: view().kind, lambda: view().conversations, **kwargs)
        yield ComposeArea(self.draft["body"], show_line_numbers=False, classes="body-editor")
        yield StagedList(("draft", self.draft["id"]))
        yield Static(DRAFT_HINT, classes="replyhint")


class DraftView(Composer, Horizontal):
    """Selected local draft plus exact captured history; no Thread ID or reply callback."""
    # The Drafts list keys work here too; text fields consume printable keys before these fire.
    BINDINGS = [Binding("j", "page('down')", "move", key_display="j/k"), Binding("k", "page('up')", show=False),
                Binding("n", "page('new')", "new draft"), Binding("x", "page('delete')", "delete draft"),
                Binding("y", "page('copy')", "copy for agent"),
                Binding("ctrl+s", "save", "save draft"),
                Binding("escape", "close", "save / close"),
                Binding("ctrl+enter", "send", "send", key_display="ctrl+enter"),
                Binding("ctrl+o", "attach", "attach")]

    def __init__(self, draft):
        super().__init__(classes="draftview")
        self.draft = dict(draft)
        self.draft_id, self.connection_id, self.kind = draft["id"], draft["connection_id"], draft["kind"]
        self.from_address = draft["sender"]  # the Connection's own address, number, or Slack user; not editable
        self.conversations = None  # a Slack Draft's picker list, fetched from the service once per editor
        self.notice, self.save_error = "", False
        self.history_key, self.history_views, self.history_note = None, [], "Choose an exact recipient."

    def compose(self):
        with Vertical(classes="convo"):
            with TextScroll(classes="timeline", can_focus=True):
                yield Static(classes="thead drafthead")
                if self.app.send_draft is None:
                    yield Static(SENDING_UNAVAILABLE, classes="draftnotice")
                yield Static(classes="draftnotice savenotice")
                yield Static(classes="draftnotice historynotice")
                yield Vertical(classes="history")
            yield DraftEditor(self.draft)
        with TextScroll(classes="props", can_focus=False):
            yield Static(classes="detailtext")

    def on_mount(self):
        self.paint()
        self.refresh_history()
        self.load_conversations()
        if self.app.edit_draft == self.draft_id:  # a new forward opens ready to edit
            self.app.edit_draft = None
            self.call_after_refresh(self.query_one(DraftConnection).focus)

    def load_conversations(self):
        if self.kind == "slack" and self.conversations is None and self.connection_id and self.app.slack_conversations:
            self.fetch_conversations(self.connection_id)

    @work(thread=True, exclusive=True, group="conversations")
    def fetch_conversations(self, connection_id):
        try:
            found, error = self.app.slack_conversations(connection_id), None
        except ReplyError as e:
            found, error = None, str(e)
        self.app.call_from_thread(self.conversations_loaded, found, error)

    def conversations_loaded(self, found, error):
        if not self.is_attached:
            return
        if error:
            self.app.notify(f"Slack conversations unavailable · edits kept. {error}", severity="error")
            return
        self.conversations = found
        for field in self.query(AddressInput):
            field.refresh_suggestion()

    def values(self):
        if len(self.query(".toinput, .ccinput, .bccinput, .subjectinput")) != 4 or not self.query(TextArea):
            return {k: self.draft[k] for k in DRAFT_FIELDS}
        body = self.query_one(TextArea).text
        if body.replace("\r\n", "\n").replace("\r", "\n") == self.draft["body"].replace("\r\n", "\n").replace("\r", "\n"):
            body = self.draft["body"]  # TextArea normalizes line endings even when the body is untouched.
        return dict(connection_id=self.connection_id, kind=self.kind,
                    sender=self.from_address,
                    to=self.query_one(".toinput", Input).value,
                    cc=self.query_one(".ccinput", Input).value if FORMATS[self.kind].cc_subject else "",
                    bcc=self.query_one(".bccinput", Input).value if self.has_bcc else "",
                    subject=self.query_one(".subjectinput", Input).value if FORMATS[self.kind].cc_subject else None,
                    body=body)

    @property
    def has_bcc(self):
        """Only an email New Thread Draft has Bcc (inbox.NO_BCC)."""
        return FORMATS[self.kind].cc_subject and not self.draft.get("thread_id")

    @property
    def dirty(self):
        return self.values() != {k: self.draft[k] for k in DRAFT_FIELDS}

    def connection(self):
        try:
            return next((c for c in inbox.connections(self.app.db) if c["id"] == self.connection_id), None)
        except Exception:  # a failed store must not also take the editable envelope off screen
            return None

    def paint(self):
        if not self.query(".toinput"):
            return
        values, connection = self.values(), self.connection()
        label = connection_label(connection) if connection else (
            "Connection unavailable" if self.connection_id is not None else "Choose Connection")
        self.query_one(DraftConnection).update(escape(label))
        for row in self.query(".field.cc, .field.subject"):
            row.display = FORMATS[self.kind].cc_subject
        self.query_one(".field.bcc").display = self.has_bcc
        self.query_one(".toinput", Input).placeholder = "channel or DM · tab completes" if self.kind == "slack" else "exact destination"
        state = "Unsaved" if self.dirty else "Saved"
        title = (values["subject"] or FORMATS[self.kind].new_title).replace("\r", "↵").replace("\n", "↵")
        head = f"[b #45707a]{escape(title)}[/]   [#928374]{ICON['edited']} {state}[/]"
        if self.has_class("narrow"):
            envelope = ["To " + (self.recipient_label(values) or "not selected")]
            if values["cc"]:
                envelope.append("Cc " + values["cc"])
            if values["bcc"]:
                envelope.append("Bcc " + values["bcc"])
            head += "\n[#928374]" + escape("\n".join(envelope)) + "[/]"
        self.query_one(".thead").update(head + "\n")
        locked = bool(self.draft.get("sending_at"))
        for field in self.query(".fields Input, TextArea, DraftConnection"):
            field.disabled = locked
        notice = self.query_one(".savenotice")
        notice.update(escape(SEND_UNKNOWN if locked and not self.notice else self.notice or scheduled_note(self.draft)))
        notice.set_class(self.save_error or locked or bool(not self.notice and self.draft.get("send_error")), "error")
        self.hint("Not sent · edits kept" if self.save_error and self.notice.startswith("Not sent") else
                  "Save failed · edits kept" if self.save_error else
                  "Locked · send outcome unknown" if locked else
                  DRAFT_HINT if self.attach_owner() else DRAFT_HINT.replace(" · ctrl+o attach", ""),
                  self.save_error or locked)
        note = "none captured" if self.history_note.startswith("No captured match") else self.history_note
        history = "\n".join(escape(v["thread"].title) for v in self.history_views) or escape(note)
        self.query_one(".historynotice").display = self.has_class("narrow") or self.history_note.startswith("Captured history unavailable")
        self.query_one(".detailtext").update(
            f"[#928374]{ICON['status']} status[/]\n{state}\n\n"
            f"[#928374]{ICON['person']} from[/]\n{escape(self.sender_label(values, connection) or 'not selected')}\n\n"
            f"[#928374]{ICON['person']} recipient[/]\n{escape(self.recipient_label(values) or 'not selected')}\n\n"
            f"[#928374]{ICON['channel']} channel[/]\n{FORMATS[self.kind].label}\n\n"
            f"[#928374]{ICON['connection']} connection[/]\n{escape(label)}\n\n"
            f"[#928374]{ICON['person']} other threads[/]\n{history}\n\n"
            "[#928374]External history unavailable[/]")

    def recipient_label(self, values):
        """A Slack Draft names its conversation without the ID it posts to."""
        return inbox.recipient_names(self.app.db, values["to"], "slack") if self.kind == "slack" else values["to"]

    def sender_label(self, values, connection):
        """Slack Drafts send as Jeremy's Slack user; show the workspace rather than its user ID."""
        return conn_name(connection) if self.kind == "slack" and connection else values["sender"]

    def on_resize(self, event):
        self.set_class(event.size.width < 84, "narrow")
        self.paint()

    def on_input_changed(self, event):
        event.stop()
        self.paint()
        if event.input.has_class("toinput"):
            self.refresh_history()
        self.schedule_autosave()

    def on_text_area_changed(self, event):
        event.stop()
        self.paint()
        self.schedule_autosave()

    def autosave(self):
        if self.is_attached and self.dirty:
            self.save(refresh=False)

    def refresh_data(self, draft):
        """A storage refresh may update a clean editor, never replace current unsaved words."""
        if not self.is_mounted:  # queued list refresh can run before editor fields mount
            return
        self.draft.update(send_at=draft.get("send_at"), send_error=draft.get("send_error"))  # no revision of its own
        if not self.dirty and draft["revision"] > self.draft["revision"]:
            self.draft = dict(draft)
            self.connection_id, self.kind, self.from_address = draft["connection_id"], draft["kind"], draft["sender"]
            for name in ("to", "cc", "bcc", "subject"):
                self.query_one(f".{name}input", Input).value = draft[name] or ""
            self.query_one(TextArea).text = draft["body"]
            for field in self.query(AddressInput):
                field.refresh_suggestion()
        self.paint()
        self.refresh_history(force=True)

    def refresh_history(self, force=False):
        if not self.query(".history"):
            return
        destination = self.query_one(".toinput", Input).value
        key = self.kind, destination
        if not force and key == self.history_key:
            return
        self.history_key, self.history_views = key, []
        self.history_note = "Choose an exact recipient."
        try:
            views = draft_history(self.app.db, self.kind, self.connection_id, destination, self.app.files)
            if views is not None:
                self.history_views = views
                self.history_note = "No captured match · prior contact unknown." if not views else "Captured local history"
        except Exception:
            self.history_views = []
            self.history_note = "Captured history unavailable · lookup failed."
        self.paint_history()
        self.paint()

    def paint_history(self):
        if not self.query(".history"):
            return
        self.query_one(".historynotice").update(escape(self.history_note) + "\nExternal history unavailable")
        widgets = []
        for view in self.history_views:
            t = view["thread"]
            widgets.append(Static(
                f"[@click=app.open_thread({t.id!r})][b #45707a]{escape(t.title)}[/][/]  {status_markup(t)}",
                classes="sectionhead"))
            widgets.append(Vertical(*message_widgets(view, self.app.message_state(t.id), self.app.raw), classes="msgs"))
        show_messages(self.query_one(".history"), widgets, self.query_one(".timeline"))

    def choose_connection(self):
        try:
            connections = {str(c["id"]): c for c in inbox.connections(self.app.db)
                           if PLATFORMS[c["platform"]].format in FORMATS}
        except Exception:
            self.app.notify("Connections unavailable · edits kept.", severity="error")
            return
        options = [("none", "Not selected · email")]
        options += [(cid, f"{conn_icon(c)} {escape(PLATFORMS[c['platform']].title)} · {escape(conn_name(c))}")
                    for cid, c in connections.items()]

        def chosen(choice):
            if choice is None or not self.is_attached:
                return
            connection = connections.get(choice)
            kind = PLATFORMS[connection["platform"]].format if connection else "email"
            values = self.values()
            if not FORMATS[kind].cc_subject and (values["cc"] or values["bcc"] or values["subject"]):
                name = FORMATS[kind].label
                self.app.push_screen(Pick(f"Switch to {name}", [("clear", f"Clear Cc and subject · use {name}"),
                                                               ("cancel", "Keep email")],
                                          f"{name} has no Cc or subject. Current email fields will be cleared."),
                                     lambda answer: self.apply_connection(connection) if answer == "clear" and self.is_attached else None)
            else:
                self.apply_connection(connection)

        self.app.push_screen(Pick("Connection", options), chosen)

    def apply_connection(self, connection):
        self.from_address = (connection["self_id"] or "") if connection else ""
        self.connection_id = connection["id"] if connection else None
        self.kind = PLATFORMS[connection["platform"]].format if connection else "email"
        self.conversations = None
        self.load_conversations()
        if not FORMATS[self.kind].cc_subject:
            self.query_one(".ccinput", Input).value = ""
            self.query_one(".bccinput", Input).value = ""
            self.query_one(".subjectinput", Input).value = ""
        for field in self.query(AddressInput):
            field.refresh_suggestion()
        self.notice, self.save_error = "", False
        self.paint()
        self.refresh_history()

    def save(self, refresh=True):
        if not self.dirty:
            return True
        try:
            draft = inbox.save_draft(self.app.db, self.values(), draft_id=self.draft_id,
                                     expected_revision=self.draft["revision"])  # the latest save wins (ADR 0012)
        except Exception:
            self.notice = "Save failed · edits kept; retry ctrl+s."
        else:
            self.draft, self.notice, self.save_error = dict(draft), "", False
            self.paint()
            if refresh and isinstance(self.app.main.list, DraftsPage):
                self.app.main.list.refresh_data()
            return True
        self.save_error = True
        self.paint()
        self.query_one(TextArea).focus()
        return False

    def action_save(self):
        self.save()

    def action_page(self, action):
        if isinstance(self.app.main.list, DraftsPage):
            getattr(self.app.main.list, f"action_{action}")()
        elif isinstance(self.app.main.list, TasksPage):  # an email Task's Draft: x skips, y copies
            self.app.main.list.action_page(action)

    def action_close(self):
        if self.save():
            self.app.main.focus_list()


    def attach_owner(self):
        """This Draft (FR-A8); None for SMS and Fastmail (FR-A16) or while its send outcome is unknown."""
        c = self.connection()
        return ("draft", self.draft_id) if attachable(c and c["platform"]) and not self.draft.get("sending_at") else None

    def action_send(self):
        self.cancel_autosave()
        if self.app.send_draft is None:
            self.app.notify(SENDING_UNAVAILABLE)
            return
        if not self.save():
            return
        if self.draft.get("sending_at"):
            self.app.push_screen(Pick("Send outcome unknown", [
                ("keep", "Keep locked"), ("again", "Send again anyway"), ("sent", "Mark as sent · remove Draft")],
                "This Draft may already have gone out. Check the provider's Sent folder first."), self.resolve_unknown)
            return
        problem = inbox.draft_problem(self.values())
        if problem:
            self.notice, self.save_error = f"Not sent · {problem}.", True
            self.paint()
            return
        v, connection = self.values(), self.connection()
        lines = [("Connection", connection_label(connection) if connection else ""),
                 ("From", self.sender_label(v, connection)), ("To", v["to"])] + (
                [("Cc", v["cc"]), ("Bcc", v["bcc"]), ("Subject", v["subject"])] if FORMATS[self.kind].cc_subject else [])
        body = "\n".join(f"[#928374]{k:<11}[/]{escape(val)}" for k, val in lines if val)
        options, later = send_menu(self.draft)
        self.app.push_screen(Pick("Send", options, body),
                             lambda choice: self.chose_send(choice, later) if self.is_attached else None)

    def chose_send(self, choice, later):
        window = inbox.undo_window(self.app.db) if choice == "send" else 0
        if choice == "send" and not window:
            self.dispatch_send()
        elif choice in later or window:
            when = clock.now() + timedelta(seconds=window) if window else later[choice]
            try:
                self.draft = dict(inbox.schedule_draft(self.app.db, self.draft_id, when))
            except inbox.SendUnknown as e:
                self.notice, self.save_error = f"Not scheduled · {e}", True
            else:
                self.notice, self.save_error = "", False
                if window:  # it waits out the Undo window on the Service (ADR 0021)
                    self.app.offer_undo(f"Sending in {window} s.")
            self.paint()
            page = self.app.main.current
            if isinstance(page, DraftsPage):
                page.refresh_data(select_id=self.draft_id)

    def resolve_unknown(self, choice):
        if not self.is_attached:
            return
        if choice == "again":
            self.dispatch_send(again=True)
        elif choice == "sent":
            page = self.app.main.list
            neighbor = page.neighbor(self.draft_id) if isinstance(page, DraftsPage) else None
            try:
                inbox.delete_draft(self.app.db, self.draft_id)
            except Exception:
                self.app.notify("Draft not removed · delete failed.", severity="error")
                return
            if isinstance(page, DraftsPage):
                page.refresh_data(select_id=neighbor)

    def dispatch_send(self, again=False):
        self.notice, self.save_error = "", False
        self.hint("sending…")
        self.send(partial(self.app.send_draft, self.draft_id, self.draft["revision"], again))

    def not_sent(self, error, status):
        try:
            self.draft = dict(inbox.get_draft(self.app.db, self.draft_id))
        except (KeyError, sqlite3.Error):  # the send went through after all and removed it
            self.sent()
            return
        if status == 504:
            self.notice, self.save_error = "", False
        else:
            self.notice, self.save_error = f"Not sent · {error}", True
        if self.is_attached:
            self.paint()
            if status == 504:  # the editor is now disabled; keep ctrl+enter within reach
                self.query_one(".timeline").focus()

    def sent(self):
        super().sent()
        page = self.app.main.list
        if isinstance(page, DraftsPage):
            page.refresh_data(select_id=page.neighbor(self.draft_id))
        elif isinstance(page, TasksPage):  # the Task is done; the next one shows
            self.app.main.showing = None
            page.refresh_data()


class DraftsPage(Page):
    TITLE = f"{ICON['edited']} drafts"
    RAIL = "drafts"
    KIND = "drafts"
    SIDE = f"{ICON['edited']} draft"
    BINDINGS = [Binding("j", "down", "move", key_display="j/k"), Binding("k", "up", show=False),
                Binding("n", "new", "new draft"), Binding("x", "delete", "delete draft"),
                Binding("y", "copy", "copy for agent"),
                Binding("ctrl+s", "save", "save draft"), Binding("ctrl+enter", "send", show=False)]

    def __init__(self):
        super().__init__()
        self.items = []

    def compose(self):
        yield ClickTable(id="table", cursor_type="row", show_header=False)

    def on_mount(self):
        self.refresh_data()

    def on_resize(self, _):
        self.call_after_refresh(self.refresh_data)

    def refresh_data(self, select_id=None):
        if not self.query(DataTable) or not self.on_screen:
            return
        try:
            items = inbox.list_drafts(self.app.db, tasks=False)  # an email Task's Draft shows as its Task (2026-11-04)
            # grouped by status (Jeremy, 2026-10-17): failed sends first, then unsent, then scheduled by send time
            items.sort(key=lambda d: (2, d["send_at"]) if d.get("send_at") and not d.get("send_error") else
                       (0 if d.get("send_error") else 1, ""))
        except Exception:
            self.app.notify("Draft list unavailable · current edits kept.", severity="error")
            return
        before, self.items = [d["id"] for d in self.items], items
        table = self.query_one(DataTable)
        view = self.app.main.draft_view
        shown = repr((self.size.width, items, (view.draft_id, view.dirty) if view else None))
        if select_id is None and shown == getattr(self, "_shown", None):
            pass  # the same Drafts: keep the table, its cursor and scroll (ADR 0012)
        else:
            self._shown = shown
            table.clear(columns=True)
            narrow = self.size.width < 40
            self.columns = table.add_columns(*(("status", "title") if narrow else ("", "To", "Subject", "Status")))
            for draft in items:
                table.add_row(*self.cells(draft), key=str(draft["id"]))
            table.show_cursor = bool(items)
            if items:
                ids = [d["id"] for d in items]
                wanted = self.app.selected_draft if select_id is None else select_id
                if wanted not in ids and wanted in before:  # it left (sent, deleted): the one below, else above
                    i = before.index(wanted)
                    wanted = next((x for x in before[i + 1:] + before[:i][::-1] if x in ids), None)
                table.move_cursor(row=ids.index(wanted) if wanted in ids else 0)
            else:
                table.add_row("[#928374]No drafts · n new[/]", "", *(("", "") if not narrow else ()))
        if self.host is not None:
            self.host.list_changed(self)
        if self.active:
            self.show_selected()
        self.app.main.refresh_chrome()

    def cells(self, draft):
        narrow = self.size.width < 40
        room = max(1, self.size.width - 3 - (4 if narrow else 8) - 7 - (0 if narrow else 19))
        cut = lambda text, width: text if len(text) <= width else text[:max(0, width - 1)] + "…"  # noqa: E731
        title = (draft["subject"] or draft["body"] or "New draft").replace("\r", "↵").replace("\n", " ")
        view = self.app.main.draft_view
        if view and view.draft_id == draft["id"] and view.dirty:
            state = "unsaved"
        elif draft.get("send_error"):
            state = "failed"  # a scheduled send did not go out
        elif draft.get("needs_edit"):
            state = "edit me"  # Needs edit: unsendable until its text changes
        elif draft.get("send_at"):
            state = f"{ICON['time']} {datetime.fromisoformat(draft['send_at']).astimezone():%a}"
        else:
            state = "saved"
        status = f"[{'#c14a4a' if state == 'failed' else '#b47109' if state == 'edit me' else '#928374'}]{state:7}[/]"
        kind = "Reply Draft · " if draft["thread_id"] else ""  # a New Thread Draft keeps the room for its subject
        shown = cut(kind + title, room)
        shown = f"[#45707a]{escape(shown[:len(kind)])}[/]{escape(shown[len(kind):])}" if kind else escape(shown)
        return (status, shown) if len(self.columns) == 2 else (
            f"[#928374]{ICON[draft['kind']]}[/]",
            f"[b]{escape(cut(inbox.recipient_names(self.app.db, draft['to'], draft['kind']) or 'No recipient', 18))}[/]", shown, status)

    def neighbor(self, draft_id):
        """The Draft to select once this one leaves the list."""
        ids = [d["id"] for d in self.items]
        if draft_id not in ids:
            return None
        index = ids.index(draft_id)
        return (ids[index + 1:] or ids[:index][-1:] or [None])[0]

    def repaint_row(self, draft):
        """Show a draft saved while switching rows; the full refresh would move the cursor."""
        ids = [d["id"] for d in self.items]
        if draft["id"] in ids:
            self.items[ids.index(draft["id"])] = draft
            table = self.query_one(DataTable)
            for column, value in zip(self.columns, self.cells(draft)):
                table.update_cell(str(draft["id"]), column, value)

    def selected(self):
        return self.items[min(self.query_one(DataTable).cursor_row, len(self.items) - 1)] if self.items else None

    def show_selected(self):
        selected = self.selected()
        if selected:
            try:
                selected = inbox.get_draft(self.app.db, selected["id"])
            except (KeyError, ValueError, sqlite3.Error):
                ids = [d["id"] for d in self.items]
                if self.app.selected_draft in ids:
                    self.query_one(DataTable).move_cursor(row=ids.index(self.app.selected_draft))
                self.app.notify("Draft unavailable · current edits kept.", severity="error")
                return
        view = self.app.main.draft_view
        if view and selected and view.draft_id == selected["id"]:
            view.refresh_data(selected)
            return
        showing = f"draft:{selected['id']}" if selected else "draft:none"
        if self.app.main.showing == showing:  # mounting finishes later; queued highlights must not mount twice
            return
        if view and not view.save(refresh=False):
            ids = [d["id"] for d in self.items]
            if view.draft_id in ids:
                self.query_one(DataTable).move_cursor(row=ids.index(view.draft_id))
            return
        if view:
            self.repaint_row(view.draft)
        self.app.selected_draft = selected["id"] if selected else None
        self.app.main.showing = showing
        pane = self.app.main.query_one("#thread")
        pane.remove_children()
        if selected and selected["thread_id"]:  # a Reply Draft: its Thread here, enter opens the Composer on it
            pane.mount(ThreadView(selected["thread_id"]))
            return
        pane.mount(DraftView(selected) if selected else
                   Static("[#928374]No draft selected. Press n for a blank draft.[/]", classes="threadempty"))

    def on_data_table_row_highlighted(self, event):
        event.stop()
        if self.active:
            self.show_selected()

    def on_data_table_row_selected(self, event):
        event.stop()
        selected = self.selected()
        if selected and selected["thread_id"]:
            self.reply_box(open=True)
        else:
            self.focus_editor()

    def reply_box(self, open=False):
        """The shown Reply Draft's Composer (its Thread's reply box), opened on it when `open`."""
        tv, selected = self.app.main.thread_view, self.selected()
        if tv is None or not selected or not selected["thread_id"] or not tv.query(ReplyBox):
            return None
        box = tv.query_one(ReplyBox)
        if open and not box.has_class("open") and tv.view is not None:
            box.open(tv.view, "all")
        return box

    def after_change(self):  # a Reply Draft sent from its Composer here: on to the next Draft
        self.refresh_data()
        self.app.main.refresh_chrome()
        self.call_after_refresh(self.focus_first)

    def focus_editor(self):
        view = self.app.main.draft_view
        if view is not None and self.app.screen is self.app.main and view.query(DraftConnection):
            view.query_one(DraftConnection).focus()

    def action_down(self):
        self.query_one(DataTable).action_cursor_down()

    def action_up(self):
        self.query_one(DataTable).action_cursor_up()

    def action_save(self):
        view = self.app.main.draft_view
        if view:
            view.save()
        elif (box := self.reply_box()) is not None and box.has_class("open"):
            box.action_save()

    def action_send(self):
        view = self.app.main.draft_view
        if view:
            view.action_send()
        elif (box := self.reply_box(open=True)) is not None:
            self.call_after_refresh(box.action_send)

    def action_copy(self):
        """The shown Draft as its editor holds it now, saved or not."""
        view = self.app.main.draft_view
        if view is None:
            return
        copy_for_agent(self.app, draft_text(view.draft | view.values(), connection_label(view.connection()), view.history_views,
                                            self.app.raw, (view.draft_id, view.draft["revision"]),
                                            staged_files(self.app.db, ("draft", view.draft_id))), "the draft")

    def action_delete(self):
        selected = self.selected()
        if selected is None or not self.app.main.save_draft():  # undo restores the edits saved here
            return
        neighbor = self.neighbor(selected["id"])
        try:
            draft = inbox.delete_draft(self.app.db, selected["id"])
        except Exception:
            self.app.notify("Draft not deleted · delete failed.", severity="error")
            return
        self.app.offer_undo("Draft deleted.")
        self.refresh_data(select_id=neighbor)

    def action_new(self):
        if not self.app.main.save_draft():
            return
        try:
            draft = inbox.save_draft(self.app.db, dict(connection_id=None, kind="email", sender="", to="", cc="",
                                                      subject="", body=""))
        except Exception:
            self.app.notify("Draft not created · save failed.", severity="error")
            return
        self.refresh_data(select_id=draft["id"])
        self.call_after_refresh(self.focus_editor)


class TablePage(Page):
    """A browsable list: rows from `rows()`, Enter opens `open(row)`."""
    BINDINGS = [Binding("j", "down", "move", key_display="j/k"), Binding("k", "up", show=False),
                Binding("escape", "back", "back")]
    COLUMNS: tuple = ()
    EMPTY = "Nothing here."
    INTRO = ""
    TABLE = None  # ClickTable unless a page needs more (People drags one Person onto another)

    def compose(self) -> ComposeResult:
        if self.INTRO:
            yield Static(self.INTRO, id="intro")
        yield (self.TABLE or ClickTable)(id="table", cursor_type="row")
        yield Static(id="below")

    def on_mount(self):
        self.query_one(DataTable).add_columns(*self.COLUMNS)
        self.refresh_data()

    def rows(self) -> list[tuple[dict, tuple]]:
        return []

    def refresh_data(self):
        table = self.query_one(DataTable)
        row = table.cursor_row
        items = self.rows()
        shown = repr([cells for _, cells in items])
        if items and shown == getattr(self, "_shown", None):
            self.items = items  # the same rows: keep the table, its cursor and scroll (ADR 0012)
            return
        self._shown = shown
        table.clear()
        self.items = items
        for _, cells in self.items:
            table.add_row(*cells)
        table.show_cursor = bool(self.items)
        if not self.items:
            table.add_row("", f"[#928374]{self.EMPTY}[/]", *[""] * (len(self.COLUMNS) - 2))
        elif row is not None:
            table.move_cursor(row=min(row, len(self.items) - 1))

    def selected(self):
        return self.items[self.query_one(DataTable).cursor_row][0] if self.items else None

    def on_data_table_row_selected(self, _):
        item = self.selected()
        if item is not None:
            self.open(item)

    def open(self, item):
        pass

    def action_down(self):
        self.query_one(DataTable).action_cursor_down()

    def action_up(self):
        self.query_one(DataTable).action_cursor_up()

    def action_back(self):
        self.app.main.back()


def initial(name: str) -> str:
    """The People list letter a name files under: its first letter without accents (É is E), else #."""
    first = unicodedata.normalize("NFKD", name.strip()[:1]).encode("ascii", "ignore").decode().upper()
    return first if first.isalpha() else "#"


def thread_cells(t) -> tuple:
    return (glyph(t.status_detail), escape(t.title), status_markup(t))


class PeoplePage(TablePage):
    """People; drag one Person onto another (or g) to merge them after a preview (#121)."""
    RAIL = "people"
    TITLE = f"{ICON['people']} people"
    COLUMNS = ("", "Name", "Address", "Organizations", "Blocked", "Todo")
    EMPTY = "No people yet. Everyone who writes to you appears here."
    TABLE = DragTable
    BINDINGS = [Binding("g", "merge", "merge into…"), Binding("c", "collapse_all", "collapse / expand all"),
                Binding("s", "enroll", "enroll in Sequence")]

    def action_enroll(self):
        p = self.selected()
        if p and "id" in p:
            enroll_person(self.app, p["id"], p["name"])

    def on_drag_table_dropped(self, event):
        drop, keep = self.items[event.source][0], self.items[event.target][0]
        if "id" in drop and "id" in keep:
            self.offer_merge(drop, keep)

    def action_merge(self):
        drop = self.selected()
        if drop is None or "id" not in drop:
            return
        others = {str(p["id"]): p for p, _ in self.items if p.get("id", drop["id"]) != drop["id"]}
        opts = [(pid, f"{ICON['person']} {escape(p['name'])}  [#928374]{escape(p['address'])}[/]")
                for pid, p in others.items()]
        self.app.push_screen(Pick(f"Merge {drop['name']} into", opts),
                             lambda choice: choice and self.offer_merge(drop, others[choice]))

    def offer_merge(self, drop, keep):
        """Show the merged Person; merge only on Accept. `keep` is the one dropped onto."""
        r = inbox.merge_preview(self.app.db, keep["id"], drop["id"])
        ids = "\n".join(f"  {ICON[IDENTITY_ICON.get(i['kind'], 'email')]} {escape(i['value'])}" for i in r["identities"])
        body = (f"[#928374]{escape(drop['name'])} joins {escape(keep['name'])}:[/]\n\n"
                f"[b]{escape(r['name'])}[/]\n{ids}\n"
                f"[#928374]{escape(', '.join(r['organizations']) or 'no organization')} · "
                f"{r['threads']} thread{'s' * (r['threads'] != 1)}, {r['todo']} todo[/]")

        def chosen(choice):
            if choice == "accept":
                inbox.merge_persons(self.app.db, keep["id"], drop["id"])
                self.refresh_data()
                self.app.main.refresh_chrome()
                self.app.notify(f"Merged into {r['name']}.")
        self.app.push_screen(Pick("Merge people", [("accept", f"{ICON['ok']} Accept"), ("cancel", "Cancel")], body), chosen)

    def rows(self):
        """A header row per first letter, like Case headers on Threads (#120); Enter on one folds it."""
        groups = {}
        for p in inbox.people(self.app.db):
            groups.setdefault(initial(p["name"]), []).append(p)
        self.letters, out = sorted(groups, key=lambda k: (k == "#", k)), []
        for key in self.letters:
            shut = key in self.app.people_collapsed
            n = len(groups[key])
            out.append(({"letter": key}, (f"[#928374]{ICON['collapsed' if shut else 'expanded']}[/]", f"[b #45707a]{key}[/]",
                                          f"[#928374]{n} {'person' if n == 1 else 'people'}[/]", "", "", "")))
            out += [] if shut else [(p, (
                f"[#654735]{ICON['person']}[/]", f"[b]{escape(p['name'])}[/]", f"[#928374]{escape(p['address'])}[/]",
                escape(", ".join(p["organizations"]) or "—"),
                f"[#c14a4a]{ICON['blocked']} {p['blocked']}/{p['identities']}[/]" if p["blocked"]
                else f"[#928374]0/{p['identities']}[/]",
                f"[#45707a]{ICON['TODO']} {p['todo']}[/]" if p["todo"] else "")) for p in groups[key]]
        return out

    def open(self, p):
        if "letter" in p:
            self.app.people_collapsed ^= {p["letter"]}
            self.refresh_data(p["letter"])
        else:
            self.app.main.open(lambda: PersonPage(p["id"]))

    def on_mount(self):
        # Textual runs TablePage.on_mount (columns, rows) for this page too, so calling it here added every column twice.
        self.call_after_refresh(self.past_first_header)

    def past_first_header(self):
        if len(self.items) > 1:  # past the first letter header, like Threads past the first Case header
            self.query_one(DataTable).move_cursor(row=1)

    def action_collapse_all(self):
        item = self.selected()
        if item is None:
            return
        shut = set(self.letters) != self.app.people_collapsed
        self.app.people_collapsed = set(self.letters) if shut else set()
        self.refresh_data(item.get("letter") or initial(item["name"]))

    def refresh_data(self, letter=None):
        """`letter` keeps the cursor on that letter's header after folding."""
        super().refresh_data()
        if letter is not None:
            rows = [i for i, (item, _) in enumerate(self.items) if item.get("letter") == letter]
            if rows:
                self.query_one(DataTable).move_cursor(row=rows[0])


def org_stage_cells(held: dict) -> tuple[str, str]:
    """Stage and Value for the Organizations list: Revenue's (FR-PL-29; Fundraising holds People, ADR 0016)."""
    s = next((held[p] for p in pipeline.PIPELINES if held.get(p, {}).get("stage")), None)
    return (escape(s["stage"]), pipeline.money(s["value"]) if s["value"] is not None else "") if s else ("", "")


class OrganizationsPage(TablePage):
    RAIL = "organizations"
    TITLE = f"{ICON['organizations']} organizations"
    COLUMNS = ("", "Domain", "People", "Todo", "Stage", "Value")
    EMPTY = "No organizations yet. They form from company email domains."

    def rows(self):
        states = pipeline.states(self.app.db)
        return [(o, (f"[#654735]{ICON['organization']}[/]", f"[b]{escape(o['domain'])}[/]",
                     f"[#928374]{ICON['people']} {o['people']}[/]",
                     f"[#45707a]{ICON['TODO']} {o['todo']}[/]" if o["todo"] else "", *org_stage_cells(states.get(o["id"], {}))))
                for o in inbox.organizations(self.app.db)]

    def open(self, o):
        self.app.main.open(lambda: OrganizationPage(o["domain"]))


def case_counts(counts: dict) -> str:
    """A Case's Threads per Status: '2 todo · 1 snoozed · 4 done' (#120)."""
    return " · ".join(f"{n} {view.lower()}" for view, n in counts.items() if n) or "no threads yet"


class CasesPage(TablePage):
    """One Status view of Cases: a Case's Status is the earliest of its Threads' (#120)."""
    MODULE = "cases"
    COLUMNS = ("", "Title", "Threads")
    BINDINGS = [Binding("n", "new_case", "new case")]
    EMPTIES = {
        "Todo": "No case needs you. Press n to start one, or l on a thread.",
        "Snoozed": "No case is waiting on anyone.",
        "Done": "No case is done yet.",
        "Ignored": "No ignored cases.",
    }

    @property
    def RAIL(self):
        return f"cases:{self.app.case_view}"

    @property
    def TITLE(self):
        return f"{ICON['cases']} cases · {inbox.CASE_VIEWS[self.app.case_view].lower()}"

    def refresh_data(self):
        self.EMPTY = self.EMPTIES[inbox.CASE_VIEWS[self.app.case_view]]
        super().refresh_data()

    def rows(self):
        return [(c, (f"[#654735]{ICON['case']}[/]", f"[b]{escape(c['title'])}[/]", f"[#928374]{case_counts(c['counts'])}[/]"))
                for c in inbox.case_queue(self.app.db, inbox.CASE_VIEWS[self.app.case_view])]

    def open(self, c):
        self.app.main.open(lambda: CasePage(c["id"], c["title"]))

    def action_new_case(self):
        def named(title):
            if title:
                inbox.create_case(self.app.db, title)
                self.app.main.go("cases:0")  # a Case with no Threads is Todo
                self.app.notify(f"Case “{title}” started. Press l on a thread to add it.")
        self.app.push_screen(Ask("New case title", "What is the goal?"), named)


class ThreadListPage(TablePage):
    """Threads of one Case or Organization; Enter opens a Thread."""
    COLUMNS = ("", "Title", "Status")
    EMPTY = "No threads here."

    def threads(self):
        return []

    def rows(self):
        return [(t, thread_cells(t)) for t in self.threads()]

    def open(self, t):
        self.app.main.open_thread(t.id)


def set_member(app, person_id: int, name: str, domain: str, member: bool):
    """Membership (GLOSSARY): Jeremy adds a Person to an Organization or removes them; z undoes."""
    try:
        before = inbox.set_membership(app.db, person_id, domain, member)
    except inbox.FreeMail:
        app.notify(f"Not added: {domain} is a free-mail or incomplete domain, never an Organization.", severity="error")
        return
    app.offer_undo(f"Added {name} to {domain}." if member else f"Removed {name} from {domain}.")
    app.main.refresh_all()


class OrganizationPage(ThreadListPage):
    """An Organization: its Threads in the list; its Pipeline section and people in the right pane (Jeremy,
    2026-10-12; FR-PL-26). s and v set its Stage and Value."""
    RAIL = "organizations"
    SIDE = f"{ICON['people']} people"
    BINDINGS = ThreadListPage.BINDINGS + [Binding("s", "stage", "stage"), Binding("v", "value", "value"),
                                          Binding("p", "people", "people")]

    def __init__(self, domain):
        super().__init__()
        self.domain, self.TITLE = domain, f"{ICON['organization']} organization · {domain}"

    def threads(self):
        return inbox.organization_view(self.app.db, self.domain)["threads"]

    def org(self) -> dict:
        r = self.app.db.execute("SELECT id, domain, name FROM organizations WHERE domain = ?", (self.domain,)).fetchone()
        return dict(r) if r else None

    def action_stage(self):
        o = self.org()
        if o:
            set_org_stage(self.app, o)

    def action_value(self):
        o = self.org()
        if o:
            set_org_value(self.app, o)

    def action_people(self):
        people = inbox.organization_view(self.app.db, self.domain)["people"]
        options = [("add", "+ add a Person…")] + [(str(p["id"]), f"− remove {p['name']}") for p in people]
        names = {str(p["id"]): p["name"] for p in people}

        def found(text):
            matches = inbox.find_people(self.app.db, text or "")
            if not text:
                return
            if not matches:
                self.app.notify(f"No Person matches {text}. Add the address to a Person first.", severity="error")
            elif len(matches) == 1:
                set_member(self.app, matches[0][0], matches[0][1], self.domain, True)
            else:
                self.app.push_screen(Pick(f"Add to {self.domain}", [(str(i), n) for i, n in matches]),
                                     lambda pid: pid and set_member(self.app, pid, dict(matches)[pid],
                                                                    self.domain, True))

        def picked(choice):
            if choice == "add":
                self.app.push_screen(Ask(f"Add a Person to {self.domain}", "email address, phone number, or name"), found)
            elif choice:
                set_member(self.app, choice, names[choice], self.domain, False)
        self.app.push_screen(Pick(f"People · {self.domain}", options), picked)

    def refresh_data(self):
        super().refresh_data()
        if self.app.main.current is not self:
            return
        people = inbox.organization_view(self.app.db, self.domain)["people"]
        emails = [i["value"] for p in people for i in p["identities"] if i["kind"] == "email"]
        o = self.org()
        pipe = pipeline_section(self.app.db, o["id"]) if o else ""  # empty while Pipelines is off (ADR 0017)
        self.app.main.show_side(org_side_markup(self.app.db, self.domain, people, pipe), tana=(emails, [self.domain]))


# --- Pipelines (ADR 0006; docs/design/console.md § Pipeline) ------------------------------------------------

PIPELINE_NARROW = 110  # columns below which a Pipeline page drops its Organizations pane


def subject_current(db, subject: dict) -> dict:
    """{pipeline: {stage, since, value}} for a Pipeline subject: an Organization, or a Person (`person` true)."""
    return pipeline.current(db, person_id=subject["id"]) if subject.get("person") else pipeline.current(db, subject["id"])


def org_pipelines(db, subject: dict) -> list[str]:
    """The Pipelines an Organization or Person holds a Stage in."""
    return [p for p, s in subject_current(db, subject).items() if s["stage"]]


def subject_pipelines(subject: dict) -> tuple:
    """The Pipelines a subject can be in: Fundraising and Talent for a Person, Revenue for an Organization."""
    return pipeline.PEOPLE if subject.get("person") else (pipeline.REVENUE,)


def choose_pipeline(app, org: dict, then, what: str):
    """Its only possible Pipeline, or the one it holds a Stage in; else ask (FR-PL-27, FR-PL-28)."""
    can = subject_pipelines(org)
    held = org_pipelines(app.db, org)
    if len(can) == 1 or len(held) == 1:
        then(can[0] if len(can) == 1 else held[0])
        return
    app.push_screen(Pick(f"{what} · {org['name']}", [(p, f"{ICON[p.lower()]} {pipeline.NAMES[p]}") for p in can]),
                    lambda p: p and then(p))


def set_org_stage(app, org: dict, p: str | None = None):
    """s on an Organization (p on a Person, `person` true): the Pipeline's Stages, the current one marked, plus a
    switch to its other Pipeline."""
    if p is None:
        choose_pipeline(app, org, lambda q: set_org_stage(app, org, q), "Stage")
        return
    now = subject_current(app.db, org).get(p, {}).get("stage")
    opts = [(s, f"{'▸ ' if s == now else '  '}{s}" + ("  [#928374](current)[/]" if s == now else ""))
            for s in pipeline.STAGES[p]] + [(f"pipeline:{q}", f"  [#928374]{pipeline.NAMES[q]}…[/]")
                                           for q in subject_pipelines(org) if q != p]

    def chosen(stage):
        if stage is None:
            return
        if stage.startswith("pipeline:"):
            set_org_stage(app, org, stage.split(":")[1])
            return
        try:
            entry = pipeline.set_stage(app.db, org["id"], p, stage)
        except pipeline.Refused as e:
            app.notify(f"Not changed: {e}", severity="error")
            return
        if entry is not None:
            app.offer_undo(f"{org['name']} → {stage}.")
        app.main.refresh_all()
    app.push_screen(Pick(f"Stage · {org['name']} ({pipeline.NAMES[p]})", opts), chosen)


def set_org_value(app, org: dict):
    """v: an Organization's Revenue Value or a Person's Fundraising Value; Value belongs to the Pipeline, not the
    Stage. Talent has none."""
    def ask(p):
        if p not in pipeline.MATH:
            app.notify("Talent has no Value.", severity="warning")
            return
        hint = "CAD, next 12 months, e.g. 90k" if p == pipeline.REVENUE else "CAD cheque, e.g. 250k"

        def typed(text):
            if text is None:
                return
            try:
                entry = pipeline.set_value(app.db, org["id"], p, text)
            except pipeline.Refused as e:
                app.notify(f"Not changed: {e}", severity="error")
                return
            if entry is not None:
                app.offer_undo(f"{org['name']}: {pipeline.NAMES[p]} Value CAD {pipeline.parse_amount(text):,}.")
            app.main.refresh_all()
        app.push_screen(Ask(f"{pipeline.NAMES[p]} Value · {org['name']}", hint), typed)
    if org.get("person"):  # a Person's only Value is Fundraising's
        ask(pipeline.FUNDRAISING)
        return
    choose_pipeline(app, org, ask, "Value")


def pipeline_section(db, org_id: int, person: bool = False) -> str:
    """The Organization page's Pipeline section (FR-PL-26), or a Person's (person=True; ADR 0016); none while
    Pipelines is off (ADR 0017)."""
    if "pipelines" not in inbox.modules_on(db):
        return ""
    g, now = PALETTE["grey1"], clock.now()
    out = [f"[b]{ICON['pipeline']} Pipeline[/]"]
    for p, s in (pipeline.current(db, person_id=org_id) if person else pipeline.current(db, org_id)).items():
        stage = f"{s['stage']} · {(now - s['since']).days}d" if s["stage"] else f"[{g}]no Stage[/]"
        value = f"CAD {s['value']:,}" if s["value"] is not None else f"[{g}]no Value[/]"
        out.append(f"{pipeline.NAMES[p]}  {stage}" + (f"\n[{g}]{pipeline.NAMES[p]} Value[/]  {value}" if p in pipeline.MATH else ""))
    if len(out) == 1:
        out.append(f"[{g}]In no Pipeline yet.[/]")
    a = pipeline.attention(db, person).get(org_id)
    if a:
        out.append(f"[{g}]Now[/]  {rollup_text(a['rollup'], a['wakes'], a['unattended'])}")
    for h in (pipeline.history(db, person_id=org_id) if person else pipeline.history(db, org_id))[:8]:
        if h["kind"] == "STAGE":
            change = f"{h['old']} → {h['new']}" if h["old"] else h["new"]
        else:
            change = f"Value {pipeline.money(h['old'])} → {pipeline.money(h['new'])}" if h["old"] is not None \
                else f"Value {pipeline.money(h['new'])}"
        out.append(f"[{g}]  {h['at'].astimezone():%Y-%m-%d}  {escape(change)}[/]")
    out.append(f"[{g}]  ({'p' if person else 's'} stage · v value)[/]")
    return "\n".join(out)


def pipeline_bar(s: dict, width: int = 30, label: bool = True) -> str:
    """Projected ÷ Target: █ paying, ▓ weighted, ░ the gap; the glyphs carry it without colour."""
    amount = s["target"]["amount"]
    paid = min(width, round(width * s["paying"] / amount))
    weighted = min(width - paid, round(width * s["weighted"] / amount))
    return (f"[{PALETTE['green']}]{'█' * paid}[/][{PALETTE['aqua']}]{'▓' * weighted}[/]"
            f"[{PALETTE['grey0']}]{'░' * (width - paid - weighted)}[/]"
            + (f"  [b]{s['share'] * 100:.0f}%[/]" if label else ""))


def pace_cell(x) -> str:
    if x is None:
        return f"[{PALETTE['grey1']}]—[/]"
    return f"[{PALETTE['red'] if x < 0 else PALETTE['green']}]{pipeline.signed(x)}[/]"


def kv(label: str, value: str, width: int = 11) -> str:
    """One aligned 'label  value' line for the Progress box."""
    return f"[{PALETTE['grey1']}]{label:<{width}}[/]{value}"


def pipeline_progress(m: dict) -> str:
    """The Progress box: the share of the Target as the one big number, then aligned facts."""
    s = m["summary"]
    t = s["target"]
    if not t:
        return "\n".join([f"[{PALETTE['grey1']}]No Target yet.[/]", "Set one from the command line (This week)."])
    what = "TTM revenue" if m["pipeline"] == pipeline.REVENUE else "raised"
    verdict, why = pipeline.on_track(m)
    tone = {"On track": "green", "On pace": "green", "Pace unknown": "grey1"}.get(verdict, "red")
    out = [f"[b {PALETTE[tone]}]{verdict.upper()}[/]", why, "",
           f"[b]{s['share'] * 100:.0f}%[/] projected  {pipeline_bar(s, 24, label=False)}", "",
           kv("Target", f"[b]CAD {pipeline.money(t['amount'])}[/] {what} by {t['due']}"),
           kv("Projected", f"CAD {pipeline.money(s['projected'])}"),
           kv("Today", f"[green]█[/] customers CAD {pipeline.money(s['paying'])} ({s['paying_count']})"),
           kv("Coverage", f"[aqua]▓[/] open CAD {pipeline.money(s['weighted'])} covers"
                          f" {pipeline.pct(s['coverage'])} of CAD {pipeline.money(s['new'])} needed"),
           kv("Closes", f"open CAD {pipeline.money(s['weighted_all'])} by {s['closes']},"
                        f" CAD {pipeline.money(s['weighted'])} by the deadline" if s["closes"] else "nothing open"),
           kv("Gap", f"[b]{s['customers']} new customers[/] at CAD {pipeline.money(s['average'])}"
              if s["customers"] is not None else f"CAD {pipeline.money(s['gap'])}"),
           kv("Deadline", f"reach {m['paying_stage']} by {s['deadline']} ({s['weeks']:.0f} weeks)")]
    if m["pipeline"] == pipeline.REVENUE:
        b = "b" if s["nrr_benchmark"] else ""
        out.append(kv("Customers", f"keep {pipeline.marked(s['grr'])}, grow {pipeline.marked(s['expansion'])}"
                                   f" a year (net {pipeline.pct(s['nrr'])}{b})"))
    return "\n".join(out).replace("[green]", f"[{PALETTE['green']}]").replace("[aqua]", f"[{PALETTE['aqua']}]")


def pipeline_week(m: dict) -> str:
    """The This week box: numbered actions in bold, each with its reason under it."""
    items = pipeline.this_week(m)
    if not items:
        return f"[{PALETTE['grey1']}]Nothing short this week.[/]"
    return "\n".join(f"[b {PALETTE['blue']}]{n}[/]  [b]{escape(act)}[/]\n   [{PALETTE['grey1']}]{escape(why)}[/]"
                     for n, (act, why) in enumerate(items, 1))


def pipeline_constraint(m: dict) -> str:
    c = m["summary"]["constraint"]
    if not c:
        return (f"[{PALETTE['grey1']}]None: no rate is below its 2-year level, and the plan shows no shortfall in new"
                f" {m['noun']}.[/]")
    if c["kind"] == "volume":
        return (f"[b]New {escape(c['stage'])} {m['noun']}[/]   [b {PALETTE['red']}]{pipeline.num(c['getting'])}[/]"
                f" a week   [{PALETTE['grey1']}]need {pipeline.num(c['need'])}[/]")
    what = {"GRR": "customers keep", "Expansion": "customers grow"}.get(c["stage"], "move on")
    name = {"GRR": "Retention", "Expansion": "Expansion"}.get(c["stage"], f"{c['stage']} → {c['next']}")
    return (f"[b]{escape(name)}[/]   [b {PALETTE['red']}]{pipeline.pct(c['rate'])}[/] {what}"
            + f"   [{PALETTE['grey1']}]benchmark {pipeline.pct(c['benchmark'])}[/]")


def column_head(r: dict, hot: bool) -> str:
    """A board column's header: the Stage, then its count and what moves on from it (the Bowtie)."""
    g = PALETTE["grey1"]
    if r.get("measure"):
        used = r["rate"] if r["rate"] is not None else r["benchmark"]
        word = "keep" if r["measure"] == "GRR" else "grow"
        flow = f"{word} {pipeline.pct(used)}{'' if r['rate'] is not None else 'b'}" if used is not None else ""
    elif "rate" in r and "used" in r:
        flow = (f"{pipeline.pct(r['rate'])} →" if r["rate"] is not None else
                f"{pipeline.pct(r['used'])}b →" if r["assumed"] else "— →")
    else:
        flow = ""
    colour = PALETTE["red"] if hot else "#654735"
    mark = " ◀" if hot else ""
    return (f"[b {colour}]{r['stage']}{mark}[/]\n[b]{len(r['orgs'])}[/]"
            + (f"  [{PALETTE['red'] if hot else g}]{flow}[/]" if flow else ""))


def rollup_text(rollup: str | None, wakes, unattended: bool) -> str:
    """An Organization's roll-up (FR-OA-7): Todo, Snoozed until a date, Unattended in red, or Done."""
    if unattended:
        return f"[b {PALETTE['red']}]Unattended[/]"
    if rollup == "Snoozed":
        return f"[{PALETTE['grey1']}]Snoozed" + (f" until {wakes.astimezone():%b %-d}" if wakes else "") + "[/]"
    return f"[{PALETTE['blue']}]Todo[/]" if rollup == "Todo" else f"[{PALETTE['grey1']}]{rollup or 'Done'}[/]"


def card(o: dict, now, valued: bool = True) -> str:
    """A board card; a Person's names their Organizations (ADR 0016); a Pipeline with no math (Talent) has no Value
    to ask for."""
    g = PALETTE["grey1"]
    value = f"CAD {pipeline.money(o['value'])} · " if o["value"] is not None else \
        f"[{PALETTE['red']}]no Value[/] · " if valued else ""
    last = when(o["last_message"].isoformat(), now) if o["last_message"] else "—"
    orgs = f"\n[{g}]{escape(', '.join(o['organizations']))}[/]" if o.get("organizations") else ""
    return (f"[b]{escape(o['name'])}[/]{orgs}\n{value}{o['days']}d\n{rollup_text(o['rollup'], o['wakes'], o['unattended'])}"
            f"\n[{g}]last message {last}[/]")


class BoardColumn(OptionList):
    """One Stage's Organizations or People on the Pipeline board: enter opens one; s and v set its Stage and Value;
    ←/→ move to the next Stage."""
    MODULE = "pipelines"  # a widget of a Pipelines page (ADR 0017)
    BINDINGS = [Binding("j", "cursor_down", show=False), Binding("k", "cursor_up", show=False),
                Binding("s", "stage", "stage"), Binding("v", "value", "value")]

    def __init__(self, stage: str, valued: bool = True, **kw):
        super().__init__(**kw)
        self.stage, self.orgs, self.valued = stage, [], valued

    def show(self, orgs: list, now):
        keep = self.highlighted
        self.orgs = orgs
        self.clear_options()
        for i, o in enumerate(orgs):
            self.add_option(Option(card(o, now, self.valued), id=str(i)))
            if i < len(orgs) - 1:
                self.add_option(None)  # a separator line between cards
        if not orgs:
            self.add_option(Option(f"[{PALETTE['grey0']}]·[/]", disabled=True))
        else:
            self.highlighted = min(keep or 0, self.option_count - 1)

    def org(self):
        o = self.highlighted is not None and self.get_option_at_index(self.highlighted)
        return self.orgs[int(o.id)] if o and o.id is not None else None

    def on_option_list_option_selected(self, event):
        event.stop()
        o = self.org()
        if o:
            self.app.main.open((lambda: PersonPage(o["id"])) if o["person"] else (lambda: OrganizationPage(o["domain"])))

    def action_stage(self):
        o = self.org()
        if o:
            set_org_stage(self.app, o)

    def action_value(self):
        o = self.org()
        if o:
            set_org_value(self.app, o)


def box(title: str, *children, id=None, classes="") -> Vertical:
    """A titled, bordered section (the console's panel style)."""
    b = Vertical(*children, id=id, classes=f"plbox {classes}".strip())
    b.border_title = f"[b]{title}[/]"
    return b


class PipelinePage(Page):
    """One Pipeline, action first (.agents/discovery/2026-10-24-pipeline-page-layout.md): boxes for This week and
    Progress, the Constraint, the Organizations board (each Stage once, its header carrying the Bowtie's count and
    conversion), and the Weekly review."""
    MODULE = "pipelines"
    BINDINGS = [Binding("y", "copy", "copy for agent"), Binding("pagedown", "scroll(1)", show=False),
                Binding("pageup", "scroll(-1)", show=False), Binding("space", "scroll(1)", show=False)]
    WEEKLY = ("Stage", "Organizations", "Convert", "Benchmark", "Days in Stage", "Reach {paid}", "Need a week",
              "Getting a week", "Short by")

    def __init__(self, p: str):
        super().__init__()
        self.p, self.RAIL = p, f"pipeline:{p.lower()}"
        self.TITLE = f"{ICON[p.lower()]} pipeline · {pipeline.NAMES[p].lower()}"
        self.columns = pipeline.OPEN[p] + tuple(label for label, _ in pipeline.END_ROWS[p])
        self.m = None

    def compose(self) -> ComposeResult:
        cols = [Vertical(Static(id=f"plhead{i}", classes="plcolhead"),
                         BoardColumn(stage, self.p in pipeline.MATH, id=f"plcol{i}", classes="plcards"), classes="plcol")
                for i, stage in enumerate(self.columns)]
        with VerticalScroll(id="plscroll"):
            yield Horizontal(box("THIS WEEK", Static(id="plweek"), id="plweekbox"),
                             box("PROGRESS", Static(id="plprogress"), id="plprogressbox"), id="pltop")
            yield box("CONSTRAINT", Static(id="plconstraint"), classes="plred", id="plconstraintbox")
            noun = pipeline.NOUN[self.p].upper()
            yield box(f"{noun}  ·  each Stage, how many move on  ·  enter opens · s Stage · v Value · ←/→"
                      if self.p in pipeline.MATH else f"{noun}  ·  each Stage  ·  enter opens · s Stage · ←/→",
                      HorizontalScroll(*cols, id="plboard"))
            yield box("WEEKLY REVIEW", DataTable(id="plweekly", cursor_type="none", show_cursor=False),
                      Static(id="pllegend"), id="plweeklybox")

    def on_mount(self):
        paid = pipeline.PAYING[self.p][0]
        self.query_one("#plweekly", DataTable).add_columns(
            *[c.format(paid=paid).replace("Organizations", pipeline.NOUN[self.p]) for c in self.WEEKLY])
        self.query_one("#plweekly", DataTable).can_focus = False
        self.refresh_data()
        self.call_after_refresh(self.focus_first)

    def focus_first(self):
        cols = list(self.query(BoardColumn))
        if cols:  # the board mounts after the page's first refresh; This week stays in view
            (next((c for c in cols if c.orgs), None) or cols[0]).focus(scroll_visible=False)

    def refresh_data(self):
        g = PALETTE["grey1"]
        self.m = m = pipeline.math(self.app.db, self.p)
        board_only = self.p not in pipeline.MATH  # Talent: the board, with no Target or math (FR-SEQ-42)
        for box_id in ("#pltop", "#plconstraintbox", "#plweeklybox"):
            for w in self.query(box_id):
                w.display = not board_only
        self.query_one("#plweek", Static).update(pipeline_week(m))
        self.query_one("#plprogress", Static).update(pipeline_progress(m))
        self.query_one("#plconstraint", Static).update(pipeline_constraint(m))
        rows = {r["stage"]: r for r in m["stages"] + m["ending"]}
        c = m["summary"]["constraint"]
        for i, stage in enumerate(self.columns):
            r = rows[stage]
            hot = not board_only and c is not None and bool(r.get("constraint") or (r.get("measure") and r["measure"] == c["stage"]))
            head = f"[b #654735]{r['stage']}[/]\n[b]{len(r['orgs'])}[/]" if board_only else column_head(r, hot)
            self.query_one(f"#plhead{i}", Static).update(head)
            self.query_one(f"#plcol{i}", BoardColumn).show(r["orgs"], m["now"])
        table = self.query_one("#plweekly", DataTable)
        table.clear()
        for r in m["stages"]:
            convert = pipeline.pct(r["rate"]) if r["rate"] is not None else \
                f"[{g}]{pipeline.pct(r['used'])} (benchmark)[/]" if r["assumed"] else f"[{g}]no data[/]"
            days = f"{r['time']:.0f}" if r["time"] is not None else "—"
            name = f"[b {PALETTE['red']}]{r['stage']} ◀[/]" if r["constraint"] else r["stage"]
            short = f"[{PALETTE['red']}]{pipeline.num(-r['pace'])}[/]" if r["pace"] is not None and r["pace"] < 0 \
                else f"[{g}]—[/]"
            table.add_row(name, str(len(r["orgs"])), convert, pipeline.pct(r["benchmark"]), days,
                          pipeline.pct(r["to_paying"]), pipeline.num(r["need"]), pipeline.num(r["entries"]), short)
        for r in m["ending"]:
            if r["measure"]:
                word = "keep" if r["measure"] == "GRR" else "grow"
                rate = f"{word} {pipeline.pct(r['rate'])}" if r["rate"] is not None else f"[{g}]no data[/]"
                table.add_row(r["stage"], str(len(r["orgs"])), rate, pipeline.pct(r["benchmark"]), *[""] * 5)
        self.query_one("#pllegend", Static).update(
            f"[{g}]Convert: share of {m['noun']} that moved on to the next Stage in the last 90 days · Benchmark:"
            f" the same rate over the last 2 years · Need and Getting: {m['noun']} entering the Stage a week"
            " · Short by: how many more a week the Target needs[/]")

    def on_resize(self, event):
        """Stack This week over Progress when narrow; share the width among the board's columns, which scroll
        sideways below 18 each."""
        stacked = event.size.width < 140
        top = self.query_one("#pltop")
        top.styles.layout = "vertical" if stacked else "horizontal"
        top.set_class(stacked, "-stacked")
        cols = list(self.query(".plcol"))
        if cols:
            each = max(18, (event.size.width - 8) // len(cols) - 1)
            for c in cols:
                c.styles.width = each

    def action_scroll(self, step):
        s = self.query_one("#plscroll", VerticalScroll)
        s.scroll_page_down() if step > 0 else s.scroll_page_up()

    def move_column(self, step) -> bool:
        """←/→ on the board: the next Stage's Organizations; False at the edge."""
        cols = list(self.query(BoardColumn))
        at = next((i for i, c in enumerate(cols) if c.has_focus), None)
        if at is None or not 0 <= at + step < len(cols):
            return False
        cols[at + step].focus()
        cols[at + step].scroll_visible()
        return True

    def action_copy(self):
        if self.p not in pipeline.MATH:
            copy_for_agent(self.app, pipeline.board_markdown(self.app.db, self.p) + "\nFresh copy: `comms-terminal pipeline"
                           f" {self.p.lower()}`\n", f"the {pipeline.NAMES[self.p]} Pipeline")
            return
        copy_for_agent(self.app, pipeline.markdown(self.m) + f"\nFresh copy: `comms-terminal pipeline "
                       f"{self.m['name'].lower()}`\n", f"the {self.m['name']} Pipeline")


def person_rest(db, p: dict, modules) -> str:
    """A Person page under its Identities, for the Console and the App (core person.page): Organizations, any
    Pipeline and Sequence section, then one timeline of their Threads, Meetings and Promises, newest first (design
    pass 2026-12-02: header, then a timeline). An empty part says so once, in words."""
    grey = "#928374"
    orgs = ", ".join(f"[@click=app.open_org('{o}')][underline]{escape(o)}[/][/]" for o in p["organizations"])
    out = [f"\n[{grey}]{ICON['organizations']} organizations[/]", orgs or f"[{grey}]none yet[/]"]
    if "pipelines" in modules and pipeline.current(db, person_id=p["id"]):  # Fundraising and Talent (ADR 0016)
        out += ["", pipeline_section(db, p["id"], person=True)]
    if section := sequence_section(db, p["id"]):
        out += ["", section]
    if "cases" in modules:
        out += ["", f"[{grey}]{ICON['cases']} cases[/]", escape(", ".join(p["cases"])) or f"[{grey}]none yet[/]"]
    if "issues" in modules:
        out += ["", linked_issues_markup(db, "person", p["id"])]
    out += ["", f"[{grey}]{ICON['threads']} timeline[/]"]
    items = inbox.person_timeline(db, p["id"], [t.id for t in p["threads"]])
    for it in items:
        day = datetime.fromisoformat(it["at"]).astimezone(sequences.LOCAL).strftime("%b %d") if it["at"] else ""
        if it["kind"] == "promise":
            state = {"FULFILLED": "kept", "CANCELLED": "cancelled", "TENTATIVE": "tentative"}.get(it["state"], "owed")
            what = f"[{PALETTE['yellow']}]{ICON['promise']}[/] {escape(it['title'])} [{grey}]· {state}[/]"
        else:
            mark = f"[{grey}]{ICON['meeting']}[/]" if it["kind"] == "meeting" else glyph(it["status_detail"])
            what = f"[@click=app.open_thread({it['id']!r})]{mark} [underline]{escape(it['title'])}[/][/]"
        out.append(f"[{grey}]{day:<7}[/]{what}")
    if not items:
        out.append(f"[{grey}]Nothing yet: Threads, Meetings and Promises with them show here.[/]")
    return "\n".join(out)


class PersonPage(Page):
    RAIL = "people"
    BINDINGS = [Binding("escape", "back", "back"), Binding("j", "down", "move", key_display="j/k"),
                Binding("k", "up", show=False), Binding("b", "block", "block / unblock"),
                Binding("n", "rename", "rename"), Binding("a", "add", "add identity"),
                Binding("x", "remove", "remove identity"), Binding("s", "enroll", "enroll in Sequence"),
                Binding("r", "resume", "resume"), Binding("f", "finish", "finish"),
                Binding("o", "organizations", "organizations"), Binding("p", "stage", "pipeline stage"),
                Binding("v", "value", "value"),
                Binding("1", "pick(1)", show=False), Binding("2", "pick(0)", show=False)]

    def __init__(self, person_id: int):
        super().__init__()
        self.person_id, self.TITLE = person_id, f"{ICON['person']} person"

    def compose(self) -> ComposeResult:
        with TextScroll():
            yield Static(id="pname")
            yield DataTable(id="ids", cursor_type="row", show_header=False)
            yield Static(id="prest")
            yield from context_sections()

    def on_mount(self):
        self.query_one(DataTable).add_columns("kind", "value", "blocked")
        self.refresh_data()

    def refresh_data(self):
        p = inbox.person_view(self.app.db, self.person_id)
        self.person = p
        self.query_one("#pname").update(f"[b #45707a]{ICON['person']} {escape(p['name'])}[/]\n\n"
                                        f"[#928374]{ICON['identity']} identities[/]")
        table = self.query_one(DataTable)
        table.clear()
        for i in p["identities"]:
            kind = ICON[IDENTITY_ICON[i["kind"]]]
            table.add_row(f"[#654735]{kind}[/]", escape(i["value"]),
                          f"[#c14a4a]{ICON['blocked']} blocked[/]" if i["blocked"] else "")
        self.query_one("#prest").update(person_rest(self.app.db, p, self.app.modules))
        load_context(self, [i["value"] for i in p["identities"] if i["kind"] == "email"],
                                         p["organizations"])

    def selected(self):
        ids = self.person["identities"]
        return ids[self.query_one(DataTable).cursor_row] if ids else None

    def action_enroll(self):
        enroll_person(self.app, self.person_id, self.person["name"])

    def subject(self) -> dict:
        return {"id": self.person_id, "name": self.person["name"], "person": True}

    def action_stage(self):
        set_org_stage(self.app, self.subject())

    def action_value(self):
        set_org_value(self.app, self.subject())

    def action_organizations(self):
        p = self.person
        options = [("add", "+ add to an Organization…")] + [(d, f"− remove from {d}") for d in p["organizations"]]

        def picked(choice):
            if choice == "add":
                self.app.push_screen(Ask(f"Add {p['name']} to an Organization", "company domain, such as lclexcavation.com"),
                                     lambda text: text and set_member(self.app, self.person_id, p["name"], text, True))
            elif choice:
                set_member(self.app, self.person_id, p["name"], choice, False)
        self.app.push_screen(Pick(f"Organizations · {p['name']}", options), picked)

    def action_resume(self):
        resume_enrollment(self.app, self.person_id)

    def action_finish(self):
        finish_enrollment(self.app, self.person_id)

    def action_pick(self, choice):
        pick_task(self.app, self.person_id, choice)

    def action_back(self):
        self.app.main.back()

    def action_down(self):
        self.query_one(DataTable).action_cursor_down()

    def action_up(self):
        self.query_one(DataTable).action_cursor_up()

    def action_block(self):
        i = self.selected()
        if i:
            inbox.block(self.app.db, i["kind"], i["value"], not i["blocked"])
            message = (f"Unblocked {i['value']}: future messages follow normal Thread rules." if i["blocked"] else
                       f"Blocked messages from {i['value']}: existing Threads won't reopen on messages, edits or deletes; "
                       "new Threads start Ignored.")
            self.app.offer_undo(message)
            self.refresh_data()

    def action_rename(self):
        old = self.person["name"]

        def renamed(text):
            if not text or text == old:
                return
            inbox.rename_person(self.app.db, self.person_id, text)
            self.app.offer_undo(f"Renamed {old} to {text}.")
            self.refresh_data()
        self.app.push_screen(Ask(f"Rename {old}", old), renamed)

    def action_add(self):
        def added(text):
            if not text:
                return
            kind = "email" if "@" in text else "phone" if text.startswith("+") else "slack_user"
            try:
                inbox.add_identity(self.app.db, self.person_id, kind, text)
            except inbox.IdentityTaken:
                self.app.notify(f"Not added: {text} belongs to another person. Remove it there first.", severity="error")
                return
            self.app.notify(f"Added {text}: its messages now belong to {self.person['name']}.")
            self.refresh_data()
        self.app.push_screen(Ask("Add identity", "email address, phone number (+1…), or Slack user ID"), added)

    def action_remove(self):
        i = self.selected()
        if i:
            inbox.remove_identity(self.app.db, i["id"])
            self.app.offer_undo(f"Removed {i['value']} from {self.person['name']}.")
            self.refresh_data()


KIND_NAME = {"public": "channel", "private": "private channel", "im": "DM", "mpim": "group DM"}
RULE_KIND = {"channel": "is exactly", "prefix": "starts with", "suffix": "ends with"}


class ChannelsPage(TablePage):
    RAIL = "channels"
    TITLE = f"{ICON['channels']} channels"
    COLUMNS = ("", "Match", "Name")
    EMPTY = "No rules yet. Press a to add one."
    INTRO = ("Slack DMs and group DMs always sync. A channel syncs when one of these rules matches its name.")
    SIDE = f"{ICON['channels']} channels seen"
    BINDINGS = TablePage.BINDINGS + [Binding("a", "add", "add rule"), Binding("x", "delete", "delete rule")]

    def slack_id(self):
        r = self.app.db.execute("SELECT id FROM connections WHERE platform = 'slack'").fetchone()
        return r and r["id"]

    def rows(self):
        cid = self.slack_id()
        return [(r, (f"[#654735]{ICON['rule']}[/]", f"[#928374]{RULE_KIND[r['kind']]}[/]", f"[b]{escape(r['value'])}[/]"))
                for r in (inbox.channel_rules(self.app.db, cid) if cid else [])]

    def refresh_data(self):
        super().refresh_data()
        from .slack import selected
        cid = self.slack_id()
        rules = [(r["kind"], r["value"]) for r, _ in self.items]
        seen = self.app.db.execute("SELECT native_id, name, kind FROM channels WHERE connection_id = ?"
                                   " ORDER BY kind, name", (cid,)).fetchall() if cid else []
        line = lambda c: (f"{ICON.get(c['kind'], ICON['channel'])} {escape(c['name'] or c['native_id'])}"  # noqa: E731
                          f"  [#928374]{KIND_NAME.get(c['kind'], c['kind'])}[/]")
        on = [line(c) for c in seen if selected(c["name"], c["kind"], rules)]
        off = [line(c) for c in seen if not selected(c["name"], c["kind"], rules)]
        self.app.main.show_side(
            f"[b #6c782e]{ICON['ok']} Syncing[/] [#928374]{len(on)}[/]\n" + ("\n".join(on) or "[#928374]none[/]")
            + f"\n\n[b #928374]{ICON['ignore']} Not syncing[/] [#928374]{len(off)}[/]\n"
            + ("\n".join(f"[#928374]{x}[/]" for x in off) or "[#928374]none[/]")
            + "\n\n[#928374]Channels appear here once Slack sends a message from them.[/]")

    def action_add(self):
        cid = self.slack_id()
        if cid is None:
            self.app.notify("No Slack connection yet: run comms-terminal init with --slack-team first.", severity="error")
            return

        def value_for(kind):
            def done(value):
                if value:
                    inbox.add_channel_rule(self.app.db, cid, kind, value.lstrip("#"))
                    self.app.notify(f"Rule added: channels whose name {RULE_KIND[kind]} “{value.lstrip('#')}” now sync.")
                    self.refresh_data()
            return done

        def chosen(kind):
            if kind:
                self.app.push_screen(Ask(f"Name {RULE_KIND[kind]}", {"channel": "e.g. general", "prefix": "e.g. ext-",
                                                                     "suffix": "e.g. -alerts"}[kind]), value_for(kind))
        self.app.push_screen(Pick("Sync channels whose name…", [("channel", "is exactly…"), ("prefix", "starts with…"),
                                                                ("suffix", "ends with…")]), chosen)

    def action_delete(self):
        r = self.selected()
        if r:
            cid = self.slack_id()
            inbox.delete_channel_rule(self.app.db, r["id"])
            self.app.offer_undo(f"Rule deleted: “{r['value']}” channels stop syncing.")
            self.refresh_data()




def connection_markup(c) -> str:
    """A Connection page: its name and health, the Platform's guidance for that state, account, when connected,
    the last health check and the problem."""
    p = PLATFORMS.get(c["platform"])
    ok = health_ok(c)
    state = (f"[#6c782e]{ICON['ok']} OK[/]" if ok else
             f"[#c14a4a]{ICON['broken']} {'BROKEN' if p else 'UNAVAILABLE'}[/]")
    description = (p.healthy if ok else p.broken) if p else (
        f"This client does not support the {escape(c['platform'])} platform. "
        "Update Comms Terminal to use this connection.")
    detail = problem(c) or "None."
    return (f"[b]{conn_icon(c)} {escape(conn_name(c))}[/]  {state}\n{description}\n\n"
            f"[#928374]account[/]\n{escape(c['external_id'])}\n\n"
            f"[#928374]connected[/]\n{stamp(c['connected_at'])}\n\n"
            f"[#928374]last health check[/]\n{stamp(c['probed_at']) or 'Never.'}\n\n[#928374]problem[/]\n{escape(detail)}")


def context_markup(key: str, state: str | None, checked_at: str | None, cases: bool = True) -> str:
    """A Context source page (FR-MOD-16), as a Connection page: its name and state, what it adds context to, the last
    check and the problem. `state` is "ok", "checking", None (not connected) or the error."""
    title, icon = CONTEXT_SOURCES[key][:2]
    shown = (f"[#6c782e]{ICON['ok']} OK[/]" if state == "ok" else "[#928374]… CHECKING[/]" if state == "checking"
             else f"[#c14a4a]{ICON['broken']} {'BROKEN' if state else 'NOT CONNECTED'}[/]")
    scope = "Threads, People, Organizations and Cases" if cases else "Threads, People and Organizations"
    detail = "None." if state in ("ok", "checking") else state or "It is not set up on the inbox service."
    return (f"[b]{ICON[icon]} {title}[/]  {shown}\nA Context connection: it shows read-only context beside pages and holds"
            f" no Threads.\n\n[#928374]adds context to[/]\n{scope}\n\n"
            f"[#928374]last check[/]\n{stamp(checked_at) or 'Never.'}\n\n[#928374]problem[/]\n{escape(detail)}")


class ContextSourcePage(Page):
    """One Context source (FR-MOD-16): read-only, opened from its rail row."""
    BINDINGS = [Binding("escape", "back", "back")]

    def __init__(self, key):
        super().__init__()
        self.key, self.RAIL, self.TITLE = key, f"context:{key}", f"{ICON[CONTEXT_SOURCES[key][1]]} context connection"

    def compose(self) -> ComposeResult:
        yield Static(id="context")

    def on_mount(self):
        self.refresh_data()
        self.can_focus = True
        self.focus()

    def refresh_data(self):
        app = self.app
        self.query_one("#context").update(context_markup(self.key, app.source_state.get(self.key),
                                                         app.source_checked.get(self.key), "cases" in app.modules))

    def action_back(self):
        self.app.main.back()


class ConnectionPage(Page):
    @property
    def RAIL(self):
        return f"conn:{self.connection_id}"

    BINDINGS = [Binding("escape", "back", "back")]

    def __init__(self, connection_id):
        super().__init__()
        self.connection_id, self.TITLE = connection_id, f"{ICON['connection']} connection"

    def compose(self) -> ComposeResult:
        yield Static(id="conn")

    def on_mount(self):
        self.refresh_data()
        self.can_focus = True
        self.focus()

    def refresh_data(self):
        c = next(c for c in inbox.connections(self.app.db) if c["id"] == self.connection_id)
        self.query_one("#conn").update(connection_markup(c))

    def action_back(self):
        self.app.main.back()




KEY_GROUP = {  # bottom bar order: move · reply · triage · organize · general
    "j": 0, "escape": 0, "u": 0, "r": 1, "a": 1, "i": 1, "ctrl+enter": 1, "ctrl+o": 1, "e": 2, "g": 2, "b": 2, "m": 2,
    "l": 3, "s": 3, "z": 4, "question_mark": 4, "q": 4,
}


@cache
def build_version() -> str:
    """YYYY-MM-DD-HHMM-commit, in local time, from the BUILD file baked in at install (build_hook.py); '' when
    running from source."""
    try:
        stamp, sha = (resources.files("comms_terminal") / "BUILD").read_text().split()
        return datetime.fromtimestamp(int(stamp)).strftime("%Y-%m-%d-%H%M") + "-" + sha
    except (OSError, ValueError):
        return ""


_next_event: dict = {}


def next_event_markup(db) -> str:
    """The bottom bar's Event in progress (time left) and the next one on any day (ADR 0005), read once a minute
    or after a change."""
    now = clock.local()
    key = (id(db), db.execute("PRAGMA database_list").fetchone()[2], db.execute("PRAGMA data_version").fetchone()[0],
           now.strftime("%Y%m%d%H%M"))
    if _next_event.get("key") != key:
        try:
            current, nxt = cal.now_and_next(db, now)
        except Exception:  # noqa: BLE001 - a bad Event must not take the bottom bar down; the Calendar says why
            current = nxt = None
        b, out = PALETTE, []
        short = lambda e: escape(e["title"] if len(e["title"]) <= 24 else e["title"][:23] + "…")  # noqa: E731
        if current:
            left = int((clock.local(current["end"]) - now).total_seconds() // 60)
            out.append(f"[b {b['fg1']}]now[/] {short(current)} [{b['grey1']}]{left} min left[/]")
        if nxt:
            start = clock.local(nxt["start"])
            days = (start.date() - now.date()).days
            when = (f"{start:%H:%M}" if days == 0 else f"tomorrow {start:%H:%M}" if days == 1 else
                    f"{start:%a %H:%M}" if days < 7 else f"{start:%b %-d %H:%M}")
            out.append(f"[{b['grey1']}]next[/] {short(nxt)} [{b['grey1']}]{when}[/]")
        text = f" [{b['grey0']}]·[/] ".join(out)
        _next_event.update(key=key, value=f"[@click=screen.go('calendar')][{b['grey1']}]{ICON['calendar']}[/] {text}[/]"
                           if text else "")
    return _next_event["value"]


class StatusLine(Static):
    """The one bottom bar (#97): mode on the left, then the page's keys grouped by task, then counts and
    Connection health on the right. Keys are clickable. Flat, like the reference vim/tmux bars."""

    def on_mount(self):
        self.screen.bindings_updated_signal.subscribe(self, lambda _: self.refresh_line())
        self.refresh_line()

    def on_unmount(self):
        self.screen.bindings_updated_signal.unsubscribe(self)

    def keys_markup(self) -> list[list[str]]:
        groups: dict[int, list[str]] = {}
        for key, active in self.screen.active_bindings.items():
            bnd = active.binding
            if not bnd.show or not active.enabled:
                continue
            label = bnd.key_display or {"escape": "esc", "question_mark": "?"}.get(key, key)
            item = (f"[@click=app.simulate_key('{key}')][b {PALETTE['blue']}]{escape(label)}[/] "
                    f"[{PALETTE['grey2']}]{escape(bnd.description)}[/][/]")
            if bnd.action in ("react", "refresh_reactions", "app.thread('react')", "app.thread('refresh_reactions')"):
                item = f"[b {PALETTE['blue']}]{escape(label)}[/] [{PALETTE['grey2']}]{escape(bnd.description)}[/]"
            if bnd.action in ("react", "app.thread('react')"):
                groups.setdefault(4, []).insert(0, item)  # entry remains discoverable with the protected general keys
            elif bnd.action in ("refresh_reactions", "app.thread('refresh_reactions')"):
                groups.setdefault(3, []).insert(0, item)  # keep refresh before secondary organize hints when space fits
            else:
                groups.setdefault(KEY_GROUP.get(key, 3), []).append(item)
        return [groups[g] for g in sorted(groups)]

    def refresh_line(self):
        app, main, b = self.app, self.app.main, PALETTE
        if app.respond_target is not None:
            scope = " · whole series" if app.respond_whole_series else ""
            line = (f"[b {b['bg0']} on {b['grey2']}] RESPOND{scope} [/] [b {b['blue']}]y[/] yes · [b {b['blue']}]m[/] maybe · "
                    f"[b {b['blue']}]n[/] no · [b {b['blue']}]esc[/] cancel")
            if line != getattr(self, "shown", None):
                self.shown = line
                self.update(line)
            return
        if app.react_mode:
            line = f"[b {b['bg0']} on {b['grey2']}] REACT [/] [b {b['blue']}]j/k[/] message · [b {b['blue']}]esc[/] exit"
            if line != getattr(self, "shown", None):
                self.shown = line
                self.update(line)
            return
        sec = main.section
        mode = VIEW_NAMES[app.view].upper() if sec.startswith("view:") else (
            f"CASES · {inbox.CASE_VIEWS[app.case_view].upper()}" if sec.startswith("cases:") else
            "CONNECTION" if sec.startswith("conn:") else
            f"CONTEXT · {CONTEXT_SOURCES[sec.split(':')[1]][0].upper()}" if sec.startswith("context:") else
            f"PIPELINE · {sec.split(':')[1].upper()}" if sec.startswith("pipeline:") else sec.upper())
        if sec == "today" and main.list is not None and main.list.KIND and main.list.selectable_rows():
            mode += f" › {main.list.KIND.upper()}"
        if len(main.stack) > 1 and main.page is not None:  # deeper than the rail section: say where
            mode += f" › {main.page.TITLE.split(' ', 1)[-1].upper()}"
        left = f"[b {b['bg0']} on {b['grey2']}] {mode} [/][{b['grey2']}]\ue0bc[/] "
        if app.remote is not None and not app.remote.online:
            left += f"[b {b['bg0']} on {b['red']}] READ-ONLY [/] "
        sep = f" [{b['grey0']}]/[/] "
        counts = inbox.view_counts(app.db)
        parts = [f"[{b['grey1']}]{ICON['TODO']}[/] {counts['Todo']} todo",
                 f"[{b['grey1']}]{ICON['SNOOZED']}[/] {counts['Snoozed']} snoozed"]
        if (soon := next_event_markup(app.db)):
            parts.insert(0, soon)
        if (why := cal.broken(app.db)):
            parts.append(f"[b {b['bg0']} on {b['red']}] {ICON['broken']} Google Calendar broken [/]")
        for c in inbox.connections(app.db):
            # Icon only while healthy; name broken or unsupported Connections in full.
            parts.append(f"[{b['grey1']}]{conn_icon(c)}[/] [{b['green']}]{ICON['ok']}[/]" if health_ok(c) else
                         f"[b {b['bg0']} on {b['red']}] {ICON['broken']} {escape(conn_name(c))}"
                         f"{' writes' if (c['last_error'] or '').startswith(gcal.WRITES_BROKEN) else ''} "
                         f"{'broken' if c['platform'] in PLATFORMS else 'unavailable'} [/]")
        if build_version():
            parts.append(f"[{b['grey1']}]{build_version()}[/]")
        right = sep.join(parts) + " "
        from rich.text import Text
        width = self.size.width or self.app.size.width
        room = width - Text.from_markup(left).cell_len - Text.from_markup(right).cell_len - 2
        groups = self.keys_markup()
        gap = f"  [{b['grey0']}]·[/]  "
        keys = gap.join("   ".join(g) for g in groups)
        while groups and Text.from_markup(keys).cell_len > room:  # too narrow: drop keys from the end of
            target = max((g for g in groups[:-1] if g), key=len, default=None)  # the busiest group, keep general
            if target is None:
                break
            target.pop()
            groups = [g for g in groups if g]
            keys = gap.join("   ".join(g) for g in groups)
        pad = max(1, room + 2 - Text.from_markup(keys).cell_len)
        line = left + keys + " " * pad + right
        if line != getattr(self, "shown", None):  # same text: no redraw
            self.shown = line
            self.update(line)

    def on_resize(self, _):
        self.refresh_line()



class CaseCard(Vertical):
    """A Thread inside a Case, like a synced Slack thread on a Linear issue: its messages stay together in
    one card, the card sits in the Case's activity right after the Thread was added, and a reply goes in it."""

    def __init__(self, thread_id: int, index: int):
        super().__init__(classes="card")
        self.thread_id, self.index, self.order = thread_id, index, ()

    def compose(self) -> ComposeResult:
        yield MessageText(classes="cardbody")
        yield Vertical(classes="msgs")
        yield ReplyBox(self.thread_id)

    def show(self, v, expanded: bool, selected: bool):
        t, msgs = v["thread"], v["messages"]
        expanded |= self.query_one(ReplyBox).has_class("open")
        self.thread = t
        plat = v["channel"]["platform"]
        self.border_title = f"{ICON[PLATFORMS[plat].icon]} [b]{escape(t.title)}[/] [#928374]· {escape(v['where'])}[/]"
        self.border_subtitle = status_markup(t)
        msgs_box = self.query_one(".msgs")
        if expanded:
            body = ""
            show_messages(msgs_box, message_widgets(
                v, self.app.message_state(t.id), self.app.raw, reactions=self.app.reaction_view(v),
                selected=self.app.react_target if selected else None))
        else:  # folded with enter
            msgs_box.remove_children()
            last = msgs[-1]["at"] if msgs else None
            body = (f"[#928374]{len(msgs)} message{'s' * (len(msgs) != 1)} · last {ago(last)} · "
                    f"[/][@click=app.case_toggle({self.index!r})][#928374 underline]show[/][/]")
        self.query_one(".cardbody").update(body)
        self.query_one(".cardbody").display = bool(body)
        box = self.query_one(ReplyBox)
        box.set_view(v)
        box.display = expanded
        self.set_class(selected, "sel")

    def on_click(self, _):
        page = self.app.main.page
        if isinstance(page, CasePage):
            page.select(self.index)


class DescriptionBox(Vertical):
    """A Case's description, always shown in its box: click or d edits in place, ctrl+enter saves, esc cancels."""
    BINDINGS = [Binding("ctrl+enter", "save", "save", key_display="ctrl+enter"),
                Binding("ctrl+s", "save", show=False), Binding("escape", "cancel", "cancel")]

    def __init__(self):
        super().__init__(classes="descbox composer")
        self.text = ""

    def compose(self) -> ComposeResult:
        yield Static(classes="idle")
        yield PagedTextArea(classes="desctext")
        yield Static("[#928374]ctrl+enter save · esc cancel[/]", classes="replyhint")

    def show(self, text):
        self.text = text
        if not self.has_class("open"):
            self.query_one(".idle").update(
                f"[#654735]{escape(text)}[/]" if text else
                "[#928374]Add a description: what this Case is about, who is involved, what done looks like.  "
                "[#a89984]d edit[/][/]")

    def on_click(self, event):
        if not self.has_class("open"):
            event.stop()
            self.open()

    def open(self):
        self.query_one(TextArea).text = self.text
        self.add_class("open")
        self.query_one(TextArea).focus()

    def action_save(self):
        page = self.app.main.page
        old, new = self.text, self.query_one(TextArea).text.strip()
        self.remove_class("open")
        if new != old:
            inbox.set_case_description(self.app.db, page.case_id, new)
            self.app.offer_undo("Description saved.")
        page.after_change()

    def action_cancel(self):
        self.remove_class("open")
        self.show(self.text)
        self.app.main.focus_list()


class CasePage(Page, ThreadActions):
    """A Case laid out like a Linear issue: title, one activity timeline (Case events, each Thread card
    after its "Added" line), and properties on the right. j/k select a Thread card; Thread keys act on it."""
    MODULE = "cases"

    @property
    def RAIL(self):
        return f"cases:{self.app.case_view}"

    can_focus = True
    BINDINGS = [
        Binding("escape", "back", "back"),
        Binding("j", "down", "move", key_display="j/k"), Binding("k", "up", show=False),
        Binding("down", "down", show=False), Binding("up", "up", show=False),
        Binding("enter", "toggle", show=False), *THREAD_KEYS, Binding("d", "describe", "description"),
        Binding("space", "scroll(1)", show=False), Binding("pagedown", "scroll(1)", show=False),
        Binding("pageup", "scroll(-1)", show=False),
    ]

    def __init__(self, case_id: int, title: str = ""):
        super().__init__()
        self.case_id, self.TITLE = case_id, f"{ICON['case']} case"
        self.sel, self.toggled, self.views = 0, set(), []

    def compose(self) -> ComposeResult:
        with Horizontal(classes="caseview"):
            with TextScroll(classes="activity", can_focus=False):
                yield Static(classes="casehead")
                yield Static("[b]Description[/]", classes="sectionhead")
                yield DescriptionBox()
                yield Static("[b]Activity[/]", classes="activityhead")
                yield Vertical(classes="cards")
            with TextScroll(classes="props", can_focus=False):
                yield Static(classes="caseprops")
                yield from context_sections()

    def on_mount(self):
        self.refresh_data()
        self.app.schedule_reaction_snapshot(self.current_thread_id())

    def focus_first(self):
        self.focus()

    def check_action(self, action, parameters):
        return self.has_focus if action in ("down", "up") else super().check_action(action, parameters)

    def refresh_data(self):
        db = self.app.db
        keep = self.current_thread_id()
        keep = inbox.get_thread(db, keep).id if keep is not None else None
        self.toggled = {inbox.get_thread(db, tid).id for tid in self.toggled}
        case = db.execute("SELECT title, description, created_at FROM cases WHERE id = ?", (self.case_id,)).fetchone()
        self.description = case["description"]
        # One timeline: each card follows the line that last added its Thread; a Thread with no such line
        # (it joined before the audit log) sits by when it started.
        feed = inbox.case_feed(db, self.case_id)
        at = lambda iso: datetime.fromisoformat(iso).astimezone() if iso else datetime.min.astimezone()  # noqa: E731
        added = {e["thread_id"]: (at(e["at"]), i, 1) for i, e in enumerate(feed) if e["kind"] == "added"}
        card_order = lambda v: added.get(v["thread"].id) or (  # noqa: E731
            at(v["messages"][0]["at"] if v["messages"] else None), -1, 1)
        self.views = sorted((inbox.thread_view(db, t.id, self.app.files) for t in inbox.case_threads(db, self.case_id)),
                            key=card_order)
        threads = [v["thread"] for v in self.views]
        ids = [t.id for t in threads]
        self.sel = ids.index(keep) if keep in ids else max(0, min(self.sel, len(self.views) - 1))
        status = inbox.rollup([t.status_detail for t in threads])  # rolled up from its Threads (#120)
        icon_name, color = VIEW_ICON[status]
        self.query_one(".casehead").update(
            f"[b #45707a]{escape(case['title'])}[/]\n[{color}]{ICON[icon_name]} {status}[/]"
            f"[#928374] · {len(threads)} thread{'s' * (len(threads) != 1)}[/]")
        self.query_one(DescriptionBox).show(self.description)
        self.query_one(".caseprops").update(self.props_markup())
        load_context(self, *thread_addresses(self.views))
        cards = self.query_one(".cards")
        lines = list(cards.query(".feedline"))
        for _ in range(len(feed) - len(lines)):  # the feed is append-only, so lines only grow
            lines.append(Static(classes="feedline"))
            cards.mount(lines[-1])
        for i, (line, e) in enumerate(zip(lines, feed)):
            line.update(case_feed_markup(e))
            line.order = (at(e["at"]), i, 0)
        if [c.thread_id for c in self.live_cards()] != [t.id for t in threads]:
            old, retained = self.live_cards(), []
            for i, t in enumerate(threads):
                matches = [c for c in old if inbox.get_thread(db, c.thread_id).id == t.id]
                if matches:
                    card = max(matches, key=lambda c: (c.query_one(ReplyBox).has_focus_within,
                                                       c.query_one(ReplyBox).has_class("open")))
                    card.thread_id, card.index = t.id, i
                    retained.append(card)
                else:
                    card = CaseCard(t.id, i)
                    cards.mount(card)
                card.order = card_order(self.views[i])
            for card in old:
                if card not in retained:
                    card.query_one(ReplyBox).keep_draft()
                    card.thread_id = None  # removal finishes later; paint and the next refresh skip it
                    card.remove()
            cards.sort_children(key=lambda c: c.order)
            self.call_after_refresh(self.paint)
        else:
            for card, v in zip(self.live_cards(), self.views):
                card.order = card_order(v)
            cards.sort_children(key=lambda c: c.order)
            self.paint()

    def expanded(self, v) -> bool:
        return v["thread"].id not in self.toggled  # every Thread shows; enter folds one to a line

    def live_cards(self) -> list:
        """Cards for the Case's Threads, in order; a card being removed has no Thread."""
        return sorted((c for c in self.query(CaseCard) if c.thread_id is not None), key=lambda c: c.index)

    def paint(self):
        for card, v in zip(self.live_cards(), self.views):
            card.show(v, self.expanded(v), card.index == self.sel)

    def props_markup(self) -> str:
        head = lambda icon, text: f"[#928374]{ICON[icon]} {text}[/]"  # noqa: E731
        counts = {}
        for v in self.views:
            name = next(n for n in VIEW_NAMES if v["thread"].status_detail in inbox.VIEWS[n])
            counts[name] = counts.get(name, 0) + 1
        status = "\n".join(f"[{VIEW_ICON[n][1]}]{ICON[VIEW_ICON[n][0]]}[/] {k} {n.lower()}" for n, k in counts.items())
        people = {v["person"]["id"]: v["person"]["name"] for v in self.views if v["person"]}
        orgs = sorted({o for v in self.views if v["person"] for o in v["person"]["organizations"]})
        where = sorted({v["where"] for v in self.views})
        return "\n".join([
            head("status", "status"), status or "[#928374]none[/]", "",
            head("people", "people"), *[f"[@click=app.open_person({pid!r})][underline]{escape(n)}[/][/]"
                                        for pid, n in people.items()], "",
            head("organizations", "organizations"),
            ", ".join(f"[@click=app.open_org('{o}')][underline]{escape(o)}[/][/]" for o in orgs) or "[#928374]none[/]", "",
            head("channels", "channels"), *[escape(w) for w in where]])

    def current_thread_id(self):
        return self.views[self.sel]["thread"].id if self.views else None

    def after_change(self):
        self.refresh_data()
        self.app.main.refresh_chrome()
        self.focus()

    def select(self, i):
        if not self.views:
            return
        before = self.current_thread_id()
        self.sel = max(0, min(i, len(self.views) - 1))
        if self.current_thread_id() != before:
            if self.app.respond_target is not None:
                self.app.respond_target, self.app.respond_whole_series = None, False
                self.app.main.query_one(StatusLine).refresh_line()
            self.app.reaction_owner_changed(self.current_thread_id())
            self.app.schedule_reaction_snapshot(self.current_thread_id())
        self.paint()
        cards = self.live_cards()
        if self.sel < len(cards):
            self.query_one(".activity").scroll_to_widget(cards[self.sel], animate=False)

    def action_down(self):
        self.select(self.sel + 1)

    def action_up(self):
        self.select(self.sel - 1)

    def action_toggle(self):
        tid = self.current_thread_id()
        if tid is not None:
            self.toggled ^= {tid}
            self.paint()
            if tid not in self.toggled:
                self.app.schedule_reaction_snapshot(tid, force=True)

    def action_reply(self, mode="all"):
        if not self.views:
            return
        v = self.views[self.sel]
        if not self.expanded(v):
            self.toggled ^= {v["thread"].id}
            self.paint()
        self.live_cards()[self.sel].query_one(ReplyBox).open(v, mode)

    def action_link(self):
        link = self.views and native_link(self.views[self.sel])
        self.app.notify(f"[link='{render.target(link)}']{escape(link)}[/link]" if link else "No link for this thread.")

    def action_scroll(self, direction):
        a = self.query_one(".activity")
        a.scroll_page_down() if direction > 0 else a.scroll_page_up()

    def action_back(self):
        self.app.main.back()

    def action_describe(self):
        self.query_one(DescriptionBox).open()


# --- Sequences: the Tasks and Sequences pages, enrolling, the Sequence section --------------------
# (.agents/prd/2026-10-16-sequencing.md; layout from the accepted storybook/native/sequencing.py mocks)

KIND_LABEL = {"email": "Email", "call": "Call", "linkedin": "LinkedIn", "letter": "Letter", "action": "Action", "if": "If"}
FINISH_REASONS = [("GOAL_MET", "Goal met · what it was for happened; its On completion runs"),
                  ("NOT_RIGHT_NOW", "Not Right Now · they want to come back to it later; its On completion runs"),
                  ("LOST", "Lost · they said no; its On completion runs"),
                  ("CANCELED", "Canceled · you stopped it; no On completion, enrolling again is allowed"),
                  ("UNSUBSCRIBED", "Unsubscribed · they asked to stop; ends every Sequence for them")]


def props_head(icon_name: str, text: str) -> str:
    return f"[#928374]{ICON[icon_name]} {text}[/]"


def sequence_section(db, person_id: int, keys: bool = True) -> str:
    """One block per Enrollment, live first: state, day, the next Task, and the Tasks timeline (FR-SEQ-19); none
    while Sequences is off (ADR 0017)."""
    if "sequences" not in inbox.modules_on(db):
        return ""
    blocks = []
    for e in sequences.enrollments(db, person_id):
        if e["state"] == "FINISHED":
            blocks.append(f"[#928374]{escape(e['sequence'])} · Finished: {e['reason'].title()}[/]")
            continue
        lines = [f"[b]{escape(e['sequence'])}[/] · [#928374]{e['state'].title()} · Day {e['day']} of {e['days']}[/]"]
        if e["state"] == "PAUSED":
            why = "they called" if e["pause_reason"] == "call" else "they replied"
            lines.append(f"[#928374]{ICON['pause']} paused: {why} {stamp(e['paused_at'])}[/]")
        for x in e["timeline"]:
            label = f"Day {x['day']:<2} {KIND_LABEL[x['step']['kind']]}"
            if x["state"] in ("done", "skipped"):
                lines.append(f"[#6c782e]{ICON['done']}[/] {label} · {x['state']}")
            elif x["state"] == "due":
                lines.append(f"[#c35e0a]▸[/] {label} · [#928374]{'next, due when resumed' if e['state'] == 'PAUSED' else 'due'}[/]")
            else:
                lines.append(f"[#928374]· {label}[/]")
        blocks.append("\n".join(lines))
    if not blocks:
        return ""
    tail = "\n\n[#928374]r resume · f finish · s enroll[/]" if keys else ""
    return f"{props_head('sequence', 'sequence')}\n" + "\n\n".join(blocks) + tail


def enroll_person(app, person_id: int, name: str):
    """Pick a Sequence for one Person (FR-SEQ-6); refusals say why."""
    live = {e["sequence_id"]: e["state"] for e in sequences.enrollments(app.db, person_id) if e["state"] != "FINISHED"}
    active = [q for q in sequences.sequences(app.db) if not q["archived_at"]]
    if not active:
        app.notify("No Sequences yet: make one under Sequences (n).", severity="warning")
        return
    options = [(str(q["id"]), f"[#928374]{escape(q['name'])} · already in it, {live[q['id']].title()}[/]" if q["id"] in live
                else f"{escape(q['name'])} · {q['steps']} Steps" + (f"\n[#928374]{escape(q['description'])}[/]" if q["description"] else ""))
               for q in active]
    names = {str(q["id"]): q["name"] for q in active}

    picked = {}

    def enroll(sid, start=None):
        try:
            org = picked.get("org")
            if org == "sole":
                org = inbox.create_sole_proprietorship(app.db, person_id)
            eid = sequences.enroll(app.db, person_id, sid, start=start, organization_id=org,
                                   identity_id=picked.get("identity"))
        except sequences.Refused as e:
            app.notify(f"Not enrolled: {e}", severity="error")
            return
        app.offer_undo(f"Enrolled {name} in {names[sid]}: the first Task is due {sequences.first_due(app.db, eid)},"
                       " under Tasks.")
        app.main.refresh_all()

    def chosen(sid):
        if sid is None:
            return

        def typed(text):
            if text is None:
                return
            start = sequences.parse_start(text, clock.now())
            if start is None:
                app.notify(f"Not enrolled: {text!r} is neither a date (2026-12-01) nor a number of days.",
                           severity="error")
                return
            enroll(sid, start)

        def when(choice):
            if choice == "today":
                enroll(sid)
            elif choice == "later":
                app.push_screen(Ask("Start on", "2026-12-01, or a number of days from today"), typed)
        def start():
            app.push_screen(Pick(f"Start {names[sid]}", [("today", "Start today"), ("later", "Start later…")],
                                 "Start later holds the first Task until that day."), when)

        def address(identity):
            if identity is None:
                return
            picked["identity"] = identity
            start()

        def organization(org):
            if org is None:
                return
            picked["org"] = None if org == "none" else "sole" if org == "sole" else org
            addresses = sequences.address_choices(app.db, person_id, picked["org"] if picked["org"] not in (None, "sole") else None)
            if len(addresses) < 2:
                return start()
            app.push_screen(Pick(f"Send to which address? · {name}", [(str(a["id"]), escape(a["value"])) for a in addresses],
                                 "Its emails go here. First: the one at its Organization, else the one added last."),
                            address)
        orgs = [(str(o["id"]), escape(o["name"])) for o in sequences.organization_choices(app.db, person_id)]
        app.push_screen(Pick(f"For which Organization? · {name}", orgs + [("sole", f"New sole proprietorship: {escape(name)}")]
                             + ([] if orgs else [("none", "[#928374]None for now[/]")]),
                             "Its Actions set this Organization's Stage. First: the one their latest message came from."),
                        organization)
    app.push_screen(Pick(f"Enroll {name}", options, "Every active Sequence. One live Enrollment per Person per Sequence."),
                    chosen)


def pick_enrollment(app, person_id: int, states: tuple, then):
    """`then(enrollment)` for the Person's one live Enrollment in `states`, or the one Jeremy picks."""
    live = [e for e in sequences.enrollments(app.db, person_id) if e["state"] in states]
    if not live:
        app.notify("No " + (" or ".join(s.title() for s in states)) + " Enrollment here.", severity="warning")
    elif len(live) == 1:
        then(live[0])
    else:
        app.push_screen(Pick("Which Enrollment?", [(str(e["id"]), f"{escape(e['sequence'])} · {e['state'].title()}") for e in live]),
                        lambda eid: eid and then(next(e for e in live if str(e["id"]) == eid)))


def pick_task(app, person_id: int, choice: int):
    """1 or 2 on a Person page: answer their If that asks Jeremy (FR-SEQ-31)."""
    asks = [t for t in sequences.tasks_due(app.db) if t["person_id"] == person_id and t["kind"] == "if"
            and t["condition"] == "jeremy_picks"]
    if not asks:
        app.notify("Nothing is waiting for your pick here.", severity="warning")
        return
    t = asks[0]
    undo = sequences.pick(app.db, t["id"], choice)
    app.offer_undo(f"{t['person']}: {t['subject']} → {t['true_label'] if choice else t['false_label']}.")
    app.main.refresh_all()


def resume_enrollment(app, person_id: int):
    def go(e):
        sequences.resume(app.db, e["id"])
        app.notify(f"Resumed {e['sequence']}: each Task keeps its due date.")
        app.main.refresh_all()
    pick_enrollment(app, person_id, ("PAUSED",), go)


def finish_enrollment(app, person_id: int):
    def reason(e):
        def go(why):
            if why is None:
                return
            try:
                undo = sequences.finish(app.db, e["id"], why)
            except sequences.Refused as x:
                app.notify(f"Not finished: {x}", severity="error")
                return
            runs = " Its On completion ran." if why in sequences.FINISHING_REASONS else ""
            app.offer_undo(f"Finished {e['sequence']}: {sequences.REASON_LABEL[why]}.{runs} Its unsent Task Drafts are gone.")
            app.main.refresh_all()
        options = FINISH_REASONS if e["reason"] is None else [r for r in FINISH_REASONS if r[0] in ("CANCELED", "UNSUBSCRIBED")]
        app.push_screen(Pick(f"Finish {e['sequence']}", options), go)
    pick_enrollment(app, person_id, ("ACTIVE", "PAUSED", "FINISHING"), reason)


def task_props(t: dict) -> str:
    nxt = "last Step" if t["position"] >= t["steps"] else f"Step {t['position'] + 1}"
    return (f"{props_head('tasks', 'task')}\nDay {t['day']} · {KIND_LABEL[t['kind']]}\n[#928374]Step {t['position']} of {t['steps']}[/]\n\n"
            f"{props_head('sequence', 'enrollment')}\nActive · Day {t['day']}\n[#928374]{escape(t['sequence'])}[/]\n\n"
            f"{props_head('wait', 'next')}\n{nxt}\n\n"
            f"{props_head('person', 'person')}\n[@click=app.open_person({t['person_id']!r})][b underline]{escape(t['person'])}[/][/]\n\n"
            f"{props_head('organizations', 'organization')}\n{escape(t['organization']) if t['organization'] else '[#928374]none[/]'}")


def task_markdown(db, t: dict) -> str:
    """One Task for a terminal agent: what to do, for whom, with the Person's addresses."""
    fill_values = sequences.person_fill(db, t["person_id"])
    body, _ = sequences.fill(t["body"], fill_values)
    ids = [r[0] for r in db.execute("SELECT value FROM identities WHERE person_id = ? ORDER BY kind, id", (t["person_id"],))]
    lines = [f"# {KIND_LABEL[t['kind']]} Task · Day {t['day']} of {t['sequence']}", "",
             f"- Person: {t['person']} ({', '.join(ids)})", f"- Organization: {t['organization'] or 'none'}",
             f"- Due: {t['group']}" + (f" · sends {t['send_at']}" if t.get("send_at") else ""), f"- Task id: {t['id']}"]
    if t["flag"]:
        lines.append(f"- Flag: {t['flag']}")
    if t["draft_id"]:
        lines.append(f"- Draft: {t['draft_id']} (`comms-terminal draft {t['draft_id']}`)")
    lines += ["", body]
    if t["kind"] == "call" and t["voicemail"]:
        lines += ["", "Voicemail:", sequences.fill(t["voicemail"], fill_values)[0]]
    return "\n".join(lines) + "\n"


def task_pane_markup(db, t: dict) -> list[str]:
    """The Task pane's body (FR-SEQ-16) as Console markup, one block per Static: what to do for this kind of Task."""
    values = sequences.person_fill(db, t["person_id"])
    text = lambda s: escape(sequences.fill(s or "", values)[0])  # noqa: E731
    phone = db.execute("SELECT value FROM identities WHERE person_id = ? AND kind = 'phone' ORDER BY id LIMIT 1",
                       (t["person_id"],)).fetchone()
    out = []
    if t["kind"] == "call":
        out.append(f"[b]{escape(phone[0]) if phone else '[#c14a4a]no phone[/]'}[/]   "
                   f"[#928374]{ICON['call']} dial in Quo · the call appears in their Thread[/]")
        out.append(f"\n[#928374]{ICON['summary']} script[/]\n{text(t['body']) or '[#928374]none[/]'}")
        if t["voicemail"]:
            out.append(f"\n[#928374]{ICON['summary']} voicemail[/]\n{text(t['voicemail'])}")
    elif t["kind"] == "linkedin":
        out.append(f"[b]{(t['linkedin_move'] or 'connect').title()}[/]   [#928374]{ICON['linkedin']} on their LinkedIn profile[/]")
        out.append(f"\n[#928374]{ICON['summary']} note[/]\n{text(t['body']) or '[#928374]none[/]'}")
        out.append("\n[#928374]LinkedIn replies do not reach Inbox. If they reply there, pause on their Person page.[/]")
    elif t["kind"] == "letter":
        out.append(f"[#928374]{ICON['letter']} letter[/]\n{text(t['body'])}")
    elif t["kind"] == "if":
        out.append(f"[b]{escape(t['subject'] or 'You pick')}[/]")
        out.append(f"\n[b #45707a]1[/] {escape(t['true_label'])}    [b #45707a]2[/] {escape(t['false_label'])}")
        if t["body"]:
            out.append(f"\n[#928374]{ICON['summary']} note[/]\n{text(t['body'])}")
    elif t["kind"] == "action" and t["action_kind"] != "enroll":
        out.append(f"[b]{escape(sequences.ACTION_LABEL[t['action_kind']])}[/]")
        if t["flag"]:
            out.append(f"[#c14a4a]{ICON['warn']} Waiting for you: {escape(t['flag'])}. e marks it done, x skips.[/]")
    elif t["action_kind"] == "enroll":
        out.append(f"[b]Enroll in {escape(t['enroll_sequence'] or 'no Sequence')}[/]")
        if t["flag"]:
            out.append(f"[#c14a4a]{ICON['warn']} Waiting for you: {escape(t['flag'])}. e enrolls them anyway, x skips.[/]")
        if t["body"]:
            out.append(f"\n[#928374]{ICON['summary']} note[/]\n{text(t['body'])}")
    elif t["flag"] == "reply target skipped":
        out.append(f"[#c14a4a]{ICON['warn']} Reply target skipped[/]")
        out.append("[#c14a4a]This Task replies in an earlier email's Thread, but that email was skipped. "
                   "Choose: n start a new Thread, or x skip this Task.[/]")
        out.append(f"\n[#928374]{ICON['summary']} text[/]\n{text(t['body'])}")
    elif t["flag"] == "reply Draft already there":
        out.append(f"[#c14a4a]{ICON['warn']} The Thread already has a reply Draft[/]")
        out.append("[#928374]It was left as it is. Open the Thread (enter) to send it, or x skip this Task.[/]")
        out.append(f"\n[#928374]{ICON['summary']} this Step's text[/]\n{text(t['body'])}")
    elif t["thread_id"] or t["draft_id"]:
        out.append(f"[#928374]{ICON['reply']} reply in the Thread · enter opens its reply box to edit and send[/]")
        out.append(f"\n{text(t['body'])}")
    else:
        out.append(f"[#c14a4a]{ICON['warn']} {escape(t['flag'] or 'No Draft yet')}[/]")
    return out


def task_hint(t: dict) -> str:
    if t["kind"] == "email":
        return "n new Thread · x skip · p person" if t["flag"] == "reply target skipped" else "enter open Thread · x skip · p person"
    if t["kind"] == "if":
        return f"1 {t['true_label']} · 2 {t['false_label']} · x skip · p person"
    if t["action_kind"] == "enroll":
        return "e enroll · next · x skip · next · p person"
    return "e done · next · x skip · next · p person · y copy for agent"


class TaskPane(Horizontal):
    """A non-email Task, or an email Task waiting for Jeremy, laid out like the Thread pane (FR-SEQ-16)."""

    def __init__(self, task: dict):
        super().__init__(classes="threadview")
        self.item = task

    def compose(self):
        t = self.item
        with Vertical(classes="convo"):
            with TextScroll(classes="timeline", can_focus=True):
                yield Static(classes="thead")
                for markup in task_pane_markup(self.app.db, t):
                    yield Static(markup)
            yield Static(self.hint(), classes="replyhint")
        with TextScroll(classes="props", can_focus=False):
            yield Static(classes="detailtext")
            yield from context_sections()

    def hint(self):
        return task_hint(self.item)

    def on_mount(self):
        self.paint()
        emails = [r[0] for r in self.app.db.execute("SELECT value FROM identities WHERE person_id = ? AND kind = 'email'",
                                                    (self.item["person_id"],))]
        load_context(self, emails, inbox.person_organizations(self.app.db, self.item["person_id"]))

    def on_resize(self, event):
        narrow = event.size.width < 84
        if narrow != self.has_class("narrow"):
            self.set_class(narrow, "narrow")
            self.paint()

    def paint(self):
        t = self.item
        head = f"[b #45707a]Day {t['day']} · {KIND_LABEL[t['kind']]} · {escape(t['person'])}[/]"
        if self.has_class("narrow"):
            head += f"\n[#928374]{escape(t['organization'] or 'no organization')} · {escape(t['sequence'])}[/]"
        self.query_one(".thead").update(head + "\n")
        self.query_one(".detailtext").update(task_props(t))


class TaskDraftView(DraftView):
    """An email Task's new-Thread Draft: the real Draft editor, with the Task's notice and properties."""

    def __init__(self, draft, task):
        super().__init__(draft)
        self.item = task

    def on_mount(self):
        problem = sequences.send_problem(self.app.db, self.draft)
        if problem:
            self.query_one(".timeline").mount(Static(escape(problem), classes="draftnotice error"), after=self.query_one(".thead"))
        self.query_one(".props").mount(*context_sections())
        emails = [r[0] for r in self.app.db.execute("SELECT value FROM identities WHERE person_id = ? AND kind = 'email'",
                                                    (self.item["person_id"],))]
        load_context(self, emails, inbox.person_organizations(self.app.db, self.item["person_id"]))

    def paint(self):
        super().paint()
        if not self.query(".detailtext"):
            return
        detail = self.query_one(".detailtext")
        rest = str(detail.content).split("\n\n", 1)[-1]
        detail.update(task_props(self.item) + "\n\n" + rest)


class TasksPage(Page):
    """Due Tasks (FR-SEQ-15): Overdue, Due today, Later today; the selected one in the side pane."""
    MODULE = "sequences"
    TITLE = f"{ICON['tasks']} tasks · due"
    RAIL = "tasks"
    KIND = "tasks"

    def selectable_rows(self):
        return [i for i, t in enumerate(self.items) if t]
    SIDE = f"{ICON['tasks']} task"
    BINDINGS = [Binding("j", "down", "move", key_display="j/k"), Binding("k", "up", show=False),
                Binding("e", "done", "done · next"), Binding("x", "skip", "skip · next"),
                Binding("n", "new_thread", show=False), Binding("slash", "filter", "filter", key_display="/"),
                Binding("p", "person", "person"), Binding("y", "copy", "copy for agent"),
                Binding("1", "pick(1)", "first path", show=False), Binding("2", "pick(0)", "second path", show=False)]

    def __init__(self):
        super().__init__()
        self.items, self.filter = [], None  # filter: a kind, or ("sequence", id)

    def compose(self):
        yield ClickTable(id="table", cursor_type="row", show_header=False)
        yield Static(id="below")

    def on_mount(self):
        self.refresh_data()

    def on_resize(self, _):
        self.call_after_refresh(self.refresh_data)

    today = False  # Today's tasks pane: due Tasks only; the Tasks page adds scheduled email Tasks (decision #146)

    def tasks(self):
        # an email Task stays a Task until its Draft is sent (decisions #145, #146)
        ts = sequences.tasks_due(self.app.db, scheduled=not self.today)
        if isinstance(self.filter, str):
            ts = [t for t in ts if t["kind"] == self.filter]
        elif self.filter:
            ts = [t for t in ts if t["sequence_id"] == self.filter[1]]
        return ts

    def refresh_data(self, select_id=None):
        if not self.query(DataTable) or not self.on_screen:
            return
        table = self.query_one(DataTable)
        keep = select_id or (self.selected() or {}).get("id")
        width = self.size.width
        narrow = width < 50
        tasks = self.tasks()
        shown = repr((width, tasks))
        rebuild = shown != getattr(self, "_shown", None)  # the same Tasks: no rebuild, no jump (ADR 0012)
        add = table.add_row if rebuild else (lambda *cells: None)
        if rebuild:
            self._shown = shown
            table.clear(columns=True)
            table.add_columns("", "Person", "Task", "Sequence", "When")
        self.items, group = [], None
        for t in tasks:
            if t["group"] != group:
                group = t["group"]
                self.items.append(None)
                add("", f"[b #7c6f64]{group.upper()}[/]", "", "", "")
            mark = f"[#c14a4a]{ICON['warn']}[/] " if t["flag"] else ""
            name = t["person"][:max(4, width - 8 - 2 * bool(t["flag"]))]
            room = max(4, width - 40)
            seq = t["sequence"] if len(t["sequence"]) <= room else t["sequence"][:room - 1] + "…"
            when = (f"{t['age']}d" if t["group"] == "overdue" else
                    datetime.fromisoformat(t["due_at"]).astimezone(sequences.LOCAL).strftime("%H:%M") if t["group"] == "later today" else
                    f"{ICON['time']} " + datetime.fromisoformat(t["send_at"]).astimezone(sequences.LOCAL).strftime("%a %H:%M")
                    if t["group"] == "scheduled" else "")
            self.items.append(t)
            add(f"[#654735]{ICON[t['kind']]}[/]", mark + f"[b]{escape(name)}[/]",
                          "" if narrow else f"Day {t['day']}", "" if narrow else f"[#928374]{escape(seq)}[/]",
                          "" if narrow else f"[{'#c14a4a' if t['group'] == 'overdue' else '#928374'}]{when}[/]")
        if not self.items:
            add("", "[#928374]All caught up: no Tasks due. Tasks come due from Enrollments; enroll People from People (s).[/]",
                          "", "", "")
        table.show_cursor = bool(self.items)
        ids = [t and t["id"] for t in self.items]
        row = ids.index(keep) if keep is not None and keep in ids else next((i for i, t in enumerate(self.items) if t), 0)
        if rebuild or table.cursor_row != row:
            table.move_cursor(row=row)
        label = {None: "due"} | {k: KIND_LABEL[k].lower() for k in KIND_LABEL}
        self.TITLE = f"{ICON['tasks']} tasks · " + (label.get(self.filter) if not isinstance(self.filter, tuple) else
                                                     escape(sequences.get_sequence(self.app.db, self.filter[1])["name"]))
        if self.host is None:
            self.app.main.query_one("#main").border_title = pill(self.TITLE, "blue")
        count = sum(1 for t in self.items if t and t["group"] != "scheduled")
        later = sum(1 for t in self.items if t and t["group"] == "scheduled")
        below = f"{count} due" + (f" · {later} scheduled" if later else "")
        self.query_one("#below").update(f"[#928374]{below} · / filters by kind or Sequence[/]" if count or later else "")
        if self.host is not None:
            self.host.list_changed(self)
        if self.active:
            self.show_selected()
        self.app.main.refresh_chrome()

    def selected(self):
        if not self.items or not self.query(DataTable):
            return None
        return self.items[min(self.query_one(DataTable).cursor_row, len(self.items) - 1)]

    replying = None  # the Task whose Reply Draft shows here as its Thread, with the Composer open (decision #144)

    def show_selected(self):
        t = self.selected()
        reply = bool(t) and t["id"] == self.replying
        showing = f"task:{t['id']}:{t['draft_id']}:{t['flag']}:{reply}" if t else "task:none"
        view = self.app.main.draft_view
        if self.app.main.showing == showing:
            if view and t and view.draft_id == t["draft_id"]:  # follow a newer stored copy, as the Drafts list does
                view.refresh_data(inbox.get_draft(self.app.db, t["draft_id"]))
            return
        if view and not view.save(refresh=False):
            return
        self.app.main.showing = showing
        pane = self.app.main.query_one("#thread")
        pane.remove_children()
        if t is None:
            pane.mount(Static("[#928374]No Task selected.[/]", classes="threadempty"))
            return
        draft = inbox.get_draft(self.app.db, t["draft_id"]) if t["draft_id"] else None
        if draft and draft["thread_id"] is None:
            self.app.selected_draft = draft["id"]
            pane.mount(TaskDraftView(draft, t))
        elif reply and draft:
            tv = ThreadView(draft["thread_id"])
            tv.reply_on_mount = True
            pane.mount(tv)
        else:
            pane.mount(TaskPane(t))

    def on_data_table_row_highlighted(self, event):
        event.stop()
        row = event.cursor_row
        if row != self.query_one(DataTable).cursor_row:  # stale: a rebuild's clear() highlights row 0 after its move_cursor (FR-T11)
            return
        if 0 <= row < len(self.items) and self.items[row] is None:  # a group header: step onto its first Task
            prev = getattr(self, "last_row", 0)
            target = row + 1 if row >= prev or row == 0 else row - 1
            if 0 <= target < len(self.items) and self.items[target] is not None:
                self.query_one(DataTable).move_cursor(row=target)
                return
        self.last_row = row
        if self.active:
            self.show_selected()

    def on_data_table_row_selected(self, event):
        event.stop()
        t = self.selected()
        if not t:
            return
        draft = inbox.get_draft(self.app.db, t["draft_id"]) if t["draft_id"] else None
        if draft and draft["thread_id"]:  # in place, as the Drafts page shows a Reply Draft (FR-UD-6)
            self.replying = t["id"]
            self.show_selected()
        elif draft:
            view = self.app.main.draft_view
            if view is not None and view.query(DraftConnection):
                view.query_one(DraftConnection).focus()

    def after_change(self):
        self.refresh_data()

    def _next_after(self, t):
        ids = [x["id"] for x in self.items if x]
        i = ids.index(t["id"])
        return (ids[i + 1:] or ids[:i][-1:] or [None])[0]

    def action_down(self):
        self.query_one(DataTable).action_cursor_down()

    def action_up(self):
        self.query_one(DataTable).action_cursor_up()

    def action_done(self):
        t = self.selected()
        if not t:
            return
        if t["kind"] == "email":
            self.app.notify("An email Task is done when its Draft sends: ctrl+enter in the Draft, or enter to open its Thread.")
            return
        if t["kind"] == "if":
            self.app.notify(f"Pick a path: 1 {t['true_label']} · 2 {t['false_label']}.")
            return
        nxt = self._next_after(t)
        try:
            sequences.complete_task(self.app.db, t["id"])
        except sequences.Refused as e:
            self.app.notify(f"Not enrolled: {e}", severity="error")
            return
        done = f"Enrolled {t['person']} in {t['enroll_sequence']}." if t["action_kind"] == "enroll" else \
            f"Done: {t['person']}, Day {t['day']} {KIND_LABEL[t['kind']]}."
        self.app.notify(done)  # a done Task is not undone (D-3)
        self.refresh_data(select_id=nxt)

    def action_pick(self, choice):
        """1 or 2 on an If that asks Jeremy (FR-SEQ-31): the Enrollment takes that path."""
        t = self.selected()
        if not t or t["kind"] != "if" or t["condition"] != "jeremy_picks":
            return
        nxt = self._next_after(t)
        sequences.pick(self.app.db, t["id"], choice)
        label = t["true_label"] if choice else t["false_label"]
        self.app.offer_undo(f"{t['person']}: {t['subject']} → {label}.")
        self.refresh_data(select_id=nxt)

    def action_skip(self):
        t = self.selected()
        if not t:
            return
        nxt = self._next_after(t)
        sequences.skip_task(self.app.db, t["id"])
        self.app.offer_undo(f"Skipped: {t['person']}, Day {t['day']} {KIND_LABEL[t['kind']]}. The next Step counts from today.")
        self.refresh_data(select_id=nxt)

    def action_page(self, action):  # the Draft editor's x and y reach here
        {"delete": self.action_skip, "copy": self.action_copy}.get(action, lambda: None)()

    def action_delete(self):
        self.action_skip()

    def action_new_thread(self):
        t = self.selected()
        if t and t["flag"] == "reply target skipped":
            sequences.task_new_thread(self.app.db, t["id"])
            self.refresh_data(select_id=t["id"])

    def action_filter(self):
        ts = sequences.tasks_due(self.app.db, scheduled=not self.today)
        counts = Counter(t["kind"] for t in ts)
        by_seq = Counter((t["sequence_id"], t["sequence"]) for t in ts)
        options = [("all", f"All Tasks · {sum(counts.values())}")] + [
            (k, f"{ICON[k]} {KIND_LABEL[k]} · {counts[k]}") for k in KIND_LABEL] + [
            (f"seq:{sid}", f"{ICON['sequence']} {escape(name)} · {n}") for (sid, name), n in by_seq.items()]

        def chosen(choice):
            if choice is None:
                return
            self.filter = None if choice == "all" else ("sequence", choice[4:]) if choice.startswith("seq:") else choice
            self.refresh_data()
        self.app.push_screen(Pick("Filter Tasks", options), chosen)

    def action_person(self):
        t = self.selected()
        if t:
            self.app.main.open_person(t["person_id"])

    def action_copy(self):
        t = self.selected()
        if t:
            copy_for_agent(self.app, task_markdown(self.app.db, t), "the task")


class SequencesTable(ClickTable):
    MODULE = "sequences"  # a widget of a Sequences page (ADR 0017)
    BINDINGS = [Binding("enter", "steps", "Steps"), Binding("n", "new_sequence", "new Sequence"),
                Binding("a", "archive", "archive / restore"), Binding("x", "delete_sequence", "delete"),
                Binding("R", "rename", "rename"), Binding("w", "describe", "use when"),
                Binding("f", "sends_from", "sends from")]

    def action_steps(self):
        self.screen.query_one(SequencesPage).enter_steps()

    def action_new_sequence(self):
        self.screen.query_one(SequencesPage).new_sequence()

    def action_archive(self):
        self.screen.query_one(SequencesPage).archive()

    def action_delete_sequence(self):
        self.screen.query_one(SequencesPage).delete_sequence()

    def action_rename(self):
        self.screen.query_one(SequencesPage).rename()

    def action_describe(self):
        self.screen.query_one(SequencesPage).describe()

    def action_sends_from(self):
        self.screen.query_one(SequencesPage).sends_from()


class StepsTable(ClickTable):
    MODULE = "sequences"  # a widget of a Sequences page (ADR 0017)
    BINDINGS = [Binding("escape", "sequences", "Sequences"), Binding("enter", "edit", "edit"),
                Binding("n", "new_step", "new Step"), Binding("x", "delete_step", "delete Step"),
                Binding("J", "move(1)", "move", key_display="J/K"), Binding("K", "move(-1)", show=False)]

    def action_sequences(self):
        self.screen.query_one("#seqs").focus()

    def action_edit(self):
        editors = self.screen.query(StepEditor)
        if editors:
            editors.first().query_one(".fvalue").focus()

    def action_new_step(self):
        self.screen.query_one(SequencesPage).new_step()

    def action_delete_step(self):
        self.screen.query_one(SequencesPage).delete_step()

    def action_move(self, delta):
        self.screen.query_one(SequencesPage).move_step(delta)


def sequence_props_markup(db, q) -> str:
    """The Sequences page's side pane for one Sequence: size, edited, use when, archived, sends from, Enrollments, keys."""
    conn = db.execute("SELECT * FROM connections WHERE id = ?", (q["connection_id"],)).fetchone()
    size = f"{q['steps']} Steps · {q['days']} days" if q["steps"] else "no Steps yet"
    enrolled = (f"{q['active']} active · {q['paused']} paused · {q['finished']} finished\n[#928374]{q['due_today']} Tasks due today[/]"
                if q["used"] else "none\n[#928374]Enroll People from People (s) once it has Steps.[/]")
    keys = "a restores it" if q["archived_at"] else "enter edits its Steps · w use when · f changes sends from · a archives"
    return (
        f"{props_head('sequence', 'sequence')}\n[b]{escape(q['name'])}[/]\n[#928374]{size} · edited {stamp(q['updated_at'])}[/]"
        + (f"\nUse when: {escape(q['description'])}" if q["description"] else "\n[#928374]No use-when line: w adds one.[/]")
        + (f"\n[#928374]{ICON['archive']} archived {stamp(q['archived_at'])}[/]" if q["archived_at"] else "") + "\n\n"
        f"{props_head('connection', 'sends from')}\n{escape(connection_label(conn)) if conn else '[#c14a4a]no email Connection[/]'}\n\n"
        f"{props_head('people', 'enrollments')}\n{enrolled}\n\n[#928374]{keys}[/]")


class SequencesPage(Page):
    """Two stacked panes (Jeremy, 2026-10-16): every Sequence on top, the selected Sequence's Steps below; the side
    pane shows the selected Sequence, or the selected Step's editor once the Steps pane has focus (FR-SEQ-18)."""
    MODULE = "sequences"
    TITLE = f"{ICON['sequence']} sequences"
    RAIL = "sequences"
    SIDE = f"{ICON['sequence']} sequence"
    BINDINGS = [Binding("j", "down", "move", key_display="j/k"), Binding("k", "up", show=False)]

    def __init__(self):
        super().__init__()
        self.rows, self.show_archived, self.sequence_id, self.steps, self.lines = [], False, None, [], []

    def compose(self):
        top = Vertical(id="seqpane", classes="stackpane")
        top.border_title = pill(f"{ICON['sequence']} sequences", "blue")
        with top:
            yield SequencesTable(id="seqs", cursor_type="row")
        bottom = Vertical(id="steppane", classes="stackpane")
        bottom.border_title = pill(f"{ICON['sequence']} steps", "blue")
        with bottom:
            yield StepsTable(id="steps", cursor_type="row")

    def on_mount(self):
        self.app.main.query_one("#main").add_class("stacked")
        self.refresh_data()

    def on_unmount(self):
        self.app.main.query_one("#main").remove_class("stacked")

    def on_resize(self, _):
        self.call_after_refresh(self.refresh_data)

    def focus_first(self):
        for table in self.query("#seqs"):
            table.focus()

    def refresh_data(self):
        if len(self.query("#seqs, #steps")) != 2:
            return
        narrow = self.size.width < 60
        all_seqs = sequences.sequences(self.app.db)
        active = [q for q in all_seqs if not q["archived_at"]]
        archived = [q for q in all_seqs if q["archived_at"]]
        self.rows = active + [None] + (archived if self.show_archived else [])
        table = self.query_one("#seqs", DataTable)
        keep = self.sequence_id
        table.clear(columns=True)
        table.add_columns(*(("", "Sequence", "Due") if narrow else ("", "Sequence", "Use when", "Enrolled", "Due")))
        for q in self.rows:
            if q is None:
                head = (f"[#928374]{ICON['expanded' if self.show_archived else 'collapsed']}[/]", f"[#928374]Archived · {len(archived)}[/]")
                table.add_row(*head, "", *(() if narrow else ("", "")))
                continue
            enrolled = (f"{q['active']} active" + (f" · {q['paused']} paused" if q["paused"] else "")
                        if q["active"] or q["paused"] else "[#928374]never used[/]")
            due = f"[#45707a]{q['due_today']}[/]" if q["due_today"] else "[#928374]·[/]"
            icon = f"[#928374]{ICON['archive']}[/]" if q["archived_at"] else f"[#654735]{ICON['sequence']}[/]"
            name = f"[b]{escape(q['name'])}[/]" if not q["archived_at"] else f"[#928374]{escape(q['name'])}[/]"
            when = f"[#928374]{escape(q['description'])}[/]"
            table.add_row(icon, name, due) if narrow else table.add_row(icon, name, when, enrolled, due)
        ids = [q and q["id"] for q in self.rows]
        table.move_cursor(row=ids.index(keep) if keep is not None and keep in ids else 0)
        self.query_one("#seqpane").border_subtitle = f"[#928374]{len(active)} active · {len(archived)} archived[/]"
        self.show_sequence()

    def selected_sequence(self):
        if not self.rows:
            return None
        return self.rows[min(self.query_one("#seqs", DataTable).cursor_row, len(self.rows) - 1)]

    def show_sequence(self, step_row=None, step_id=None):
        """The Steps pane as an outline (FR-SEQ-43): On start, the Steps, each If's two paths indented beneath it,
        and each path's own On completion; `n` on a heading adds a Step to that path."""
        q = self.selected_sequence()
        table = self.query_one("#steps", DataTable)
        if step_row is None and step_id is None and q and q["id"] == self.sequence_id and self.lines:
            kept = self.selected_line()  # a refresh keeps the Step, or the heading
            step_id = kept["step"]["id"] if kept["step"] else None
            step_row = None if step_id else table.cursor_row
        self.sequence_id = q["id"] if q else None
        narrow = self.size.width < 60
        table.clear(columns=True)
        table.add_columns(*(("#", "", "Step") if narrow else ("#", "", "Step", "Gap", "Time", "What")))
        self.steps = sequences.sequence_steps(self.app.db, q["id"]) if q else []
        self.lines = sequences.outline(self.steps) if q else []
        problems = dict(sequences.validate(self.app.db, q["id"])) if q else {}
        by_id = {s["id"]: s for s in self.steps}
        names = dict(self.app.db.execute("SELECT id, name FROM sequences").fetchall())
        for line in self.lines:
            s, pad = line["step"], "  " * line["depth"]
            if s is None:
                cells = ("", "", f"{pad}[b #7c6f64]{escape(line['label'])}[/]")
                table.add_row(*cells) if narrow else table.add_row(*cells, "", "", "")
                continue
            reply = f" [#928374]↩ {by_id[s['reply_to_step_id']]['position']}[/]" if s["reply_to_step_id"] in by_id else ""
            flag = f" [#c14a4a]{ICON['warn']}[/]" if s["id"] in problems else ""
            label = sequences.ACTION_LABEL.get(s["action_kind"]) if s["kind"] == "action" else \
                f"If · {sequences.CONDITION_LABEL[s['condition']]}" if s["kind"] == "if" else KIND_LABEL[s["kind"]]
            what = sequences.step_summary(s, names)
            cells = (f"[#928374]{s['position']}[/]", f"[#654735]{ICON[s['kind']]}[/]", pad + label + reply + flag)
            table.add_row(*cells) if narrow else table.add_row(
                *cells, f"+{s['gap_days']}", s["at_time"] or "[#928374]·[/]",
                f"[#928374]{escape(what.splitlines()[0][:60] if what else '')}[/]")
        table.show_cursor = bool(self.lines)
        if step_id is not None:
            step_row = next((i for i, x in enumerate(self.lines) if x["step"] and x["step"]["id"] == step_id), step_row)
        if step_row is None and self.lines:  # the first Step, else the Steps heading
            step_row = next((i for i, x in enumerate(self.lines) if x["step"]), 2)
        if step_row is not None and self.lines:
            table.move_cursor(row=min(step_row, len(self.lines) - 1))
        pane = self.query_one("#steppane")
        pane.border_title = pill(f"{ICON['sequence']} steps · {escape(q['name'])}" if q else f"{ICON['sequence']} steps", "blue")
        pane.border_subtitle = (f"[#928374]{len(self.steps)} Steps · {q['active']} active · n on a heading adds to that path ·"
                                " edits apply to Tasks not yet due[/]" if q else "")
        self.show_side()

    def selected_line(self):
        if not self.lines:
            return None
        return self.lines[min(self.query_one("#steps", DataTable).cursor_row, len(self.lines) - 1)]

    def selected_step(self):
        line = self.selected_line()
        return line["step"] if line else None

    def show_side(self):
        """The side pane follows focus: the Step editor while the Steps pane has focus, else the Sequence."""
        main = self.app.main
        pane = main.query_one("#thread")
        st = self.selected_step()
        on_steps = self.query_one("#steps").has_focus or bool(pane.query(StepEditor) and pane.query(StepEditor).first().has_focus_within)
        showing = f"step:{st['id']}" if on_steps and st else f"sequence:{self.sequence_id}"
        if main.showing == showing:
            return
        for editor in pane.query(StepEditor):
            editor.save()
        main.showing = showing
        pane.remove_children()
        pane.border_title = pill(f"{ICON['sequence']} {'step' if showing.startswith('step') else 'sequence'}", "green")
        if showing.startswith("step"):
            pane.mount(StepEditor(st["id"]))
            return
        q = next((q for q in sequences.sequences(self.app.db) if q["id"] == self.sequence_id), None)
        if q is None:
            pane.mount(Static("[#928374]No Sequences yet. n makes one.[/]" if not self.rows or self.rows == [None]
                              else "[#928374]enter on Archived shows archived Sequences.[/]", classes="threadempty"))
            return
        pane.mount(Static(sequence_props_markup(self.app.db, q), classes="threadempty"))

    def on_data_table_row_highlighted(self, event):
        event.stop()
        if event.data_table.id == "seqs":
            if self.selected_sequence() is None or self.selected_sequence()["id"] != self.sequence_id:
                self.show_sequence()
        else:
            self.show_side()

    def on_data_table_row_selected(self, event):
        event.stop()
        if event.data_table.id == "seqs":
            self.enter_steps()

    def on_descendant_focus(self, event):
        self.call_after_refresh(self.show_side)

    def action_down(self):
        self.app.focused.action_cursor_down() if isinstance(self.app.focused, DataTable) else None

    def action_up(self):
        self.app.focused.action_cursor_up() if isinstance(self.app.focused, DataTable) else None

    def after_change(self):
        self.app.main.showing = None
        self.refresh_data()

    def enter_steps(self):
        q = self.selected_sequence()
        if q is None:
            self.show_archived = not self.show_archived
            self.refresh_data()
            return
        self.query_one("#steps").focus()

    def new_sequence(self):
        def named(name):
            if not name:
                return
            sid = sequences.create_sequence(self.app.db, name)
            self.sequence_id = sid
            self.app.main.showing = None
            self.refresh_data()
            self.query_one("#steps").focus()
            self.app.notify(f"Created {name}. n adds the first Step.")
        self.app.push_screen(Ask("New Sequence", "name, e.g. Trade show follow-up"), named)

    def rename(self):
        q = self.selected_sequence()
        if q is None:
            return

        def named(name):
            if name and name != q["name"]:
                sequences.rename_sequence(self.app.db, q["id"], name)
                self.after_change()
        self.app.push_screen(Ask(f"Rename {q['name']}", q["name"]), named)

    def describe(self):
        """w: the selected Sequence's one-line "use when"."""
        q = self.selected_sequence()
        if q is None:
            return

        def typed(text):
            if text and text != q["description"]:
                sequences.describe_sequence(self.app.db, q["id"], text)
                self.after_change()
        self.app.push_screen(Ask(f"Use {q['name']} when", q["description"] or "e.g. they replied and a call is booked"), typed)

    def sends_from(self):
        """f: the email Connection the selected Sequence's email Tasks send from, any of Jeremy's addresses."""
        q = self.selected_sequence()
        mail = sequences.email_connections(self.app.db)
        if q is None or not mail:
            return

        def chosen(cid):
            if cid and cid != q["connection_id"]:
                sequences.set_connection(self.app.db, q["id"], cid)
                self.after_change()
        self.app.push_screen(Pick(f"{q['name']} sends from", [(str(c["id"]), connection_label(c)) for c in mail]), chosen)

    def archive(self):
        q = self.selected_sequence()
        if q is None:
            return
        if q["archived_at"]:
            sequences.restore_sequence(self.app.db, q["id"])
            self.app.offer_undo(f"Restored {q['name']}: it takes new Enrollments again.")
            self.after_change()
            return
        live = q["active"] + q["paused"]

        def chosen(choice):
            if choice is None:
                return
            undo = sequences.archive_sequence(self.app.db, q["id"], cancel_live=choice == "cancel")
            self.app.offer_undo(f"Archived {q['name']}" + (f": {live} Enrollments Canceled." if choice == "cancel" else "."))
            self.after_change()
        options = ([("cancel", f"Cancel the {live} live Enrollments · Finished: Canceled"),
                    ("finish", "Let them finish · no new Enrollments")] if live else [("finish", "Archive · no new Enrollments")])
        self.app.push_screen(Pick(f"Archive {q['name']}", options,
                                  "Archived Sequences take no new Enrollments and can be restored (a)."), chosen)

    def delete_sequence(self):
        q = self.selected_sequence()
        if q is None:
            return
        try:
            rows = sequences.delete_sequence(self.app.db, q["id"])
        except sequences.Refused as e:
            self.app.notify(f"Not deleted: {e} Archive it (a).", severity="error")
            return
        self.app.offer_undo(f"Deleted {q['name']}.")
        self.after_change()

    def new_step(self):
        """n: a new Step after the selected one on its path, or last on the path of the selected heading; an If
        asks what it checks and an Action what it does."""
        if self.sequence_id is None:
            return
        line = self.selected_line()
        st = line["step"] if line else None
        if st and st["kind"] == "if":
            self.app.notify("Nothing follows an If on its path: select ✓ or ✗ under it to add to a path.", severity="warning")
            return
        path = line["path"] if line else ("body", None, None)

        def add(kind, **how):
            try:
                sid = sequences.add_step(self.app.db, self.sequence_id, kind, after=st["position"] if st else None,
                                         section=path[0], parent_step_id=path[1], branch=path[2], **how)
            except sequences.Refused as e:
                self.app.notify(str(e), severity="error")
                return
            self.app.main.showing = None
            self.show_sequence(step_id=sid)
            self.query_one("#steps").focus()

        def chosen(kind):
            if kind == "action":
                self.app.push_screen(Pick("Action does", list(sequences.ACTION_LABEL.items())),
                                     lambda k: k and add("action", action_kind=k))
            elif kind == "if":
                if path[0] == "start":
                    self.app.notify("An If cannot be in On start.", severity="warning")
                    return
                options = [(c, label) for c, label in sequences.CONDITION_LABEL.items()
                           if c != "end_reason" or path[0] == "completion"]
                self.app.push_screen(Pick("If checks", options), lambda c: c and add("if", condition=c))
            elif kind is not None:
                add(kind)
        self.app.push_screen(Pick("New Step", [(k, f"{ICON[k]} {KIND_LABEL[k]}") for k in KIND_LABEL]), chosen)

    def delete_step(self):
        st = self.selected_step()
        if st is None:
            return
        row = self.query_one("#steps", DataTable).cursor_row
        moved, undo = sequences.delete_step(self.app.db, st["id"])
        what = "and its paths " if st["kind"] == "if" else ""
        self.app.offer_undo(f"Step {st['position']} {what}deleted. {moved} Enrollment{'s' * (moved != 1)} on it moved on.")
        self.app.main.showing = None
        self.show_sequence(step_row=row)

    def move_step(self, delta):
        st = self.selected_step()
        if st is None:
            return
        sequences.move_step(self.app.db, st["id"], delta)
        self.app.main.showing = None
        self.show_sequence(step_id=st["id"])


STEP_FIELDS_BY_KIND = {"email": ("Gap", "Time", "Reply to", "Subject"), "call": ("Gap", "Time"),
                       "linkedin": ("Gap", "Time", "Move"), "letter": ("Gap", "Time")}
STEP_ACTION_FIELDS = {"set_stage": ("Gap", "Time", "Pipeline", "Stage"), "enroll": ("Gap", "Time", "Sequence"),
                      "end_for_others": ("Gap", "Time"), "set_value": ("Gap", "Time", "Pipeline", "Value")}
STEP_IF_FIELDS = {"end_reason": ("Gap", "Is", "Path 1", "Path 2"), "has_channel": ("Gap", "Is", "Path 1", "Path 2"),
                  "stage": ("Gap", "Pipeline", "Stage", "Path 1", "Path 2"),
                  "jeremy_picks": ("Gap", "Question", "Path 1", "Path 2")}
STEP_BODY_LABEL = {"email": "body", "call": "script", "linkedin": "note", "letter": "letter", "action": "note", "if": "note"}


def step_fields(st) -> tuple:
    """The Step editor's fields for this kind of Step."""
    if st["kind"] == "action":
        return STEP_ACTION_FIELDS[st["action_kind"]]
    if st["kind"] == "if":
        return STEP_IF_FIELDS[st["condition"]]
    return STEP_FIELDS_BY_KIND[st["kind"]]


def step_placeholder(st, label) -> str:
    return {"Gap": "business days after the previous Step",
            "Time": "HH:MM, or empty for any time",
            "Reply to": "an earlier email Step's number, or empty for a new Thread",
            "Subject": "subject with {first_name} {last_name} {company}",
            "Move": "connect, message, or engage",
            "Pipeline": "Revenue, Fundraising, or Talent",
            "Stage": "a Stage of that Pipeline",
            "Value": "CAD, e.g. 90k",
            "Question": "what you decide, e.g. Ready to sign?",
            "Path 1": "label of the first path (yes)",
            "Path 2": "label of the second path (no)",
            "Is": "Goal met, Not Right Now, Lost, Completed"
            if st["condition"] == "end_reason" else "email or phone",
            "Sequence": "the Sequence to enroll them in, by name"}[label]


def step_field_values(db, st) -> dict:
    """Each Step editor field's text as stored."""
    steps = {s["id"]: s for s in sequences.sequence_steps(db, st["sequence_id"])}
    return {"Gap": str(st["gap_days"]), "Time": st["at_time"] or "", "Subject": st["subject"],
            "Reply to": str(steps[st["reply_to_step_id"]]["position"]) if st["reply_to_step_id"] in steps else "",
            "Move": st["linkedin_move"] or "connect",
            "Pipeline": (st["pipeline"] or "").title(), "Stage": st["stage"] or "",
            "Value": "" if st["value"] is None else str(st["value"]), "Question": st["subject"],
            "Path 1": st["true_label"], "Path 2": st["false_label"],
            "Is": ", ".join(sequences.REASON_LABEL.get(r.strip(), r) for r in st["operand"].split(",") if r.strip())
            if st["condition"] == "end_reason" else st["operand"],
            "Sequence": sequences.get_sequence(db, st["enroll_sequence_id"])["name"] if st["enroll_sequence_id"] else ""}


def step_values(db, st, raw: dict, body: str, voicemail: str | None = None) -> dict:
    """The Step editor's typed fields (by label) as save_step's values."""
    get = raw.get
    out = {"body": body}
    if voicemail is not None:
        out["voicemail"] = voicemail
    if (gap := get("Gap")) is not None:
        out["gap_days"] = int(gap) if gap.isdigit() else gap
    if (at := get("Time")) is not None:
        out["at_time"] = at
    if (subject := get("Subject")) is not None:
        out["subject"] = subject
    if (move := get("Move")) is not None:
        out["linkedin_move"] = move
    if (p := get("Pipeline")) is not None:
        out["pipeline"] = p.upper() or None
    if (stage := get("Stage")) is not None:
        out["stage"] = stage
    if (value := get("Value")) is not None:
        out["value"] = pipeline.parse_amount(value) if value else None
    if (question := get("Question")) is not None:
        out["subject"] = question
    if (one := get("Path 1")) is not None:
        out["true_label"] = one
    if (two := get("Path 2")) is not None:
        out["false_label"] = two
    if (is_ := get("Is")) is not None:
        if st["condition"] == "end_reason":
            codes = {v.lower(): k for k, v in sequences.REASON_LABEL.items()}
            out["operand"] = ",".join(codes.get(w.strip().lower(), w.strip().upper().replace(" ", "_"))
                                      for w in is_.split(",") if w.strip())
        else:
            out["operand"] = is_.lower()
    if (name := get("Sequence")) is not None:
        found = db.execute("SELECT id FROM sequences WHERE lower(name) = lower(?) ORDER BY archived_at IS NOT NULL, id",
                           (name,)).fetchone()
        out["enroll_sequence_id"] = found[0] if found else name or None
    if (reply := get("Reply to")) is not None:
        steps = {str(s["position"]): s["id"] for s in sequences.sequence_steps(db, st["sequence_id"])}
        out["reply_to_step_id"] = steps.get(reply) if reply else None
    return out


def step_markup(db, st) -> tuple[str, str, str]:
    """The Step editor's heading, its problems, and a preview filled for an enrolled Person, as Console markup."""
    problems = [m for sid, m in sequences.validate(db, st["sequence_id"]) if sid == st["id"]]
    kind = sequences.ACTION_LABEL.get(st["action_kind"]) if st["kind"] == "action" else \
        f"If · {sequences.CONDITION_LABEL[st['condition']]}" if st["kind"] == "if" else KIND_LABEL[st["kind"]]
    head = f"[b #45707a]Step {st['position']} · {kind}[/]"
    trouble = "\n".join(f"[#c14a4a]{ICON['warn']} {escape(m)}[/]" for m in problems)
    who = db.execute("SELECT e.person_id, p.display_name FROM enrollments e JOIN persons p ON p.id = e.person_id"
                     " WHERE e.sequence_id = ? ORDER BY e.state != 'ACTIVE', e.id DESC LIMIT 1",
                     (st["sequence_id"],)).fetchone() or \
        db.execute("SELECT id, display_name FROM persons ORDER BY id LIMIT 1").fetchone()
    if who is None:
        return head, trouble, ""
    values = sequences.person_fill(db, who[0])
    subject = sequences.fill(st["subject"], values)[0] if st["kind"] == "email" else ""
    text = " ".join(sequences.fill(st["body"], values)[0].split())
    return head, trouble, (f"\n[#928374]{ICON['person']} preview · {escape(who[1])}[/]\n"
                           + (f"[b]{escape(subject)}[/]\n" if subject else "")
                           + escape(text if len(text) <= 300 else text[:299] + "…"))


class StepEditor(Vertical):
    """One Step's fields and text, with a preview for an enrolled Person (FR-SEQ-18); ctrl+s or leaving saves."""
    BINDINGS = [Binding("ctrl+s", "save", "save Step"), Binding("escape", "close", "back to Steps")]
    def fields(self, st) -> tuple:
        return step_fields(st)

    def __init__(self, step_id: int):
        super().__init__(classes="stepeditor")
        self.step_id = step_id

    def compose(self):
        st = dict(self.app.db.execute("SELECT * FROM sequence_steps WHERE id = ?", (self.step_id,)).fetchone())
        self.step = st
        values = step_field_values(self.app.db, st)
        with TextScroll(classes="timeline", can_focus=False):
            yield Static(classes="thead")
            yield Static(classes="draftnotice problems")
            yield Static(classes="preview")
        with Vertical(classes="composer open"):
            with Vertical(classes="fields"):
                for label in self.fields(st):
                    with Horizontal(classes="field"):
                        yield Static(label, classes="flabel")
                        yield Input(values[label], placeholder=step_placeholder(st, label),
                                    classes="fvalue", id=f"f-{label.lower().replace(' ', '')}")
            label = {"email": "body", "call": "script", "linkedin": "note", "letter": "letter", "action": "note",
                     "if": "note"}[st["kind"]]
            if st["action_kind"] == "enroll":
                yield Static("[#928374]enrolls them on its day · waits for you if they responded[/]", classes="replyhint")
            yield Static(f"[#928374]{label} · fill-ins {{first_name}} {{last_name}} {{company}}[/]", classes="replyhint")
            yield PagedTextArea(st["body"], classes="body-editor", id="f-body")
            if st["kind"] == "call":
                yield Static("[#928374]voicemail, left on the second call[/]", classes="replyhint")
                yield PagedTextArea(st["voicemail"], classes="body-editor", id="f-voicemail")
            yield Static("ctrl+s save · edits apply to Tasks not yet due · esc back to Steps", classes="replyhint")

    def on_mount(self):
        self.paint()

    def values(self) -> dict:
        raw = {label: self.query_one(f"#f-{label.lower().replace(' ', '')}").value.strip() for label in self.fields(self.step)}
        voice = self.query_one("#f-voicemail", TextArea).text if self.query("#f-voicemail") else None
        return step_values(self.app.db, self.step, raw, self.query_one("#f-body", TextArea).text, voice)

    def save(self) -> bool:
        if not self.query("#f-body"):
            return True
        try:
            v = self.values()
        except pipeline.Refused as e:
            self.query(".replyhint").last().update(f"[#c14a4a]Not saved: {escape(str(e))}[/]")
            return False
        blank = ("at_time", "linkedin_move", "reply_to_step_id", "pipeline", "stage")  # save_step stores an empty one as NULL
        if all((self.step.get(k) or None) == (val or None) if k in blank else self.step.get(k) == val
               for k, val in v.items()):
            return True
        try:
            if type(v.get("gap_days", 0)) is not int:
                raise ValueError("Gap is a whole number of business days, 0 or more.")
            if (sid := v.get("enroll_sequence_id")) is not None and not self.app.db.execute(
                    "SELECT 1 FROM sequences WHERE id = ?", (sid,)).fetchone():  # values() keeps an unknown name
                raise ValueError(f"No Sequence is named {sid}.")
            self.step = sequences.save_step(self.app.db, self.step_id, **v)
        except (ValueError, pipeline.Refused) as e:
            self.query(".replyhint").last().update(f"[#c14a4a]Not saved: {escape(str(e))}[/]")
            return False
        self.query(".replyhint").last().update("[#928374]saved · edits apply to Tasks not yet due · esc back to Steps[/]")
        self.paint()
        return True

    def action_save(self):
        if self.save():
            page = self.screen.query(SequencesPage)
            if page:
                row = page.first().query_one("#steps", DataTable).cursor_row
                self.app.main.showing = f"step:{self.step_id}"
                page.first().show_sequence(step_row=row)

    def action_close(self):
        self.action_save()
        for table in self.screen.query("#steps"):
            table.focus()

    def on_descendant_blur(self, _):
        if not self.app._console_stopping and not self.app._console_closed:
            self.save()

    def paint(self):
        head, problems, preview = step_markup(self.app.db, self.step)
        self.query_one(".thead").update(head + "\n")
        self.query_one(".problems").update(problems)
        self.query_one(".preview").update(preview)


class UnattendedPage(TablePage):
    """Today's Unattended Organizations and People (FR-OA-6, FR-SEQ-38; ADR 0016): in an open or paying Stage with no
    Todo or Snoozed Thread and no Active or Finishing Enrollment for them. Enter opens the Organization or Person;
    its Pipeline section fills the right pane."""
    MODULE = "pipelines"
    KIND = "organizations"
    SIDE = f"{ICON['organization']} organization"
    COLUMNS = ("", "Organization", "Stage", "Last message")

    def rows(self):
        now = clock.local()
        return [(o, (f"[{PALETTE['red']}]{ICON['person' if o['person_id'] else 'organization']}[/]", f"[b]{escape(o['name'])}[/]",
                     f"[#928374]{escape(' · '.join(o['stages'].values()))}[/]",
                     f"[#928374]{when(o['last'].isoformat(), now) if o['last'] else 'never'}[/]"))
                for o in pipeline.unattended(self.app.db)]

    def refresh_data(self):
        if not self.query(DataTable) or not self.on_screen:
            return
        super().refresh_data()
        if self.host is not None:
            self.host.list_changed(self)
        if self.active:
            self.show_selected()

    def show_selected(self):
        o = self.selected()
        if o is None:
            return
        person = o["person_id"] is not None
        self.app.main.showing = f"{'person' if person else 'organization'}:{o['id']}"
        under = ", ".join(o["organizations"]) if person else o["domain"] if o["domain"] != o["name"] else ""
        domain = f"  [#928374]{escape(under)}[/]" if under else ""
        self.app.main.show_side(f"[b]{escape(o['name'])}[/]{domain}\n\n" + pipeline_section(self.app.db, o["id"], person))

    def on_data_table_row_highlighted(self, event):
        event.stop()
        if self.active:
            self.show_selected()

    def open(self, o):
        self.app.main.open((lambda: PersonPage(o["person_id"])) if o["person_id"] else (lambda: OrganizationPage(o["domain"])))


class PausedPage(TablePage):
    """Today's Paused Enrollments (FR-SEQ-39): a reply or call paused each, and it waits for Jeremy to resume or
    finish it. Enter opens the Person; r resumes; f finishes."""
    MODULE = "sequences"
    KIND = "sequence"
    SIDE = f"{ICON['person']} person"
    COLUMNS = ("", "Person", "Sequence", "Paused")
    BINDINGS = [Binding("r", "resume", "resume"), Binding("f", "finish", "finish")]

    def rows(self):
        now = clock.local()
        return [(e, (f"[{PALETTE['yellow']}]{ICON['sequence']}[/]", f"[b]{escape(e['person'])}[/]",
                     f"[#928374]{escape(e['sequence'])}" + (f" · finishing as {sequences.REASON_LABEL[e['reason']]}"
                                                            if e["reason"] else "") + "[/]",
                     f"[#928374]{e['pause_reason'] or 'paused'} {when(e['paused_at'], now)}[/]"))
                for e in sequences.paused(self.app.db)]

    def refresh_data(self):
        if not self.query(DataTable) or not self.on_screen:
            return
        super().refresh_data()
        if self.host is not None:
            self.host.list_changed(self)
        if self.active:
            self.show_selected()

    def show_selected(self):
        e = self.selected()
        if e is None:
            return
        self.app.main.showing = f"paused:{e['id']}"
        self.app.main.show_side(f"[b]{escape(e['person'])}[/]\n\n" + sequence_section(self.app.db, e["person_id"], keys=False)
                                + "\n\n[#928374]r resume · f finish · enter opens the Person[/]")

    def on_data_table_row_highlighted(self, event):
        event.stop()
        if self.active:
            self.show_selected()

    def action_resume(self):
        e = self.selected()
        if e:
            resume_enrollment(self.app, e["person_id"])

    def action_finish(self):
        e = self.selected()
        if e:
            finish_enrollment(self.app, e["person_id"])

    def open(self, e):
        self.app.main.open(lambda: PersonPage(e["person_id"]))


PROMISE_SECTION = {"overdue": ("Overdue", "red", "warn"), "urgent": ("Urgent", "orange", "time"),
                   "at_risk": ("At risk", "yellow", "time"),
                   "today": ("Today", "yellow", "today"), "this_week": ("This week", "blue", "calendar"),
                   "later": ("Later", "grey1", "calendar"), "tentative": ("Tentative", "grey1", "tentative")}
PROMISE_STATUS = {"overdue": ("Overdue", "red", "warn"), "urgent": ("Urgent", "orange", "time"),
                  "at_risk": ("At risk", "yellow", "time"),
                  "on_track": ("On track", "green", "TODO"),
                  "tentative": ("Tentative", "grey1", "tentative")}
VIA_ICON = {"email": "email", "slack": "slack", "sms": "sms", "call": "call", "meeting": "meeting", "words": "person",
            "customer_request": "issues", "tana": "tana", "activity": "message"}


def minutes_text(m: int) -> str:
    sign, m = ("-" if m < 0 else ""), abs(m)
    return f"{sign}{m // 1440}d" if m >= 2880 else f"{sign}{m // 60}h{m % 60:02d}" if m >= 60 else f"{sign}{m}m"


def due_in(p: dict, now: datetime) -> str:
    """Time to a Promise's due time, as a Thread row shows its age: 6h, 2d; late ones count up, -20h."""
    m = int((datetime.fromisoformat(p["due_at"]) - now).total_seconds() // 60)
    a = abs(m)
    text = f"{a // 1440}d" if a >= 2880 else f"{a // 60}h" if a >= 60 else f"{a}m"
    return f"-{text}" if m < 0 else text


def promise_markup(p: dict, *, console: bool = False) -> str | Text | Content:
    """One read-only Promise in the right pane: summary, Work log if present, and History with Origins (ADR 0024).
    A Meeting's Prep (`kind` "prep") shows its start, leave-by time, Prep and Brief instead."""
    grey = "#928374"
    now = clock.now()
    if p.get("kind") == "prep":
        return prep_markup(p, now)
    name, color, icon = PROMISE_STATUS[promises.status(p)]
    hue = PALETTE.get(color, grey)
    due = datetime.fromisoformat(p["due_at"]).astimezone(sequences.LOCAL).strftime("%a %d %b %H:%M")
    late = f" {due_in(p, now).lstrip('-')}" if name == "Overdue" else ""
    # Header, then a timeline (design pass 2026-12-02): the status and who it is owed to, the ask once, the facts on
    # one row; then the Work log's dated entries newest first, then History.
    lines = [f"[{hue}]{ICON[icon]} {name}{late}[/]  [{grey}]Owed to[/]  [b]{escape(', '.join(x['display_name'] for x in p['people']))}[/]",
             f"[b]{escape(p['what'])}[/]",
             f"[{grey}]due[/] {due}{' (inferred)' if p['due_inferred'] else ''}   [{grey}]Work[/]  {minutes_text(p['work_minutes'])}"
             f"   [{grey}]Travel[/]  {minutes_text(p['travel_minutes'])}"
             f"   [{grey}]Slack-time[/]  [{hue if p['risk'] else PALETTE['fg0']}]{minutes_text(p['slack_time'])}[/]"]
    if p["draft_ready"]:
        lines.append(f"[{PALETTE['yellow']}]{ICON['edited']} Draft ready[/]")
    for link in p["links"]:
        label = escape(link["label"])
        if link["kind"] == "url":
            label = f"[link='{render.target(link['target'])}']{label}[/link]"
        elif link["kind"] == "thread":
            label = f"[@click=app.open_thread({link['target']!r})][underline]{label}[/][/]"
        lines.append(f"[{grey}]{link['kind'].title()}[/]  {label}")
    status, entries = work_log_parts(p.get("work_log") or "")
    log_head = ""
    if status or entries:
        log_head = "\n".join([*lines, "", f"[{grey}]Work log[/]", ""])
        lines = [""]
    lines += ["", f"[{grey}]History[/]"]
    for h in p["history"]:
        at = datetime.fromisoformat(h["at"]).astimezone(sequences.LOCAL).strftime("%d %b %H:%M")
        lines.append(f"[{grey}]{ICON.get(VIA_ICON.get(h['origin_via'], 'message'), '')}[/] {escape(h['origin'])}")
        lines.append(f"    [{grey}]{h['change']} · {at}[/]")
    lines += ["", f"[{grey}]Read-only: tell an agent to change a Promise (ADR 0024) · enter opens its Thread[/]"]
    markup = "\n".join(lines)
    if not log_head:
        return markup
    # Keep the existing markup parser for each surface; never parse the Work log as markup.
    text = Content if console else Text
    log = [status + ("\n\n" if entries else "")] if status else []
    for n, (day, entry) in enumerate(entries):
        log += [(f"{day:<8}", grey), entry + ("\n" if n < len(entries) - 1 else "")]
    return text.assemble(text.from_markup(log_head), *log, text.from_markup(markup))


WORK_LOG_ENTRY = re.compile(r"^(\d{4}-\d{2}-\d{2}):[ \t]*(.*)$")


def work_log_parts(log: str) -> tuple[str, list[tuple[str, str]]]:
    """A Work log as agents write it (the current work status, then dated `YYYY-MM-DD: …` entries, oldest first):
    the status text and the entries newest first as ("Nov 30", text). A line without a date continues its entry."""
    status, entries = [], []
    for line in log.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        m = WORK_LOG_ENTRY.match(line)
        try:
            day = date.fromisoformat(m[1]).strftime("%b %d") if m else None
        except ValueError:
            day = None  # not a real date: an ordinary line
        if day:
            entries.append([day, m[2]])
        elif entries:
            entries[-1][1] += "\n" + line
        else:
            status.append(line)
    return "\n".join(status).strip(), [(d, x.strip()) for d, x in reversed(entries)]


def prep_markup(p: dict, now: datetime, *, raw_times: tuple[int | None, int | None] | None = None) -> str:
    """A Meeting's Prep (ADR 0025), read-only. Today Detail passes raw Prep and Travel minutes."""
    grey = "#928374"
    name, color, icon = PROMISE_STATUS[promises.status(p)]
    hue = PALETTE.get(color, grey)
    at = lambda v, f="%a %d %b %H:%M": datetime.fromisoformat(v).astimezone(sequences.LOCAL).strftime(f)  # noqa: E731
    state = ("Tana unreadable: counted as not prepared" if p["unread"] else "Prepped" if p["prepared"]
             else "Not prepared" if p["has_prep"] else "No Prep yet")
    prep, travel = raw_times if raw_times is not None else (p["work_minutes"], p["travel_minutes"])
    prep_time = "unknown" if prep is None else minutes_text(prep)
    travel_time = "unknown" if travel is None else minutes_text(travel)
    leave_by = "unknown" if travel is None else at(p["leave_at"], "%H:%M")
    slack_time = ("unknown" if travel is None or (prep is None and not p["prepared"])
                  else minutes_text(p["slack_time"]))
    lines = [f"[b]{escape(p['what'])}[/]",
             f"[{hue}]{ICON[icon]} {name}[/]  [{grey}]{at(p['due_at'])}–{at(p['end_at'], '%H:%M')}[/]", "",
             f"[{grey}]{ICON['meeting']} Prep[/]  [b {PALETTE['green'] if p['prepared'] else hue if p['risk'] else PALETTE['yellow']}]{state}[/]"]
    if raw_times is not None and p["unread"]:
        lines.append(f"[{grey}]Last known Prep metadata[/]")
    lines.append(f"[{grey}]Prep[/]  {prep_time}   [{grey}]Travel[/]  {travel_time}"
                 f"   [{grey}]Leave by[/]  {leave_by}"
                 f"   [{grey}]Slack-time[/]  [{hue if p['risk'] else PALETTE['fg0']}]{slack_time}[/]")
    if p["location"]:
        lines.append(f"[{grey}]Where[/]  {escape(p['location'])}")
    for link in p["links"]:
        url = link["target"]
        label = escape(url)
        if url.startswith("http"):
            href = render.target(url)
            # Keep legacy quoting; Today's Rich parser treats quotes as part of the URL.
            href = f"'{href}'" if raw_times is None else href
            label = f"[link={href}]{label}[/link]"
        lines.append(f"[{grey}]Brief[/]  {label}")
    lines += ["", f"[{grey}]Read-only: Prep lives on the Meeting in Tana (ADR 0025)[/]"]
    return "\n".join(lines)


class PromisesPage(TablePage):
    """Promises (FR-PR-8), laid out as the Threads list: a header per section (Overdue, Urgent, At risk, Today, This week,
    Later, Tentative) with its glyph and count, then its Promises, each with the section's glyph, who it is owed to,
    what, and the time to its due time. Read-only (ADR 0024); enter opens the Promise's Thread. Only the
    standalone page shows the Later section (FR-PR-9)."""
    TITLE = f"{ICON['promise']} promises"
    RAIL = "promises"
    KIND = "promise"
    SIDE = f"{ICON['promise']} promise"
    BINDINGS = [Binding("y", "copy", "copy for agent")]
    COLUMNS = ("", "", "", "")
    EMPTY = "No Promises owed."

    def rows(self):
        now = clock.now()
        v = promises.view(self.app.db, now)
        if self.host is not None:
            v = promises.for_today(v)
        self.captured = v["captured"]
        out = []
        for key in promises.SECTIONS:
            items = v["sections"][key]
            if not items:
                continue
            name, color, icon = PROMISE_SECTION[key]
            hue = PALETTE.get(color, "#928374")
            out.append(({"header": key}, (f"[{hue}]{ICON[icon]}[/]", f"[b {hue}]{name}[/]", "",
                                          f"[#928374]{len(items)}[/]")))
            for p in items:
                who = ", ".join(x["display_name"] for x in p["people"])
                who = f"{ICON['meeting']} {who}" if p.get("kind") == "prep" else who
                who = who if len(who) <= 13 else who[:12] + "…"
                what = p["what"] if len(p["what"]) <= 15 else p["what"][:14] + "…"
                dim = key == "tentative"
                _, scolor, sicon = PROMISE_STATUS[promises.status(p)]
                out.append((p, (f"  [{PALETTE.get(scolor, '#928374')}]{ICON[sicon]}[/]", f"[b {'#928374' if dim else PALETTE['fg1']}]{escape(who)}[/]",
                                f"[{'#928374' if dim else PALETTE['fg0']}]{escape(what)}[/]"
                                + (f" [{PALETTE['yellow']}]{ICON['edited']}[/]" if p["draft_ready"] else ""),
                                f"[{hue if p['risk'] else '#928374'}]{due_in(p, now)}[/]")))
        return out

    def selectable_rows(self):
        return [i for i, (item, _) in enumerate(getattr(self, "items", [])) if not item.get("header")]

    def refresh_data(self):
        if not self.query(DataTable) or not self.on_screen:
            return
        super().refresh_data()
        rows = self.selectable_rows()
        table = self.query_one(DataTable)
        if rows and table.cursor_row not in rows:
            table.move_cursor(row=rows[0])
        if self.host is None and self.query("#below"):
            at = getattr(self, "captured", None)
            when_text = (datetime.fromisoformat(at["occurred_at"] or at["at"]).astimezone(sequences.LOCAL).strftime("%a %d %b %H:%M")
                         if at else "nothing yet")
            self.query_one("#below", Static).update(f"[#928374]{ICON['captured']} Captured up to {when_text}[/]")
        if self.host is not None:
            self.host.list_changed(self)
        if self.active:
            self.show_selected()

    def selected(self):
        item = super().selected()
        return None if item is None or item.get("header") else item

    def _copyable_promise(self):
        p = self.selected() if self.active and getattr(self, "items", None) else None
        return p if p is not None and p["kind"] == "promise" else None

    def check_action(self, action, parameters):
        if action == "copy":
            return self._copyable_promise() is not None
        return super().check_action(action, parameters)

    def action_copy(self):
        if (p := self._copyable_promise()) is not None:
            from .agent import promise_handoff

            copy_for_agent(self.app, promise_handoff(self.app.db, p["id"]), "the Promise")

    def _step(self, step: int):
        """↓/↑ skip the section headers, as the Threads list skips its status headers."""
        rows, table = self.selectable_rows(), self.query_one(DataTable)
        later = [r for r in rows if (r > table.cursor_row if step > 0 else r < table.cursor_row)]
        if later:
            table.move_cursor(row=later[0] if step > 0 else later[-1])
        elif self.host is not None:
            self.host.run_on(self, step)

    def action_down(self):
        self._step(1)

    def action_up(self):
        self._step(-1)

    def show_selected(self):
        self.refresh_bindings()
        p = self.selected()
        if p is None:
            return
        self.app.main.showing = f"promise:{p['id']}"
        self.app.main.show_side(promise_markup(p, console=True))
        self.app.main.query_one("#thread").border_title = pill(self.SIDE, "green")

    def on_data_table_row_highlighted(self, event):
        event.stop()
        rows, row = self.selectable_rows(), event.cursor_row
        if rows and row not in rows:  # arrows or a click on a section header: on to the nearest Promise that way
            step = 1 if row >= getattr(self, "_last_row", -1) else -1
            ahead = [r for r in rows if (r > row if step > 0 else r < row)] or rows
            self.query_one(DataTable).move_cursor(row=ahead[0] if step > 0 else ahead[-1])
            return
        self._last_row = row
        if self.active:
            self.show_selected()

    def open(self, p):
        thread = next((l["target"] for l in p["links"] if l["kind"] == "thread"), None)
        if thread:
            self.app.main.open_thread(thread)


class TodayPage(Page):
    """Today (GLOSSARY; .agents/prd/2026-10-17-today-view.md): Todo Threads, the Drafts list (a Thread whose Reply Draft
    is ready shows through that Draft), Paused Enrollments, Due Tasks (an email Task with its Draft until sent, Jeremy
    2026-11-04), Issues and Unattended Organizations, stacked in that order (Drafts and Paused above Tasks, Jeremy 2026-11-12); a list with nothing in it hides. The list holding the cursor fills the
    right pane; ↓/↑ run on from one list into the next, and tab jumps to the next list."""
    TITLE = f"{ICON['today']} today"
    RAIL = "today"
    BINDINGS = [Binding("tab", "next_list", show=False)]
    PANES = ("todaypromises", "todaythreads", "todaydrafts", "todaypaused", "todaytasks", "todayissues", "todayorgs")

    def __init__(self):
        super().__init__()
        threads = ThreadsPage()
        threads.fixed_view, threads.today = 0, True
        self.threads, self.tasks = threads, TasksPage()
        self.tasks.today = True
        self.issues = IssuesPage(today=True)
        self.drafts = DraftsPage()
        self.paused, self.orgs = PausedPage(), UnattendedPage()
        self.promises = PromisesPage()
        for page in self.lists:
            page.host = self
        self.current_list = threads

    @property
    def lists(self):
        return [self.promises, self.threads, self.drafts, self.paused, self.tasks, self.issues, self.orgs]

    @property
    def active_list(self):
        return self.current_list

    @property
    def SIDE(self):  # the right pane's title follows the list in use
        return self.current_list.SIDE

    def compose(self):
        for page, pane in zip(self.lists, self.PANES):
            with Vertical(id=pane, classes="stackpane todaypane"):
                yield page
        clear = Static(id="allclear", classes="stackpane")
        clear.border_title = pill(self.TITLE, "blue")
        yield clear

    def on_mount(self):
        self.app.main.query_one("#main").add_class("stacked")

    def on_unmount(self):
        self.app.main.query_one("#main").remove_class("stacked")

    @staticmethod
    def count(page) -> int:
        return len(page.selectable_rows())

    def refresh_data(self):
        for page in self.lists:
            page.refresh_data()

    def after_change(self):  # undo
        before = self.threads.current_thread_id()
        self.refresh_data()
        self.app.main.refresh_chrome()
        if self.threads.active and self.threads.current_thread_id() != before:
            self.app.schedule_reaction_snapshot(self.threads.current_thread_id())

    def list_changed(self, page):
        """A list rebuilt (FR-T3–T9): retitle it, hide it when empty, show All clear when every list is empty,
        and move the cursor on when the list in use has emptied."""
        n = self.count(page)
        if page is self.promises:  # owed Promises first (FR-PR-9)
            late = sum(1 for p, _ in page.items if p and p.get("risk") and p.get("status") != "tentative")
            title = pill(f"{ICON['promise']} promises · {n}", "blue") + (f" [b #c14a4a]{late} at risk or overdue[/]" if late else "")
        elif page is self.threads:
            title = pill(f"{ICON['TODO']} threads · {n}", "blue")
        elif page is self.tasks:
            late = sum(1 for t in page.items if t and t["group"] == "overdue")
            title = pill(f"{ICON['tasks']} tasks · {n}", "blue") + (f" [b #c14a4a]{late} overdue[/]" if late else "")
        elif page is self.issues:  # today's Planned Issues and the day's capacity (FR-UI-2)
            title = pill(f"{ICON['issues']} issues · {n}", "blue") + " " + capacity_markup(getattr(page, "capacity", None))
        elif page is self.drafts:
            title = pill(f"{ICON['edited']} drafts · {n}", "blue")
        elif page is self.paused:
            title = pill(f"{ICON['sequence']} paused · {n}", "yellow")
        else:
            title = pill(f"{ICON['organization']} unattended · {n}", "red")
        page.parent.border_title = title
        page.parent.display = n > 0
        shown = [p.parent for p in self.lists if p.parent.display]
        for p in self.lists:  # the bottom list shown takes the spare height
            p.parent.set_class(bool(shown) and p.parent is shown[-1], "fill")
        if not self.query("#allclear"):
            return
        empty = not any(self.count(p) for p in self.lists)
        clear = self.query_one("#allclear", Static)
        clear.display = empty
        if empty:
            t = inbox.today(self.app.db)
            when = lambda at: datetime.fromisoformat(at).astimezone(sequences.LOCAL).strftime("%a %d %b %H:%M")  # noqa: E731
            clear.update("\n".join([f"[b #6c782e]{ICON['done']} All clear[/]: nothing needs you now."]
                                   + ([f"[#928374]{ICON['SNOOZED']} Next wake · {when(t['next_wake'])}[/]"] if t["next_wake"] else [])
                                   + ([f"[#928374]{ICON['tasks']} Next Task · {when(t['next_task'])}[/]"] if t["next_task"] else [])))
        elif not self.count(self.current_list):  # the list in use emptied: on to the next list, else the one before
            i = self.lists.index(self.current_list)
            target = next((p for p in self.lists[i + 1:] + self.lists[:i][::-1] if self.count(p)), None)
            if target is not None and self.current_list.has_focus_within:
                self.call_after_refresh(lambda: self.enter(target, 1))
            elif target is not None:
                self.current_list = target

    def run_on(self, page, step) -> bool:
        i = self.lists.index(page)
        later = self.lists[i + 1:] if step > 0 else self.lists[:i][::-1]
        target = next((p for p in later if self.count(p)), None)
        return target is not None and self.enter(target, step)

    def enter(self, target, step) -> bool:
        """Make `target` the list in use: the Draft being edited saves first (kept on a failed save); the cursor
        lands on its first row going down, its last going up, and stays put for tab."""
        if target is not self.current_list and not self.app.main.save_draft():
            return False
        self.current_list = target
        rows, table = target.selectable_rows(), target.query_one(DataTable)
        if rows and step:
            table.move_cursor(row=rows[0] if step > 0 else rows[-1])
        table.focus()
        self.show_list()
        return True

    def show_list(self):
        self.current_list.show_current()
        self.app.main.query_one("#thread").border_title = pill(self.SIDE, "green")
        self.app.main.query_one(StatusLine).refresh_line()

    def on_descendant_focus(self, event):
        """A click (or ←/→) into another list makes it the list in use."""
        page = next((p for p in self.lists if p in event.widget.ancestors_with_self), None)
        if page is not None and page is not self.current_list:
            if not self.app.main.save_draft():
                return
            self.current_list = page
            self.show_list()

    def action_next_list(self):
        i = self.lists.index(self.current_list)
        target = next((p for p in self.lists[i + 1:] + self.lists[:i] if self.count(p)), None)
        if target is not None:
            self.enter(target, 0)

    def focus_first(self):
        target = self.current_list if self.count(self.current_list) else next(
            (p for p in self.lists if self.count(p)), None)
        if target is None:
            return
        if target is self.current_list:
            target.query_one(DataTable).focus()
        else:
            self.enter(target, 1)


# --- Issues and the Action Queue (ADR 0019, ADR 0020; PRD FR-UI-1, FR-UI-2, FR-UI-4) ---------------------------

ISSUE_DISPLAY = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "comms-terminal" / "issues.json"
PROPERTY_LABEL = {"status": "Status", "priority": "Priority", "estimate": "Estimate", "due_date": "Due",
                  "planned_day": "Planned", "project": "Project", "labels": "Labels", "team": "Team"}


def issue_display() -> dict:
    """The Issues page's Display options, kept on this machine (G14)."""
    try:
        return issues.display(json.loads(ISSUE_DISPLAY.read_text()))
    except (OSError, ValueError):
        return issues.display(None)


def save_issue_display(options: dict) -> None:
    try:
        ISSUE_DISPLAY.parent.mkdir(parents=True, exist_ok=True)
        ISSUE_DISPLAY.write_text(json.dumps(options, indent=1))
    except OSError:
        pass  # a read-only home keeps the options for this session only


def capacity_markup(cap: dict | None) -> str:
    """A day's "used of capacity"; Today's also gives its Overdue hours apart (FR-PL-13)."""
    if not cap:
        return ""
    over = cap["used"] > cap["capacity"]
    late = f" [{PALETTE['red']}]· {cap['overdue']:g} h overdue[/]" if cap.get("overdue") else ""
    return f"[{PALETTE['red'] if over else '#928374'}]{cap['used']:g} of {cap['capacity']:g} h[/]{late}"


def issue_cell(i: dict, prop: str) -> str:
    grey = "#928374"
    if prop == "status":
        return escape(i.get("state_name") or "")
    if prop == "priority":
        return {1: f"[{PALETTE['red']}]urgent[/]", 2: "high", 3: "medium", 4: f"[{grey}]low[/]"}.get(i["priority"], "")
    if prop == "estimate":
        return "" if i["estimate"] is None else f"{i['estimate']:g}p"
    if prop == "due_date":
        return escape(i["due_date"] or "")
    if prop == "planned_day":
        return escape(i["planned_day"] or "") + (f" {ICON['pin']}" if i.get("pinned") else "")
    if prop == "labels":
        return escape(", ".join(i["data"].get("labels", [])))
    if prop == "team":
        return escape(i["data"].get("team_key") or "")
    return escape(i["data"].get(prop) or "")


def issue_markup(i: dict) -> str:
    """One Issue in the right pane: its fields, warnings, a refused change, the keys, and its description."""
    grey, red = "#928374", PALETTE["red"]
    lines = [f"[b]{escape(i['identifier'])}[/]  {escape(i['title'])}", ""]
    for k in ("status", "priority", "estimate", "due_date", "planned_day", "project", "labels", "team"):
        value = issue_cell(i, k)
        if value:
            lines.append(f"[{grey}]{PROPERTY_LABEL[k]}[/]  {value}")
    lines.append(f"[{grey}]Size[/]  {i['size']:g} h · [{grey}]Urgency[/]  {i['urgency']:.1f}"
                 + (f" · {ICON['pin']} Pinned" if i.get("pinned") else ""))
    if i.get("overdue"):
        lines.append(f"[{red}]Overdue[/]")
    for w in i["warnings"]:
        lines.append(f"[{red}]{ICON['warn']} {escape(w)}[/]")
    if i.get("not_saved"):
        lines.append(f"[{red}]{escape(i['not_saved'])}[/]")
    if i.get("url"):
        lines.append(f"[link='{render.target(i['url'])}']{escape(i['url'])}[/link]")
    lines.append(f"[{grey}]Linked[/]  " + (", ".join(
        f"[@click=app.open_{'org' if l['kind'] == 'organization' else 'person'}({l['target']!r})]"
        f"[underline]{escape(l['label'])}[/][/]" for l in i.get("links") or []) or f"[{grey}]nothing yet · l links[/]"))
    lines += ["", f"[{grey}]p plan Issues · w day · f pin · s status · i priority · e estimate · d due · t title"
                  " · l link · n new · o open in Linear · v display · z undo[/]"]
    if i.get("description"):
        lines += ["", escape(i["description"])]
    return "\n".join(lines)


def linked_issues_markup(db, kind: str, target: str) -> str:
    """The open Issues linked to an Organization or a Person (FR-IS-15), for its page in the Console and the App."""
    grey = "#928374"
    rows = issues.linked(db, kind, target)
    return "\n".join([f"[{grey}]{ICON['issues']} issues[/]"] + [
        f"[@click=app.open_issue({i['id']!r})][{grey}]{escape(i['identifier'])}[/] [underline]{escape(i['title'])}[/][/]"
        for i in rows] + ([] if rows else [f"[{grey}]none linked · l on an Issue links one[/]"]))


def org_side_markup(db, domain: str, people: list[dict], pipe: str) -> str:
    """An Organization's right pane: its Pipeline section, its People with their Identities, and its linked
    Issues while the Issues Module is on (the Console's OrganizationPage and the App's organization.page)."""
    out = (pipe + "\n\n" if pipe else "") + ("\n\n".join(
        f"[@click=app.open_person({p['id']!r})][b underline]{escape(p['name'])}[/][/]\n"
        + "\n".join(f"[#928374]{ICON[IDENTITY_ICON[i['kind']]]} {escape(i['value'])}[/]" for i in p["identities"])
        for p in people) or "[#928374]No people yet.[/]")
    if "issues" in inbox.modules_on(db):
        out += "\n\n" + linked_issues_markup(db, "organization", domain)
    return out


class IssuesPage(Page):
    """Jeremy's Issues (FR-UI-1): Linear's List with its Display options, plus Planned day and Urgency. Today's
    section is this list kept to what Today lists (FR-PL-12): planned or due today or earlier, Overdue marked.
    p runs Plan Issues, w sets one Issue's Planned day, f pins (ADR 0023)."""
    TITLE = f"{ICON['issues']} issues"
    MODULE = "issues"
    RAIL = "issues"
    KIND = "issues"
    SIDE = f"{ICON['issues']} issue"
    BINDINGS = [Binding("j", "down", "move", key_display="j/k"), Binding("k", "up", show=False),
                Binding("p", "plan_all", "plan"), Binding("w", "plan", "day"), Binding("f", "pin", "pin"),
                Binding("s", "status", "status"), Binding("i", "priority", show=False),
                Binding("e", "estimate", show=False), Binding("d", "due", show=False), Binding("t", "title", show=False),
                Binding("l", "links", "link"), Binding("n", "new", "new"), Binding("o", "open_link", show=False),
                Binding("v", "display", "display"), Binding("z", "undo_issue", show=False)]
    today = False

    def __init__(self, today: bool = False, select: str | None = None):
        super().__init__()
        self.today, self.items, self.select = today, [], select

    def compose(self):
        yield ClickTable(id="table", cursor_type="row", show_header=False)
        yield Static(id="below")

    def on_mount(self):
        self.refresh_data(self.select)

    def selectable_rows(self):
        return [n for n, (kind, _) in enumerate(self.items) if kind == "issue"]

    def focus_first(self):
        table, rows = self.query_one(DataTable), self.selectable_rows()
        table.focus()
        if rows and table.cursor_row not in rows:
            table.move_cursor(row=rows[0])
        self.show_selected()

    def view(self):
        db = self.app.db
        if self.today:
            return issues.view(db, {"grouping": "none", "completed": "none"}, today_list=True)
        return issues.view(db, issue_display())

    def refresh_data(self, select_id=None):
        if not self.query(DataTable) or not self.on_screen:
            return
        table = self.query_one(DataTable)
        keep = select_id or (self.selected() or {}).get("id")
        v = self.view()
        self.options = v["options"]
        props = ["status", "planned_day"] if self.today else self.options["properties"]
        rows = issues.flat(v)
        shown = repr((self.size.width, props, rows))
        rebuild = shown != getattr(self, "_shown", None)
        if rebuild:
            self._shown = shown
            table.clear(columns=True)
            table.add_columns("", "Issue", *[PROPERTY_LABEL[p] for p in props])
        self.items = rows
        if rebuild:
            for kind, x in rows:
                if kind == "issue":
                    mark = f"[{PALETTE['red']}]{ICON['warn']}[/] " if x["warnings"] or x.get("not_saved") else ""
                    mark += f"[b {PALETTE['red']}]overdue[/] " if x.get("overdue") else ""
                    table.add_row(f"[#928374]{escape(x['identifier'])}[/]", mark + escape(x["title"]),
                                  *[issue_cell(x, p) for p in props])
                else:
                    indent = "" if kind == "group" else "  "
                    table.add_row("", f"{indent}[b #7c6f64]{escape(x['title'].upper())}[/] [#928374]{x['count']}[/] "
                                  + capacity_markup(x.get("capacity")), *[""] * len(props))
            if not rows or not self.selectable_rows():
                table.add_row("", "[#928374]No Issues here. They come from Linear: those assigned to Jeremy.[/]",
                              *[""] * len(props))
        table.show_cursor = bool(self.selectable_rows())
        ids = [x["id"] if kind == "issue" else None for kind, x in rows]
        row = ids.index(keep) if keep in ids else (self.selectable_rows() or [0])[0]
        if rebuild or table.cursor_row != row:
            table.move_cursor(row=row)
        if self.today:
            self.capacity = issues.today_load(self.app.db)
        else:
            o = self.options
            self.query_one("#below").update(
                f"[#928374]grouped by {o['grouping'].replace('_', ' ')} · ordered by {o['ordering'].replace('_', ' ')}"
                f" · v changes the display[/]")
            self.app.main.query_one("#main").border_title = pill(self.TITLE, "blue")
        if self.host is not None:
            self.host.list_changed(self)
        if self.active:
            self.show_selected()

    def selected(self):
        if not self.items or not self.query(DataTable):
            return None
        row = self.query_one(DataTable).cursor_row
        kind, x = self.items[min(row, len(self.items) - 1)]
        return x if kind == "issue" else None

    def show_selected(self):
        i = self.selected()
        if i is None:
            return
        self.app.main.showing = f"issue:{i['id']}"
        self.app.main.show_side(issue_markup(i))

    def on_data_table_row_highlighted(self, event):
        event.stop()
        if self.active:
            self.show_selected()

    def action_down(self):
        rows, table = self.selectable_rows(), self.query_one(DataTable)
        later = [r for r in rows if r > table.cursor_row]
        if later:
            table.move_cursor(row=later[0])

    def action_up(self):
        rows, table = self.selectable_rows(), self.query_one(DataTable)
        earlier = [r for r in rows if r < table.cursor_row]
        if earlier:
            table.move_cursor(row=earlier[-1])

    def change(self, i, fields, what):
        try:
            issues.update(self.app.db, i["id"], fields, now=clock.now())
        except (KeyError, ValueError) as e:
            self.app.notify(str(e.args[0] if e.args else e), severity="error")
            return
        self.app.notify(f"{i['identifier']}: {what}. Linear updates in a moment · z undoes")
        self.refresh_data(i["id"])

    def action_plan(self):
        i = self.selected()
        if i is None:
            return

        def go(text):
            if text is None:
                return
            t = text.strip().lower()
            day = {"today": issues.today(), "tomorrow": issues.today() + timedelta(days=1)}.get(t)
            if day is None and t in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
                n = ("mon", "tue", "wed", "thu", "fri", "sat", "sun").index(t)
                day = issues.today() + timedelta(days=(n - issues.today().weekday()) % 7 or 7)
            try:
                value = None if t == "none" else (day or date.fromisoformat(t)).isoformat()
                issues.plan(self.app.db, i["id"], value, now=clock.now())
            except ValueError:
                return self.app.notify("A Planned day is YYYY-MM-DD, today, tomorrow, mon…sun, or none.", severity="error")
            self.app.notify(f"{i['identifier']}: " + (f"planned for {value}" if value else "Unplanned"))
            self.refresh_data(i["id"])
        self.app.push_screen(Ask(f"Plan {i['identifier']} for", "today, tomorrow, mon…sun, YYYY-MM-DD, none"), go)

    def action_plan_all(self):
        """p: Plan Issues (ADR 0023): every open Issue that is not Pinned gets a Planned day."""
        try:
            n = issues.plan_all(self.app.db, now=clock.now())
        except inbox.ModuleDisabled as e:
            return self.app.notify(str(e), severity="warning")
        if not n:
            return self.app.notify("Plan Issues: every Issue already sits on its day.")
        self.app.offer_undo(f"Planned {n} Issue{'s' if n != 1 else ''}.")
        self.refresh_data()

    def action_pin(self):
        """f: pin or unpin the Issue; Plan Issues leaves a Pinned Issue alone (FR-PL-9)."""
        i = self.selected()
        if i is None:
            return
        issues.pin(self.app.db, i["id"], not i.get("pinned"), now=clock.now())
        self.app.offer_undo(f"{i['identifier']}: " + ("unpinned" if i.get("pinned") else "pinned"))
        self.refresh_data(i["id"])

    def action_status(self):
        i = self.selected()
        if i is None:
            return
        opts = [(r["id"], escape(r["name"])) for r in self.app.db.execute(
            "SELECT id, name FROM issue_statuses WHERE team_id = ? ORDER BY position", (i["team_id"],))]
        self.app.push_screen(Pick(f"Status of {i['identifier']}", opts),
                             lambda sid: sid and self.change(i, {"state_id": sid}, "status changed"))

    def action_priority(self):
        i = self.selected()
        if i is None:
            return
        opts = [(str(n), issues.PRIORITY_NAMES[n].title()) for n in issues.PRIORITY_ORDER]
        self.app.push_screen(Pick(f"Priority of {i['identifier']}", opts),
                             lambda n: n and self.change(i, {"priority": int(n)}, "priority changed"))

    def ask_field(self, field, label, hint, parse):
        i = self.selected()
        if i is None:
            return

        def go(text):
            if text is None:
                return
            try:
                value = parse(text)
            except ValueError:
                return self.app.notify(f"{label}: {hint}", severity="error")
            self.change(i, {field: value}, f"{label.lower()} changed")
        self.app.push_screen(Ask(f"{label} of {i['identifier']}", hint), go)

    def action_estimate(self):
        self.ask_field("estimate", "Estimate", "whole points (1 point = 30 minutes), or none",
                       lambda t: None if t.lower() == "none" else int(t))

    def action_due(self):
        self.ask_field("due_date", "Due date", "YYYY-MM-DD, or none",
                       lambda t: None if t.lower() == "none" else date.fromisoformat(t).isoformat())

    def action_title(self):
        self.ask_field("title", "Title", "the new title", lambda t: t)

    def action_links(self):
        """l: link the Issue to an Organization or a Person, or remove one of its Issue links (FR-IS-14)."""
        i = self.selected()
        if i is None:
            return
        names = {f"{l['kind']}:{l['target']}": l["label"] for l in i.get("links") or []}

        def write(fn, value, label, verb):
            kind, target = value.split(":", 1)
            try:
                fn(self.app.db, i["id"], kind, target, now=clock.now())
            except (KeyError, ValueError, inbox.ModuleDisabled) as e:
                return self.app.notify(str(e.args[0] if e.args else e), severity="error")
            self.app.offer_undo(f"{i['identifier']}: {verb} {label}")
            self.refresh_data(i["id"])

        def found(text):
            if not text:
                return
            matches = issues.link_candidates(self.app.db, text)
            if not matches:
                return self.app.notify(f"No Organization or Person matches {text}.", severity="error")
            if len(matches) == 1:
                return write(issues.link, matches[0][0], matches[0][1].split(" · ", 1)[1], "linked to")
            labels = dict(matches)
            self.app.push_screen(Pick(f"Link {i['identifier']} to", [(v, escape(l)) for v, l in matches]),
                                 lambda v: v and write(issues.link, v, labels[v].split(" · ", 1)[1], "linked to"))

        def picked(choice):
            if choice == "add":
                self.app.push_screen(Ask(f"Link {i['identifier']} to", "an Organization or a Person: name, domain, "
                                         "email address or phone number"), found)
            elif choice:
                write(issues.unlink, choice, names[choice], "unlinked from")
        self.app.push_screen(Pick(f"Links · {i['identifier']}", [("add", "+ link an Organization or Person…")] + [
            (v, f"− unlink {escape(n)}") for v, n in names.items()]), picked)

    def action_new(self):
        teams = self.app.db.execute("SELECT DISTINCT team_id, json_extract(data, '$.team_key') AS key FROM issues"
                                    " WHERE key IS NOT NULL ORDER BY key").fetchall()
        if not teams:
            return self.app.notify("No team known yet: Issues arrive from Linear first.", severity="warning")

        def titled(team_id):
            if team_id is None:
                return

            def go(title):
                if not title:
                    return
                import uuid
                try:
                    issues.create(self.app.db, str(uuid.uuid4()), team_id, title, now=clock.now())
                except ValueError as e:
                    return self.app.notify(str(e), severity="error")
                self.app.notify("New Issue: its identifier arrives when Linear confirms.")
                self.refresh_data()
            self.app.push_screen(Ask("New Issue", "title"), go)
        self.app.push_screen(Pick("New Issue in team", [(t["team_id"], escape(t["key"])) for t in teams]), titled)

    def action_open_link(self):
        i = self.selected()
        url = i and i.get("url")
        self.app.notify(f"[link='{render.target(url)}']{escape(url)}[/link]" if url else "No Linear link yet.")

    def action_undo_issue(self):
        """z: Undo the newest Command, as everywhere else (ADR 0021); a Plan Issues run undoes whole."""
        self.app.action_undo()

    def action_display(self):
        o = issue_display()
        opts = [(f"grouping={g}", f"Group by {g.replace('_', ' ')}") for g in issues.GROUPINGS]
        opts += [(f"subgrouping={g}", f"Sub-group by {g.replace('_', ' ')}") for g in issues.GROUPINGS]
        opts += [(f"ordering={g}", f"Order by {g.replace('_', ' ')}") for g in issues.ORDERINGS]
        opts += [(f"completed={g}", f"Completed: {g}") for g in issues.COMPLETED]
        opts += [("sub_issues", ("Hide" if o["sub_issues"] else "Show") + " sub-issues"),
                 ("empty_groups", ("Hide" if o["empty_groups"] else "Show") + " empty groups")]
        opts += [(f"property={p}", ("Hide " if p in o["properties"] else "Show ") + PROPERTY_LABEL[p].lower())
                 for p in issues.PROPERTIES]

        def go(choice):
            if not choice:
                return
            if choice in ("sub_issues", "empty_groups"):
                o[choice] = not o[choice]
            elif choice.startswith("property="):
                p = choice.split("=", 1)[1]
                o["properties"] = [x for x in o["properties"] if x != p] if p in o["properties"] else o["properties"] + [p]
            else:
                k, v = choice.split("=", 1)
                o[k] = v
            save_issue_display(issues.display(o))
            self._shown = None
            self.refresh_data()
        self.app.push_screen(Pick("Display options", opts), go)


class ActionQueuePage(TablePage):
    """The Action Queue (ADR 0022): every Action that waits for a time, as one timeline: Upcoming furthest ahead
    first, In flight, then Sent from the last 7 days. Each day counts its Actions by kind; Enter opens the record
    behind a row. It opens at now. The Command log has no page; `comms-terminal history` reads it."""
    TITLE = f"{ICON['actions']} action queue"
    RAIL = "actions"
    SIDE = f"{ICON['actions']} action"
    COLUMNS = ("", "What", "Target")  # the outcome rides with What, so the target keeps the width
    EMPTY = "Nothing is scheduled to happen by itself."
    SECTION = {"upcoming": "Upcoming", "in_flight": "In flight", "sent": "Sent"}
    OUTCOME = {"confirmed": "#6c782e", "refused": "#c14a4a", "unknown": "#b47109"}

    MARK = {"confirmed": "✓", "refused": "✗", "unknown": "?"}

    EMPTY_SECTION = {"upcoming": "Nothing scheduled", "in_flight": "Nothing in flight",
                     "sent": "Nothing sent in the last 7 days"}

    def rows(self):
        """Three sections, always shown, each a band with its count; a muted header per day with its counts by kind
        and the rows under it; a NOW bar between the future (Upcoming) and the rest (PRD 2026-11-08-action-queue)."""
        out = []
        found = actions.queue(self.app.db)
        counts = actions.counts(found)
        teal = "#45707a"
        for section in actions.SECTIONS:
            mine = [r for r in found if r["section"] == section]
            words = f"{self.SECTION[section].upper()} · " + ("last 7 days · " if section == "sent" else "") + str(len(mine))
            faded = section == "sent"  # Sent is the past: faded (Jeremy, 2026-11-08)
            out.append(({"header": section}, ("", f"[b #a89984]{words}[/]" if faded else f"[b]{words}[/]", "")))
            if not mine:
                out.append(({"header": f"{section}:empty"}, ("", f"[#a89984]  {self.EMPTY_SECTION[section]}[/]", "")))
            day = None
            for r in mine:
                if r["day"] != day:
                    day = r["day"]
                    n = " · ".join(f"{k} {c}" for k, c in counts[day].items())
                    out.append(({"header": f"{section}:{day}"}, ("", f"[{'#bdae93' if faded else '#7c6f64'}]  {date.fromisoformat(day):%a %b %-d}[/]",
                                                                 f"[{'#d5c4a1' if faded else '#a89984'}]{n}[/]")))
                mark = f"[{self.OUTCOME[r['outcome']]}]{self.MARK[r['outcome']]}[/] " if r["outcome"] else "  "
                what = f"[#a89984]{escape(r['what'])}[/]" if faded else escape(r["what"])
                target = f"[#a89984]{escape(r['target'] or '')}[/]" if faded else escape(r["target"] or "")
                at = datetime.fromisoformat(r["at"]).astimezone(sequences.LOCAL)
                out.append((r, (f"[{'#bdae93' if faded else '#928374'}]{at:%H:%M}[/]", f"  {mark}{what}", target)))
            if section == "upcoming":
                now = clock.now().astimezone(sequences.LOCAL)
                out.append(({"header": "now"}, (f"[b {teal}]NOW[/]", f"[b {teal}]{now:%H:%M} {'━' * 14}[/]", f"[{teal}]{'━' * 30}[/]")))
        return out

    def now_row(self) -> int:
        """The first row at or after now: In flight, else the first Sent row, else the last."""
        for n, (r, _) in enumerate(self.items):
            if "header" not in r and r["section"] != "upcoming":
                return n
        return max(len(self.items) - 1, 0)

    def on_mount(self):
        super().on_mount()
        if self.items:
            self.query_one(DataTable).move_cursor(row=self.now_row())

    def show_selected(self):
        r = self.selected()
        if not r or "header" in r:
            return
        when = datetime.fromisoformat(r["at"]).astimezone(sequences.LOCAL)
        self.app.main.show_side(f"[b]{escape(r['what'])}[/]  {escape(r['target'] or '')}\n\n"
                                f"[#928374]{self.SECTION[r['section']]}[/]  {when:%a %b %-d %H:%M}\n"
                                + (f"[#928374]Outcome[/]  {r['outcome']}\n" if r["outcome"] else "")
                                + (f"\n[{PALETTE['red']}]{escape(r['error'])}[/]" if r["error"] else ""))

    def on_data_table_row_highlighted(self, event):
        event.stop()
        self.show_selected()

    def refresh_data(self):
        super().refresh_data()
        self.show_selected()

    def open(self, r):
        """Enter: the record behind the row, where it lives."""
        if "header" in r or r["target_id"] is None:
            return
        kind, rid = r["target_kind"], r["target_id"]
        if kind == "thread":
            self.app.main.open_thread(rid)
        elif kind == "person":
            self.app.main.open(lambda: PersonPage(rid))
        elif kind in ("task", "draft"):
            page = TasksPage() if kind == "task" else DraftsPage()
            self.app.main.open(lambda: page)
            self.app.call_after_refresh(lambda: page.refresh_data(select_id=rid))


# --- Calendar (ADR 0005) -------------------------------------------------------

CAL_LINES = 4  # Event lines in a day cell; the rest show as +N
CAL_COUNTS = (("task", "tasks"), ("snooze", "SNOOZED"), ("draft", "edited"), ("enrollment", "sequence"),
              ("issue", "issues"), ("promise", "promise"), ("prep", "promise"))


def cal_by_day(items) -> dict:
    """Calendar Items by local day; an Event that spans days is on each of them."""
    out = {}
    for i in items:
        day = last = i["at"].date()
        if i["kind"] == "event":
            last = max(day, (clock.local(i["end"]) - timedelta(microseconds=1)).date())
        while day <= last:
            out.setdefault(day, []).append(i)
            day += timedelta(days=1)
    return out


def cal_time(value) -> str:
    """10:00 -> 10, 9:30 -> 9:30: the shortest clear start in a day cell."""
    t = clock.local(value)
    return f"{t.hour}" if t.minute == 0 else f"{t.hour}:{t.minute:02}"


def cal_style(e) -> str:
    return ("strike #a89984" if e["deleted_at"] else "#a89984" if e["state"] == "DECLINED" else
            "#45707a" if e["all_day"] else "#654735")


def cal_mark(e) -> str:
    return "?" if e["state"] == "NEEDS-ACTION" else "~" if e["state"] == "TENTATIVE" else ""


CAL_KIND = {"outside": "blue", "internal": "purple", "block": "yellow", "allday": "green"}  # chip colours (NFR-CAL-2)
CAL_LABEL = {"promise": "orange", "prep": "orange"}  # a non-Event item's label colour; the rest are aqua


def cal_span(style: str, text: str) -> str:
    return f"[{style}]{escape(text)}[/]" if style else escape(text)


def cal_fit(text: str, width: int) -> str:
    """Cut or pad to `width` terminal cells: a wide emoji in a title must not push the next day over."""
    return set_cell_size(set_cell_size(text, width - 1) + "…", width) if cell_len(text) > width else set_cell_size(text, width)


CAL_CHIP_LINES = 2  # a chip wraps its title onto a second line before it cuts it


def cal_clock(hhmm: str) -> str:
    """10:00 -> 10h, 09:30 -> 9h30 (Jeremy's format): short, so more of the title fits."""
    h, m = hhmm.split(":")
    return f"{int(h)}h" if m == "00" else f"{int(h)}h{m}"


def cal_wrap(text: str, width: int) -> list[str]:
    """`text` on up to CAL_CHIP_LINES lines of `width` cells, the last cut with … if it still does not fit."""
    lines = textwrap.wrap(text, width, max_lines=CAL_CHIP_LINES, placeholder="…") or [""]
    return [cal_fit(line, width) for line in lines]


def cal_chip(c: dict, width: int, chosen: bool = False, out: bool = False, hover: bool = False,
             ground: str = "") -> list[str]:
    """One chip (calendar.chip) as lines of `width` cells: an Event's kind bar and tint, or a non-Event's coloured
    label (FR-CAL-3); the start time quieter than the title; repeats, items over and other months' days faded;
    declined dashed and struck; `?` unanswered; a long title wraps onto a second line. The chip under the pointer
    is bold (FR-CAL-9); `ground` is the day's own background behind an untinted chip."""
    flags = (" dim" if c["faded"] or c["past"] or out else "") + (" reverse" if chosen else "") + (" b" if hover else "")
    when = f"{cal_clock(c['time'])} " if c["time"] else ""
    if c["label"] is None:
        colour = PALETTE[CAL_KIND[c["kind"]]]
        bg = f" on {ground}" if c["declined"] and ground else "" if c["declined"] else f" on {PALETTE[CAL_KIND[c['kind']] + '_bg']}"
        fg = PALETTE["grey1"] if c["declined"] or c["deleted"] else PALETTE["fg1"]
        strike = " strike" if c["declined"] or c["deleted"] else ""
        bar = cal_span(f"{colour}{bg}{flags}", "┆" if c["declined"] else "▌")
        lines = cal_wrap(f"{when}{'?' if c['unanswered'] else ''}{c['title']}", width - 1)
        head = len(when) if lines[0].startswith(when) else 0
        return [bar + cal_span(f"{PALETTE['grey2']}{bg}{flags}", lines[0][:head])
                + cal_span(f"{fg}{bg}{strike}{flags}", lines[0][head:])] + [
            bar + cal_span(f"{fg}{bg}{strike}{flags}", line) for line in lines[1:]]
    bg = f" on {ground}" if ground else ""
    lines = cal_wrap(f" {when}{c['label']} {c['title']}", width)
    t, head = len(f" {when}"), len(f" {when}{c['label']}")
    label = PALETTE[CAL_LABEL.get(c["kind"], "aqua")]
    return [cal_span(f"{PALETTE['grey2']}{bg}{flags}", lines[0][:t]) + cal_span(f"{label}{bg}{flags}", lines[0][t:head])
            + cal_span(f"{PALETTE['fg0']}{bg}{flags}", lines[0][head:])] + [
        cal_span(f"{PALETTE['fg0']}{bg}{flags}", line) for line in lines[1:]]


def cal_rule(widths: list[int], below: int | None, above: int | None) -> str:
    """The line between two weeks: the selected day's outline closes under it (└─┘) or opens over it (┌─┐)."""
    out = []
    for col, w in enumerate(widths):
        corners = "└┘" if col == below else "┌┐" if col == above else None
        if corners:
            out.append(cal_span(f"b {PALETTE['blue']}", corners[0] + "─" * (w - 1) + corners[1]))
        else:
            out.append(cal_span(PALETTE["bg5"], ("" if col and (col - 1) in (below, above) else "─") + "─" * (w - 1)))
    return "".join(out) + ("" if len(widths) - 1 in (below, above) else cal_span(PALETTE["bg5"], "─"))


def cal_selected(week: list, cursor: date) -> int | None:
    return next((n for n, c in enumerate(week) if c["date"] == cursor.isoformat()), None)


def cal_week(week: list, widths: list[int], cursor: date, item: int | None, next_week: list | None = None,
             hover: tuple | None = None) -> str:
    """One week row of calendar.month: each day's date and every chip (FR-CAL-11: the row grows to fit), Saturday
    and Sunday on a quieter ground, the selected day outlined, the rule under the week. `hover` is (col, chip)
    under the pointer: that chip is bold, that day's date underlined."""
    sel = cal_selected(week, cursor)
    cells, grounds = [], []
    for col, (cell, width) in enumerate(zip(week, widths)):
        day, out = date.fromisoformat(cell["date"]), not cell["in_month"]
        ground = PALETTE["bg2"] if col >= 5 else ""
        on = f" on {ground}" if ground else ""
        num = f"{day.day}" + (f" {day:%b}" if day.day == 1 else "")
        under = " underline" if hover and hover[0] == col else ""
        style = (f"b {PALETTE['bg0']} on {PALETTE['red']}" if cell["today"] else
                 f"b {PALETTE['fg1'] if col == sel else PALETTE['grey0'] if out else PALETTE['grey1']}{on}{under}")
        lines = [cal_span(ground and f"on {ground}", " ") + cal_span(style, num)
                 + cal_span(ground and f"on {ground}", " " * max(0, width - 2 - cell_len(num)))]
        open_ = col == sel and item is not None  # an entered day lists its todos; otherwise one "N todos" line on top
        if cell["todos"] and not open_:
            lines.append(cal_span(f"{PALETTE['aqua']}{' dim' if out else ''}{' b' if hover == (col, 0) else ''}"
                                  f"{' on ' + ground if ground else ''}", cal_fit(cal_todos(cell), width - 1)))
        skip = 0 if open_ else len(cell["todos"])  # indexes count every item, todos first
        for n, c in enumerate(cell_items(cell, open_), skip):
            lines += cal_chip(c, width - 1, col == sel and item == n, out, bool(hover) and hover == (col, n), ground)
        cells.append(lines)
        grounds.append(ground)
    rows = max(3, max(map(len, cells)))
    edge = lambda k: cal_span(f"b {PALETTE['blue']}" if sel is not None and k in (sel, sel + 1) else PALETTE["bg5"], "│")  # noqa: E731
    blank = lambda w, g: cal_span(g and f"on {g}", " " * (w - 1))  # noqa: E731
    body = "\n".join(edge(0) + "".join(
        (lines[r] if r < len(lines) else blank(w, g)) + edge(k + 1)
        for k, (lines, w, g) in enumerate(zip(cells, widths, grounds))) for r in range(rows))
    return body + "\n" + cal_rule(widths, sel, cal_selected(next_week, cursor) if next_week else None)


def cal_todos(cell: dict) -> str:
    n = len(cell["todos"])
    return f" {n} todo{'' if n == 1 else 's'}"


def cell_items(cell: dict, open_: bool) -> list:
    """What a day's items are: its todos once the day is entered (Jeremy: todos on top), then its Events."""
    return (cell["todos"] if open_ else []) + cell["chips"]


def cal_hit(cell: dict, width: int, y: int, open_: bool = False) -> int | None:
    """The item under line `y` of a day cell (line 0 is the date), or None; the "N todos" line is the first todo.
    Indexes count every item, todos first, as MonthGrid.items does."""
    if y < 1:
        return None
    line, skip = 1, 0
    if cell["todos"] and not open_:
        if y == 1:
            return 0
        line, skip = 2, len(cell["todos"])
    for n, c in enumerate(cell_items(cell, open_), skip):
        line += len(cal_chip(c, width - 1))
        if y < line:
            return n
    return None


class CalWeek(Static):
    """One week row; a click selects the day under it, or its chip, and a double-click opens the chip (FR-CAL-9)."""

    def __init__(self, n: int):
        super().__init__(classes="calweek")
        self.n = n

    def col_at(self, x: int) -> int:
        edges = list(accumulate(self.parent.widths(), initial=1))[1:]
        return next((n for n, e in enumerate(edges) if x < e), 6)

    def on_click(self, event):
        self.parent.click(self.n, self.col_at(event.x), event.y, event.chain)

    def on_mouse_move(self, event):
        grid, col = self.parent, self.col_at(event.x)
        cell = grid.weeks[self.n][col]
        open_ = cell["date"] == grid.cursor.isoformat() and grid.item is not None
        grid.hover_at((self.n, col, cal_hit(cell, grid.widths()[col], event.y, open_)))

    def on_leave(self, _):
        self.parent.hover_at(None)


class CalHead(Static):
    """The month's name with ‹ › and Today, each clickable (FR-CAL-9)."""

    def action_prev(self):
        self.app.main.query_one(MonthGrid).action_month(-1)

    def action_next(self):
        self.app.main.query_one(MonthGrid).action_month(1)

    def action_today(self):
        self.app.main.query_one(MonthGrid).action_today()


class MonthGrid(VerticalScroll, can_focus=True):
    """The Calendar's month (FR-CAL-1..11): one row per week, grown to fit its busiest day, the cursor on a day.
    Enter steps into the day so up and down pick its items; Escape steps back out (FR-CAL-8)."""
    BINDINGS = [Binding("h", "move(-1)", "day", key_display="←/→"), Binding("l", "move(1)", show=False),
                Binding("j", "move(7)", "week", key_display="↑/↓"), Binding("k", "move(-7)", show=False),
                Binding("down", "move(7)", show=False), Binding("up", "move(-7)", show=False),
                Binding("left_curly_bracket", "month(-1)", "month", key_display="{/}"),
                Binding("right_curly_bracket", "month(1)", show=False), Binding("t", "today", "today"),
                Binding("enter", "enter", "open"), Binding("o", "join", "join link"),
                Binding("tab", "rail", show=False), Binding("escape", "back", show=False)]

    def __init__(self):
        super().__init__(id="monthgrid")
        self.cursor = clock.local().date()
        self.first = self.cursor.replace(day=1)
        self.weeks, self.item, self.hover = [], None, None

    def on_mount(self):
        self.load()

    def on_resize(self, _):
        self.draw()

    def widths(self) -> list[int]:
        """Seven day widths (each with its right border) filling the page after the left border (FR-CAL-1)."""
        base, extra = divmod(max(56, self.scrollable_content_region.width - 1), 7)  # inside the scrollbar
        return [base + (n < extra) for n in range(7)]

    def load(self):
        """Lay out the month (calendar.month) and draw it."""
        self.weeks = cal.month(self.app.db, self.first)
        if len(self.children) != len(self.weeks):
            self.remove_children()
            self.mount_all([CalWeek(n) for n in range(len(self.weeks))])
        self.draw()

    def draw(self):
        if not self.size.width:
            return
        widths = self.widths()
        page = self.parent
        page.query_one("#calhead").update(
            f"[b {PALETTE['fg1']}]{self.first:%B %Y}[/]   [@click=prev] ‹ [/] [@click=today] Today [/] [@click=next] › [/]")
        this_week = [c["today"] for w in self.weeks for c in w]
        today_col = this_week.index(True) % 7 if True in this_week else None
        page.query_one("#calweekdays").update(" " + "".join(
            cal_span(f"b {PALETTE['red']}" if n == today_col else PALETTE["grey1"], cal_fit(f" {d}", w))
            for n, (d, w) in enumerate(zip(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"), widths)))
            + "\n" + cal_rule(widths, None, cal_selected(self.weeks[0], self.cursor) if self.weeks else None))
        for n, (widget, week) in enumerate(zip(self.children, self.weeks)):
            nxt = self.weeks[n + 1] if n + 1 < len(self.weeks) else None
            hover = self.hover[1:] if self.hover and self.hover[0] == n else None
            widget.update(cal_week(week, widths, self.cursor, self.item, nxt, hover))

    def cell(self, day: date | None = None) -> dict:
        key = (day or self.cursor).isoformat()
        return next(c for week in self.weeks for c in week if c["date"] == key)

    def items(self) -> list:
        return cell_items(self.cell(), True)

    def chosen(self) -> dict | None:
        items = self.items()
        return items[self.item] if self.item is not None and self.item < len(items) else None

    def set_cursor(self, day: date, item: int | None = None):
        self.cursor, self.item = day, item
        if day.replace(day=1) != self.first:  # a day of another month shows that month (AS-CAL-4)
            self.first = day.replace(day=1)
            self.load()
        else:
            self.draw()
        week = next((n for n, w in enumerate(self.weeks) if any(c["date"] == day.isoformat() for c in w)), None)
        if week is not None:
            self.scroll_to_widget(self.children[week], animate=False)

    def hover_at(self, target):
        if target != self.hover:  # redraw only when the pointer moves onto another chip or day
            self.hover = target
            self.draw()

    def click(self, week: int, col: int, y: int, chain: int):
        cell = self.weeks[week][min(col, 6)]
        item = cal_hit(cell, self.widths()[min(col, 6)], y, cell["date"] == self.cursor.isoformat() and self.item is not None)
        self.focus()
        self.set_cursor(date.fromisoformat(cell["date"]), item)
        if item is not None and chain >= 2:
            self.action_enter()

    def action_move(self, days):
        items = self.items()
        if self.item is not None and abs(days) == 7:  # inside a day, up and down step through its items
            self.item = max(0, min(len(items) - 1, self.item + (1 if days > 0 else -1)))
            self.draw()
        else:
            self.set_cursor(self.cursor + timedelta(days=days))

    def action_month(self, step):
        first = self.first
        self.set_cursor((first + timedelta(days=32)).replace(day=1) if step > 0 else (first - timedelta(days=1)).replace(day=1))

    def action_today(self):
        self.set_cursor(clock.local().date())

    def action_enter(self):
        if self.item is None:
            if self.items():
                self.item = 0
                self.draw()
        elif c := self.chosen():
            cal_chip_open(self.app, c)

    def action_join(self):
        c = self.chosen() or next((c for c in self.cell()["chips"] if c.get("join_url") and not c["past"]), None)
        url = c and c.get("join_url")
        self.app.notify(f"[link='{render.target(url)}']{escape(url)}[/link]" if url else "No join link for this.")

    def action_rail(self):
        self.app.main.rail.focus()

    def action_back(self):
        if self.item is not None:
            self.item = None
            self.draw()
        else:
            self.app.main.back()


def cal_chip_open(app, c):
    """Open a chip where it lives: an Event's page, else as cal_open opens its Calendar Item."""
    if c["label"] is None:
        e = cal.current(app.db, c["event"])
        if e is None:
            app.notify("This Event is unavailable.")
            return
        app.main.open(lambda: EventPage({**e, "kind": "event", "type": e["kind"], "at": clock.local(e["start"])}))
    else:
        cal_open(app, c)


def cal_line(i) -> str:
    """One Calendar Item in the day pane."""
    grey = PALETTE["grey1"]
    if i["kind"] != "event":
        icon = dict(CAL_COUNTS)[i["kind"]]
        when = "" if i["all_day"] else f"{i['at']:%H:%M}  "
        what = {"task": "Task", "snooze": "wakes", "draft": "sends", "enrollment": "starts", "issue": "planned",
                "promise": "due", "prep": "prep"}[i["kind"]]
        return f"[{grey}]{when}{ICON[icon]} {what}[/]  {escape(i['title'])}"
    when = "all day" if i["all_day"] else f"{clock.local(i['start']):%H:%M}–{clock.local(i['end']):%H:%M}"
    state = {"NEEDS-ACTION": "unanswered", "TENTATIVE": "maybe", "DECLINED": "declined"}.get(i["state"], "")
    tags = " · ".join(t for t in (i["type"] if i["type"] == "block" else "", state,
                                  "deleted" if i["deleted_at"] else "") if t)
    where = i["location"].split("\n")[0][:40]
    who = len(i["attendees"])
    sub = " · ".join(t for t in (where, f"{who} people" if who > 1 else "", ICON["link"] if i["join_url"] else "") if t)
    return (f"[{grey}]{when}[/]  [{cal_style(i)}]{escape(i['title'])}[/]" + (f"  [{grey}]{tags}[/]" if tags else "")
            + (f"\n        [{grey}]{escape(sub)}[/]" if sub else ""))


def cal_open(app, i):
    """Open a Calendar Item where it lives: an Event's details, a Thread, a Task, a Draft, or a Person."""
    main = app.main
    if i["kind"] == "event":
        main.open(lambda: EventPage(i))
    elif i["kind"] == "snooze":
        main.open_thread(i["ref"])
    elif i["kind"] == "enrollment":
        main.open_person(i["ref"])
    elif i["kind"] == "prep" and i.get("event") and (e := cal.current(app.db, i["event"])):
        main.open(lambda: EventPage({**e, "kind": "event", "type": e["kind"], "at": clock.local(e["start"])}))
    elif i["kind"] in ("promise", "prep"):  # a Promise, or a Prep without its Event, opens on the Promises page
        main.open(PromisesPage)
    elif i["kind"] == "issue":  # a planned Issue opens on the Issues page (FR-UI-3)
        page = IssuesPage()
        main.open(lambda: page)
        app.call_after_refresh(lambda: app.call_after_refresh(lambda: page.refresh_data(i["ref"])))
    else:  # a Task, or a scheduled send: its Task's when it is an email Task's (decision #146), else the Draft
        task = i.get("task") or (i["ref"] if i["kind"] == "task" else None)
        page = TasksPage() if task else DraftsPage()
        main.open(lambda: page)
        app.call_after_refresh(lambda: app.call_after_refresh(lambda: page.refresh_data(select_id=task or i["ref"])))


class CalendarPage(Page):
    """Jeremy's work calendar (ADR 0005): the month at full width, no day pane (FR-CAL-1, FR-CAL-16)."""
    RAIL = "calendar"
    TITLE = f"{ICON['calendar']} calendar"

    def compose(self):
        yield Static(id="calbanner")
        yield CalHead(id="calhead")
        yield Static(id="calweekdays")
        yield MonthGrid()

    def on_mount(self):
        self.refresh_data()

    def focus_first(self):
        self.query_one(MonthGrid).focus()

    def refresh_data(self):
        p, why = cal.provider(self.app.db), cal.broken(self.app.db)
        banner = self.query_one("#calbanner")
        if p is None:
            banner.update(f"[{PALETTE['grey1']}]No Event provider yet: add the google-calendar-ics credential "
                          "(runbook §3g).[/]")
        elif why:
            since = clock.local(datetime.fromisoformat(p["ok_at"])).strftime("%a %H:%M") if p["ok_at"] else "earlier"
            banner.update(f"[b {PALETTE['bg0']} on {PALETTE['red']}] {ICON['broken']} Google Calendar unreachable [/]"
                          f" [{PALETTE['grey1']}]{escape(why)} · showing the copy as of {since}[/]")
        else:
            banner.update("")
        banner.display = p is None or bool(why)
        self.query_one(MonthGrid).load()


def event_markup(db, e: dict) -> tuple[str, list[str], list[str]]:
    """An Event page's body as Console markup, with the attendees' emails (not Jeremy's) and their known
    Organization domains for its Context sections."""
    b = PALETTE
    start, end = clock.local(e["start"]), clock.local(e["end"])
    when = (f"{start:%a %b %-d} · all day" if e["all_day"] else f"{start:%a %b %-d} · {start:%H:%M}–{end:%H:%M}")
    state = {"ACCEPTED": "Accepted", "TENTATIVE": "Tentative", "NEEDS-ACTION": "Unanswered",
             "DECLINED": "Declined"}.get(e["state"], e["state"].title())
    out = [f"[b {b['blue']}]{escape(e['title'])}[/]  [{b['grey1']}]\\[{state}][/]",
           f"{when}" + (" · repeats" if e["repeats"] else ""),
           f"[{b['grey1']}]{ICON['calendar']} [b]i[/] respond[/]"]
    if e["location"]:
        out.append(escape(e["location"]))
    if e["join_url"]:
        out.append(f"[{b['grey1']}]Join[/] [link='{render.target(e['join_url'])}']{escape(e['join_url'])}[/link]  [{b['grey1']}](o)[/]")
    mine = cal.me(db)
    if e["organizer"]:
        out.append(f"[{b['grey1']}]Organizer[/] {event_who(db, e['organizer']['email'], e['organizer']['name'])}")
    people = e["attendees"]
    if people:
        out.append(f"\n[{b['grey1']}]{ICON['people']} attendees ({len(people)})[/]")
        answer = {"ACCEPTED": "Accepted", "TENTATIVE": "Maybe", "NEEDS-ACTION": "Unanswered", "DECLINED": "Declined"}
        for a in people:
            out.append(f"  {event_who(db, a['email'], a['name'])}  [{b['grey1']}]{answer.get(a['state'], a['state'].title())}[/]")
    domains = sorted({inbox._org(a["email"].split("@")[1]) for a in people if a["email"] not in mine and "@" in a["email"]})
    known = [r["domain"] for r in db.execute(f"SELECT domain FROM organizations WHERE domain IN ({','.join('?' * len(domains))})",
                                                domains)] if domains else []
    if known:
        out.append(f"\n[{b['grey1']}]{ICON['organizations']} organizations[/]\n" + ", ".join(
            f"[@click=app.open_org('{d}')][underline]{escape(d)}[/][/]" for d in known))
    if e["description"]:
        text, boiler = (e["description"].split("-::~", 1) + [""])[:2]  # Google's Meet/Zoom footer folds away
        shown, trimmed = render.html_body(text) if "<" in text else render.text_body(text)
        out.append(f"\n[{b['grey1']}]description[/]\n{shown}" + (f"\n[{b['grey1']}]•••[/]" if boiler or trimmed else ""))
    emails = sorted({a["email"] for a in people if a["email"] not in mine})
    return "\n".join(out), emails, known


def event_who(db, email, name) -> str:
    r = db.execute("SELECT person_id FROM identities WHERE kind = 'email' AND value = ? AND person_id IS NOT NULL",
                   (email,)).fetchone()
    name = "" if name.lower() == email else name
    label = escape(name or email) + (" (you)" if email in cal.me(db) else "")
    if r is None:
        return f"{label}" + (f" [{PALETTE['grey1']}]{escape(email)}[/]" if name else "")
    p = inbox.person_view(db, r[0])
    open_ = [t for t in p["threads"] if t.status in ("TODO", "SNOOZED")]
    extra = " · ".join(t for t in (f"{len(open_)} open Threads" if open_ else "",
                                   "Case: " + ", ".join(p["cases"]) if p["cases"] else "") if t)
    return (f"[@click=app.open_person({r[0]!r})][underline]{label}[/][/]"
            + (f" [{PALETTE['grey1']}]{escape(extra)}[/]" if extra else ""))


class EventPage(Page):
    """One Event: when, where, the join link, who comes with their answers (linked to People, Threads, Cases,
    Organizations), the description, and the Context sources' view of its people beside it."""
    BINDINGS = [Binding("escape", "back", "back"), Binding("o", "join", "join link"), Binding("i", "respond", "respond"),
                Binding("j", "scroll(1)", "scroll", key_display="j/k"), Binding("k", "scroll(-1)", show=False)]
    SIDE = f"{ICON['tana']} context"
    RAIL = "calendar"

    def __init__(self, event: dict):
        super().__init__()
        self.event, self.TITLE = event, f"{ICON['calendar']} event"
        self.event_available = True

    def compose(self):
        with TextScroll(id="eventscroll"):
            yield Static(id="eventbody")

    def on_mount(self):
        self.refresh_data()

    def focus_first(self):
        self.query_one("#eventscroll").focus()

    def refresh_data(self):
        db, e, b = self.app.db, self.event, PALETTE
        fresh = cal.current(db, e)
        if fresh is not None:
            self.event = {**fresh, "kind": "event", "type": fresh["kind"], "at": clock.local(fresh["start"])}
        self.event_available = fresh is not None and not fresh["deleted_at"]
        reason = "This Event is deleted." if fresh and fresh["deleted_at"] else "This Event is unavailable."
        if self.app.respond_target == {"event_uid": e["uid"]} and (
                not self.event_available or self.event != e):
            self.app.respond_target, self.app.respond_whole_series = None, False
            self.app.notify("Not answered · " + ("This Event changed; review it before answering."
                            if self.event_available else reason), severity="warning")
            self.app.main.query_one(StatusLine).refresh_line()
        if not self.event_available:
            self.query_one("#eventbody").update(f"[b {b['blue']}]{escape(self.event['title'])}[/]\n"
                                               f"[{b['grey1']}]Event unavailable · {reason}[/]")
            self.app.main.show_side("", tana=([], []))
            return
        markup, emails, known = event_markup(db, self.event)
        self.query_one("#eventbody").update(markup)
        self.app.main.show_side("", tana=(emails, known))

    def who(self, email, name) -> str:
        return event_who(self.app.db, email, name)

    def action_respond(self):
        self.refresh_data()
        if not self.event_available:
            reason = "This Event is deleted." if self.event["deleted_at"] else "This Event is unavailable."
            self.app.notify(f"Not answered · {reason}", severity="error")
            return
        self.app.enter_respond(event=self.event)

    def action_join(self):
        self.refresh_data()
        if not self.event_available:
            self.app.notify("No current Event details available.")
            return
        url = self.event["join_url"]
        self.app.notify(f"[link='{render.target(url)}']{escape(url)}[/link]" if url else "No join link for this Event.")

    def action_scroll(self, step):
        self.query_one("#eventscroll").scroll_relative(y=step * 3, animate=False)

    def action_back(self):
        self.app.main.back()


MODULE_LINES = {  # what hides while a Module is off, as App Settings › Modules says it (FR-MOD-13, FR-MOD-14)
    "pipelines": "Revenue, Fundraising and Talent; Stages and Values; Unattended on Today",
    "sequences": "Sequences, Tasks and Enrollments; Tasks and Paused on Today and the Calendar",
    "cases": "Cases in the rail, Case headers in Threads lists, the case key",
    "issues": "Issues in the rail, Issues on Today and the Calendar, the issue commands",
}


class SettingsPage(TablePage):
    """Settings › Modules (FR-MOD-14): this Service's Modules, with the App Settings section's rows and wording."""
    RAIL = "settings"
    TITLE = f"{ICON['settings']} settings"
    COLUMNS = ("", "Module", "", "What hides while it is off")
    INTRO = "Modules and the Undo window · For this Service · every Client shows the same. Enter or space changes one."
    BINDINGS = TablePage.BINDINGS + [Binding("space", "toggle", "on / off")]

    def rows(self):
        on = self.app.modules
        window = inbox.undo_window(self.app.db)
        return [(m, (f"[#654735]{ICON['settings']}[/]", f"[b]{name}[/]",
                     "[#6c782e]on[/]" if m in on else "[#928374]off[/]", f"[#928374]{MODULE_LINES[m]}[/]"))
                for m, name in inbox.MODULES.items()] + [
            ("undo_window", (f"[#654735]{ICON['settings']}[/]", "[b]Undo window[/]", f"{window} s",
                             "[#928374]Send now waits this long, so z can call it back; 0 sends at once[/]"))]

    def open(self, item):
        self.action_toggle()

    def action_toggle(self):
        module, app = self.selected(), self.app
        if module is None:
            return
        if module == "undo_window":  # the next of Gmail's choices (ADR 0021)
            now = inbox.undo_window(app.db)
            seconds = inbox.UNDO_WINDOWS[(inbox.UNDO_WINDOWS.index(now) + 1) % len(inbox.UNDO_WINDOWS)] \
                if now in inbox.UNDO_WINDOWS else inbox.UNDO_WINDOW
            inbox.set_undo_window(app.db, seconds)
            self.refresh_data()
            app.offer_undo(f"Undo window {seconds} s.")
            return
        on = module not in app.modules

        inbox.set_module(app.db, module, on)
        app.refresh_modules()
        app.main.refresh_chrome()
        self.refresh_data()
        app.offer_undo(f"{inbox.MODULES[module]} turned {'on' if on else 'off'}.")


SECTIONS = {"today": TodayPage, "threads": ThreadsPage, "people": PeoplePage, "organizations": OrganizationsPage,
            "cases": CasesPage, "channels": ChannelsPage, "tasks": TasksPage, "sequences": SequencesPage,
            "calendar": CalendarPage, "issues": IssuesPage, "actions": ActionQueuePage, "promises": PromisesPage}


class MainScreen(Screen):
    """Rail | main panel | thread pane (Threads views). Arrows move focus without opening anything."""
    BINDINGS = [
        Binding("z", "app.undo", "undo"), Binding("question_mark", "app.help", "help", key_display="?"),
        Binding("q", "app.quit", "quit"), Binding("u", "back", show=False),
        Binding("left", "focus_pane(-1)", show=False, priority=True),
        Binding("right", "focus_pane(1)", show=False, priority=True),
        Binding("1", "go('today')", show=False),  # Today first, the rest in rail order (FR-T13)
        *[Binding(str(i + 2), f"go('view:{i}')", show=False) for i in range(4)],
        Binding("6", "go('drafts')", show=False),
        Binding("7", "go('people')", show=False), Binding("8", "go('organizations')", show=False),
        Binding("9", "go('cases:0')", show=False), Binding("0", "go('channels')", show=False),
        Binding("ctrl+comma", "go('settings')", show=False),
        Binding("semicolon", "app.expand_all(True)", show=False), Binding("colon", "app.expand_all(False)", show=False),
    ]

    def __init__(self):
        super().__init__()
        self.stack, self.current, self.pending_select, self.showing = [], None, None, None
        self.side_text = None

    def compose(self) -> ComposeResult:
        with Horizontal():
            rail = Rail(id="rail")
            rail.border_title = pill(f"{ICON['inbox']} inbox", "red")
            yield rail
            yield Vertical(id="main")
            yield Vertical(id="thread")
        yield StatusLine(id="statusline")

    @property
    def rail(self) -> Rail:
        return self.query_one(Rail)

    @property
    def page(self) -> Page | None:
        return self.current

    @property
    def list(self) -> Page | None:
        """The list in use: the current page, or the one of Today's lists holding the cursor."""
        return self.current.active_list if self.current is not None else None

    def pane_views(self, kind):
        """The thread pane's live views of `kind`. A pane clear removes its old view over later frames, while the
        next page is already mounting; repainting that half-removed view crashed the console
        (.agents/issues/2026-10-20-commsterminal-crash-opening-drafts-from-today.md)."""
        return [v for v in self.query(f"#thread {kind.__name__}") if not v._pruning]  # set as the removal starts

    @property
    def thread_view(self) -> ThreadView | None:
        return next(iter(self.pane_views(ThreadView)), None)

    @property
    def draft_view(self) -> DraftView | None:
        return next((v for v in self.pane_views(DraftView) if v.draft_id == self.app.selected_draft), None)

    def save_draft(self):
        lists = self.current.lists if self.current is not None else []
        view = self.draft_view if any(isinstance(x, (DraftsPage, TasksPage)) for x in lists) else None
        return view.save(refresh=False) if view is not None else True

    def on_mount(self):
        self.go(self.app.home)

    def action_go(self, target):
        self.go(target)

    def action_back(self):
        self.back()

    def check_action(self, action, parameters):
        if action == "focus_pane":
            return self.app.screen is self and not isinstance(self.focused, (Input, TextArea))
        if action == "go" and parameters and target_module(parameters[0]) not in (None, *self.app.modules):
            return False  # an off Module's rail key (ADR 0017)
        return True

    def action_focus_pane(self, direction):
        if not self.check_action("focus_pane", (direction,)):
            return
        tv = self.thread_view or self.draft_view
        if self.rail.has_focus:
            if direction > 0:
                self.focus_list()
        elif isinstance(self.current, PipelinePage) and isinstance(self.focused, BoardColumn):
            if not self.current.move_column(direction) and direction < 0:
                self.rail.focus()
        elif isinstance(self.current, CalendarPage):  # arrows move the day; tab reaches the rail (FR-CAL-8)
            if isinstance(self.focused, MonthGrid):
                self.focused.action_move(direction)
            else:
                self.current.focus_first() if direction > 0 else self.rail.focus()
        elif tv is not None and tv.has_focus_within:
            if direction < 0:
                self.focus_list()
        elif direction < 0:
            self.rail.focus()
        elif isinstance(self.list, (ThreadsPage, DraftsPage)) and tv is not None:
            timelines = tv.query(".timeline")
            if timelines:
                timeline = timelines.first()
                if timeline.is_on_screen and self.query_one("#thread").display:
                    timeline.focus()

    @property
    def section(self) -> str:
        """The rail item for what is on screen: always derived from the current page, never stored."""
        return self.current.RAIL if self.current is not None else f"view:{self.app.view}"

    def go(self, target: str):
        """Open a rail section (resets the stack): a Status view, a browse list, or a Connection."""
        if target == "view:4":  # old UI callers; the backend's All query remains a Status read
            target = "drafts"
        if target == "drafts" and isinstance(self.current, DraftsPage):
            self.focus_list()
            return
        if (module := target_module(target)) and module not in self.app.modules:
            self.app.notify(f"{inbox.MODULES[module]} is disabled · turn it on in Settings")
            return
        if not self.save_draft():
            self.refresh_chrome()
            return
        if target == "drafts":
            self.stack = [DraftsPage]
        elif target.startswith("conn:"):
            cid = target.split(":", 1)[1]
            self.stack = [lambda: ConnectionPage(cid)]
        elif target.startswith("view:"):
            self.app.view = int(target.split(":")[1])
            self.stack = [ThreadsPage]
        elif target.startswith("cases:"):
            self.app.case_view = int(target.split(":")[1])
            self.stack = [CasesPage]
        elif target.startswith("pipeline:"):
            p = target.split(":")[1].upper()
            self.stack = [lambda: PipelinePage(p)]
        elif target == "settings":
            self.stack = [SettingsPage]
        elif target.startswith("context:"):
            key = target.split(":", 1)[1]
            self.stack = [lambda: ContextSourcePage(key)]
        else:
            self.stack = [SECTIONS[target]]
        self._show()

    def open(self, factory):
        if not self.save_draft():
            return
        self.stack.append(factory)
        self._show()

    def open_thread(self, thread_id):
        """Show a Thread where it lives: its Status view, selected, in the thread pane."""
        if not self.save_draft():
            return
        thread = inbox.get_thread(self.app.db, thread_id)
        self.pending_select = thread.id
        view = next(i for i, name in enumerate(VIEW_NAMES) if thread.status_detail in inbox.VIEWS[name])
        tv = self.thread_view
        if isinstance(self.current, ThreadsPage) and tv is not None and inbox.get_thread(self.app.db, tv.thread_id).id == thread.id:
            self.app.view = view
            self.query_one("#main").border_title = pill(self.current.TITLE, "blue")
            self.current.refresh_data()
            self.refresh_chrome()
        else:
            self.go(f"view:{view}")
        self.app.schedule_reaction_snapshot(thread.id, force=True)

    def open_person(self, person_id):
        self.open(lambda: PersonPage(person_id))

    def back(self):
        if len(self.stack) > 1 and self.save_draft():
            self.stack.pop()
            self._show()

    def show_thread(self, thread_id):
        """Fill the thread pane (Threads views only); the same Thread is refreshed in place."""
        pane = self.query_one("#thread")
        tv = self.thread_view
        if thread_id is not None:
            thread_id = inbox.get_thread(self.app.db, thread_id).id
        if self.app.respond_target is not None and self.app.respond_target != {"thread_id": thread_id}:
            self.app.respond_target, self.app.respond_whole_series = None, False
            self.query_one(StatusLine).refresh_line()
        self.app.reaction_owner_changed(thread_id)
        if thread_id is not None and tv is not None and inbox.get_thread(self.app.db, tv.thread_id).id == thread_id:
            self.showing = thread_id
            tv.refresh_data()
            return
        if thread_id is not None and tv is not None and tv.retarget(thread_id):
            self.showing = thread_id
            return
        pane.remove_children()
        self.showing = thread_id
        if thread_id is None:
            pane.mount(Static("[#928374]No thread selected.[/]", classes="threadempty"))
        else:
            pane.mount(ThreadView(thread_id))

    def show_side(self, markup, tana=None):
        """Text for the right pane (pages other than Threads), and the Context sections for (emails, domains)."""
        if self.side_text is None or not self.side_text.is_attached:
            pane = self.query_one("#thread")
            pane.remove_children()
            self.side_text = Static(markup, classes="sidetext")
            pane.mount(TextScroll(self.side_text, *context_sections(), classes="sidescroll", can_focus=False))
        self.side_text.update(markup)
        if tana is not None:
            self.call_after_refresh(lambda: load_context(self.query_one("#thread"), *tana))

    def focus_list(self):
        if self.current is not None:
            self.current.focus_first()

    def _show(self):
        self.app.respond_target, self.app.respond_whole_series = None, False
        self.app.leave_react(repaint=False)
        self.app.reaction_owner_changed()
        main, pane = self.query_one("#main"), self.query_one("#thread")
        main.remove_children()
        page = self.stack[-1]()
        while page.MODULE is not None and page.MODULE not in self.app.modules:  # its Module went off (ADR 0017)
            self.stack.pop()
            self.stack = self.stack or [TodayPage]
            page = self.stack[-1]()
        self.current = page
        pane.remove_children()
        self.showing, self.side_text = None, None
        pane.set_class(bool(page.SIDE), "open")
        main.set_class(bool(page.SIDE), "split")
        main.set_class(isinstance(page, (CalendarPage, PipelinePage)), "wide")
        pane.border_title = pill(page.SIDE, "green") if page.SIDE else ""
        main.mount(page)
        main.border_title = pill(page.TITLE, "blue")
        self.rail.refresh_rail()
        self.query_one(StatusLine).refresh_line()
        self.call_after_refresh(page.focus_first)

    def refresh_chrome(self):
        """Rail counts and the statusline (after any change)."""
        self.rail.refresh_rail()
        self.query_one(StatusLine).refresh_line()

    def refresh_all(self):
        for module in self.app.refresh_modules():  # turned off elsewhere: its pages close (FR-MOD-10)
            self.app.notify(f"{inbox.MODULES[module]} turned off")
            if self.current is not None and self.current.MODULE == module:
                self._show()
                return
        self.refresh_chrome()
        if self.current is not None:
            self.current.refresh_data()


class ReplyDrafts(MutableMapping):
    """Reply box texts by the Thread id each was saved under, kept as reply Drafts (inbox.save_reply_draft) so
    they survive a restart and show on the Drafts page. Empty text deletes the Draft."""

    def __init__(self, app):
        self.app, self.own = app, None
        # Latest (text, write time, state) per (saved Thread, expected target).
        self.held: dict[tuple[str, str | None], tuple[str, datetime, str]] = {}
        self.receipts = Counter()  # In-order receipts can share a write time when the clock repeats.

    @property
    def db(self):
        if getattr(self.app, "db", None) is not None:
            return self.app.db
        if self.own is None:  # before the console mounts (tests fill drafts first)
            self.own = inbox.connect(self.app.db_path)
            inbox.migrate(self.own)
        return self.own

    def body(self, thread_id, draft):
        """Use held text only with the same pin as the supplied Draft."""
        pin = (draft or {}).get("reply_to_activity_id")
        held = self.held.get((thread_id, pin))
        if held is not None and held[2] != "refused":
            return held[0]
        return draft["body"] if draft is not None else ""

    def _all(self):
        texts = inbox.reply_drafts(self.db)
        for key, _ in self.held:
            draft = inbox.reply_draft(self.db, key)
            text = self.body(key, draft)
            if draft is not None or text.strip():
                texts[key] = text
            else:
                texts.pop(key, None)
        return texts

    def __getitem__(self, thread_id):
        return self._all()[thread_id]

    def __setitem__(self, thread_id, text):
        self.save(thread_id, text)

    def save(self, thread_id, text, *, expected_reply_to_activity_id=None):
        from .remote import Offline
        key = thread_id, expected_reply_to_activity_id
        previous = self.held.get(key)
        at = previous[1] if previous is not None and previous[0] == text and previous[2] != "pending" else clock.now()
        if previous is not None and previous[2] == "refused":
            self.held[key] = (text, at, "refused")
            raise inbox.DraftConflict("Earlier reply edits were not saved.")
        try:
            inbox.save_reply_draft(self.db, thread_id, text, now=at,
                                   expected_reply_to_activity_id=expected_reply_to_activity_id)
        except Offline:
            draft = inbox.reply_draft(self.db, thread_id)
            if (draft or {}).get("reply_to_activity_id") != expected_reply_to_activity_id:
                self.held[key] = (text, at, "refused")
                raise inbox.DraftConflict("Reply target changed.") from None
            self.held[key] = (text, at, "offline")
            self.app.notify("Read-only · reply edits kept here until they can be saved.",
                            severity="warning")
            return False
        except inbox.DraftConflict:
            self.held[key] = (text, at, "refused")
            raise
        self.track_save(key, text, at)
        return True

    def track_save(self, key, text, at):
        """Record a successful local write; the laptop still needs its Service receipt."""
        if getattr(self.app, "remote", None) is None:
            self.discard_held(*key)
        else:
            self.held[key] = (text, at, "pending")
            self.receipts[key, at] += 1

    def discard_held(self, thread_id, activity_id):
        self.held.pop((thread_id, activity_id), None)

    def reply_save_finished(self, thread_id, activity_id, text, at, error):
        key = thread_id, activity_id
        receipt = key, at
        if (rest := self.receipts.pop(receipt, 0) - 1) > 0:
            self.receipts[receipt] = rest
            return
        if self.held.get(key) != (text, at, "pending"):
            return  # An older receipt must not touch newer edits or reopen discarded ones.
        if error is None:
            self.discard_held(*key)
        else:
            self.held[key] = (text, at, "refused")
            self.offer_recovery(key)

    def offer_recovery(self, key, close=None):
        held = self.held.get(key)
        if held is None or held[2] != "refused":
            return False
        text, _, _ = held
        preview = text.strip().partition("\n")[0][:100] or "(empty)"

        def chosen(choice):
            if choice not in ("copy", "discard") or self.held.get(key) != held:
                return
            if choice == "copy":
                self.app.copy_to_clipboard(text)
                self.app.notify("Copied reply edits.")
            self.discard_held(*key)
            if close is not None:
                close()

        self.app.push_screen(Pick("Reply edits not confirmed", [("copy", "Copy text"), ("discard", "Discard text")],
                                  f"{escape(preview)}\n\nCopy or discard these edits without changing the saved Reply Draft."),
                             chosen)
        return True

    def __delitem__(self, thread_id):
        if thread_id not in self._all():
            raise KeyError(thread_id)
        self[thread_id] = ""

    def __iter__(self):
        return iter(self._all())

    def __len__(self):
        return len(self._all())

    def save_held(self):
        for (thread_id, activity_id), (text, _, state) in list(self.held.items()):
            if state != "offline":
                continue
            try:
                self.save(thread_id, text, expected_reply_to_activity_id=activity_id)
            except inbox.DraftConflict:
                self.offer_recovery((thread_id, activity_id))


APP_LOCK_PATH = Path("/run/comms-terminal-deploy/app.lock")
UPDATE_EXIT = 75  # Comms Terminal: the launcher installs the service's build and opens the console again


def inherited_app_lock_fd():
    """Only adopt the helper's actual, already-shared-locked deployment file."""
    value = os.environ.get("COMMS_TERMINAL_APP_LOCK_FD")
    if value is None:
        return None
    try:
        if not re.fullmatch(r"[0-9]+", value) or int(value) < 3:
            raise ValueError
        fd = int(value)
        actual, expected = os.fstat(fd), APP_LOCK_PATH.lstat()
        if (not stat.S_ISREG(expected.st_mode) or not stat.S_ISREG(actual.st_mode)
                or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino)
                or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY):
            raise ValueError
        lock = Path(f"/proc/self/fdinfo/{fd}").read_text()
        if not re.search(r"^lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+READ\s+", lock, re.M):
            raise ValueError
    except (OSError, ValueError, OverflowError):
        # Never close an arbitrary descriptor selected by an untrusted environment.
        raise RuntimeError("Invalid managed console application lock.") from None
    os.set_inheritable(fd, False)
    return fd


class ConsoleUpdateScreen(Screen):
    def compose(self) -> ComposeResult:
        yield Static("[b]Restart required[/b]\n\nYour drafts are saved. The inbox is updating.\n"
                     "Quit with ctrl+q, then restart the app to load the new version.",
                     classes="threadempty")


class Console(App):
    CSS = CSS
    TITLE = "Comms Terminal"
    HOME = "today"  # where the console opens (FR-T2)
    ENABLE_COMMAND_PALETTE = False
    CONSOLE_UPDATE_PROTOCOL = 1

    def __init__(self, db_path: str, reply=None, sources=None, send_draft=None, slack_conversations=None,
                 files=FILE_SERVER, remote=None, syncer=None, *, reactions=None, respond=None):
        super().__init__()
        commands.default = "console"  # this process's changes are Console Commands (ADR 0021)
        self.remote, self.syncer = remote, syncer  # Comms Terminal's laptop copy (remote.py, ADR 0004)
        self.db_path, self.send_reply, self.view, self.cursor = db_path, reply, 0, {}
        self.home = self.HOME
        self.drafts = ReplyDrafts(self)
        self.files = files  # the service's LAN file server (host, port): Attachment links and upload pages
        self.send_draft, self.slack_conversations = send_draft, slack_conversations
        self.selected_draft = None
        self.edit_draft = None  # the Draft whose editor takes focus when it opens
        # Context sources (FR-13a, FR-13b), {"tana": fetch, "attio": fetch}; each state is None (not connected),
        # "checking", "ok", or the error
        self.sources = {k: f for k, f in (sources or {}).items() if f}
        self.source_state = {k: "checking" for k in self.sources}
        self.source_checked = {}  # key -> ISO time of the last answer, for its Context source page (FR-MOD-16)
        self.case_view = 0  # the Cases section's Status view (#120)
        self.people_collapsed = set()  # People list letters folded shut
        self.msg_states = {}  # thread id -> which messages, quotes, and recipient lines are open (#107)
        self.reactions, self.reaction_states = reactions, {}
        self.respond, self.respond_target = respond, None  # invite Responses (FR-13e); the target awaiting y/m/n
        self.respond_whole_series = False
        self.react_mode, self.react_target, self.react_revision = False, None, None
        self.last_opened_message = {}
        self._reaction_reads, self._reaction_read_active = [], None
        self._reaction_timer, self._reaction_owner = None, None
        self._reaction_display_owner = None
        self._reaction_viewport_generation = 0
        self._reaction_passive_started, self._reaction_passive_used = None, 0
        self._app_lock_fd = inherited_app_lock_fd()
        self._managed_console = self._app_lock_fd is not None
        self._console_stopping = self._console_closed = self._console_editors_saved = False
        self._console_exit_requested = False
        self._console_signals = {}

    @property
    def main(self) -> MainScreen:
        return self.get_screen("main")

    def on_mount(self):
        self.theme = "textual-light"  # toasts and built-in widgets match the light palette
        self.db = inbox.connect(self.db_path)
        if self.remote is None:
            inbox.migrate(self.db)
        else:  # the copy is the service's database: only its snapshots change the schema
            self.remote.app = self
            self.check_copy()
            self.syncer.start()
        self.raw = files.raw_dir(self.db)
        self.data_version = self.db.execute("PRAGMA data_version").fetchone()[0]
        self.install_screen(MainScreen(), "main")
        self.push_screen("main")
        self._refresh_timers = [self.set_interval(2, self.check_changes),
                                self.set_interval(60, self.minute),
                                self.set_interval(1, self.tick_countdowns)]
        if self._managed_console:
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGUSR1, signal.SIGTERM, signal.SIGHUP):
                self._console_signals[sig] = signal.getsignal(sig)
                loop.add_signal_handler(sig, self._request_console_stop, sig != signal.SIGUSR1)
        mine = [c["self_id"] for c in inbox.connections(self.db) if "@" in (c["self_id"] or "")]
        for key in self.sources:
            self.check_source(key, mine)

    def on_unmount(self):
        for sig, previous in self._console_signals.items():
            asyncio.get_running_loop().remove_signal_handler(sig)
            signal.signal(sig, previous)

    async def on_event(self, event):
        if self._console_stopping or self._console_closed:
            if isinstance(event, events.InputEvent):
                if isinstance(event, events.Key) and event.key in ("ctrl+q", "q"):
                    await self.action_quit()
                event.stop()
                event.prevent_default()
                return
        if isinstance(event, events.Key) and (self._respond_key(event.key) or self._reaction_key(event.key, event.time)):
            event.stop()
            event.prevent_default()
            return
        await super().on_event(event)

    async def run_action(self, action, default_namespace=None, namespaces=None):
        if (self._console_stopping or self._console_closed) and action not in ("quit", "app.quit"):
            return False
        from .remote import Offline
        try:
            return await super().run_action(action, default_namespace, namespaces)
        except Offline as e:  # a write while the laptop copy is read-only: say so, keep running
            self.notify(str(e), severity="warning")
            return False

    def push_screen(self, screen, callback=None, *args, **kwargs):
        if callback is not None and self.remote is not None:
            from .remote import Offline
            chosen = callback

            def callback(result):
                try:
                    return chosen(result)
                except Offline as e:
                    self.notify(str(e), severity="warning")
        return super().push_screen(screen, callback, *args, **kwargs)

    def call_from_thread(self, callback, *args, **kwargs):
        if not self._managed_console:
            return super().call_from_thread(callback, *args, **kwargs)
        if self._console_editors_saved:
            return None
        def guarded():
            if not self._console_editors_saved:
                return callback(*args, **kwargs)
        return super().call_from_thread(guarded)

    def _request_console_stop(self, exit_requested=False):
        self._console_exit_requested |= exit_requested
        if self._console_closed:
            if self._console_exit_requested:
                self.exit()
        elif not self._console_stopping:
            self._console_stopping = True
            self.call_later(self._stop_console)

    def _save_console_drafts(self):
        if not self.main.save_draft():
            return False
        for editor in self.main.query(DraftView):
            if not editor.save(refresh=False):
                return False
        for reply in self.main.query(ReplyBox):
            if reply.keep_draft() is False:
                return False
            if reply.has_class("open") and reply.email:
                draft = inbox.reply_draft(self.db, reply.draft_key)
                if draft is not None:
                    values = {key: draft[key] for key in DRAFT_FIELDS}
                    values.update(to=reply.query_one(".toinput", Input).value,
                                  cc=reply.query_one(".ccinput", Input).value)
                    inbox.save_draft(self.db, values, draft_id=draft["id"], expected_revision=draft["revision"])
        if self.drafts.held:
            return False
        for editor in self.main.query(DescriptionBox):
            if editor.has_class("open"):
                page = next(parent for parent in editor.ancestors if isinstance(parent, CasePage))
                text = editor.query_one(TextArea).text.strip()
                if text != editor.text:
                    inbox.set_case_description(self.db, page.case_id, text)
                    editor.text = text
        return all(editor.save() for editor in self.main.query(StepEditor))

    async def _stop_console(self):
        if self._console_closed:
            if self._console_exit_requested:
                self.exit()
            return
        try:
            if not self._save_console_drafts():
                raise RuntimeError("Draft save failed")
            # Do not cancel thread workers: cancellation does not stop their callbacks or socket requests.
            async with asyncio.timeout(40):
                results = await asyncio.shield(asyncio.gather(
                    *(worker.wait() for worker in self.workers), return_exceptions=True))
                if any(isinstance(result, BaseException) and not isinstance(result, WorkerCancelled)
                       for result in results):
                    raise RuntimeError("Background work did not settle")
            if not self._save_console_drafts():
                raise RuntimeError("Draft save failed")
        except Exception:
            self._console_stopping = False
            self.notify("Could not pause safely · drafts and update lock kept. "
                        "Resolve any save error, then retry quit or the update.", severity="error", timeout=60)
            return
        self._console_editors_saved = True
        for timer in self._refresh_timers:
            timer.stop()
        while self.screen is not self.main:
            await self.pop_screen()
        await self.switch_screen(ConsoleUpdateScreen())
        # Remove every old widget and its timers/message queue before SQLite or the shared lock is closed.
        await self.main.remove()
        self.db.close()
        if self.drafts.own is not None:
            self.drafts.own.close()
        os.close(self._app_lock_fd)
        self._app_lock_fd = None
        self._console_closed = True
        if self._console_exit_requested:
            self.exit()

    def minute(self):
        """Health goes stale with no write to notice; on Today, a Task can come due by the clock alone (FR-T11)."""
        if self._console_stopping or self._console_closed:
            return
        if isinstance(self.main.current, TodayPage):
            self.main.refresh_all()
        else:
            self.main.refresh_chrome()

    async def action_quit(self):
        if self._managed_console:
            self._request_console_stop(exit_requested=True)
        elif self.main.save_draft():
            if self.remote is not None:
                for reply in self.main.query(ReplyBox):
                    if not reply._pruning:
                        reply.cancel_autosave()
                        reply.keep_draft(only_changed=True)
                if self.drafts.held:
                    self.notify("Console kept open · wait for the Service to save reply edits, "
                                "or use Escape in the reply box to recover refused text.", severity="warning")
                    return
                self._console_editors_saved = True  # Do not queue unchanged replies again on unmount.
            self.exit()

    @work(thread=True)
    def check_source(self, key, emails):
        """One fetch for Jeremy's own addresses at start: the Service records the answer as its Context connection's
        health (ADR 0018), which the rail shows under connections."""
        try:
            state = "ok" if self.sources[key](emails, []) is not None else None
        except ReplyError as e:
            state = str(e)
        def show():
            if self.source_state[key] == "checking":  # a page's fetch may have answered first
                self.source_state[key] = state
            self.source_checked[key] = clock.iso(clock.now())
            self.main.refresh_chrome()
        self.call_from_thread(show)

    def tick_countdowns(self):
        """Snoozed Threads count down every second: list rows, the Thread's status, and Case cards."""
        if self._console_stopping or self._console_closed:
            return
        for page in self.screen.query(ThreadsPage):
            page.tick()
        for tv in self.screen.query(ThreadView):
            if getattr(tv, "view", None) is not None and tv.view["thread"].status == "SNOOZED":
                tv.paint_status(details=False)
        for card in self.screen.query(CaseCard):
            t = getattr(card, "thread", None)
            if t is not None and card.thread_id is not None and t.status == "SNOOZED":
                card.border_subtitle = status_markup(t)

    def thread_drafts(self, thread_id: int) -> list[tuple[int, str]]:
        """Saved texts stay under their original keys; aliases only change which Thread offers them."""
        members = set(inbox.snapshot(self.db, thread_id)["_members"])
        return [(key, text) for key, text in self.drafts.items()
                if text.strip() and key in members]

    def reaction_scope(self):
        """Only the active Thread, or selected expanded Case card; never a Draft's history."""
        page = self.main.list
        if isinstance(page, ThreadsPage):
            pane = self.main.thread_view
            if pane is not None and getattr(pane, "view", None) and pane.thread_id == page.current_thread_id():
                return pane.view, pane.query_one(".msgs"), pane.query_one(".timeline")
        elif isinstance(page, CasePage) and page.views:
            cards = page.live_cards()
            if page.sel < len(cards) and page.expanded(page.views[page.sel]):
                return page.views[page.sel], cards[page.sel].query_one(".msgs"), page.query_one(".activity")
        return None

    def _reaction_identity(self, v, m):
        c = self.db.execute("SELECT platform, external_id, self_id FROM connections WHERE id = ?",
                            (v["channel"]["connection_id"],)).fetchone()
        return (*tuple(c), v["channel"]["native_id"], m["native_id"]) if c else None

    def _reaction_target(self, key):
        try:
            v = inbox.thread_view(self.db, key[0], self.files)
        except (ValueError, KeyError):
            return None
        if v["thread"].id != key[0] or v["channel"]["platform"] != "slack" or v["channel"]["connection_id"] != key[2]:
            return None
        m = next((m for m in v["messages"] if m["id"] == key[1] and not m["deleted"]), None)
        if m is None or not inbox.is_id(m.get("revision")):
            return None
        return m, self._reaction_identity(v, m)

    def _reaction_state(self, key):
        return self.reaction_states.setdefault(key, dict(generation=0, ready=False, pending=False, totals=None,
                                                        groups=[], own={}, feedback="", write_outcome=None,
                                                        write_feedback=""))

    def _reaction_unavailable(self, key, feedback="Reaction snapshot partial · v to check · f5 later"):
        state = self._reaction_state(key)
        state.update(ready=False, totals="unavailable")
        if not state["pending"] and state["write_outcome"] not in ("unknown", "confirmed"):
            state["feedback"] = feedback

    def reaction_view(self, v):
        """Invalidate known edits/identity loss on repaint, without reading Slack."""
        for m in v["messages"]:
            key = (v["thread"].id, m["id"], v["channel"]["connection_id"])
            lost = [s for k, s in self.reaction_states.items() if k[1] == m["id"] and k != key
                    and s["write_outcome"] == "unknown"]
            if lost:
                self._reaction_state(key).update(ready=False, totals="unavailable", blocked=True,
                                                 feedback="Outcome unknown — original target unavailable")
                continue
            state = self.reaction_states.get(key)
            # A never-queried partial snapshot has no checked binding to lose.
            if state and (m["deleted"] or ("identity" in state and state["identity"] != self._reaction_identity(v, m))
                          or ("revision" in state and state["revision"] != m.get("revision"))):
                state.update(ready=False, totals="unavailable")
                if state["write_outcome"] != "confirmed":
                    lost_identity = "identity" in state and state["identity"] != self._reaction_identity(v, m)
                    state["feedback"] = ("Outcome unknown — original target unavailable" if
                                         state["write_outcome"] == "unknown" and (m["deleted"] or lost_identity) else
                                         "Original reaction target unavailable" if m["deleted"] or lost_identity else
                                         "Message changed — review")
        return self.reaction_states

    def _reaction_repaint(self, *, preserve_viewport=True, target=None):
        scope = self.reaction_scope()
        if target is not None and (scope is None or scope[0]["thread"].id != target[0]):
            preserve_viewport = False
        scroller, y = (scope[2], scope[2].scroll_y) if scope and preserve_viewport else (None, None)
        owner, generation = self._reaction_current_owner(), self._reaction_viewport_generation
        if scroller is not None:
            scroller.pinned = False
        self.repaint_messages()
        if scroller is not None:
            def restore():
                if (scroller.is_attached and self._reaction_current_owner() == owner
                        and self._reaction_viewport_generation == generation):
                    scroller.scroll_to(y=y, animate=False, immediate=True)
            self.call_after_refresh(restore)
        self.main.query_one(StatusLine).refresh_line()

    def leave_react(self, repaint=True):
        self.react_mode, self.react_target, self.react_revision = False, None, None
        if repaint:
            self._reaction_repaint()

    def reaction_owner_changed(self, thread_id=None):
        self._reaction_viewport_generation += 1
        owner = (id(self.main.page), thread_id) if thread_id is not None else None
        if self._reaction_display_owner != owner:
            self._reaction_display_owner = owner
            self._reaction_owner = None
            self._reaction_reads = [j for j in self._reaction_reads if j["owner"] is None]
            if self._reaction_timer is not None:
                self._reaction_timer.stop()
                self._reaction_timer = None
        if self.react_mode and (self.react_target is None or self.react_target[0] != thread_id):
            self.leave_react(repaint=False)

    def schedule_reaction_snapshot(self, thread_id, *, force=False):
        """One settled user activation; internal paints/replica refreshes never call this."""
        if self.reactions is None or thread_id is None:
            return
        if self._reaction_timer is not None:
            self._reaction_timer.stop()
        page = self.main.page
        self._reaction_timer = self.set_timer(
            PREVIEW_GAP, lambda: self._reaction_snapshot(page, thread_id, force))

    def _reaction_snapshot(self, page, thread_id, force):
        self._reaction_timer = None
        if page is not self.main.page:
            return
        scope = self.reaction_scope()
        if scope is None or scope[0]["thread"].id != thread_id:
            pane = self.main.thread_view
            if pane is not None and pane.thread_id == thread_id and not getattr(pane, "view", None):
                self.schedule_reaction_snapshot(thread_id, force=force)  # the pane is still painting; read once it has
            return
        owner = (id(page), thread_id)
        if self._reaction_owner == owner and not force:
            return
        self._reaction_owner = owner
        self._reaction_reads = [j for j in self._reaction_reads if j["owner"] is None]
        v = scope[0]
        if v["channel"]["platform"] == "slack":
            now = time.monotonic()
            if self._reaction_passive_started is None or now - self._reaction_passive_started >= REACTION_PASSIVE_SECONDS:
                self._reaction_passive_started, self._reaction_passive_used = now, 0
            messages = [m for m in v["messages"] if not m["deleted"]]
            recent = messages[-REACTION_SNAPSHOT_LIMIT:]
            available = max(0, REACTION_PASSIVE_LIMIT - self._reaction_passive_used)
            selected = {m["id"] for m in recent[-available:]} if available else set()
            active = self._reaction_read_active
            if active and active["owner"] == owner and active["key"][1] in {m["id"] for m in recent}:
                selected.add(active["key"][1])
            for m in messages:
                key = (thread_id, m["id"], v["channel"]["connection_id"])
                if m["id"] in selected:
                    self._reaction_read(key, owner=owner)
                else:
                    self._reaction_unavailable(key)
            self._reaction_repaint(preserve_viewport=False)

    def _reaction_candidates(self):
        scope = self.reaction_scope()
        if scope is None or scope[0]["channel"]["platform"] != "slack":
            return [], []
        v, container, scroller = scope
        eligible = {m["id"] for m in v["messages"] if not m["deleted"]}
        widgets = [w for w in container.query(".mrow.open") if getattr(w, "reaction_key", (None, None))[1] in eligible]
        visible = [w for w in widgets if w.region.overlaps(scroller.scrollable_content_region)]
        return widgets, visible

    def enter_respond(self, thread_id=None, *, event=None):
        """`i`: an Event page, Meeting Thread or invitation shares the same next-key picker (FR-IR-1)."""
        if event is not None:
            if event["deleted_at"]:
                self.notify("Not answered · This Event is deleted.", severity="error")
                return
            target = {"event_uid": event["uid"]}
        else:
            v = inbox.thread_view(self.db, thread_id)
            if v["where"] != "Meeting" and not any(message_body(m, self.raw).invite for m in v["messages"]
                                                    if not m["deleted"]):
                self.notify("Nothing to respond to: not a Meeting Thread or an invitation.")
                return
            target = {"thread_id": thread_id}
        if self.respond is None or getattr(self, "outdated", False) or (self.remote is not None and not self.remote.online):
            self.notify("Not answered · Responses unavailable: service offline or update required.", severity="error")
        else:
            self.respond_target, self.respond_whole_series = target, bool(event and event["repeats"])
            self.main.query_one(StatusLine).refresh_line()

    def _respond_key(self, key) -> bool:
        """The key after `i`: y, m or n answers once, in the background (NFR-IR-3); anything else cancels."""
        if self.respond_target is None:
            return False
        if key in RESPOND_KEYS and "event_uid" in self.respond_target:
            if isinstance(self.main.page, EventPage):
                self.main.page.refresh_data()
            else:
                self.respond_target, self.respond_whole_series = None, False
                self.notify("Not answered.")
            if self.respond_target is None:
                self.main.query_one(StatusLine).refresh_line()
                return True
        target, self.respond_target, self.respond_whole_series = self.respond_target, None, False
        if (answer := RESPOND_KEYS.get(key)) is None:
            self.notify("Not answered.")
        elif self.respond is None or getattr(self, "outdated", False) or (self.remote is not None and not self.remote.online):
            self.notify("Not answered · Responses unavailable: service offline or update required.", severity="error")
        else:
            self.notify(f"Answering {ANSWER_WORDS[answer].lower()}…")
            self._respond_call(target, answer)
        self.main.query_one(StatusLine).refresh_line()
        return True

    @work(thread=True)
    def _respond_call(self, target, answer):
        self.call_from_thread(self._respond_done, answer, self.respond(target | {"answer": answer}))

    def _respond_done(self, answer, result):
        """The outcome is shown exactly (FR-IR-9); the Invite state itself comes from the next feed read."""
        outcome = result.get("outcome") if isinstance(result, dict) else None
        if outcome == "confirmed":
            self.notify(f"{ANSWER_WORDS[answer]} · Google told the organizer.")
        elif outcome in ("refused", "unavailable"):
            self.notify(f"Not answered · {result.get('error') or 'Google Calendar unavailable'}", severity="error")
        else:
            self.notify("Outcome unknown · check the Event in Google Calendar before answering again.", severity="error")
        self.main.query_one(StatusLine).refresh_line()

    def enter_react(self):
        if self.screen is not self.main or isinstance(self.focused, (Input, TextArea)):
            return
        scope = self.reaction_scope()
        if scope is None:
            return
        self.react_mode, self.react_target = True, None
        owner, generation = self._reaction_current_owner(), self._reaction_viewport_generation
        # A source completion may be remounting message widgets. Resolve visibility after layout, not
        # from zero-sized replacements; React already owns early keys, so no gesture is buffered.
        self.call_after_refresh(lambda: self._enter_react_target(owner, generation))
        self.main.query_one(StatusLine).refresh_line()

    def _enter_react_target(self, owner, generation):
        if (not self.react_mode or self.react_target is not None or owner != self._reaction_current_owner()
                or generation != self._reaction_viewport_generation):
            return
        scope = self.reaction_scope()
        if scope is None:
            return
        widgets, visible = self._reaction_candidates()
        last = self.last_opened_message.get(scope[0]["thread"].id)
        chosen = next((w for w in visible if w.reaction_key[1] == last), None)
        chosen = chosen or (visible[-1] if visible else None)
        if chosen is not None:
            self._reaction_select(chosen.reaction_key)
        else:
            self.notify("No open Slack message visible · j/k to select." if widgets else "Expand a Slack message first.")
            self._reaction_repaint()

    def _reaction_select(self, key, *, recovery=False):
        self.react_target = key
        target = self._reaction_target(key)
        self.react_revision = target[0]["revision"] if target else None
        self._reaction_read(key, check=True, recovery=recovery)
        self._reaction_repaint()

    def _reaction_key(self, key, event_at=None):
        if not self.react_mode:
            return False
        scope = self.reaction_scope()
        if self.screen is not self.main or isinstance(self.focused, (Input, TextArea)) or scope is None:
            self.leave_react()
            return False
        if self.react_target is not None and scope[0]["thread"].id != self.react_target[0]:
            self.leave_react()
            return False
        if key == "escape":
            self.leave_react()
        elif key in ("j", "k", "down", "up"):
            widgets, _ = self._reaction_candidates()
            if widgets:
                keys = [w.reaction_key for w in widgets]
                delta = 1 if key in ("j", "down") else -1
                index = keys.index(self.react_target) if self.react_target in keys else (-1 if delta > 0 else len(keys))
                selected = widgets[max(0, min(index + delta, len(widgets) - 1))]
                if selected.reaction_key != self.react_target:
                    self._reaction_select(selected.reaction_key, recovery=True)
                    wanted = selected.reaction_key
                    def reveal():
                        current = self.reaction_scope()
                        if current and self.react_target == wanted:
                            w = next((w for w in current[1].query(".mrow.open") if w.reaction_key == wanted), None)
                            if w:
                                current[2].scroll_to_widget(w, animate=False)
                    self.call_after_refresh(reveal)
        elif key in ("1", "2", "3"):
            self._reaction_choose(int(key) - 1, event_at=event_at)
        elif key == "c":
            if self.react_target is not None:
                self._reaction_select(self.react_target, recovery=True)
        elif key == "o":
            target = self._reaction_target(self.react_target) if self.react_target else None
            link = target[0].get("link") if target else None
            self.notify(f"[link='{render.target(link)}']{escape(link)}[/link]" if link else
                        "Original reaction target unavailable")
        else:
            return False
        return True

    def _reaction_read(self, key, *, check=False, recovery=False, owner=None):
        state, target = self._reaction_state(key), self._reaction_target(key)
        if state["pending"]:
            return
        if state.get("blocked") or target is None or (
                state.get("identity") is not None and state["identity"] != target[1]):
            state.update(ready=False, totals="unavailable")
            if state["write_outcome"] != "confirmed":
                state["feedback"] = "Original reaction target unavailable"
            return
        m, identity = target
        state.update(ready=False, totals="checking")
        if check and state["write_outcome"] != "unknown":
            state["feedback"] = "Checking reactions…"
        for job in ([self._reaction_read_active] if self._reaction_read_active else []) + self._reaction_reads:
            if job["key"] == key and job["revision"] == m["revision"] and job["generation"] == state["generation"]:
                job["check"] |= check
                job["recovery"] |= recovery
                if check:
                    job["owner"] = None
                return
        state["generation"] += 1
        state.update(revision=m["revision"], identity=identity)
        job = dict(key=key, revision=m["revision"], identity=identity, generation=state["generation"],
                   check=check, recovery=recovery, owner=owner)
        if check or owner is None:
            self._reaction_reads.insert(0, job)
        else:
            self._reaction_reads.append(job)
        self._reaction_next_read()

    def _reaction_current_owner(self):
        scope = self.reaction_scope()
        return (id(self.main.page), scope[0]["thread"].id) if scope else None

    def _reaction_next_read(self):
        if self._reaction_read_active is not None or self._console_stopping or self._console_closed:
            return
        while self._reaction_reads:
            job = self._reaction_reads.pop(0)
            if job["owner"] is not None and job["owner"] != self._reaction_current_owner():
                continue
            if self._reaction_state(job["key"])["generation"] != job["generation"]:
                continue
            if job["owner"] is not None:
                if self._reaction_passive_used >= REACTION_PASSIVE_LIMIT:
                    self._reaction_unavailable(job["key"])
                    continue
                self._reaction_passive_used += 1
            self._reaction_read_active = job
            self._reaction_fetch(job)
            break

    def _reaction_call(self, payload):
        changing = payload["op"] != "read"
        if self.reactions is None or getattr(self, "outdated", False) or (self.remote is not None and not self.remote.online):
            return {"outcome": "unavailable", "error": "Reactions unavailable · Connection offline or update required."}
        try:
            return self.reactions(payload)
        except ReplyError as e:
            return {"outcome": "unknown" if changing and e.status != 503 else "unavailable",
                    "error": "Reaction service unavailable."}
        except Exception:  # source/relay exceptions contain no safe result proof
            return {"outcome": "unknown" if changing else "unavailable", "error": "Reaction service unavailable."}

    @work(thread=True)
    def _reaction_fetch(self, job):
        tid, mid, cid = job["key"]
        result = self._reaction_call(dict(op="read", thread_id=tid, message_id=mid, connection_id=cid))
        self.call_from_thread(self._reaction_read_done, job, result)

    def _reaction_echo(self, result, job):
        return isinstance(result, dict) and all(inbox.is_id(result.get(field)) and result[field] == value
                                               for field, value in zip(("thread_id", "message_id", "connection_id"),
                                                                       job["key"]))

    def _reaction_read_done(self, job, result):
        if self._reaction_read_active is job:
            self._reaction_read_active = None
        state = self._reaction_state(job["key"])
        current = (state["generation"] == job["generation"] and
                   (job["owner"] is None or job["owner"] == self._reaction_current_owner()))
        if current:
            target = self._reaction_target(job["key"])
            groups = result.get("groups") if isinstance(result, dict) else None
            valid = (self._reaction_echo(result, job) and result.get("outcome") == "ready"
                     and inbox.is_id(result.get("revision")) and result["revision"] == job["revision"]
                     and isinstance(groups, list) and all(
                         isinstance(g, dict) and isinstance(g.get("name"), str) and g["name"]
                         and type(g.get("count")) is int and g["count"] >= 0 and type(g.get("mine")) is bool
                         for g in groups) and len({g["name"] for g in groups}) == len(groups))
            unchanged = target and target[0]["revision"] == job["revision"] and target[1] == job["identity"]
            changed = (not unchanged or (isinstance(result, dict) and (
                result.get("outcome") == "review_required" or
                (self._reaction_echo(result, job) and result.get("outcome") == "ready"
                 and inbox.is_id(result.get("revision")) and result["revision"] != job["revision"]))))
            if valid and unchanged and (state["write_outcome"] != "unknown" or job["recovery"]):
                state.update(groups=groups, own={g["name"]: g["mine"] for g in groups}, totals="ready",
                             ready=job["check"])
                state["ready_at"] = Message().time  # same clock as events.Key.time, including already-forwarded keys
                if state["write_outcome"] == "unknown":
                    state.update(write_outcome=None, feedback="Current reactions checked")
                else:
                    state["feedback"] = state["write_feedback"] if state["write_outcome"] == "confirmed" else ""
            else:
                state.update(ready=False, totals="unavailable")
                if state["write_outcome"] not in ("confirmed", "unknown"):
                    reason = result.get("error", "Service unavailable") if isinstance(result, dict) else "Service unavailable"
                    state["feedback"] = "Message changed — review" if changed else f"Couldn’t check reactions · {reason}"
                elif state["write_outcome"] == "confirmed":
                    state["feedback"] = state["write_feedback"] + (" · Message changed — review" if changed else "")
                elif changed:
                    state["feedback"] = "Outcome unknown · Message changed — review"
                # Local target refusals/edits leave later items eligible; unavailable service reads stop the batch.
                local = changed or (isinstance(result, dict) and result.get("outcome") in ("refused", "review_required"))
                if job["owner"] is not None and not valid and not local:
                    remaining = [j for j in self._reaction_reads if j["owner"] == job["owner"]]
                    self._reaction_reads = [j for j in self._reaction_reads if j not in remaining]
                    for skipped in remaining:
                        self._reaction_unavailable(skipped["key"], "Couldn’t check reactions · f5 to refresh")
            self._reaction_repaint(preserve_viewport=job["owner"] is None, target=job["key"])
        self._reaction_next_read()

    def _reaction_choose(self, index, *, event_at=None):
        key = self.react_target
        if key is None:
            return
        state, target = self._reaction_state(key), self._reaction_target(key)
        if state["pending"] or not state["ready"]:
            return
        if event_at is not None and event_at <= state.get("ready_at", float("inf")):
            return  # Created while checking: discard, even if a source callback won the event-queue race.
        widgets, _ = self._reaction_candidates()
        if key not in [w.reaction_key for w in widgets]:
            self.leave_react()
            return
        if target is None or target[1] != state.get("identity") or target[0]["revision"] != self.react_revision:
            state.update(ready=False, totals="unavailable", feedback="Message changed — review")
            self._reaction_repaint()
            return
        if self.reactions is None or getattr(self, "outdated", False) or (self.remote is not None and not self.remote.online):
            state.update(ready=False, feedback="Reactions unavailable · Connection offline or update required.")
            self._reaction_repaint()
            return
        name, emoji, _ = REACTION_CHOICES[index]
        op = "remove" if state["own"].get(name, False) else "add"
        state["generation"] += 1
        state.update(ready=False, pending=True, feedback=f"{'Removing' if op == 'remove' else 'Adding'} {emoji}…")
        job = dict(key=key, revision=self.react_revision, generation=state["generation"], op=op, name=name)
        self.leave_react()
        self._reaction_change(job)

    @work(thread=True)
    def _reaction_change(self, job):
        tid, mid, cid = job["key"]
        result = self._reaction_call(dict(op=job["op"], name=job["name"], expected_revision=job["revision"],
                                         thread_id=tid, message_id=mid, connection_id=cid))
        self.call_from_thread(self._reaction_change_done, job, result)

    def _reaction_change_done(self, job, result):
        state = self._reaction_state(job["key"])
        if state["generation"] != job["generation"]:
            return
        state["pending"] = False
        confirmed = (self._reaction_echo(result, job) and result.get("outcome") == "confirmed"
                     and result.get("op") == job["op"] and result.get("name") == job["name"]
                     and inbox.is_id(result.get("revision")) and result["revision"] == job["revision"]
                     and type(result.get("mine")) is bool and result["mine"] == (job["op"] == "add")
                     and type(result.get("changed")) is bool)
        if confirmed:
            state["own"][job["name"]] = result["mine"]
            verb = "Added" if result["mine"] else "Removed"
            state.update(write_outcome="confirmed", totals="checking",
                         feedback=f"{verb if result['changed'] else 'Already ' + verb.lower()} {REACTION_GLYPHS[job['name']]}")
            state["write_feedback"] = state["feedback"]
            self._reaction_read(job["key"])
        else:
            outcome = result.get("outcome") if isinstance(result, dict) else None
            if isinstance(result, dict) and any(
                    field in result and result[field] != value
                    for field, value in zip(("thread_id", "message_id", "connection_id"), job["key"])):
                outcome = "unknown"
            if outcome not in ("refused", "unavailable", "review_required"):
                state.update(write_outcome="unknown", ready=False, totals="unavailable",
                             feedback="Outcome unknown — use React to check")
            else:
                verb = "Not added" if job["op"] == "add" else "Not removed"
                feedback = "Message changed — review" if outcome == "review_required" else (
                    f"{verb} · {result.get('error', 'Reactions unavailable')}")
                state.update(write_outcome=outcome, ready=False, feedback=feedback)
        self._reaction_repaint(target=job["key"])

    # Mouse: markup links ([@click=app.…]) and the rail, tables, menus, and footer keys are all clickable.
    def view_token(self):
        """Moves while nothing changed: this connection's own writes and everyone else's commits."""
        return self.db.total_changes, self.db.execute("PRAGMA data_version").fetchone()[0]

    def prefetch(self, thread_ids):
        """Read these Threads' views and parse their messages on a reader thread, so moving to one paints from
        memory (ADR 0012). A view counts only while view_token() is unchanged."""
        token, cache = self.view_token(), self.__dict__.setdefault("_prefetched", {})
        wanted = [t for t in thread_ids if cache.get(t, (None,))[0] != token]
        if not wanted:
            return

        def work():
            db = inbox.connect(self.db_path)
            try:
                for tid in wanted:
                    v = inbox.thread_view(db, tid, self.files)
                    for m in v["messages"]:
                        if (sha := m["data"].get("raw")) and self.raw is not None:
                            render.load(str(self.raw / f"{sha}.eml"))  # cached: the move needs no parse
                    cache[tid] = (token, v)
            except Exception:  # noqa: BLE001, S110 - a missed prefetch only means a normal read later
                pass
            finally:
                db.close()
        threading.Thread(target=work, daemon=True).start()

    def prefetched(self, thread_id):
        token, v = self.__dict__.get("_prefetched", {}).pop(thread_id, (None, None))
        return v if token == self.view_token() else None

    def message_state(self, thread_id: int) -> dict:
        tid = inbox.get_thread(self.db, thread_id).id
        st = self.msg_states.setdefault(tid, new_message_state())
        for old_id in list(self.msg_states):
            if old_id != tid and inbox.get_thread(self.db, old_id).id == tid:
                old = self.msg_states.pop(old_id)
                for key in ("open", "closed", "trim", "to"):
                    st[key].update(old[key])
                st["lines"] |= old["lines"]
        return st

    def repaint_messages(self):
        tv = self.main.thread_view
        if tv is not None:
            tv.refresh_data()
        draft = self.main.draft_view
        if draft is not None:
            draft.paint_history()
        if isinstance(self.main.page, CasePage):
            self.main.page.paint()

    def _flip(self, thread_id, key, i):
        if isinstance(i, int):
            i = inbox.thread_view(self.db, thread_id)["messages"][i]["native_id"]
        self.message_state(thread_id)[key] ^= {i}
        self.repaint_messages()

    def action_msg_toggle(self, thread_id, i):
        st = self.message_state(thread_id)
        v = inbox.thread_view(self.db, thread_id)
        native_id = v["messages"][i]["native_id"] if isinstance(i, int) else i
        opened = {v["messages"][j]["native_id"] for j in default_open(v["messages"])}
        now_open = native_id in st["open"] or (native_id in opened and native_id not in st["closed"])
        st["open"].discard(native_id), st["closed"].discard(native_id)
        (st["closed"] if now_open else st["open"]).add(native_id)
        if not now_open:
            m = next((m for m in v["messages"] if m["native_id"] == native_id), None)
            if m and v["channel"]["platform"] == "slack" and not m["deleted"]:
                self.last_opened_message[v["thread"].id] = m["id"]
        elif self.react_target is not None and self.react_target[:2] == (
                v["thread"].id, next(m["id"] for m in v["messages"] if m["native_id"] == native_id)):
            self.leave_react(repaint=False)
        self.repaint_messages()

    def action_msg_trim(self, thread_id, i):
        self._flip(thread_id, "trim", i)

    def action_msg_to(self, thread_id, i):
        self._flip(thread_id, "to", i)

    def action_msg_lines(self, thread_id):
        self.message_state(thread_id)["lines"] = True
        self.repaint_messages()

    def action_expand_all(self, expand: bool):
        """`;` opens every message in the shown Thread, `:` collapses them (Gmail's keys)."""
        tv, page = self.main.thread_view, self.main.page
        if tv is not None:
            tid = tv.thread_id
        elif isinstance(page, CasePage) and page.views:
            tid = page.views[page.sel]["thread"].id
        else:
            return
        ids = {m["native_id"] for m in inbox.thread_view(self.db, tid)["messages"]}
        st = self.message_state(tid)
        st["open"], st["closed"] = (ids, set()) if expand else (set(), ids)
        st["lines"] = expand
        if not expand:
            self.leave_react(repaint=False)
        self.repaint_messages()

    def action_status_tab(self, i):
        self.main.go(f"view:{i}")

    def action_open_thread(self, thread_id):
        self.main.open_thread(thread_id)

    def action_open_person(self, person_id):
        self.main.open_person(person_id)

    def action_open_org(self, domain):
        self.main.open(lambda: OrganizationPage(domain))

    def action_open_issue(self, issue_id):
        self.main.open(lambda: IssuesPage(select=issue_id))

    def action_open_case(self, case_id):
        self.main.open(lambda: CasePage(case_id))

    def action_back(self):
        self.main.back()

    async def action_thread(self, name):
        """Run a Thread action from the focused thread pane or a properties link."""
        page = self.main.list
        if isinstance(page, (ThreadsPage, CasePage)):
            await self.run_action(name, page)

    def action_case_reply(self, index):
        page = self.main.page
        if isinstance(page, CasePage):
            page.select(index)
            page.action_reply()

    def action_case_toggle(self, index):
        page = self.main.page
        if isinstance(page, CasePage):
            page.select(index)
            page.action_toggle()

    def action_help(self):
        if not isinstance(self.screen, Help):
            self.push_screen(Help())

    @property
    def modules(self) -> set[str]:
        """The Modules on for this Service (ADR 0017), read again by refresh_modules."""
        if getattr(self, "_modules", None) is None:
            self._modules = inbox.modules_on(self.db)
        return self._modules

    def refresh_modules(self) -> set[str]:
        """Read the Modules again; returns those that went off since the last read."""
        before = self.modules
        self._modules = inbox.modules_on(self.db)
        return before - self._modules

    def offer_undo(self, message):
        """Say what changed and what it means; z undoes it (the Command log, ADR 0021)."""
        self.notify(f"{message}  [b #45707a]z[/] undo")

    def action_undo(self):
        """z: Undo the newest Command from the Console, the App or the CLI (ADR 0021)."""
        c = commands.newest(self.db)
        if c is None:
            self.notify("Nothing to undo.")
            return
        try:
            commands.undo(self.db, c["id"])
        except inbox.ModuleDisabled as e:  # kept: it undoes once the Module is on again (FR-MOD-11)
            self.notify(str(e).split(" on this Service")[0], severity="warning")
            return
        except (ValueError, KeyError) as e:  # refused (changed since, a newer change), stale, or offline
            self.main.refresh_all()
            self.notify(str(e.args[0]) if e.args else "Cannot undo.", severity="warning")
            return
        page = self.main.page
        if page is not None and hasattr(page, "after_change"):
            page.after_change()
        else:
            self.main.refresh_all()
        self.notify(f"Undone: {c['label']}.")

    def check_changes(self):
        """Refresh when the service has written (new mail, Slack messages, wake)."""
        if self._console_stopping or self._console_closed:
            return
        v = self.db.execute("PRAGMA data_version").fetchone()[0]
        if v != self.data_version:
            self.data_version = v
            if not getattr(self, "outdated", False) and (
                    self.db.execute("PRAGMA user_version").fetchone()[0] > inbox.SCHEMA_VERSION):
                self.outdated = True  # the service migrated the database past this console's code
                self.notify("The inbox was upgraded while this console ran · quit (q) and start it again.",
                            severity="error", timeout=24 * 3600)
            self.main.refresh_all()
            self.toast_pauses()

    def apply_snapshot(self, syncer, body):
        """A newer copy of the service's database arrived (remote.Syncer): swap it in and repaint."""
        if self._console_stopping or self._console_closed or not syncer.apply(self.db, body):
            return
        self.check_copy()
        self.data_version = self.db.execute("PRAGMA data_version").fetchone()[0]
        if syncer.changed == [] and not self.remote.unconfirmed:  # an empty Change set: nothing to repaint
            self.main.refresh_chrome()
        else:
            self.main.refresh_all()
        self.toast_pauses()

    def check_copy(self):
        """Writes stay off while the copy's schema or the service's build differ from this console's code."""
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        service = getattr(self.syncer, "service_build", None)
        mine = build_version().rsplit("-", 1)[-1] if build_version() else ""
        if version != inbox.SCHEMA_VERSION or (service and mine and service != mine):
            self.set_online("Update ready · restart Comms Terminal to load the service's version; read-only.")
            if service and mine and service != mine:
                self.update_now()
        elif self.syncer is not None and self.syncer.confirmed and self.remote is not None and self.remote.link.ready():
            self.set_online(None)

    def update_now(self):
        """The service runs another build: quit with UPDATE_EXIT, so deploy/comms-terminal-local installs that build
        and reopens, once no write is on its way and no reply text would be lost."""
        if not self.is_screen_installed("main") or not self.main.query("#main"):  # still starting: quitting now
            self.call_after_refresh(self.update_now)  # tore the main screen down mid-mount and exited 1, not 75
            return
        if (self.remote is None or not self.remote.idle.is_set() or not self.main.save_draft()
                or self.drafts.held
                or any(state["pending"] for state in self.reaction_states.values())):
            return
        self.exit(return_code=UPDATE_EXIT)

    def set_online(self, problem):
        """None: the service answers and writes are on; else why the console is read-only (status bar)."""
        remote = self.remote
        if remote is None or (remote.problem == problem and remote.online == (problem is None)):
            return
        remote.online, remote.problem = problem is None, problem
        if problem is not None:
            self.notify(problem, severity="warning", timeout=10)
        else:
            self.drafts.save_held()
        if self.is_screen_installed("main"):  # off, once the console has stopped
            for line in self.main.query(StatusLine):
                line.refresh_line()


    def toast_pauses(self):
        """A pause during a session says what it means and the way back (FR-SEQ-20)."""
        since = getattr(self, "paused_seen", None) or clock.iso(clock.now() - timedelta(minutes=5))
        for e in sequences.pauses_since(self.db, since):
            why = "called" if e["pause_reason"] == "call" else "replied"
            self.notify(f"{e['person']} {why}: their {e['sequence']} Enrollment paused and its Tasks are hidden. "
                        f"Resume or finish it in Today's Paused list or on their Person page (r, f).", timeout=20)
            since = max(since, e["paused_at"])
        self.paused_seen = max(since, clock.iso(clock.now()))
