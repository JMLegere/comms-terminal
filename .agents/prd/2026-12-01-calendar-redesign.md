# PRD: Calendar redesign (restyled month Calendar page and Today Calendar pane)

## 1. Document control

| Field | Value |
|---|---|
| Status | **Approved, revision 2** (Jeremy, 2026-12-01: "Approve, start building"; L24). Revision 1 was not approved. Revision 2 applies "the calendar view should still be a calendar view", "Month only, restyled" and "Drop it" (the day pane), plus D-2 (rows grow to fit). |
| Owner and authority | Jeremy (product owner, sole user). The authority chain is set by `AGENTS.md`: `docs/prd.md` and its FR IDs, then ADRs in `docs/adr/`, then `docs/design/console.md` and `docs/design/app.md` (the running Console is the App's reference, ADR 0014). This PRD proposes amendments to FR-13d, ADR 0005, `console.md` § Calendar and `app.md`; it does not change them by itself. |
| Source of the direction | Discovery `.agents/discovery/2026-12-01-calendar-holistic.md` (all four gates approved 2026-12-01; SHA-256 prefix `3bd066bbcca1a14b` at revision 1), then Jeremy's answers recorded in §7 L17–L22. Where they differ, the later answers win: the discovery's "Calendar page = 7-day hour-axis week" is superseded by L20. No saved Design Brief exists for this topic. |
| Created | 2026-12-01T15:19-04:00 (America/Halifax) |
| Updated | 2026-12-01T20:51-04:00 |
| Code baseline | `origin/main` at `764bba3`, worktree `/home/jerry/workspace/comms-terminal-calendar-holistic`, branch `docs/calendar-holistic-discovery` |
| History available | This Claude Code session from the discovery seed to now, plus the discovery document. Sessions before 2026-10-29 were pruned; earlier decisions come from the committed docs. |
| Implementation authorization | Phases 1–5 on a branch from `dev`, stopping at the Console capture (Phase 2) and App shots (Phase 3) and the Today gate (Phase 4) (L21, L24). Nothing goes to `main` or Oracle without his separate go (`AGENTS.md` Development). |

## 2. Executive framing

**Problem.** Jeremy works in Comms Terminal all day, with 3–5 timed Events per weekday (live data, 2026-11-02 to 11-29), but cannot read his schedule there.
- The App Calendar's month cells are about 7 characters wide, so titles are cut to 3–4 characters and most read `Age…`.
- Busy days hide Events behind `+N more`.
- Every kind of Event looks alike, and a glyph tally has no legend.
- The grid opens two weeks in the past and splits weeks at month boundaries.
- Today shows no calendar.
So he checks Google Calendar on the web or his phone several times a day (discovery §2, UX analysis items 1–10).

**Audience.** Jeremy. Agents are affected only by FR-CAL-12 (time offsets in the CLI).

**Current behaviour** (cited, Current).
- **Calendar page:** a scrolling month grid of week rows, 26 weeks back and 52 ahead, opening two weeks above this week. A cell holds up to 4 Events, then `+N more`, then a glyph tally (`app/defaults/views/calendar/main.js:1-7`; `src/comms_terminal/tui.py:7081-7130` `CAL_LINES`, `CAL_COUNTS`, `CAL_WEEKS`, `cal_blocks`, `cal_cell`; `tui.py:7325` `CalendarPage`).
- **Day pane:** the right pane lists the selected day's Calendar Items (`app/defaults/views/day/main.js`; `tui.py:7253` `DayList`).
- **Data:** `calendar.page` (`src/comms_terminal/core.py:513-541`) over `calendar.items` (`src/comms_terminal/calendar.py:377-413`). It covers Events, Tasks, Snoozes, scheduled Drafts, Enrollment starts and planned Issues, but not Promises or Prep.
- **Bottom bar:** `now` and `next` come from `calendar.now_and_next` (`calendar.py:358-367`; `core.py:84-102`). Any timed Event that is not declined or deleted counts, Blocks included.
- **Today:** list panes, plus a Detail column for the selected row (`tui.py:6474` `TodayPage`; `app/defaults/views/today/main.js:1-11`; `docs/design/app.md:42`).
- **Keys:** `h`/`l` move a day, `j`/`k` and `↑`/`↓` a week, `{`/`}` a month. `←`/`→` move focus between columns everywhere (`app/defaults/keys.json` `page:calendar` and `global`).

**Desired outcome.** Jeremy reads what is next, today, tomorrow and the coming weeks inside Comms Terminal, in both the App and the Console:
1. **Calendar page:** stays a month calendar, restyled so its titles, kinds and busy days read at a glance, with the whole page given to the month.
2. **Calendar pane on Today:** Cron-style, with a next-meeting card above today and tomorrow on an hour axis.

**Scope.**
- The Calendar page month restyle and its navigation.
- The Calendar pane on Today.
- How each kind of Calendar Item is drawn.
- Promise due and Prep as Calendar Items.
- Time offsets in `events --json`.

**Non-goals.**
- Week or day views on the Calendar page (L20).
- Phone.
- Creating, moving or editing Events; Respond is unchanged.
- Day planning.
- Meeting Thread Status rules.
- Prep and Promise rules.
- Other calendars.
- Notifications.
- Availability sharing.

**Dependencies.**
- `calendar.sync`, `prep.refresh` and `promises.view` as they are.
- The Local API OpenRPC document and its parity tests.
- Building the App on Mani.

**Success measures** (discovery Phase 2; SM-5 revised by this revision, **needs approval**):

| # | Measure | Target | How measured |
|---|---|---|---|
| SM-1 | Jeremy opens Google Calendar just to *see* his schedule | At most once a day | His report over one working week after release |
| SM-2 | Every Event this month shows its time and a title readable enough to tell it apart, or opens in one key or click | 100 % | App shot at 1100×700 and full screen; Console at 160×45 |
| SM-3 | Outside meeting, internal meeting, Block, all-day, unanswered and declined are distinguishable without opening | All six | Visual check against the legend, both renderers |
| SM-4 | Today shows the next meeting and today's and tomorrow's Calendar Items on wide windows | Always, when any exist | Rendered Today, both renderers |
| SM-5 | The next four weeks are readable from the Calendar page, with at most one page turn | Four weeks | Manual check |
| SM-6 | Days and times match Halifax time | Every surface and the CLI's JSON | Tests for FR-CAL-12; a 20:30 Event |

## 3. Requirements and coverage

Status key: **C** confirmed by Jeremy (cited), **P** proposed here, **O** open decision.

### Functional requirements

| ID | Requirement | Status and source |
|---|---|---|
| FR-CAL-1 | The Calendar page is a month: a weekday header (Mon–Sun) and one row per week, using the page's full width (no day pane). It opens on the current month. It pages by month with `‹ ›`, and a week is never split at a month boundary: neighbouring months' days show faded in the first and last rows. | C: "Month only, restyled", "Drop it" (L20); P for paging and faded neighbour days |
| FR-CAL-2 | Each cell lists its Calendar Items as one-line chips in this order: all-day Events, untimed items (Tasks, Enrollment starts, planned Issues), then timed items by start. Timed chips show `HH:MM` and the title. | P (mock `5-month-page.html`) |
| FR-CAL-3 | A chip's colour and left bar show its kind: **outside meeting** (anyone outside Jeremy's own domains invited), **internal meeting**, **Block** (no one else), **all-day**. Non-Event items carry a short label (`task`, `starts`, `due`, `prep`, `issue`) and the text colour. Colour never carries meaning alone. | C for colour by kind (mocks); P for labels (`docs/design/app.md:29`) |
| FR-CAL-4 | Repeating Events are faded. | C: "A: faded" (L13) |
| FR-CAL-5 | Declined Events: dashed outline, struck-through title, still shown. | C: "B: dashed, struck" (L13) |
| FR-CAL-6 | Unanswered invites keep `?` before the title; items already over are faded; Deleted Events stay struck through. | P; Deleted C from FR-13d |
| FR-CAL-7 | Today's cell is marked; the selected day has an outline. | P |
| FR-CAL-8 | Keys on the Calendar page: `←`/`→` move a day, `↑`/`↓` move a week, both crossing months; `t` today; `‹`/`›` or `{`/`}` page a month; `enter` enters the selected day so `↑`/`↓` step through its items, `enter` opens one (Event page, Thread, Task, Draft, Person, Issue, Promise) and `esc` returns to day moves; `o` joins the selected Event; `tab` moves focus between columns. `h`/`l`/`j`/`k` match the arrows. | C: "arrow keys should navigate the days" (L12), "Yes, Tab moves columns" (L22); P for `enter` into a day |
| FR-CAL-9 | Mouse: a click on a day selects it; a click on a chip selects that item and a double-click opens it; `‹ ›` and Today are clickable. | C: "mouse clicks should work" (L12); P for gestures |
| FR-CAL-10 | **Calendar pane on Today:** a third column right of the Detail, hidden when the window is narrow (App below about 1400 px; Console below about 200 columns). It holds a next-meeting card (title, start–end, people or place, time left, `o` join), then today and tomorrow on an hour axis. Blocks are coloured by kind; overlaps sit side by side in lanes; each day has an untimed strip; there is a now line. The axis covers the full day (00–24), scrolls, and opens with the current hour in view. | C: "combine C and B" (L14), "third column, right. hidden on narrow views" (L17), "Hide Today pane when narrow" (L21), "Full day, opens at now" (L22); P for thresholds |
| FR-CAL-11 | A week's row grows to fit every item in its tallest cell; no `+N more`. | C: D-2 "i like A" (L23) |
| FR-CAL-12 | `comms-terminal events --json` and `calendar.events` print `start`/`end` with Jeremy's local offset. | P. Verified defect: mixed `-04:00`/`+00:00` offsets, because `core.py:943-946` prints `e["start"].isoformat()` unconverted. |
| FR-CAL-13 | Calendar Items gain **Promise due** (open Promise at `due_at`, label `due`) and **Prep** (an unprepared Meeting at its leave-by time, label `prep`, title `Prep · <Meeting>`). | C: "anything with a date or time" (L5), "Prep at leave-by time" (L21) |
| FR-CAL-14 | The next-meeting card and the bottom bar's `next` use one rule: the first timed Event that is not declined or deleted, Blocks included. | C: Phase 2 glossary; Current `calendar.py:358-367` |
| FR-CAL-15 | Event page, Respond (`i`), join (`o`), feed-broken banner and "as of" copy are unchanged. | C (scope) |
| FR-CAL-17 | Calendar chips (month) and Today pane blocks drop every "agent maple" (any case) from the shown title, with the separators left at the edges (`:`, `-`, `<>`, `·`) and extra spaces. A title that would become empty stays whole. The Event page, Threads and the CLI keep the full title. | C: "drop all 'agent maple' case insensitive" (L24); P for separators and Today blocks |
| FR-CAL-16 | Removed: the day pane, the glyph tally line, opening two weeks in the past, the 26/52-week scrolling window and split-week separator rows. | C: "Drop it" (day pane); P for the rest (UX analysis items 5, 8, 9) |

### Non-functional requirements

| ID | Requirement | Status |
|---|---|---|
| NFR-CAL-1 | The core lays out both surfaces once (month cells; Today lanes and axis), and the App and the Console only draw them (ADR 0014 conformance). | C: Phase 2 "Both, shared layout" |
| NFR-CAL-2 | Kinds use semantic tokens in the App (`event-outside`, `event-internal`, `event-block`, `event-allday`, `now`) and matching `PALETTE` entries in the Console. | P (`docs/design/app.md:29`) |
| NFR-CAL-3 | App idle CPU under 1 %, and a day move or month page under 100 ms at p95 (`app/AGENTS.md`). | C (existing rule) |
| NFR-CAL-4 | Console gate for the Today pane's hour columns at 200×50 in Ghostty: a 30-minute Event shows its start and at least 10 title characters, or a coloured mark that is selectable. If this fails, stop and bring it to Jeremy. | P (discovery R1) |
| NFR-CAL-5 | A broken feed keeps showing the last copy with its banner (FR-13d). | C |

### Acceptance scenarios (written in `features/calendar.feature` before code)

| ID | Scenario |
|---|---|
| AS-CAL-1 | Opening the Calendar shows the current month, Mon–Sun header, today marked, no day pane, no glyph line. |
| AS-CAL-2 | On 2 December, the internal standup, outside Valley View Bi-Weekly and the Workbox gcloud Block are three chips in three kind colours, with the standup faded. |
| AS-CAL-3 | The declined Mobile app development series shows dashed and struck on Thursdays, and `next` skips it. |
| AS-CAL-4 | With 31 December selected, `→` selects 1 January and shows January. |
| AS-CAL-5 | With 2 December selected, `enter`, `↓`, `enter` opens the second item of the day; `esc` returns to day moves. |
| AS-CAL-6 | A click on a chip selects it; a double-click opens its Event page. |
| AS-CAL-7 | An open Promise due today at 16:00 and an unprepared 14:00 Meeting appear as `due` and `prep` chips on today. |
| AS-CAL-8 | On a wide Today, the Calendar pane shows the next card with time left, today and tomorrow on an hour axis scrolled to now; `o` on the card joins. On a narrow window the pane is absent. |
| AS-CAL-9 | `events --json` prints a 22:00Z Event as `18:00:00-04:00`. |
| AS-CAL-10 | With the feed broken, the Calendar shows the last copy and the banner. |
| AS-CAL-11 | On a day with seven items, every item shows and its week's row is taller than a quiet week's. |

### Invariants and boundaries

- A Block has no one else invited; kind comes from attendees and organizer against `calendar.me` addresses and their domains.
- A day is a Halifax day. The service and the CLI already set `TZ=America/Halifax` at start (`src/comms_terminal/main.py:16-19, 39`; `tests/test_local_time.py`), and the Oracle container leaves `TZ` unset (checked 2026-12-01).
- No item is hidden without a visible count or a way to reach it.

### Traceability

| Requirement | Phase · step | Verification |
|---|---|---|
| FR-CAL-3 data, 12, 13 | 1.1–1.3 | `tests/test_calendar.py`, `tests/test_core.py` |
| NFR-CAL-1; FR-CAL-1, 2, 4–7, 11, 16 (data) | 1.4 | `tests/test_core.py`, `tests/test_core_schema.py` |
| FR-CAL-10 data, 14 | 1.5 | `tests/test_core.py` |
| Console month: FR-CAL-1–9, 11, 15, 16 | 2.1–2.3 | `tests/test_calendar_console.py`, `features/calendar.feature` |
| App month: same, plus NFR-CAL-2, 3 | 3.1–3.4 | `tests/app_phase5_view.mjs`, `tests/test_app_parity.py`, `comms-terminal-app check` and `shot` |
| Today pane: FR-CAL-10, 14, NFR-CAL-4 | 4.1–4.3 | `tests/test_today_ui.py`, `tests/app_today_view.mjs`, Console gate capture |
| Docs | 5.1–5.3 | Diff review |
| SM-1, SM-5 | After release | Jeremy's week of use |

## 4. Architecture and solution shape

### L1 Context (Current, unchanged)

```mermaid
flowchart LR
  J[Jeremy] -->|reads, navigates| CT[Comms Terminal: App and Console]
  AG[Agents] -->|events CLI| CT
  AG -->|write Events and blocks| GC[Google Calendar]
  GC -->|secret iCal feed, 30 s| CT
  CT -->|Respond| GC
  TA[Tana] -->|Prep| CT
```

### L2 Container (Proposed changes in bold)

```mermaid
flowchart TB
  subgraph Service and Local core
    CAL[calendar.py: sync, expand, items] --> CORE[core.py queries]
    PREP[prep.py] --> CAL
    PROM[promises.py] --> CAL
    CORE --> MONTH["**calendar.month**: weeks of cells, each with ordered chips"]
    CORE --> TODAYCAL["**today.calendar**: next card plus today and tomorrow laid out on hours"]
    CORE --> EV[calendar.events / events CLI: **local offsets**]
  end
  MONTH --> CONS[Console CalendarPage]
  MONTH --> APPV[App calendar view]
  TODAYCAL --> CONS2[Console TodayPage, third column]
  TODAYCAL --> APPT[App Today, third block]
```

### L3 Component: layout in the core (Proposed)

```mermaid
flowchart LR
  ITEMS[calendar.items for the range] --> KIND[kind and label]
  KIND --> MONTHL[month: chips ordered all-day, untimed, timed; flags faded, declined, unanswered, past, deleted]
  KIND --> DAYL[today and tomorrow: untimed strip; lanes for overlaps; minutes from midnight]
  MONTHL --> OUT1[calendar.month]
  DAYL --> NEXT[now_and_next card]
  NEXT --> OUT2[today.calendar]
```

### L4 Code map

| Path | Symbol | Change |
|---|---|---|
| `src/comms_terminal/calendar.py:175` | `_occurrence` | add `outside` (bool) |
| `src/comms_terminal/calendar.py:377` | `items` | add `promise` and `prep` items |
| `src/comms_terminal/calendar.py` | **Proposed** `month(db, first)`, `day_layout(items, day)` | chip order and flags; lanes for the Today pane |
| `src/comms_terminal/core.py:513` | `_calendar_page` (`calendar.page`) | replaced by **Proposed** `calendar.month`; retired once both renderers move |
| `src/comms_terminal/core.py:940`, `src/comms_terminal/agent.py` `events` | `_events` | local offsets |
| `src/comms_terminal/core.py` | **Proposed** `today.calendar` | next card plus two laid-out days |
| `src/comms_terminal/tui.py:7081-7130` | `CAL_LINES`, `CAL_COUNTS`, `CAL_WEEKS`, `cal_blocks`, `cal_cell` | `cal_blocks` and the tally go; `cal_cell` is rewritten for chips |
| `src/comms_terminal/tui.py:7253` | `DayList` | removed from the Calendar page |
| `src/comms_terminal/tui.py:7286, 7305` | `cal_line`, `cal_open` | kept |
| `src/comms_terminal/tui.py:7325` | `CalendarPage` | month page, keys, mouse |
| `src/comms_terminal/tui.py:6474` | `TodayPage` | third column Calendar pane, width-gated |
| `app/defaults/views/calendar/main.js` | `Calendar`, `blocks`, `dateLine` | rewritten for `calendar.month` |
| `app/defaults/views/day/main.js` | `Day`, `opens` | `opens` moves to a shared file shipped by `src/workspace.rs` DEFAULTS; `day` leaves the Calendar layout |
| `app/defaults/views/today/main.js`, `app/defaults/layouts/main.json` | Today block | third block, width-gated |
| `app/defaults/keys.json` | `page:calendar` | arrows as FR-CAL-8 |
| `app/defaults/themes/*` | tokens | NFR-CAL-2 |
| `schema/local-api.openrpc.json` | queries | add `calendar.month`, `today.calendar`; remove `calendar.page` |

### Alternatives considered

- **7-day hour-axis Calendar page (revision 1):** superseded by "the calendar view should still be a calendar view" and "Month only, restyled" (L19–L20).
- **Month and week with a toggle:** not chosen (L20).
- **Agenda list (S, S+G):** rejected (L11).
- **Planner:** out of scope.

### Complexity justification

- **New:**
  - Chip ordering and flags in the core (shared by both renderers).
  - Lane packing for two Today columns only.
- **Reused:**
  - `calendar.items` and its cache.
  - `now_and_next`.
  - `opens`/`cal_open`.
  - The existing month grid structure (restyled, not replaced).
- **Not added:** no new dependency or store.

## 5. Phased execution plan

Authorized scope: Phases 1–5 on a branch from `dev`, stopping at gates (L21). This applies once this revision and D-2 are settled. Phase 6 needs a separate go.

### Phase 0: open decision

- **0.1** Done: D-2 answered A, rows grow to fit (L23).

### Phase 1: data and layout in the core

- **1.1** `calendar.py:175 _occurrence`
  - **Change:** add `outside`: true when any attendee or the organizer has a domain outside the domains of `calendar.me(db)`.
  - **Requirements:** FR-CAL-3.
  - **Test:** `tests/test_calendar.py` with internal-only, mixed and solo Events. Run `uv run pytest tests/test_calendar.py -q`.
  - **Rollback:** additive.
- **1.2** `calendar.py:377 items`
  - **Change:** add `promise` items (open Promises at `due_at`, `what · Person`) and `prep` items (unprepared Meetings from `prep.rows` at their leave-by time).
  - **Requirements:** FR-CAL-13.
  - **Test:** `tests/test_calendar.py` covers presence, and absence for fulfilled Promises or prepared Meetings.
  - **Compatibility:** `cal_open` and `opens()` route `promise` to the Promises page and `prep` to the Event page.
- **1.3** `core.py:940 _events` and the `events` CLI
  - **Change:** `clock.local(...)` offsets.
  - **Requirements:** FR-CAL-12.
  - **Test:** AS-CAL-9 in `tests/test_core.py`.
  - **Compatibility:** grep callers of `calendar.events` and `events --json`; the instants are unchanged.
- **1.4** **Proposed** `calendar.month(db, first)` and `core.py` `calendar.month(month)`
  - **Change:** weeks Mon–Sun covering the month. Each cell holds `date`, `in_month`, `today`, and chips in FR-CAL-2 order, each with `kind`, `label`, `time`, `title`, `faded`, `declined`, `unanswered`, `past`, `deleted`, `ref`/`event` and `join_url`. Overflow per D-2. Also return the banner.
  - **Requirements:** NFR-CAL-1, FR-CAL-1–7, 11, 16.
  - **Test:** `tests/test_core.py` covers AS-CAL-2, 3 and 10; `tests/test_core_schema.py` covers the schema.
- **1.5** **Proposed** `today.calendar`
  - **Change:** return `next` (from `now_and_next`, with minutes left, people count, place and join) and `days` (today and tomorrow). Each day has an untimed strip and blocks with `start_min`, `end_min`, `lane`, `lanes`, `kind` and flags.
  - **Requirements:** FR-CAL-10, 14.
  - **Test:** `tests/test_core.py`, including a check that `next` matches `shell.summary`.
  - **Exit for Phase 1:** `uv run pytest -q` green.

### Phase 2: Console Calendar page

- **2.1** Write AS-CAL-1–10 in `features/calendar.feature`, marked `wip`.
- **2.2** `tui.py:7325 CalendarPage`
  - **Change:** paged month at full width with weekday header, chip cells per kind (PALETTE) and overflow per D-2. Remove `DayList` from the page; the banner stays.
  - **Requirements:** FR-CAL-1–7, 11, 15, 16.
  - **Test:** `tests/test_calendar_console.py`, rewriting the open-and-list test.
- **2.3** Keys and mouse
  - **Change:** FR-CAL-8 and 9.
  - **Test:** AS-CAL-4–6 with Textual pilot `press` and `click`; `uv run pytest -q`; `-m wip` lists none of AS-CAL-1–7 or 10.
- **Gate:** a Textual capture of the month at 160×45, shown to Jeremy before Phase 3.

### Phase 3: App Calendar page

- **3.1** Tokens in each shipped theme.
- **3.2** `app/defaults/views/calendar/main.js`
  - **Change:** rewrite on `calendar.month`. Move `opens()` into a shared file listed in `src/workspace.rs` DEFAULTS. Remove `day` from the Calendar block of `layouts/main.json`.
- **3.3** `keys.json` `page:calendar`
  - **Change:** `left`/`right` days, `up`/`down` weeks, `enter` into the day; click handlers in the view.
  - **Test:** `tests/test_app_parity.py`, recording the page-level arrow override as an accepted difference in `docs/design/app.md` §6 if required.
- **3.4** Checks
  - **Test:** `tests/app_phase5_view.mjs`; `comms-terminal-app check <home>/views/calendar`; `comms-terminal-app shot` at 1100×700 and full screen beside the Console; `probe 300 done` and idle CPU on Mani.
- **Gate:** shots shown to Jeremy.

### Phase 4: Calendar pane on Today

- **4.1** **Console gate (NFR-CAL-4):** a capture of today and tomorrow columns at 200×50. If it fails, stop and bring it to Jeremy.
- **4.2** `tui.py:6474 TodayPage`
  - **Change:** a third column right of the Detail from `today.calendar`, hidden below about 200 columns.
  - **Test:** `tests/test_today_ui.py` for AS-CAL-8.
- **4.3** `app/defaults/views/today/main.js` and `layouts/main.json`
  - **Change:** a third block, hidden below about 1400 px.
  - **Test:** `tests/app_today_view.mjs`; `shot` of Today in `app.md` §5 states 1 and 10.

### Phase 5: documents

- **5.1** `docs/prd.md` FR-13d updated to FR-CAL-1–16 by reference, plus decision rows.
- **5.2** ADR 0005 amendment (view shape only), `docs/design/console.md` § Calendar and Keys, and `docs/design/app.md` §5 and §6.
- **5.3** `GLOSSARY.md`:
  - **Calendar Item:** add Promise due, Prep, and planned Issue.
  - **Calendar pane:** add the term.
  - **Calendar:** keep "Agenda" under _Avoid_.
- **Verification:** `uv run pytest -q` green; diff reviewed.

### Phase 6: release (separate go)

- Merge `dev` to `main` only on Jeremy's go.
- Watch the Oracle deploy status file, and run no `docker exec` during the deploy.
- Install the App on Mani.
- Verify screenshots of the Calendar page and Today, and the `events --json` offsets.
- **Rollback:** revert the merge. There is no schema migration.

## 6. Risks, unknowns and approvals

| Item | Impact | Evidence and status | Next step | Owner | Blocks |
|---|---|---|---|---|---|
| D-2 busy-cell overflow | Cell layout and SM-2 | **Resolved:** A, rows grow to fit (L23) | — | Jeremy | No |
| Revision approval (SM-5 rewording, FR-CAL-1 paging, FR-CAL-8 `enter` into a day) | Scope and keys | Draft | Jeremy approves or marks up | Jeremy | All phases |
| Shared title prefixes: most titles start "Agent Maple", so even about 14-character chips read `Agent Maple Sta…` (mock) | SM-2 at risk | Observed in the mock | Option to drop a leading "Agent Maple" or "Agent Maple:" from chip titles; ask after D-2 | Jeremy | No |
| Console legibility of Today hour columns | Could split the one-layout rule | Unverified; gate 4.1 | Capture | Agent, then Jeremy | Phase 4 |
| Today pane width thresholds | Pane absent or squeezed | Proposed about 1400 px / 200 columns | Confirm in Phase 4 shots | Jeremy | No |
| `←`/`→` override on the Calendar page | Parity test | Accepted: "Yes, Tab moves columns" (L22) | Record in `app.md` §6 | Agent | No |
| `events --json` offset change | Consumers parsing offsets | Instants unchanged | Grep in 1.3 | Agent | No |
| Discovery R5 (UTC days) | — | Resolved by code evidence | — | — | No |

## 7. Discussion and decision ledger

| # | When | Request or decision | Source | Reasoning | Status | Supersedes |
|---|---|---|---|---|---|---|
| L1 | 2026-10-20 | Read-only Calendar page from Google's secret iCal feed; month grid shipped | `.agents/discovery/2026-10-20-calendar.md`, FR-13d, decision #139 | No new credential; renCal inspiration | Shipped | #122 (Tana only) |
| L2 | 2026-10-27 to 11-24 | Respond, Meeting Threads, Booked, Held, Blocks start Done, Prep, Planned day | FR-13e, #141, #142, FR-ICA, ADRs 0019, 0023, 0025 | Earlier discoveries | Shipped | Various, as recorded there |
| L3 | 2026-12-01 | "revisit the calendar in comms terminal holistically"; scope = all calendar surfaces | Discovery seed | — | Approved | — |
| L4 | 2026-12-01 | He still uses Google Calendar web and phone; the calendar is "very jank, not easy to read"; he barely uses the App Calendar | Discovery rounds 1–2 | — | Recorded | — |
| L5 | 2026-12-01 | Wants "my agenda for the next month" and "a pane on the right for my agenda, that is shown on the today view"; the pane shows "anything with a date or time" | Round 3 | — | Recorded | 2026-10-20 "plain agenda list" not chosen |
| L6 | 2026-12-01 | Take inspiration from Cron and renCal: "i don't want to reinvent the wheel" | Round 3 | Proven patterns | Recorded | — |
| L7 | 2026-12-01 | Agents keep writing blocks to Google Calendar; phone out of scope | Rounds 2–3 | — | Approved | — |
| L8 | 2026-12-01 | Problem, scope, non-goals; Console and App change together; target of at most one Google look a day | Phase 2 gate | — | Approved | — |
| L9 | 2026-12-01 | Asked "what's the simplest end system"; agreed to the one-Agenda-list baseline (S) | Chat, "agreed" | Fewest moving parts | Approved, then superseded by L11 | — |
| L10 | 2026-12-01 | Deep survey; approach set A, B, S, S+G, W, P approved | Phase 3 gate | — | Approved | — |
| L11 | 2026-12-01 | On the first mocks: S and S+G "both not good. i want cron style"; W "like cron"; month cells "not needed. only need the current cal view and the new today pane"; one mock file per decision | Plannotator review | He saw the list and rejected it | Approved | L9 for both surfaces |
| L12 | 2026-12-01 | Calendar page: "arrow keys should navigate the days"; "mouse clicks should work" | Plannotator review | — | Approved | `←`/`→` column moves on this page |
| L13 | 2026-12-01 | 7-day week; repeats faded; declined dashed and struck | Mock picks | — | Approved | — |
| L14 | 2026-12-01 | Today pane: "combine C and B" (next card plus today and tomorrow) | Mock pick | — | Approved | — |
| L15 | 2026-12-01 | Phase 4: Cron-style strategy, diagrams and risks; SM-5 becomes "page four weeks" | Phase 4 gate | No month view | Approved | SM-5 one-screen month |
| L16 | 2026-12-01 | PRD drafted; D-1 Today layout raised; discovery R5 resolved by code evidence | This `/prd` run | `TodayPage` already has a Detail column | Draft | — |
| L17 | 2026-12-01 | D-1: Calendar pane is a third column on the right of Today, "hidden on narrow views" | Jeremy, structured question | Keeps the Detail; no squeeze on small windows | Approved | Recommendation to keep the next card on narrow windows |
| L18 | 2026-12-01 | PRD revision 1 (7-day hour-axis Calendar page) put up for approval | `/ask` round | — | Not approved | — |
| L19 | 2026-12-01 | "the calendar view should still be a calendar view" | Jeremy, answer to the approval question | Keeps a calendar (month) as the page | Approved | Revision 1 Calendar page |
| L20 | 2026-12-01 | Calendar page: "Month only, restyled"; day pane: "Drop it" | Jeremy, structured question | Month grid made readable; hour axis only on Today | Approved | L13 "B: 7 days" for the Calendar page; discovery Phase 4 Calendar page shape; L11 "only need the current cal view" now read as keep the month |
| L21 | 2026-12-01 | Build go: "Phases 1–5 on dev, stop at gates"; keep "Hide Today pane when narrow" and "Prep at leave-by time" | Jeremy, structured question | Given before this revision | Approved, applies once revision 2 and D-2 are settled | — |
| L22 | 2026-12-01 | Hour axis "Full day, opens at now"; "Yes, Tab moves columns" (arrows move days on the Calendar page) | Jeremy, structured question | — | Approved | Revision 1 "08–20, widen to fit"; global `←`/`→` on this page |
| L23 | 2026-12-01 | D-2: busy month cells, "i like A" (rows grow to fit every item) | Plannotator review of `5-month-page.html` | — | Approved | `+N more` |
| L24 | 2026-12-01 | Revision 2 approved, "Approve, start building"; titles: "drop all 'agent maple' case insensitive" | Jeremy, structured question | Shared prefix wastes chip width | Approved | Proposed "leading prefix only" |
| L25 | 2026-12-02 | Console gate: "selected day should be outlined", "text should fit better. every single event it truncated" | Plannotator review of the Console captures | Fill hid the selection; one-line chips cut every title | Done | Filled selected day; one-line chips |
| L26 | 2026-12-02 | "lets me see the app not the tui"; "cal is unreadable"; non-Event items "collapse these into 'x todos'" | Jeremy, chat and structured question | On real data about 60% of chips were Snoozed wakes, Promises due, Tasks and starts | Approved | FR-CAL-2 (every item a chip) |
| L27 | 2026-12-02 | "todos should be at the top of the day"; times "10h" and "10h30"; the outline must not displace the day's contents | Jeremy, chat on the App preview | — | Done | Todos below Events; `10`, `10:30` |
| L28 | 2026-12-02 | "the calendar should have a pane on the right that shows the selected day in detail" | Jeremy, chat on the App preview | — | Done in the App; Console to follow | L20 "Drop it" (day pane) |

## 8. Work log

| Time | Actor | Activity | Result | Evidence | Observed or reconstructed |
|---|---|---|---|---|---|
| 2026-12-01 (times not recorded) | Claude Code with Jeremy | Discovery: seed, four phases, two mock rounds, all gates approved | Approved discovery | `.agents/discovery/2026-12-01-calendar-holistic.md` | Observed in this session |
| 2026-12-01T14:48-04:00 (about) | Claude Code | Read-only live data on Oracle (Event load, Meeting Threads) | Figures in discovery §2 | Discovery §2 | Observed; time approximate |
| 2026-12-01T15:04-04:00 | Claude Code | Verified `events --json` mixed offsets and container `date` in UTC | Defect FR-CAL-12 | Discovery §6 | Observed |
| 2026-12-01T15:19-04:00 | Claude Code | Inspected `calendar.py`, `core.py`, `tui.py`, App views, `keys.json`, `main.py`, tests; checked `TZ` in the container's service processes | This PRD; R5 resolved | §2, §4, §6 citations | Observed |
| 2026-12-01T15:30-04:00 | Claude Code | Recorded D-1 answer | FR-CAL-11 placement set | §7 L17 | Observed |
| 2026-12-01T20:51-04:00 | Claude Code | `/ask` round; built month mock `5-month-page.html`; rewrote PRD as revision 2 | Draft revision 2; D-2 open | §1, §3, §5, §7 L18–L22 | Observed |
| 2026-12-02T10:30-04:00 (about) | Claude Code | Branch `feat/calendar-redesign` cut from `main`, not `dev`: `origin/dev` was 288 commits behind and recent PRs merge to `main` | Branch only; nothing pushed | `git log` | Observed |
| 2026-12-02T10:30-04:00 (about) | Claude Code | Phase 1: `outside`, Promise due and Prep items, `short_title`, `chip`, `month`, `day_layout`, `calendar.month` and `today.calendar` queries, local offsets in `events --json` and `calendar.events` | `tests/test_calendar.py`, `tests/test_core.py` pass | Steps 1.1–1.5 | Observed |
| 2026-12-02T10:30-04:00 (about) | Claude Code | Phase 2: Console month page (no day pane), keys and mouse; AS-CAL-1–7 and 9–11 written and passing; AS-CAL-8 left `@wip` for Phase 4; capture at 160×45 on real Events | Gate capture ready | `features/calendar.feature`, `tests/steps/calendar_page_steps.py`, `tests/test_calendar_console.py` | Observed |

## 9. Sources and coverage check

**Sources inspected.**
- Discovery document (full).
- `AGENTS.md` and `app/AGENTS.md`.
- `docs/prd.md` FR-13d, FR-13e, FR-OA, FR-ICA.
- `docs/design/app.md` lines 3–77 (relevant parts).
- `src/comms_terminal/calendar.py`: 160–222 and 304–413.
- `src/comms_terminal/core.py`: 80–175, 500–560 and 935–960.
- `src/comms_terminal/tui.py`: 6474–6500 and the 7081–7420 symbol list.
- `src/comms_terminal/clock.py` and `src/comms_terminal/main.py` lines 1–40.
- `src/comms_terminal/prep.py` lines 40–75, and the `promises`/`preps` schema.
- `app/defaults/views/calendar/main.js` lines 1–110 and `app/defaults/views/day/main.js` lines 1–40.
- `app/defaults/keys.json`.
- The test list and the `features/calendar.feature` scenario list.
- The live Oracle container (`TZ`, `date`, `events --json`).

**Limits.**
- `docs/design/console.md` § Calendar was read only in the key line (207–217).
- The `TodayPage` compose and the App `layouts/main.json` contents were not read in full.
- Four related discovery documents and three PRDs exist only uncommitted in `/home/jerry/workspace/comms-terminal/.agents/` and were not read for this PRD.

**Coverage gaps.**
- FR-CAL-10 width thresholds are proposed (owner Jeremy, at the Phase 4 shots).
- SM-1 and SM-5 are measured only after release (owner Jeremy).
- Prep time choice (leave-by) is proposed, not confirmed.

This `/prd` invocation implemented nothing; no product code, test, config or external system was changed.
