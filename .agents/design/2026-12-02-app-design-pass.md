# App Design Pass

Status: **Built on `design/app-design-pass`**, checked in the preview App on Mani; not merged. Directions chosen by Jeremy on 2026-12-02 in his notes on the App design review. He then said "ignore the channels feedback, execute the rest": §6 is dropped and every proposed answer below stands as the default.

Source: the App design review report (7 candidates, each with two mocked approaches) and Jeremy's 18 notes on it.

## Decided

| Candidate | Jeremy's call | Direction |
|---|---|---|
| Shorten the rail | No to both approaches | Dropped. The rail stays as it is. |
| Quiet the Context column | Yes to both: one muted line, and tabs per source. "Failures are ok red." | One box with a tab per source; a failure stays red but is one short line. |
| Give text a hierarchy | Yes. Keep mono with size steps; keep the gutter ids. "I like the console info density style." | Same mono face, clear steps, Console density, `Me`/`TS` gutter badges stay. |
| Fold signatures and legal footers | Yes | Fold signatures and confidentiality notices behind the existing `•••`. |
| Make list rows scan | No to two-line rows; yes to one line with real columns | One-line rows with column headers. |
| Structure the Promise and Person pages | Yes to header then timeline; no to sections that hide when empty | Header, then a dated timeline. |
| Use one name per thing | Dropped ("ignore the channels feedback") | Unchanged. |

## 1. Context column

**Now.** Each Context connection (Attio, Tana, Linear) is its own box under a long list of underlined links. When one fails, it fills its box with the raw error, `Attio unavailable: service not reachable: [Errno 2] No such file or directory`, three times on every Thread, Person and Case.

**First cut.**
- One box, a tab per source (`attio · tana · linear`), the first source with a record open by default.
- A failed source keeps red: a red dot on its tab and, inside, one red line `Attio can't be reached · retry`. The raw error goes to the bottom bar's Problem, which already shows broken Connections.
- The "other threads with …" lists drop the underline until hover.
- Files: `views/thread/main.js`, `views/person/main.js`, `views/case/main.js` (their context sections), `views/context/main.js`.

**Question.** When every source failed, show the box at all? Proposed: yes, one red line `Context can't be reached · retry` and no tabs.

## 2. Text hierarchy

**Now.** One mono face at nearly one size: the Thread title, the sender, a date and the body only differ by colour.

**First cut.**
- Keep JetBrains Mono and the Console's density (no new padding).
- Three steps: title 16 semibold (as now), sender 13.5 semibold with the time muted beside it, body 13.5 with line height 1.6.
- The `Me` / `TS` badges stay in the timeline gutter.
- Files: `views/thread/main.js` (header, message card, timeline rows), `views/case/main.js` (its Thread cards).

**Question.** None that changes the build; the sizes get tuned on screen.

## 3. Fold signatures and legal footers

**Now.** The fold already exists: `render.split_footer` (`src/comms_terminal/render.py:163`) moves text behind `•••`, and both screens show it (`views/thread/main.js:637`, the Console). But its pattern, `FOOTER` (`render.py:134`), only knows marketing footers (unsubscribe, ©, privacy policy). Signatures, address blocks and confidentiality notices stay in full; on the Case page the request is 5 lines and the rest is footer.

**First cut.** One change in one place, so every screen gains it:
- `split_footer` also folds from a sign-off line (`Thanks`, `Thank you`, `Best`, `Regards`, `Cheers`, `Merci`, a lone first name) to the end, when what follows is short lines (title, phone, address, links).
- `FOOTER` gains confidentiality notices in English and French (`confidential`, `intended only for`, `if you have received this`, `ce courriel`, `confidentiel`).
- The sign-off line itself stays visible.
- Tests: `tests/test_render.py` with real bodies from the Case page example (made anonymous).

**Question.** Fold Jeremy's own signature too? Proposed: yes, same rule for every sender.

## 4. List rows

**Now.** Rows pack 4 or 5 truncated columns with `·` and fixed gaps. People shows a cut-off email fragment and an unexplained `0`/`1`; Drafts prints `saved` on 13 of 15 rows.

**First cut.**
- One line, real columns, a header row: People (name, organization, open Threads), Organizations (name, domain, People, open Threads), Drafts (to, subject, state only when not `saved`, age), Cases (title, Status counts, age).
- The Console already has these headers (`docs/design/console.md`, "Headers on People, Organizations, Cases, Channels, and Thread lists"), so this brings the App level with it (ADR 0014).
- Files: `views/people`, `views/organizations`, `views/drafts`, `views/cases`.

**Question.** Threads lists too (who, where, subject, age under the Status group headings)? Proposed: yes, same as the Console.

## 5. Promise and Person pages

**Now.** A Promise opens as one block of text: what is owed, due, work, a Draft id and a Work log whose dated entries run together. A Person with little data shows four labelled sections of `—`.

**First cut.**
- Promise: a status chip (`Overdue 6d`) and who it is owed to, the ask once in bold, one row of facts (work, Draft), then the Work log as a timeline, newest first, one dated line per entry.
- Person: name, Organization and Identities on top; then one timeline, newest first, of their Threads, Meetings and Promises. Sections stay; an empty one shows a single muted line, not `—` per field.
- Files: `views/side/main.js` (Promise detail), `views/person/main.js`.

**Question.** Person timeline mixes Threads, Meetings and Promises in one list? Proposed: yes, with the type icon in the gutter (the Calendar's icons).

## 6. Channels

Dropped by Jeremy (2026-12-02): "ignore the channels feedback". The Channels page and its count stay as they are.

## Order

Proposed build order, smallest and most certain first: 3 (one function), 6, 1, 4, 2, 5. One PR each, every one checked in the preview App on Mani before merge.

## As built

- Threads lists follow the Console's columns (From, Title, Time); the Where column was dropped after the preview showed it squeezed titles to a few letters.
- The Context box's links say `details` and open each source's Context page; the preview has no Service, so only the failed state was seen on screen. The tabbed state with answers is covered by code review only.
- Text steps: Thread title 17 bold, sender 13.5 bold, time 11.5, body line height 1.6; the Case page's Thread cards match.
- Person: Organizations, Cases, then one timeline of Threads, Meetings and Promises (tui.person_rest, shared by the Console and the App).
- Promise: status, how late and who it is owed to on the first line, the ask, the facts row, then the Work log as dated entries newest first.
