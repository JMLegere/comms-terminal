// Phase 5: Calendar, Cases and Tasks as the Console's (AS-CONF-14..16), run in the shipped views.
// Usage: node --experimental-vm-modules app_phase5_view.mjs <scenario> (see case labels below)
import { answers, calls, cx, emitEvent, input, load, ran, settle, state, tasks, texts, toasts } from "./app_view_kit.mjs";

const kase = process.argv[2];
const out = {};
const make = (View, fields) => Object.assign(Object.create(View.prototype), fields);

if (kase === "join") { // D95: o toasts the link; Ctrl+click opens it
  const Calendar = await load("calendar"), Event = await load("event");
  state.page = "calendar";
  const chip = { kind: "outside", label: null, time: "10:00", title: "Valley View", join_url: "https://meet.example/abc",
    event: { uid: "u", id: "u", repeats: false }, past: false };
  const cal = make(Calendar, { cursor: new Date(2026, 10, 3), first: new Date(2026, 10, 1), item: 0,
    data: { weeks: [[{ date: "2026-11-03", in_month: true, today: false, chips: [chip] }]] } });
  cal.command("join", cx);
  await make(Event, { page: { available: true, join_url: "https://meet.example/xyz" } }).command("join", cx);
  out.toasts = toasts.splice(0);
  out.opened = ran.splice(0);
} else if (kase === "fold" || kase === "reply") {
  const Case = await load("case");
  state.page = "case";
  const c = new Case();
  c.init({}, cx); tasks.length = 0;                       // init makes the card's Composer; its loops never end
  Object.assign(c, { sel: 0, toggled: new Set(), opened: {},
    c: { id: "case-1", cards: [{ id: "t1", messages: [] }, { id: "t2", messages: [] }], timeline: [] } });
  if (kase === "fold") {
    c.command("next", cx);
    out.thread = state.thread;
    c.command("toggle", cx); out.folded = [...c.toggled];
    c.command("toggle", cx); out.unfolded = [...c.toggled];
  } else {
    answers["reply.envelope"] = { takes_replies: true, email: true, to: ["ana@example.test"], cc: [], later: {} };
    answers["thread.view"] = { reply_draft: { body: "Saved words" } };
    c.toggled.add("t1");
    c.command("reply_all", cx);
    await settle();
    out.reply = c.composer.reply?.thread; out.text = c.composer.body.value(); out.to = c.composer.to.value(); out.unfolded = !c.toggled.has("t1");
  }
} else if (kase === "reply-refresh" || kase === "reply-refresh-stale") {
  const Case = await load("case"), c = new Case();
  const cards = ["t1", "t2"].map((id) => ({ id, messages: [] }));
  answers["case.view"] = ({ case_id }) => ({ title: case_id, timeline: [], cards: case_id === "case-1" ? cards : [cards[1]] });
  answers["reply.envelope"] = { takes_replies: true, email: false, to: ["#case"], cc: [], later: {} };
  const draft = (body, revision, target) => ({ id: "d1", body, revision, reply_to_activity_id: target, kind: "slack" });
  const response = (d, staged = []) => ({ view: {}, reply_draft: d, staged, drafts: [d], senders: [], cases: [] });
  const original = draft("Original reply", 1, "a1");
  let stored = original, staged = [];
  answers["thread.view"] = () => response(stored, staged);
  state.page = "case"; state.case = "case-1";
  c.init({}, cx); tasks.splice(1); // keep only the initial load; event loops remain subscribed
  await settle();
  c.command("reply_all", cx); await settle();
  const body = c.composer.body;
  const rows = async () => { emitEvent({ kind: "rows" }); await Promise.resolve(); };
  const reads = (from = 0) => calls.slice(from).filter((x) => x.method === "thread.view").map((x) => x.params.thread_id);
  if (kase === "reply-refresh") {
    const type = (text) => { body.set_value(text); body.fire("change", cx); };
    out.texts = [body.value()];
    out.writes = [];
    answers["command.inbox.save_reply_draft"] = (p) => {
      out.writes.push(p);
      if (p.expected_reply_to_activity_id !== stored.reply_to_activity_id || p.expected_revision !== stored.revision) {
        throw new Error("Reply Draft changed");
      }
      return (stored = { ...stored, body: p.body, revision: stored.revision + 1 });
    };
    c.command("next", cx); // the open Composer is not necessarily on the selected card
    stored = draft("Replacement reply", 2, "a2");
    staged = [{ name: "replacement.txt" }];
    await rows(); await settle();
    out.texts.push(body.value());
    out.staged = c.composer.staged.map((file) => file.name);
    type("Edited replacement");
    c.command("save", cx); await settle();
    out.saved = stored.body;
    type("Local unsaved reply");
    stored = draft("Later replacement", 4, "a4");
    await rows(); await settle();
    out.texts.push(body.value());
    c.command("save", cx); await settle();
    out.refused = c.composer.unsaved && stored.body === "Later replacement";
    out.reads = reads();
  } else {
    const deferReload = async () => {
      const response = Promise.withResolvers(), answer = answers["thread.view"];
      answers["thread.view"] = () => response.promise;
      await rows();
      const [loadTask] = tasks.splice(0);
      answers["thread.view"] = answer;
      return [response.resolve, loadTask];
    };
    const [arriveOlder, olderLoad] = await deferReload();
    stored = draft("Replacement reply", 2, "a2");
    await rows(); await settle();
    arriveOlder(response(original)); await olderLoad;
    out.afterOlderLoad = body.value();
    const [arriveReopened, reopenedLoad] = await deferReload();
    c.command("close", cx);
    stored = draft("Reopened reply", 3, "a3");
    c.command("reply_all", cx); await settle();
    arriveReopened(response(original)); await reopenedLoad;
    out.afterReopen = body.value();
    const [arriveLeft, leftLoad] = await deferReload();
    state.case = "case-2";
    arriveLeft(response(original)); await leftLoad;
    out.afterLeaving = body.value();
    const from = calls.length;
    c.command("show", cx); await settle();
    out.otherCaseReads = reads(from);
  }
} else if (kase === "task-stale") { // a Task's Draft never takes the pane from the row Jeremy selected
  const Today = await load("today"), Task = await load("task");
  state.page = "today";
  const today = make(Today, { data: null, cases: {}, at: 0 });
  answers["today.page"] = { threads: [], tasks: [{ id: "k1", kind: "email", person: "Ana", group: "overdue", day: 1 }],
    drafts: [{ id: "d-reply", thread_id: "t-reply", subject: "Re: Introduction" }], paused: [], unattended: [] };
  today.load(cx); await settle();                         // arrives on the Reply Draft (Drafts stack above Tasks)
  today.move(1, cx);                                      // then selects the Task
  answers["task.pane"] = { draft: { id: "d-task", thread_id: null } };
  const task = make(Task, { pane: null, context: [] });
  task.loadContext = () => {};
  task.load(cx, true); await settle();                    // task.show: its New Thread Draft takes the pane
  out.shown = [state.draft, state.detail];
  today.move(-1, cx);                                     // then the Reply Draft row above it
  out.selected = [state.draft, state.detail, state.task ?? null];
  task.load(cx); await settle();                          // a change arrives: the Task view reloads
  out.after = [state.draft, state.detail];
} else if (kase === "task-reload") { // a Today reload leaves the Task's Draft editor in the pane
  const Today = await load("today"), Task = await load("task");
  state.page = "today";
  const today = make(Today, { data: null, cases: {}, at: 0 });
  answers["today.page"] = { threads: [], tasks: [{ id: "k1", kind: "email", person: "Ana", group: "overdue", day: 1 }],
    drafts: [], paused: [], unattended: [] };
  today.load(cx); await settle();                         // arrives on the Task
  answers["task.pane"] = { draft: { id: "d-task", thread_id: null } };
  const task = make(Task, { pane: null, context: [] });
  task.loadContext = () => {};
  task.load(cx, true); await settle();                    // task.show: its New Thread Draft takes the pane
  out.shown = [state.draft, state.detail];
  ran.length = 0;
  today.load(cx); await settle();                         // an autosave (or any change) reloads Today
  out.after = [state.draft, state.detail, state.task ?? null];
  out.reshown = ran.filter((c) => c === "task.show");
} else if (kase === "task-enter") { // FR-UD-6: a Reply Draft in place, no page change
  const Task = await load("task");
  make(Task, { pane: { draft: { id: "d1", thread_id: "t9" } } }).open(cx);
  await settle();
  out.reply = ran.splice(0); out.thread = state.thread; out.detail = state.detail; out.focus = state.focus;
  make(Task, { pane: { draft: { id: "d2", thread_id: null } } }).open(cx);
  out.fresh = ran.splice(0);
} else if (kase === "undo") { // D111
  const Tasks = await load("tasks");
  const rows = [{ id: "k1", kind: "call", person: "Ben", day: 3, group: "overdue" }, { id: "k2", kind: "call", person: "Cy", day: 1, group: "overdue" }];
  state.task = "k1";
  answers["command.sequences.skip_task"] = { task_id: "k1", restore: true };
  make(Tasks, { rows, filter: null, items: [], scroll: { scroll_to_item() {} } }).command("skip", cx);
  await settle();
  out.undo = state.undo ?? null; out.toast = toasts.at(-1); out.task = state.task;
} else if (kase === "scheduled") { // decision #146: a scheduled email Task under SCHEDULED, with its send time
  const Tasks = await load("tasks");
  const send = new Date(2026, 10, 4, 9, 30).toISOString(); // Wed 04 Nov 09:30 local
  const rows = [{ id: "k1", kind: "call", person: "Ben", day: 3, group: "overdue", age: 2 },
    { id: "k2", kind: "email", person: "Dana", day: 1, group: "scheduled", send_at: send }];
  const view = make(Tasks, { rows, filter: null, items: [], scroll: { scroll_to_item() {} } });
  texts.length = 0;
  view.render();
  out.items = view.items.map((it) => it.header ?? it.key);
  out.when = rows.map(Tasks.ns.whenOf);
  out.footer = texts.filter((x) => /^\d+ due/.test(x));
} else if (kase === "grid") { // FR-CAL-2, FR-CAL-8: compact times, date lines, what each chip opens
  const { clock, dateLine, opens } = (await load("calendar")).ns;
  out.times = ["10:00", "09:30", "13:30"].map(clock);
  out.lines = [dateLine(new Date(2026, 11, 1)), dateLine(new Date(2026, 11, 2))];
  out.opens = [{ label: null, kind: "outside", event: { uid: "u", id: "u" } }, { label: "due", kind: "promise", ref: "p1" },
    { label: "prep", kind: "prep", event: { uid: "m", id: "m" } }, { label: "wakes", kind: "snooze", ref: "t1" }]
    .map((c) => opens(c)[2]);
}
tasks.length = 0;
console.log(JSON.stringify(out));
