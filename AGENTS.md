# Comms Terminal — Agent Rules

Jeremy's single-user console for every professional conversation: Gmail, Fastmail, Slack, Quo SMS and Google Calendar land as Threads in one queue, each showing who owes the next reply. Status follows Plain. Outreach runs as Sequences, deals as Pipelines. One SQLite file, one service that holds every secret, one Textual console, and a CLI for agents.

`GLOSSARY.md` defines every term below. Use its words exactly in code, tests, docs and messages to Jeremy, and avoid the words it lists under _Avoid_.

## Where it runs

| Host | What runs there |
|---|---|
| **Oracle** (`ssh oracle`, dev-server-a1) | The live service in Docker container `comms-terminal`. It is the only writer of the live database (`/home/inbox/.local/share/comms-terminal/inbox.db` inside the container). |
| **Jeremy's laptop** | The console on a local copy of the live database (`deploy/comms-terminal-local`, ADR 0004). Every write goes to Oracle over SSH. |
| **Workbox** | Agents and repositories. `comms-terminal` there is a wrapper that runs the live CLI on Oracle (`ssh oracle sudo docker exec -i comms-terminal comms-terminal …`). The old Workbox install is retired; never reinstall it. |

## Concepts

How the parts fit. The glossary has the full definitions and edge cases.

```
Platform ─▶ Connection ─▶ Channel ─▶ Thread ◀── Activity (messages, Phone calls, Meetings)
                                       │
                         Status + Status detail ── Audit entry (why it moved)
                                       │
            Case (one goal, many Threads; Status rolls up from them)
                                       │
            Person ── Identity (email, Slack user, phone) ── Membership ── Organization
                                                                              │
            Sequence ── Step ── Enrollment (one Person, one Organization) ── Task      Pipeline ── Stage, Value, Target
```

- **Thread** is the unit of work. Email threads by headers; Slack and SMS group by quiet time (24 hours Slack, 7 days SMS). Every calendar Event is a Meeting Thread or Block Thread too.
- **Status** is Todo, Snoozed or Done, each with a **Status detail**: Needs first response, Needs next response, Investigating, Reply Draft; Waiting for them, Paused for later; Done, Ignored. A send moves a Thread to Waiting for them; their reply, or 4 days with no reply, brings it back to Todo. Snoozes always end at a date. **Reply Draft** is shown, never stored: a Todo Thread whose Reply Draft is ready to send lists last in Todo, so a Reply Draft an agent writes moves its Thread there.
- **Ignored** is Done for noise. **Blocked** flags an Identity so its new Threads start Ignored.
- **Draft** is an unsent message with its own Connection and recipients. A **Reply Draft** belongs to one Thread and sends from its reply box; every other Draft is a **New Thread Draft**. A Draft carries a **Draft revision**; **Needs edit** stops it sending until its text changes; **Send outcome unknown** locks it until Jeremy resolves it.
- **Case** groups Threads that serve one goal across Platforms. Jeremy never sets a Case's Status.
- **Person** is a set of Identities. **Organization** holds People through Memberships that follow company email domains; Jeremy's own changes win. A person acting on their own account gets a **Sole proprietorship**.
- **Sequence** is ordered Steps (touches Jeremy does, Actions the console does, Ifs that choose a path) with On start and On completion. An **Enrollment** runs one Person through it for one Organization: Active, Paused, Finishing or Finished. Any inbound message from the Person pauses it. Each Step becomes a **Task** for that Enrollment; an email Task makes a Draft and is done when the Draft is sent.
- **Pipeline** places each Organization (Revenue) or Person (Fundraising, Talent; ADR 0016) at a **Stage** with a **Value**, and works backwards from a **Target** to the **Constraint** and This week's actions. **Unattended** Organizations and People sit in an open Stage with nothing bringing them back.
- **Connection** is one account on a Platform, of one kind: Email, SMS, Slack, Calendar, Context or Issue (ADR 0018). **Context connections** (Attio, Tana, Linear) show read-only context beside Threads, People, Organizations and Cases and hold no Threads; their health shows under connections like any other.
- **Calendar** lays out Events, Tasks, waking Snoozes, scheduled Drafts and Enrollment starts. **Respond** sets Jeremy's Invite state through Google Calendar.

## Working with the app as an agent

Jeremy works in the console; agents read and prepare work through the CLI. On Workbox run the wrapper (`comms-terminal …`); from elsewhere use `ssh oracle 'sudo docker exec -i comms-terminal comms-terminal …'`. Every command prints Markdown unless it says otherwise.

| Need | Command |
|---|---|
| The queue | `comms-terminal threads [Todo\|Snoozed\|Done\|Ignored\|All]` |
| One Thread with its messages, Attachments and Attio/Tana/Linear context | `comms-terminal thread ID` |
| Change a Thread's Status or Case | `comms-terminal thread ID --status done\|wait\|investigate\|snooze --until 14:30\|todo [--detail …]\|ignore\|unignore`; `--case ID\|none\|new:TITLE` |
| Cases | `comms-terminal case new TITLE`, `case describe ID TEXT\|-` |
| People | `comms-terminal person rename\|merge\|member\|unlink\|block …` |
| A Connection's channel rules | `comms-terminal channel-rule list\|add\|delete …` |
| Drafts, then the Connections a new Draft can use | `comms-terminal drafts` |
| One Draft | `comms-terminal draft ID` |
| Change a Draft | `comms-terminal draft ID --revision N --body -` (also `--to`, `--cc`, `--bcc` (email New Thread Drafts only), `--subject`, `--needs-edit`) |
| Attach a file to a Draft, or take one off | `comms-terminal draft ID --attach NAME < file`; `--detach NAME` |
| Delete a Draft | `comms-terminal draft ID --delete` |
| Skip a Task, or start a new Thread for it | `comms-terminal task skip\|new-thread TASK_ID` |
| Start a Reply Draft | `comms-terminal draft new --thread ID --body -` |
| Start a New Thread Draft | `comms-terminal draft new --connection ID --to … --subject … --body -` |
| Due Tasks, then scheduled email Tasks, with their Person and Draft | `comms-terminal tasks` |
| Enroll a Person | `comms-terminal enroll PERSON SEQUENCE [--start DATE\|DAYS] [--org DOMAIN\|sole] [--to EMAIL]` |
| Enrollments | `comms-terminal enrollment list [PERSON]`, `resume ID`, `start ID DATE`, `finish ID REASON`, `remove ID` |
| Sequences | `comms-terminal sequence list`, `show NAME`, `apply - [--dry-run]` (Markdown on stdin), `new`, `rename`, `describe`, `sends-from`, `archive`, `delete` |
| One Step | `comms-terminal step add\|set\|move\|delete …` |
| Calendar | `comms-terminal events [--from] [--to] [--attendee] [--query] [--last N] [--json]` |
| Pipelines | `comms-terminal pipeline revenue\|fundraising\|talent`; `pipeline target\|stage\|value …` (Revenue takes a domain; Fundraising and Talent take a Person's email, phone or name) |
| Issues (ADR 0019) | `comms-terminal issues`; `issue ID` (Markdown); `issue ID --status … --priority … --estimate N --due DATE --title … --description -`; `issue ID --plan DATE\|today\|tomorrow\|none`; `issue ID --pin\|--unpin`; `issues plan` (Plan Issues, ADR 0023); `issue new --team KEY --title …` |
| Urgency coefficients | `comms-terminal urgency list`, `urgency set NAME VALUE` |
| The Action Queue (ADR 0020) | `comms-terminal actions` |
| Promises (ADR 0024) | `comms-terminal promises [--json]`; `promise ID` (Markdown with history); `promise new --what … --to PERSON --due WHEN [--inferred] [--work MIN] [--travel MIN] [--tentative] [--link KIND:TARGET] --origin ORIGIN`; `promise ID --firm\|--fulfil [--at]\|--cancel\|--due\|--what\|--work\|--travel\|--to\|--link … --origin ORIGIN` |
| Promise capture | `comms-terminal capture mark`, `capture pending [--limit N] [--json]`, `capture advance ACTIVITY_ID` |
| Promise Work log | Read `comms-terminal promise ID` for the Review revision and Evidence Threads. Use `thread ID --evidence`, `draft ID --evidence` or `events --evidence` to get the Origin. Write using `promise ID --if-current REVISION --work-log - --origin ORIGIN` (text on stdin: current work status, then prior and new dated entries). |
| At-risk SMS | `comms-terminal alerts` shows it; `alerts --mobile +1…` turns it on (Jeremy's own mobile only, ADR 0026); `alerts --off` |

`comms-terminal <command> --help` lists every flag. Jeremy can also press `y` on a Thread or Draft to copy the same Markdown for you.

The CLI matches the console. Every function that changes the database (`@writer`) appears in `agent.COMMANDS` with its command, or in `agent.CONSOLE_ONLY` with the reason it stays in the console: sending, completing Tasks, answering Ifs and undo. `tests/test_cli_parity.py` fails when a new writer is in neither, so a new console action ships with its command.

### Rules

- **Nothing sends from an agent.** The CLI never sends, completes a Task, or Responds to an invite. Prepare Drafts; Jeremy reviews and sends them from the console.
- **Check scheduled sends on the Draft.** `comms-terminal drafts` and `comms-terminal draft ID` show when a Draft is scheduled (`sends …`), failed (`Scheduled send failed`), locked (`Send outcome unknown`) or `Needs edit`. When a queued Draft is gone, read `comms-terminal thread ID` to confirm its sent time and `Waiting for them` wake date.
- **Draft edits pass the revision you read.** Read the Draft, then pass `--revision N`. The latest save wins (ADR 0012): an edit made after the stored save applies even over a newer revision, and an earlier one is refused.
- **Jeremy may have the Draft open.** Your later save replaces what he typed before it, and his next save replaces yours. Tell him before you change a Draft he is working, and after any edit name each changed Draft.
- **Name things by title.** In anything Jeremy reads, name Threads, Drafts and Tasks by subject and who they are with; an ID may follow in parentheses.
- **Issue changes go to Linear.** `issue … --status/--priority/…` and `issue new` write to Linear through the Action Queue; Jeremy's Linear rules apply (an approved change set; Issues with other people stay read-only to agents). `--plan`, `--pin` and `issues plan` stay in Comms Terminal: Plan Issues gives every open Issue that is not Pinned a Planned day, writes nothing to Linear, and agents may run it.
- **Promises are written only by agents, with an Origin (ADR 0024).** Every `promise` change needs `--origin activity:ID`, `customer_request:ID`, `tana:ID`, `calendar:REF` or `words:TEXT` (Jeremy's own words). Promise changes and `capture advance` are the one standing exception to the next rule: agents make them without asking each time. Cancel a Promise only once the Person knows, or when a Tentative promise was never owed. The Console and the App refuse Promise changes.
- An unsent Draft can be a Work-log-only Origin (`draft:ID@REVISION`), never evidence that a message was sent.
- **Prep lives on the Meeting in Tana (ADR 0025).** Create a doc titled `Prep · <Meeting title>` (the brief, with the lines `Prep minutes: N`, `Travel minutes: N` and a `- [ ] Prepped` checkbox Jeremy ticks) and pin it to the Meeting's event (`pinItem`). The Service reads the next 7 days of Meetings every 5 minutes; a Meeting without Prep, or any Prep while Tana is unreadable, counts as not prepared.
- **Live writes need Jeremy's go.** Enrolling, finishing or removing Enrollments, applying or deleting Sequences, setting Stages, Values or Targets, skipping Tasks, deleting Drafts, merging or blocking People all change the live database. Get his explicit go for that change, run `sequence apply --dry-run` first, and read the result back afterwards.
- **No opt-out lines.** Never add a "reply stop" or other opt-out line to a Draft or a Step brief.
- **Email signature.** End every email Draft with Jeremy's signature in the team format Logan proposed (adopted 2026-11-29), as three lines: `Jeremy Legere, CEO`, `506.832.4154`, `agentmaple.com`. It replaces the old block. Cold outreach (the Revenue 1 Open and Fundraising 1 Intro Sequences) adds a fourth line, `106 Route 121, Hampton, NB E5N 7T8`, because CASL requires a mailing address on cold commercial email.
- **Slack Drafts** take `--to "#channel <C0123>"`; the ID must sit inside `<…>`.
- **Scripts against the live database** read it read-only (`file:…inbox.db?mode=ro`) and write only through `comms_terminal` functions, never raw SQL. The `oracle-server` skill has the recipe.
- **After a push to `main`, run no `docker exec` for a few minutes.** That includes the Workbox wrapper. An exec during the deploy makes the updater refuse and the deploy fails. Watch `/var/lib/comms-terminal-deploy/status/deployment.json` on the Oracle host instead.

## Development

```sh
uv sync
uv run python scripts/seed_demo.py --db /tmp/demo.db   # synthetic data
uv run comms-terminal --db /tmp/demo.db                  # console on it; ? lists keys
uv run pytest                                            # unit, console and BDD scenarios
uv run pytest -m wip                                     # scenarios not built yet
```

- Branch from `dev`. **A push to `main` deploys to Oracle** (`docs/runbook.md` §8); push to `main` only with Jeremy's go.
- Feature first: write or change the scenario in `features/` (`features/AGENTS.md`), then the code. PRD names come before scenario names.
- Business rules live in `inbox.py`, `sequences.py`, `pipeline.py` and the adapters; `tui.py` renders and calls them. A function that writes the database declares itself in `writers.py` so the laptop console can run it remotely.
- Schema changes: bump `SCHEMA_VERSION` and add `MIGRATIONS[n]` in `inbox.py`, update `schema.sql`, and add the inverse to `tests/schema_history.py`. The updater validates migrations against a live backup before it switches.
- UI changes: render them with Textual's test driver and check the states in `docs/design/console.md` §5 before calling them done.
- Architecture changes get an ADR in `docs/adr/`. Discovery notes and PRDs live in `.agents/`.
- Secrets stay in the service. Never print credentials, environments or `docker inspect` output beyond named safe fields.

## Map

| Path | What |
|---|---|
| `src/comms_terminal/` | The app (`src/AGENTS.md`) |
| `app/` | The desktop App: GPUI host and gpui-shell views on the Local core (`app/AGENTS.md`, ADR 0013) |
| `schema/` | The Local API's OpenRPC document and its released copy |
| `features/` | Gherkin acceptance scenarios (`features/AGENTS.md`) |
| `tests/` | pytest, BDD steps in `tests/steps/` |
| `deploy/` | Oracle container runtime, updater, systemd units, laptop launcher, Email Worker (`deploy/AGENTS.md`) |
| `scripts/` | Demo data, OAuth sign-ins, one-time imports, Cloudflare setup |
| `storybook/` | Composition mocks and native console captures |
| `docs/` | PRD, requirements, ADRs, design, runbook |
| `GLOSSARY.md` | Domain terms |

## AGENTS.md files

Each AGENTS.md covers its own directory and ends with a pointer here. Read the existing file before you change it, keep its rules, and add one when a new directory needs its own rules.
