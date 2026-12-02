# Discovery: the calendar in Comms Terminal, end to end

## 1. Status

- Current phase: complete
- Gates: Seed approved 2026-12-01 · Phase 1 approved 2026-12-01 · Phase 2 approved 2026-12-01 · Phase 3 approved 2026-12-01 · Phase 4 approved 2026-12-01
- Last updated: 2026-12-01 (UTC)

## 2. Context

### Seed (approved 2026-12-01)

- Topic: the calendar in Comms Terminal as a whole: every surface where calendar data appears or is acted on, and how they fit as one experience.
- Need, in Jeremy's words: "i want to revisit the calendar in comms terminal holistically".
- Already known (sources: `docs/prd.md` FR-13d, FR-13e, FR-OA, FR-ICA; `.agents/discovery/2026-10-20-calendar.md`; `git log origin/main` calendar and meeting commits, 41 at 764bba3):
  - 2026-10-20 discovery built a read-only Calendar page from Google Calendar's secret iCal address (FR-13d, decision #139).
  - Since then: Respond to invites (FR-13e, #141); every Event with others, and Blocks, is a Meeting Thread (#142); Booked and Held Activities (FR-ICA); new Block bookings start Done (FR-ICA-5); Tana Prep beside Promises; Planned day, Day capacity and Rollover; Unattended Organizations on Today.
- Early solution ideas from Jeremy: none yet.
- Scope chosen by Jeremy: all calendar surfaces (not only the Calendar page, not only the day planner, not only the Meeting Thread model).
- Related earlier discoveries: `2026-10-20-calendar.md`, `2026-10-27-invite-actions.md`, `2026-11-07-linear-daily-scheduling.md`, `2026-11-12-today-orient-fanout.md`, `2026-11-22-ongoing-today-triage.md`, `2026-11-23-meeting-held-triage.md`.

### Trigger and current workflow (Jeremy, Phase 1 round 1)

- Trigger: he still leaves Comms Terminal for Google Calendar, and the calendar feels bolted on and incoherent. His words: "very jank, not easy to read".
- Where he looks at his schedule on a normal workday: Google Calendar web and his phone calendar. He did not select the Comms Terminal Calendar or Tana.
- So the 2026-10-20 problem ("has to leave the console to see his schedule") is still unsolved six weeks after the Calendar page shipped.

### Live data on Oracle (read-only, 2026-12-01, schema version 51)

Measured in the `comms-terminal` container with a read-only SQLite connection and the app's own Event expansion, in America/Halifax time.

- **Events:** 563 stored rows (555 live, 8 Deleted), 53 repeating series.
  - Next 14 days: 24 occurrences (19 meetings with others, 5 Blocks; 22 of 24 repeating).
  - Past 30 days: 100 occurrences (70 meetings with others, 20 Blocks, 2 all-day, 8 Deleted).
- **Weekday load, 2026-11-02 to 11-29:** 2.75–5 timed Events a day; meeting hours 1.8 (Mon) to 6.5 (Tue).
- **Meeting Threads:** 69, all Done. Last 30 days: 52 Booked, 52 Held, 6 Cancelled, 5 declined-by-others Activities; 39 moves into Todo caused by a meeting (32 Threads), and 93 moves to Done or Ignored on Meeting Threads. Inference: Meeting Threads enter Todo and are mostly cleared by hand.
- **Invite Responses:** 16 in the last 30 days; the `actions` table holds 10 confirmed and 3 refused Respond actions.
- **Planned day:** a column on Issues, not its own table; 66 of 117 Issues have one, all dated 2026-11-09 to 11-25. None planned after Nov 25. No Day capacity or Rollover table.
- **Prep:** 4 rows (Meetings Dec 1–8), none marked prepped; the Tana Prep read last ran 2026-11-27, four days before this check.
- **Promises:** 89 since 2026-11-18 (55 fulfilled, 19 open, 8 tentative, 7 cancelled).
- **Feed health:** no failures; newest Event change about 7 minutes before the check. No failure history is kept.
- **Container timezone is UTC.** The service's own day boundaries are UTC, not Halifax time (risk, unverified in UI).
- **Agent use of `comms-terminal events`:** unknown; read-only CLI calls are not logged.

### Surfaces today (origin/main 764bba3)

| Surface | What it shows or does | Source |
|---|---|---|
| Calendar page (Console and App) | One scrolling month grid of week rows; up to 4 Events per cell, then `+N more`; markers `?` unanswered, `~` maybe, declined dimmed, Deleted struck through, All-day blue; a count line for Tasks, Snoozes, scheduled Drafts, Enrollment starts; planned Issues as Calendar Items. Keys `h/l j/k {} t tab enter o`. No time axis, no day or week view. | `docs/design/console.md:207-217`, `docs/prd.md:183-186` |
| Day pane | Every Calendar Item of the cursor's day; Enter opens Event page, Thread, Task, Draft or Person. | same |
| Event page | Invite state, repeat, location, join link, attendees linked to People, Threads, Cases, Organizations; Context sections; `i` Respond (whole series). | FR-13e, AS-IR-8 |
| Bottom bar | Event in progress with minutes left, then next timed Event; "Google Calendar broken"; Respond picker. | `docs/prd.md:185` |
| Meeting Thread | One Thread per Event UID (a series is one Thread); cards for Booked, Held, Cancelled, Declined, Response; no reply; `o` join, `i` respond. | ADR 0007, #142 |
| Invitation email Thread | `i` respond. | FR-13e |
| Today | Promises pane with Prep rows; Issues with Day capacity; Unattended Organizations treat an upcoming Event as attention. | FR-PR-9, FR-IS-6, FR-OA-5 |
| Promises page | Prep beside Promises. | FR-PR-17 |
| CLI for agents | `comms-terminal events [--from --to --attendee --query --last --deleted --json]`; agents never respond. | `agent.py:261` |
| SMS | One At-risk alert, which covers Prep. | ADR 0026 |

Data sources: the secret iCal feed (primary calendar only, polled every 30 s, about 500 KB a pull) feeds the Calendar, Meeting Threads, Unattended and capacity; Tana's own Google sync feeds Prep; the Google Calendar API is used only to Respond.

### Rules that shape the experience

- Every Event first seen after go-live gets a Meeting Thread, internal Events and Blocks included (#142).
- Booked Meetings and All-day Events start the Thread in Todo; new Blocks start Done (FR-ICA-5). Held changes no Status (FR-ICA-1). Cancellation and attendee decline return the Thread to Todo (FR-OA-14).
- Day capacity is 9 h less busy time; a busy All-day Event zeroes the day; Rollover was removed (ADR 0023).
- Prep lives in Tana as a pinned doc per Meeting with prep and travel minutes and a Prepped tick; missing Prep counts as not prepared (ADR 0025).

### Decision history

- #122 (2026-10-13) "Meetings come from Tana only" → reversed by #139 (2026-10-20, read-only Calendar) and #140 (2026-10-24, Meetings are Threads, ADR 0007).
- #141 (2026-10-27): Respond through the Google Calendar API; supersedes "RSVP stays in Gmail" (#108) and ADR 0005's "never writes".
- #142 (2026-10-28): every Event is a Thread, all go to Todo "no exceptions"; amended 2026-11-23 (Held leaves Status alone) and 2026-11-24 (Blocks start Done).
- ADR 0019 (2026-11-07) Planned day and Day capacity; ADR 0023 (2026-11-09) Plan Issues, Rollover removed; ADR 0025 (2026-11-18) Tana owns Prep.

### Deferred or open from earlier discoveries

- Out of scope on 2026-10-20: create, edit and delete Events; personal and shared calendars; reminders and notifications. Day and week views were wanted but only a month grid shipped.
- Later use case, unbuilt: a "quick call today?" email surfaces first and free slots show beside the composer.
- Unbuilt: warning when accepting an overlapping invite (orient fan-out S3).
- Approved on 2026-11-23 but absent from the PRD: plain Calendar accepts and declines should not enter Todo.
- Ongoing triage noted: "free calendar time ≠ usable time"; travel and leave-by are unreliable without Prep.

### Observed tensions (observations, from the inventory)

1. Three readers of one calendar (iCal feed, Tana's sync, Google API), with different freshness.
2. Four "is it busy" rules: capacity, Unattended, bottom bar and Prep's `is_meeting` each exclude different Events.
3. Time-bound items are split: Events and planned Issues on the Calendar; Promises, Prep and leave-by only on Today and Promises.
4. Glossary says an Event "is never a Thread"; #142 says every Event is a Meeting Thread; ADR 0007's body still says "outside agentmaple.com".
5. Respond's reach is listed differently in the Glossary, console design and FR-13e.
6. The At-risk SMS rule is worded four different ways (ADR 0026, NFR-3, FR-PR-18, Glossary).
7. Today's spec lists five lists; the code has seven panes.
8. Shipped Calendar differs from the 2026-10-20 scope (one month grid instead of day, week and month views).

### What Jeremy has asked for in past sessions (2026-10-29 to 12-01)

Source: his own typed prompts in 882 Claude Code and OMP session files, matched by keyword; sessions before 2026-10-29 were pruned. Quotes are short; emails and numbers redacted.

- **Writes through agents, many times a week:** "make the cal invite for me in gcal" (11-06), "create the cal event" then "dont see it in my gcal" (11-13), "create the invite on gcal" (11-23), "add the coffee to my calendar" (11-26), "decline mobile app development series" / "hold it for Jan 12" (11-12), "rsvp yes" (11-29).
- **Time-blocking from the work list:** "block my cal for today for everything that needs done" / "is my cal blocked and up to date for today" (11-19); "i want issues to be scheduled similar to superplan on super productivity" (11-09).
- **Calendar as source of truth:** "make sure my cal has everything i need and is up to date" (11-12); "is there any other conflicts?" (11-12).
- **Availability:** "i want him to call me today - i am busy from 4-6 but otherwise free" (11-30).
- **Prep just before calls:** "need to prep for call in 15", "give me a meeting agenda, goal and a cheat sheet" (many dates).
- **Calendar noise in triage:** "still getting these cal emails in comms terminal" (11-24); "never have calendar updates become needs next response when held" (11-23). Both led to shipped fixes.
- No remark in this window is about the Calendar page itself. Inference: he does not use it.

### Calendar conventions from memory

- `~/.memory/2026-04-23-[pref]-adhd-workday-structure.md` and `IDENTITY.md` Calendar Conventions: peak focus 11am–3pm; calls are hard to start. Standing blocks: Agent Maple 10:30–1 and 2–5, non-Agent Maple 7–10pm, Graphite colour, marked free. Skip a window that already has an Event; move unfinished blocks rather than delete them; block titles state the outcome. Linear owns task state; the calendar owns scheduling.
- Calendar searches cover both work mailboxes; Fastmail is personal and out of scope.
- `2026-11-25-[meta-reasoning]-calendar-attendee-is-not-calendar-owner.md`: `comms-terminal events --attendee` filters Jeremy's own calendar; it cannot see anyone else's.

### Jeremy's answers, rounds 2 and 3 (2026-12-01)

- **Which surface is jank:** the desktop App Calendar, and he has "barely used it".
- **What he wants, in his words:** "i want to know my agenda for the next month. i like the foundation of the calendar view, but it is not easy to parse. also i'd like to have a pane on the right for my agenda, that is shown on the today view".
- **Why it is hard to parse (his picks):** too much noise per cell; titles truncated and hidden behind `+N more`; kinds look the same. He asked for a UX analysis of the screen (below).
- **Agenda pane contents:** "same as today. anything with a date or time".
- **Agenda pane shape:** "i want to take inspo from cron and rencal. how do they represent a narrow column? i don't want to reinvent the wheel, they have made really good solutions. we should decide which elements to take". He attached a Notion Calendar (formerly Cron) week-view screenshot.
- **Analogues:** Google Calendar, Notion Calendar (Cron) and Amie, Sunsama and Super Productivity, renCal: all four selected.
- **Day planning:** agents keep writing time blocks to Google Calendar; Comms Terminal only needs to show them well. Planned day is not a focus of this revisit.
- **Phone:** out of scope; the phone calendar keeps alerts and on-the-go checks.
- **Supersedes:** on 2026-10-20 he did not select "a plain agenda list"; he now asks for an agenda pane.

### UX analysis of the App Calendar (Jeremy's screenshot, 2026-12-01)

Screen: App, light theme. Left: Calendar grid, about half the window, weeks from Nov 16 to Jan 24. Right: the cursor day's list (Tuesday, December 1).

Ranked by how much each costs reading:

1. **Titles are unreadable.** Each day column is about 7 characters wide, so titles cut to 3–4 characters: `10 Age…`, `8 Send…`, `?Ro…`. Most work Events start with "Agent Maple", so the cut keeps the shared prefix and drops the part that tells them apart. Almost every cell reads `Age…`.
2. **A daily repeat takes the first slot every weekday.** `10 Age…` (the standup) is the first of only 4 visible lines on every weekday, so a busy day shows 3 real Events and then `+N more`. Nov 19 shows `+8 more`: the busiest days are the least visible.
3. **No weekday header.** Nothing says which column is Monday; the reader infers it from dates.
4. **Weekends take two of seven columns** and are nearly always empty, while weekday titles are cut.
5. **Weeks break at month boundaries.** The month separator splits the week of Nov 30 into a one-day row (30) and a second row (Dec 1–6). In the Dec 28 and Jan 1 rows the day columns drift out of line with the rows above (Jan 1, a Friday, sits between the Thursday and Friday columns). Inference: partial-week rows are laid out on their own.
6. **Times are inconsistent.** On-the-hour Events show the hour alone (`10`, `12`, `19`), others `10:30` or `14:30`. A bare `19` looks like a day number or a count. The `?` unanswered marker runs into the title (`?Ro…`).
7. **Kinds look alike.** Meetings with outside people, internal meetings and Blocks share one style. Only declined (grey) and all-day (blue text) differ, and blue all-day text looks like a link.
8. **The count line is cryptic.** Glyphs such as `≡✓1`, `⁝≡5`, `zᶻ2` for Tasks, Enrollment starts and Snoozes have no legend and sit far from their meaning.
9. **The view opens on the past.** Two past weeks sit above today, so the next seven days start mid-screen, and the next month needs scrolling.
10. **The day pane is the readable part.** Timed rows show range, title, place and people (`10:00-10:30 Agent Maple Standup / Slack huddle · 5 people`). But untimed Tasks and Enrollment "starts" rows sit above the timed Events, and most of the pane is empty below them.

Inference: what Jeremy likes as "the foundation" is the scrolling multi-week overview plus a readable day list. The month grid fails as the place to read titles at this width.

### Analogues: how Notion Calendar and renCal handle a narrow column

Sources: https://rencal.org/, https://github.com/t4t5/rencal, https://www.notion.com/help/guides/getting-started-with-notion-calendar, and Jeremy's Notion Calendar screenshot. Items marked *(screenshot)* come from his image; items marked *(unverified)* are from memory and not on any page read.

- **renCal**
  - Views: month (M), week (W), year (Y); vim keys `hjkl`, `?` shortcuts, `/` search, Ctrl K palette.
  - Narrow-column agenda: a one-line next-meeting countdown ("Daily standup · in 16 min") above a day-grouped list with "Today" and "Tomorrow" headers and `09:30 Daily standup` rows. Month cells use `10:00 Laundry` text lines.
  - Calendar groups hide categories ("Hide work on weekends, or see everything at once").
- **Notion Calendar (Cron)**
  - Week view on an hour axis with coloured blocks per calendar, title and time inside each block *(screenshot)*.
  - Declined or cancelled Events: dashed outline and struck-through title *(screenshot)*.
  - All-day strip pinned above the hour grid (help guide and screenshot).
  - Now-line across the day *(screenshot)*.
  - The month is a small navigator in the left sidebar, not where titles are read *(screenshot)*.
  - Narrow right panel: next upcoming meeting ("No upcoming meeting"), "Share availability", "Quick meeting: Meet with…", shortcuts *(screenshot)*.
  - Keys: `T` today, `J`/`K` next or previous week, `N`/`B` next or previous Event, Ctrl/⌘ K toggles weekends, `S` share availability (help guide).
  - Menu bar countdown to the next Event (help guide). Menu bar list rows grouped by day with a Join button *(unverified)*.
- **Pattern across both:** neither fits event titles into a narrow month grid. Narrow space shows a day-grouped list (renCal) or a single next-meeting card (Notion Calendar). The month is navigation or density, not a reading surface.

### Phase 1 summary

**Actors**

- **Jeremy:** works in the desktop App and the terminal console all day, with 3–5 timed Events a weekday. He checks his schedule in Google Calendar web and on his phone, not in Comms Terminal.
- **Agents on Workbox:** create invites, hold slots, write time blocks and check conflicts in Google Calendar for him; they read Events with `comms-terminal events`.

**Pains**

| Pain | Evidence | Frequency |
|---|---|---|
| The App Calendar cannot be read: titles cut to 3–4 characters, kinds alike, busy days hidden behind `+N more`. | Jeremy rounds 1–3; UX analysis items 1–8. | Every look; result: he barely uses it. |
| No agenda for the coming month in Comms Terminal, so he leaves for Google Calendar. | Jeremy round 3; round 1 "Google Calendar web, Phone calendar". | Several times a day (inferred from Event load). |
| Today has no agenda pane; dated and timed items are spread across Today's panes and the Calendar. | Jeremy round 3; inventory tension 3. | Every Today visit. |
| Calendar-driven triage noise (Meeting Threads into Todo). | 39 meeting-caused moves into Todo and 93 clears in 30 days; Nov 23–24 complaints, already partly fixed. | Daily; not raised again in this discovery. |

**Constraints and prior decisions**

- Google Calendar stays the source of truth; agents keep writing blocks and invites there (Jeremy round 2; memory Calendar Conventions).
- The feed is read-only except Respond (#139, #141). Create, edit and delete were out of scope on 2026-10-20; Jeremy did not ask to revisit that.
- Phone is out of scope.
- The App and the Console share one layout (App conformance, D91–D97).
- Agenda contents follow Today: anything with a date or time.
- Reuse proven calendar patterns rather than invent ("i don't want to reinvent the wheel").

**Open unknowns**

- Whether the Console (terminal) Calendar must change with the App, or the App leads.
- Whether the month overview stays as the Calendar page's main view or becomes a navigator beside a week or agenda view.
- How the service's UTC day boundary shows in the App (risk; unverified).
- Notion Calendar menu bar list details (unverified; no official page found).

_Phase 1 approved 2026-12-01 (Jeremy: "continue")._

## 3. Problem

_Approved by Jeremy at the Phase 2 gate, 2026-12-01._

### Statement

Jeremy works in Comms Terminal all day, with 3–5 timed Events each weekday and agents writing time blocks into his Google Calendar. When he needs to know what is next, what today holds, or what the coming month looks like, he cannot read it in Comms Terminal. The App Calendar cuts titles to 3–4 characters, hides the busiest days behind `+N more`, makes every kind of Event look the same, opens on past weeks, and Today has no agenda. So he checks Google Calendar web or his phone several times a day. The result: Comms Terminal is not his home base for the day, and the links it already holds between Events and People, Threads, Prep and Promises go unused.

Evidence: Phase 1 rounds 1–3; UX analysis items 1–10; live Event load (24 in the next 14 days); no calendar remark about the Calendar page in 882 session files (inference: unused).

### Scope

In scope:

- **Calendar page** in the App and the Console, one shared layout (Jeremy, Phase 2 gate): how Calendar Items are laid out and read over the coming weeks and month.
- **Agenda pane on Today:** a right-hand list of Calendar Items, upcoming first, covering anything with a date or time that Today shows.
- **Next meeting:** the one-line "now / next" view (today in the bottom bar).
- **How each kind reads:** meeting with outside people, internal meeting, Block (including agent-written blocks), all-day, unanswered, declined, Deleted; and non-Event Calendar Items (Tasks, Snoozes, scheduled Drafts, Enrollment starts, Promises due, Prep, planned Issues).
- **One shared representation** of a Calendar Item across the Calendar page, the Agenda pane and the bottom bar.
- **Local day boundaries** (America/Halifax) wherever days are drawn.

Out of scope:

- Phone (Jeremy, round 3).
- Creating, moving or editing Events in Comms Terminal; agents keep writing to Google Calendar (Jeremy, round 2).
- Day planning: Planned day, Day capacity, scheduling Issues into time.
- Meeting Thread Status rules (Booked, Held, Cancelled into Todo).
- The Prep model in Tana, and Promise rules.
- Calendars other than the work calendar.

### Non-goals

- Replacing Google Calendar as the place where Events are written.
- Availability sharing and booking links (Notion Calendar's "Share availability"); a later candidate given the 2026-11-30 "busy 4-6, otherwise free" remark.
- Notifications and reminders.

### Success measures

1. **Leaves less:** for a working week after release, Jeremy opens Google Calendar to *see* his schedule at most once a day (self-report; today: several times a day). Target approved at the Phase 2 gate.
2. **Readable:** at the App's default window size, every Event in the next 7 days shows its time and enough of its title to tell it apart; none hidden without a one-key reveal.
3. **Kinds at a glance:** outside meeting, internal meeting, Block, all-day, unanswered and declined are distinguishable without opening an Event.
4. **Agenda on Today:** Today's Agenda pane lists every Calendar Item for today and the following days in time order, starting from now, with the next meeting first.
5. **Month ahead:** the next four weeks are readable by paging the Calendar page week by week. _(Rewritten and approved at the Phase 4 gate, 2026-12-01; was: one screen without scrolling past weeks.)_
6. **Correct days:** day boundaries match Halifax time.

### Edge-case scenarios

- A Promise with a date but no time: listed on its day in an untimed group, not at midnight.
- A busy Tuesday (6.5 meeting hours) with overlapping Events: both visible, overlap evident.
- The daily standup repeating every weekday: still shown, but not crowding out one-off Events.
- An agent writes a Block at 10:30–13:00: appears as a Block on the Agenda within one feed poll.
- A declined repeating series (e.g. the mobile app development series): visibly declined, not counted as next meeting.
- An all-day Event (holiday, travel): shown apart from timed Events.
- An Event after 20:00 Halifax time: on the same day, not tomorrow (UTC boundary risk).

## 4. Glossary

_Resolved 2026-12-01: Jeremy approved the problem and agreed to the one-Agenda baseline, which uses these terms._

- **Calendar:** the page that lays Calendar Items out over time, read from Jeremy's work calendar.
- **Calendar Item:** anything with a date or time that Comms Terminal places in time: an Event, a Task, a Snoozed Thread's wake time, a scheduled Draft, an Enrollment start, a Promise due date, a Prep, a planned Issue. _Change:_ adds Promise, Prep and planned Issue to the current Glossary definition (`GLOSSARY.md:502`).
- **Agenda:** a list of Calendar Items grouped by day, upcoming first. _Change:_ the current Glossary lists "Agenda" under Calendar's _Avoid_ (`GLOSSARY.md:473`); it becomes its own term for the list form.
- **Agenda pane:** the Agenda on the right of Today.
- **Event:** an item on Jeremy's Google work calendar (unchanged).
- **Meeting:** an Event with at least one other attendee. **Outside meeting:** a Meeting with someone outside Agent Maple.
- **Block:** an Event with no other attendees, including time blocks agents write (unchanged).
- **Next line:** the first timed, not-declined row of the Agenda, shown in the bottom bar. Blocks count like any row; no separate rule. _Avoid:_ Next meeting (Blocks are not Meetings).

## 5. Approaches

_Phase 3 in progress. Candidate S was recorded 2026-12-01 after Jeremy asked "what's the simplest end system"; he agreed it is the baseline to compare against ("agreed"). Not yet chosen._

### Survey depth

Deep (Jeremy, 2026-12-01).

### Survey: frameworks and guidance

- **Glanceable dashboards (Nielsen Norman Group):** show quantities with length and position; show kinds with colour, shape and grouping; area is noticed but hard to compare. https://www.nngroup.com/articles/dashboards-preattentive/
- **Agenda view:** a day-grouped list over a set horizon. Google Schedule view (https://support.google.com/calendar/answer/37189), Fantastical "List shows" N days (https://flexibits.com/fantastical/help/settings), khal default 2 days (https://khal.readthedocs.io/en/latest/configure.html), gcalcli 5 days, Org agenda a week (https://github.com/emacs-mirror/emacs/blob/master/lisp/org/org-agenda.el).
- **Density calendar (heat map):** darker means busier, no titles. Apple year view (https://support.apple.com/guide/calendar/icl26670/mac), Fantastical iOS year view and mini-month dots (https://www.flexibits.com/fantastical-ios/help/calendar-views), GitHub contributions calendar (https://docs.github.com/en/account-and-profile/concepts/contributions-on-your-profile), calcurse mini month (https://github.com/lfos/calcurse/blob/master/src/ui-calendar.c).
- **Time-grid week view:** Events as blocks on an hour axis, all-day strip on top, now-line. Google, Notion Calendar (Jeremy's screenshot; https://www.notion.com/help/notion-calendar-settings).
- **Next-event status line:** MeetingBar (https://github.com/leits/MeetingBar), nextmeeting for Waybar and Polybar (https://github.com/chmouel/nextmeeting), calcurse notify-bar (https://calcurse.org/files/manual.html), Fantastical and Cron menu bar (https://www.cron.com/changelog/2021-04-12-menu-bar-calendar).
- Not verified: Material Design 3 and Apple HIG date-picker pages did not render or returned 404.

### Survey: reference cases

1. **Emacs Org agenda (terminal, most mature mixed list).** One day-grouped list mixes timed appointments, deadlines, scheduled tasks and all-day items. Timed items first "as a schedule for the day", then untimed by urgency. Fixed-width time gutter, blank when untimed. Kind is a leading word (`Deadline:`, `In 3 d.:`, `Sched.2x:`), not colour alone. Upcoming deadlines are echoed onto today 14 days ahead. Optional sparse time grid on today only, with a `now - - -` marker. Repeats can be limited to the next occurrence. Sources: https://orgmode.org/manual/Sorting-of-agenda-items.html, https://orgmode.org/manual/Time_002dof_002dday-specifications.html, https://orgmode.org/manual/Deadlines-and-Scheduling.html. How it went: decades of daily use; the format is the reference for text agendas (inference from longevity, no usage data).
2. **khal / ikhal (terminal).** Month calendar on the left, day-grouped agenda on the right; with `dynamic_days` the right column fills as many days as fit and the month selection follows the cursor. Day header `{name}, {date-long}` with Today and Tomorrow. Multi-day glyphs `↦ ↔ ⇥` with ASCII fallback; repeat `⟳`. Busy-day highlight optional, can show two colours for two calendars. Empty days hidden by default. Sources: https://khal.readthedocs.io/en/latest/configure.html, https://khal.readthedocs.io/en/latest/usage.html, https://github.com/pimutils/khal/blob/master/khal/khalendar/event.py.
3. **Notion Calendar / Cron and Fantastical (desktop).** Week time grid as the main view; narrow surfaces are lists. Notion's menu bar list: choose days shown, filter out all-day, no-participant and no-link events, preview the next event by title or time, join and email actions; Cron marks unanswered, maybe and all-declined with small icons and warns about the next meeting in back-to-back runs. Fantastical: list of N days, optional end times, show or hide declined, merge identical events, dim past days, mini month with event dots. Sources: https://www.notion.com/help/notion-calendar-settings, https://www.cron.com/changelog/2021-04-12-menu-bar-calendar, https://flexibits.com/fantastical/help/settings.

Also noted:
- **renCal** is a desktop app, not a terminal one, with day, week, month and year views (https://rencal.org/docs/keyboard-shortcuts/). Its sidebar is a mini month above a day-grouped list (`Today 25 Jun`, `11:00 - 12:00 Title`, `No events` on empty days). Its bar widget shows only the next event within 30 minutes that has a video link, and never shows all-day, declined or tentative events (https://github.com/t4t5/omarchy-caldir-widget). _Corrects Phase 1, which listed month, week and year only._
- **calcurse:** a dimmer mark for days with only repeating items than for days with one-off items (https://github.com/lfos/calcurse/blob/master/src/day.c).
- **gcalcli:** week and month cells word-wrap titles instead of cutting them, with a 10-character minimum; `--noweekend` widens the other columns (https://github.com/insanum/gcalcli/blob/main/gcalcli/gcal.py).
- **Sunsama, Akiflow and Amie** put tasks and events on one Today timeline for daily planning (https://help.sunsama.com/docs/usage-guides/today-view, https://product.akiflow.com/articles/2292718-upcoming-page, https://amie.so/documentation/features/tasks).
- **Undocumented everywhere searched:** list-row layout in Google Schedule view, and rules for folding daily repeats such as standups.

### Element catalog (for choosing what to take)

| Surface | Element | Seen in |
|---|---|---|
| Agenda | Day header once per day with relative name ("Today, Tue 1 Dec") | khal, renCal, Org, gcalcli |
| Agenda | Fixed-width time gutter `10:00–10:30`, blank when untimed | Org, gcalcli, khal |
| Agenda | Timed items first, untimed after (or untimed first, as the code does now) | Org (timed first); `calendar.items` (untimed first) |
| Agenda | Kind as a short leading word or glyph, not colour alone | Org, calcurse, khal |
| Agenda | Declined and tentative marked or hidden by a toggle | Cron, Fantastical, Google, Notion |
| Agenda | Repeats toned down (dim, `⟳`, or next occurrence only) | calcurse, khal, Org |
| Agenda | Due-soon items echoed onto today | Org |
| Agenda | Now marker between past and upcoming rows | Org, renCal widget, gcalcli |
| Agenda | Empty days hidden or one `No events` line | khal, renCal, calcurse |
| Agenda | Dim past items | Fantastical |
| Agenda | Optional sparse time grid on today | Org |
| Month | Density only: busier is darker; repeat-only days dimmer | calcurse, Apple, Fantastical, GitHub |
| Month | Month beside agenda; selection follows the agenda cursor | ikhal, renCal |
| Month | Hide weekends | Google, Notion, gcalcli |
| Week | Hour-axis blocks, all-day strip, now-line | Google, Notion Calendar |
| Next line | `next 14:00 Roadmap · in 20 min`; time left during an Event | MeetingBar, calcurse, Cron, Fantastical |
| Next line | Skip all-day, declined, tentative; optional skip of no-participant rows | renCal widget, MeetingBar, Notion |
| Next line | Join key on the next Event | Cron, Notion, MeetingBar |
| Keys | `t` today, `N`/`B` next and previous Event | Notion, renCal |

### Stack fit (what Comms Terminal already has)

- `calendar.items(db, start, end)` (`src/comms_terminal/calendar.py:377`) already returns one time-sorted list of Calendar Items for any range: Events, Tasks, Snoozed Threads, scheduled Drafts, Enrollment starts, planned Issues. Untimed items sort first in each day. Not included: Promises due and Prep (they live in the Promises and Prep modules). Inference: this is the Agenda's data source with two additions.
- `calendar.now_and_next(db)` (`calendar.py:358`) already drives the bottom bar.
- The day pane already renders readable rows for one day (Jeremy's screenshot); App views `app/defaults/views/{calendar,day,today}` and the Console share one layout.
- Days are computed with `clock.local`, so the UTC container risk may not reach the UI; still unverified.

### Candidate S: one Agenda, shown three ways

- One list of Calendar Items, grouped by day, upcoming first. Each row: time range, full title (wraps, never cut), people count or place; declined dimmed and struck through; unanswered marked in its own column; untimed items at the top of their day.
- **Today's Agenda pane:** that list, starting now.
- **Calendar page:** the month as a navigator with density only (no titles in cells), and the same Agenda beside it for the chosen day onward.
- **Next line:** the first timed, not-declined row of the Agenda. No separate rule; whether Blocks count is answered by the row rule itself.
- Builds on the existing day pane, which Jeremy's screenshot shows is already readable.
- Removes: titles in month cells, `+N more`, the glyph count line, weekend columns, month separators that split weeks, opening on past weeks.
- Leaves out: an hour-axis week view (Notion Calendar). Add only if seeing gaps between Events proves to matter.

### Approach set (rung order, boring first)

| Approach | Rung | Adoption evidence | New moving parts | Extra cost | Measures moved | Assumptions and risks |
|---|---|---|---|---|---|---|
| **A. No build:** use Google Calendar's Schedule view for viewing; Comms Terminal keeps only the bottom bar's now/next | 1 No build | Google Schedule view is used widely; it is what Jeremy does today | None | None | None of 2–5; measure 1 fails by definition | Gives up the home-base goal; Today keeps no agenda. Baseline only. |
| **B. Patch the grid:** add a weekday header, hide weekends, wrap titles inside cells (gcalcli style), open on this week, fix partial-week alignment, add a glyph legend; Today gets a copy of the day pane | 2 Stack | gcalcli wrap and `--noweekend`; Google and Notion hide-weekends | Small: grid layout rules only | None | 2 partly (wider cells still cut long titles), 5 partly, 4 | Assumes 5 columns at App width hold readable titles; 3–5 Events a day still overflow cells, so `+N more` stays. Kinds still alike unless added. |
| **S. One Agenda, three places** (baseline): day-grouped Agenda from `calendar.items` plus Promises due and Prep; Today pane from now; Calendar page = density month navigator beside the Agenda; Next line = first timed, not-declined row | 2 Stack + 3 Popular | Agenda view in Google, Fantastical, khal, gcalcli, Org; density month in calcurse, Apple, Fantastical; month-beside-agenda in ikhal and renCal | One shared Agenda row and list; density cell; two more item sources | None | 1, 2, 3, 4, 5, 6 | Assumes a list answers "what does next month look like" as well as a grid. Gaps between Events are read from time ranges, not seen. |
| **S+G. Agenda with a sparse time grid on today:** S, plus Org-style hour marks and a now marker inside today's group only | 3 Popular | Org agenda time grid; renCal widget now marker | Grid lines and now marker in one day group | None | Same as S, plus gaps visible today | Adds noise to the narrow Today pane if overused; Org shows it on today only for that reason. |
| **W. Week time grid:** Calendar page becomes a Notion-style week view (hour axis, blocks, all-day strip, now-line); Today gets S's Agenda pane | 3 Popular | Google, Notion Calendar, Fantastical, Apple | Hour-axis layout, overlap packing, all-day strip, and a second representation beside the Agenda | None in money; most build effort | 2, 3, 4, 6; 5 weaker (a week, not a month, per screen) | Character cells make blocks coarse (calcurse uses 4-hour slices); two representations to keep consistent across App and Console. |
| **P. Daily planner (not proposed by Jeremy):** Sunsama/Akiflow-style Today timeline where tasks and Events share one column and items can be planned into time | 3 Popular | Sunsama, Akiflow, Amie | Timeline, planning actions, write path to Google Calendar | Likely writes and new permissions | 4; others weakly | Conflicts with approved scope (no day planning, no writes; agents do blocking). Listed for completeness. |
| **Custom** | 4 | — | — | — | — | Not needed: every element above is a proven pattern. |

Early concerns (not eliminations): B likely fails measure 2 at real Event load; W costs most for the narrowest gain; P conflicts with scope.

## 6. Deciding questions

Eliminated by evidence before asking:
- **A (no build)** fails success measure 1 by definition and leaves Today without an agenda (approved scope).
- **P (planner)** conflicts with approved scope: no day planning, no writes; agents do blocking (Jeremy, round 2).
- **B (patch the grid)** at Jeremy's load: 3–5 timed Events a weekday (Oracle data) in five ~12-character columns still overflows cells, so `+N more` and cut titles remain (measure 2). Inference from the screenshot geometry; not prototyped.

Remaining: S, S+G, W. Questions, most decisive first:

| # | Scenario | Plausible answers | Effect |
|---|---|---|---|
| DQ1 | Someone emails "can we talk at 2 tomorrow?" (like 2026-11-30, "busy from 4-6 but otherwise free"). How do you want to check? | (a) read the time ranges in a list; (b) see the free space on today/tomorrow; (c) see free space across the whole week | (a) S; (b) S+G; (c) W |
| DQ2 | Monday morning, "what does the next month look like?" What should each month cell show? | (a) busyness only, read titles in the Agenda beside it; (b) busyness plus the first 1–2 one-off titles | (a) S as drafted; (b) S with a wider month and repeats removed from cells; neither favours W |
| DQ3 | The 10:00 standup repeats every weekday. In the Agenda it should be… | (a) every occurrence, dimmed; (b) shown once as "⟳ daily", hidden on other days; (c) every occurrence, normal | Element choice inside S; (b) needs a repeat-folding rule nobody documents |
| DQ4 | You declined the mobile app development series. In the Agenda it should be… | (a) dimmed and struck through; (b) hidden, with a toggle | Element choice inside S |

Jeremy asked for mocks of each answer (2026-12-01). Low-fidelity mocks built from his real Events in Halifax time: `/tmp/claude-1000/-home-jerry-workspace/bbdb7c12-3a64-492b-b9f8-4ef0f34c920b/scratchpad/calendar-mocks.html` (session scratchpad, not committed; generator `mocks.py` beside it). Opened in Plannotator for his choice.

Finding while building the mocks (verified 2026-12-01): `comms-terminal events --json` on Oracle returns correct instants, but with mixed offsets. Halifax-zoned Events come back as `-04:00` (TTS Night `19:00-04:00`); UTC-stamped Events come back as `+00:00` (Christmas on Kelti `22:00+00:00`, which is 18:00 in Halifax and shows as 18 in the App). The container clock is UTC (`date` → `Tue Dec 1 19:04:06 UTC 2026`). Risk: anything that buckets by day or reads the clock time on the service side uses UTC, and an agent reading the time without converting is off by 4 hours.

Jeremy's review of the first mocks (Plannotator, 2026-12-01), recorded as decisions:
- DQ1: "these are both not good. i want cron style" (S and S+G rejected); on W: "i want it to be like cron". The Calendar page and the Today pane use a Cron-style hour axis. This supersedes the agreed one-Agenda list baseline (candidate S) for both surfaces.
- DQ2: "this view is not needed. only need the current cal view and the new today pane". No month density view; two surfaces only: the Calendar page and the Today pane.
- DQ3: "needs a restyle like the others"; repeats are re-mocked in Cron style.
- Process: "this should be one file per decision in plannonator".

Second mocks, Cron style, one file per decision, in `/tmp/claude-1000/-home-jerry-workspace/bbdb7c12-3a64-492b-b9f8-4ef0f34c920b/scratchpad/mocks/` (generator `mocks2.py`):
1. `1-calendar-page.html`: week on an hour axis; A weekdays (weekend only when it holds an Event), B 7 days.
2. `2-today-pane.html`: A today in one column, B today and tomorrow, C next-meeting card on top then today. Untimed items in the all-day strip.
3. `3-repeats.html`: A repeats faded, B full strength.
4. `4-declined.html`: A hidden, B dashed outline and struck through.
Colour shows kind, from attendee email domains: outside meeting, internal meeting, Block, all-day.

Jeremy's review of the Cron-style mocks (Plannotator, 2026-12-01), on the Calendar page:
- "arrow keys should navigate the days". Today `←`/`→` move between the grid and the day pane (`docs/design/console.md` Keys); this changes it.
- "mouse clicks should work" (select a day, open an Event).
No option picks were sent for the four files; asked separately.

Defaults taken without asking (from the element catalog, change any at the gate): day header with relative name; fixed time gutter `10:00–10:30`; untimed items at the top of each day; kind as a short leading marker (people count, `solo`, `all day`, `due`, `task`) plus colour; unanswered `?` in its own column; now marker in today's group; empty days skipped; Calendar opens on this week; weekends hidden unless they hold an item; Next line `14:00 Roadmap · in 20 min`, time left during an Event, join key `o`; keys `t` today, `N`/`B` next and previous item.

## 7. Decision

_Approved by Jeremy at the Phase 4 gate, 2026-12-01._

**Chosen: W, a Cron-style hour axis, on two surfaces, with the Next line unchanged.**

- **Calendar page:** a 7-day week on an hour axis (Jeremy: "B: 7 days").
  - Each Event is a block whose colour shows its kind, worked out from attendee email domains: meeting with someone outside Agent Maple, internal meeting, Block, all-day.
  - Untimed Calendar Items sit in a strip across the top of each day.
  - Repeating Events are faded (Jeremy: "A: faded"). Declined Events have a dashed outline and struck-through title (Jeremy: "B: dashed, struck"). Unanswered invites are hatched. Events already over are faded. A now line marks the current time.
  - Arrow keys move between days and mouse clicks work (Jeremy's review). `t` returns to today; `enter` opens the Event page, which keeps Respond.
- **Today pane**, on the right of Today: a next-meeting card (title, time, people, time left, `o` join) above today and tomorrow as two hour columns, each with its untimed strip (Jeremy: "combine C and B").
- **Next line** in the bottom bar: the first timed, not-declined Event; Blocks count (Phase 2 glossary).
- **Calendar Items** are everything with a date or time that Today shows: Events, Tasks, Snoozes waking, scheduled Drafts, Enrollment starts, planned Issues, Promises due and Prep.
- **One shared layout** draws both surfaces in the App and the Console (Phase 2 gate).

Which answers produced it:
- DQ1 and the first mock review ("these are both not good. i want cron style") chose the hour axis over the Agenda list (S, S+G).
- DQ2 review ("this view is not needed") removed the month density view.
- Week length, repeats, declined and Today pane layout came from his picks on the second mocks.
- An answer that would change it: if the Console cannot draw blocks legibly (risk R1), the Console might keep a text list while the App draws blocks. That would break the one-layout decision, so it would come back to Jeremy.

Rejected:
- **A, no build:** fails success measure 1 and leaves Today without a calendar.
- **B, patch the month grid:** titles still cut at 3–5 Events a day; Jeremy dropped the month view.
- **S and S+G, Agenda list:** Jeremy rejected both after seeing them.
- **P, daily planner:** outside the approved scope (no day planning, no writes).

Accepted trade-offs:
- **More to build than the Agenda list:** hour layout, side-by-side lanes for overlaps, untimed strip, now line, and mouse hit areas, in two renderers.
- **No month at a glance.** The month ahead is read by paging weeks. Success measure 5 changes to "the next four weeks are readable by paging the Calendar page week by week" (for approval at this gate).
- **Short Events in narrow columns** (30 minutes in the Today pane) show a title only, often cut. Opening the Event shows the rest.
- **Untimed items take space** at the top of each day; a busy day pushes the hours down.

## 8. Validation

### Riskiest assumptions

| # | Assumption | Evidence now | Missing evidence |
|---|---|---|---|
| R1 | The terminal Console can draw Cron-style blocks legibly in character cells | Textual draws per-cell background colour; Org agenda's sparse grid and calcurse's 4-hour week slices show text calendars stay coarse (survey) | A Console prototype at a real terminal size (for example 160×45) showing this week's Events, including 15- and 30-minute ones |
| R2 | A week view answers "what does the next month look like" well enough | Jeremy: "this view is not needed. only need the current cal view and the new today pane" | One week of use against success measure 1 |
| R3 | Two hour columns fit the Today pane at the App's normal width | Mock at 340 px: titles in 30-minute Events cut to about 10 characters | Measure the real pane width in the App; try at Jeremy's normal window size |
| R4 | Kind from attendee domains is right | Live data: 7 attendee domains in the next five weeks; only `agentmaple.com` is internal | Jeremy's own `.ai` address and any alias domains; Events with no attendees but a guest in the description |
| R5 | Days and times match Halifax time everywhere | App and mocks compute in Halifax time; the Oracle container runs on UTC and `events --json` mixes `-04:00` and `+00:00` offsets | Check each service-side day computation (Held, capacity, Unattended, Prep) for UTC days |
| R6 | Mouse works in both the App and the Console over SSH | Textual supports mouse events; the App is a native window | A click test over SSH in Jeremy's terminal |

### Scenario walk-through

| Scenario | Result |
|---|---|
| "Can we talk at 2 tomorrow?" | Holds: the Today pane's tomorrow column shows 14:00 free. |
| Busy Tuesday, 6.5 meeting hours with overlaps | Holds on the Calendar page (side-by-side lanes). Bends in the Today pane: lanes in a narrow column cut titles. |
| Daily standup | Holds: faded, still in place. |
| An agent writes a Block, 10:30–13:00 | Holds: amber block within one feed read (30 s). |
| Declined Mobile app development series | Holds: dashed and struck through. |
| All-day Event on a Saturday (Logan's 30th Party, Sat 19 Dec) | Holds: the 7-day week shows it in the untimed strip. |
| Event that runs past midnight (Christmas on Kelti, 18:00–23:00 Halifax) | Holds in the App. Bends if the hour axis stops at 23:00 or the service splits days in UTC (R5). |
| Promise due on a day, no time | Holds: in the untimed strip. |
| Next month | Bends: page through four weeks (accepted trade-off). |
| 07:30 or 23:30 Event | Bends: needs a scrolling hour axis or a range set by the day's Events, not a fixed 08–23. |

## 9. Architecture (abstract)

### L1 Context

```mermaid
flowchart LR
  J[Jeremy] -->|reads and navigates| CT[Comms Terminal]
  AG[Agents on Workbox] -->|read Events| CT
  AG -->|write Events and time blocks| GC[Google Calendar]
  GC -->|calendar feed| CT
  CT -->|invite Responses| GC
  TA[Tana] -->|Prep per Meeting| CT
  LI[Linear] -->|Issues with a planned day| CT
  CT -.->|the bottom bar's Next line| J
```

### L2 Container

```mermaid
flowchart TB
  subgraph Service
    SYNC[Calendar sync] --> STORE[(Item store)]
    PREP[Prep reader] --> STORE
    INBOX[Threads, Tasks, Drafts, Enrollments, Promises, Issues] --> STORE
    ASM[Calendar Item assembly: one list for a range, in local time]
    STORE --> ASM
    RESP[Response writer]
    CLI[Agent CLI]
    ASM --> CLI
  end
  subgraph Shared layout
    TC[Time column view]
    CP[Calendar page: 7 days]
    TP[Today pane: next card + today + tomorrow]
    NB[Next line]
    CP --> TC
    TP --> TC
  end
  ASM --> CP
  ASM --> TP
  ASM --> NB
  CP -->|open Event, Respond| RESP
  CONSOLE[Console renderer] --- CP
  APP[App renderer] --- CP
  CONSOLE --- TP
  APP --- TP
```

### L3 Component: time column view (the riskiest part, R1, R3, R6)

```mermaid
flowchart LR
  IN[Calendar Items for one day] --> KIND[Kind classifier: outside, internal, Block, all-day, Task, Promise, Prep]
  KIND --> SPLIT{Timed?}
  SPLIT -->|no| STRIP[Untimed strip]
  SPLIT -->|yes| LANES[Lane packer for overlaps]
  LANES --> RANGE[Hour range: fit the day's Events]
  RANGE --> BLOCKS[Blocks: colour by kind; faded repeats; dashed declined; hatched unanswered; faded past]
  NOW[Clock in local time] --> LINE[Now line]
  NAV[Navigation: arrow keys, t, enter, mouse hit areas] --> SEL[Selected day and Event]
  BLOCKS --> OUT[Rendered column]
  STRIP --> OUT
  LINE --> OUT
  SEL --> OUT
```

## 10. Open risks and unknowns

| Item | Impact | Next evidence |
|---|---|---|
| R1 Console legibility of blocks | Could split the one-layout decision | Console prototype at a real terminal size |
| R3 Today pane width for two columns | Cut titles in the main daily surface | Measure in the App at Jeremy's window size |
| R5 Mixed offsets in `events --json` | Agents misreading times by 4 hours | Convert CLI output to Halifax time (PRD FR-CAL-12). _Correction 2026-12-01 (PRD research): service-side days are Halifax, not UTC: `main.use_local_time` sets `TZ=America/Halifax` at start (`src/comms_terminal/main.py:16-19, 39`) and the container leaves `TZ` unset._ |
| Success measure 5 rewritten (paging weeks) | Changes an approved measure | Jeremy at this gate |
| Hour range for early and late Events | Events outside 08–23 hidden or clipped | Rule for the visible range |
| Plannotator review did not appear for one file (2026-12-01) | Slows mock reviews | Launcher log says open; Jeremy could not see it. Reported, not investigated. |

## 11. Decision log

| Date | Request or decision | Source | Status | Supersedes |
|---|---|---|---|---|
| 2026-12-01 | Seed: scope is all calendar surfaces as one experience | Jeremy, seed question | Approved | — |
| 2026-12-01 | New discovery document; earlier calendar discoveries are context, not reopened | Jeremy, seed question | Approved | — |
| 2026-12-01 | Agenda pane on the right of Today, listing anything with a date or time | Jeremy, round 3 | Recorded (requirement input) | 2026-10-20 "plain agenda list" not selected |
| 2026-12-01 | Take proven elements from Notion Calendar (Cron) and renCal; decide which in Phase 3 | Jeremy, round 3 | Recorded | — |
| 2026-12-01 | Agents keep writing blocks to Google Calendar; Comms Terminal shows them | Jeremy, round 2 | Recorded | — |
| 2026-12-01 | Phone out of scope | Jeremy, round 3 | Recorded | — |
| 2026-12-01 | Phase 1 gate approved | Jeremy: "continue" | Approved | — |
| 2026-12-01 | Problem statement, scope and non-goals approved | Jeremy, Phase 2 gate | Approved | — |
| 2026-12-01 | Console and App Calendar change together, one shared layout | Jeremy, Phase 2 gate | Approved | — |
| 2026-12-01 | Success target: open Google Calendar to view at most once a day | Jeremy, Phase 2 gate | Approved | — |
| 2026-12-01 | One Agenda shown three ways (candidate S) is the Phase 3 baseline; Next line is the first timed, not-declined Agenda row, Blocks included | Jeremy: "agreed" | Approved as baseline | Bottom bar rule "next timed Event" (FR-13d) restated, unchanged in effect |
| 2026-12-01 | Phase 3 survey depth: deep | Jeremy | Approved | — |
| 2026-12-01 | Phase 3 approach set approved (A, B, S, S+G, W, P) | Jeremy, Phase 3 gate | Approved | — |
| 2026-12-01 | Cron-style hour axis for the Calendar page and Today pane; month view dropped; one mock file per decision | Jeremy, Plannotator review of first mocks | Approved | Candidate S (one Agenda list) as the baseline for these two surfaces |
| 2026-12-01 | Calendar page: arrow keys move between days; mouse clicks work | Jeremy, Plannotator review of Cron mocks | Approved (requirement input) | `←`/`→` moving between grid and day pane |
| 2026-12-01 | Calendar page shows all 7 days; repeating Events faded; declined Events dashed and struck through (Cron) | Jeremy, mock picks | Approved | — |
| 2026-12-01 | Today pane: next-meeting card above today and tomorrow hour columns | Jeremy: "combine C and B" | Approved | — |
| 2026-12-01 | Phase 4 approved: Cron-style hour axis on the Calendar page and Today pane, C4 diagrams, open risks; success measure 5 rewritten to paging four weeks | Jeremy, Phase 4 gate | Approved | Success measure 5 (one-screen month) |
| 2026-12-01 | Phase 2 gate closed; glossary resolved | Jeremy: "agreed" (inference: covers glossary terms used by the baseline) | Approved | — |

## 12. Sources

- `docs/prd.md` at origin/main 764bba3 (FR-13d, FR-13e, FR-OA, FR-ICA).
- `.agents/discovery/2026-10-20-calendar.md` (complete, all gates approved 2026-10-20).
- `git log origin/main --grep calendar --grep meeting` (41 commits).
- Repo inventory of calendar surfaces, rules and decisions at 764bba3 (`docs/prd.md`, `docs/design/console.md`, `docs/adr/`, `GLOSSARY`, `features/calendar.feature`, `src/comms_terminal/{calendar,gcal,meetings,prep,issues,pipeline,serve}.py`). Limit: four discovery documents (linear-focus, today-orient-fanout, ongoing-today-triage, meeting-held-triage) and three PRDs (invite-responses, organization-actions, today-view) exist only uncommitted in `/home/jerry/workspace/comms-terminal/.agents/`, not on origin/main.
- Live Oracle database, read-only, 2026-12-01 (scripts in the session scratchpad). Limit: Docker logs cover 19 hours; Booked versus Held cause of Todo moves not separated.
- Jeremy's typed prompts in 882 session files, 2026-10-29 to 12-01, by keyword. Limit: sessions before 2026-10-29 were pruned.
- Memory: `2026-04-23-[pref]-adhd-workday-structure.md`, `IDENTITY.md` Calendar Conventions, `2026-11-25-[meta-reasoning]-calendar-attendee-is-not-calendar-owner.md`.
- Jeremy's App Calendar screenshot and Notion Calendar screenshot (2026-12-01).
- https://rencal.org/, https://github.com/t4t5/rencal, https://www.notion.com/help/guides/getting-started-with-notion-calendar. Limit: https://www.notion.com/help/notion-calendar returned 404.
