// Calendar, as the Console's CalendarPage (ADR 0005, FR-CAL-1..17): the month at the page's full width, Monday to
// Sunday, laid out by the core (calendar.month), so the App and the Console draw the same chips. A week grows to fit
// its busiest day. Chips show their kind (outside meeting, internal meeting, Block, all-day) by colour and bar;
// repeats and items already over are faded, declined ones struck, unanswered ones marked ?; other items carry a
// label (task, wakes, sends, starts, issue, due, prep). ←/→ move a day, ↑/↓ a week, both across months; { } a
// month; t today. Enter steps into the day so ↑/↓ pick its items, Enter opens one and esc steps back out; o joins.
// A click selects a day or a chip, a double-click opens the chip. Element focus: the selected day (or chip) names
// itself in the bar.
import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex, h_resizable, resizable_panel } from "gpui-base";
import { call, nextEvent, nextCommand, theme, shared, setShared, run, toast, focusMain } from "comms";

const pad = (n) => String(n).padStart(2, "0");
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const SHORT = MONTHS.map((m) => m.slice(0, 3));
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
export const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parse = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (d, n) => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() + n); return x; };
const KIND = { outside: "event_outside", internal: "event_internal", block: "event_block", allday: "event_allday" };
// Each entity type's gutter icon (Jeremy, 2026-12-02), the same as its page's rail icon where it has one.
export const ICON = { outside: "users", internal: "users", block: "hourglass", allday: "calendar-days", promise: "handshake",
  prep: "file-text", snooze: "clock", task: "list-checks", draft: "square-pen", enrollment: "workflow", issue: "layers" };

/** 10:00 -> 10h, 09:30 -> 9h30 (Jeremy's format), as the Console's cal_clock. */
export const clock = (hhmm) => { const [h, m] = hhmm.split(":"); return `${Number(h)}h${m === "00" ? "" : m}`; };

/** A cell's date: "3", or "1 Dec" on a month's first day. */
export const dateLine = (d) => `${d.getDate()}${d.getDate() === 1 ? ` ${SHORT[d.getMonth()]}` : ""}`;

/** Where a chip opens, as the Console's cal_chip_open: [shared key, value, command]. */
export function opens(c) {
  if (c.label === null || (c.kind === "prep" && c.event)) return ["push", { page: "event", event: c.event }, "nav.push"];
  if (c.kind === "promise" || c.kind === "prep") return ["jump", { page: "promises" }, "nav.jump"];
  if (c.kind === "enrollment") return ["push", { page: "person", person: c.ref }, "nav.push"];
  if (c.kind === "task") return ["task", c.ref, "nav.tasks"];
  if (c.kind === "issue") return ["issue", c.ref, "nav.issues"]; // a planned Issue, on the Issues page (FR-UI-3)
  if (c.kind === "draft") return c.task ? ["task", c.task, "nav.tasks"] : ["draft", c.ref, "nav.drafts"]; // decision #146
  return ["thread", c.ref, null]; // a Snoozed wake: the Thread where it lives
}

export default class Calendar extends View {
  init(_props, cx) {
    this.cursor = new Date();
    this.first = new Date(this.cursor.getFullYear(), this.cursor.getMonth(), 1);
    this.item = null;
    this.data = { weeks: [], banner: null };
    this.load(cx);
    cx.spawn(async (cx) => {
      while (true) if ((await nextEvent()).kind === "rows" && shared("page") === "calendar") this.load(cx);
    });
    cx.spawn(async (cx) => {
      while (true) this.command(await nextCommand(), cx);
    });
  }

  load(cx) {
    const month = `${this.first.getFullYear()}-${pad(this.first.getMonth() + 1)}`;
    cx.spawn(async (cx) => {
      try {
        const data = await call("calendar.month", { month });
        if (month !== `${this.first.getFullYear()}-${pad(this.first.getMonth() + 1)}`) return; // paged on meanwhile
        this.data = data;
        this.error = null;
        this.loadDay(cx);
        this.target();
      } catch (e) {
        this.error = String(e);
      }
      cx.notify();
    });
  }

  /** The selected day on an hour axis (calendar.day) for the day pane. */
  loadDay(cx) {
    const want = iso(this.cursor);
    if (this.day?.date === want) return;
    cx.spawn(async (cx) => { // a fresh cx after the await: a captured one is no longer valid
      try {
        const d = await call("calendar.day", { day: want });
        if (iso(this.cursor) === want) { this.day = d; cx.notify(); }
      } catch (e) {
        toast(String(e), "error");
      }
    });
  }

    cell(day = this.cursor) {
    const k = iso(day);
    for (const w of this.data.weeks ?? []) for (const c of w) if (c.date === k) return c;
    return { date: k, chips: [], todos: [] };
  }

  /** The selected day's items: its todos (listed on top once the day is entered), then its Events. */
  items() { const c = this.cell(); return [...(c.todos ?? []), ...c.chips]; }

  chosen() { return this.item === null ? null : this.items()[this.item] ?? null; }

  /** The bar's line for the selected day or chip (element focus): what it is and the keys it takes. */
  target() {
    if (shared("page") !== "calendar") return;
    const d = this.cursor, c = this.chosen();
    setShared("target", c
      ? { col: "detail", label: `${c.label ?? "Event"} · ${c.time ? c.time + " " : ""}${c.title}`,
        keys: [["enter", "open"], ...(c.join_url ? [["o", "join"]] : []), ["↑/↓", "item"], ["esc", "day"]] }
      : { col: "detail", label: `Day · ${DAYS[d.getDay()]}, ${MONTHS[d.getMonth()]} ${d.getDate()}`,
        keys: [["enter", "its items"], ["←/→", "day"], ["↑/↓", "week"], ["{ }", "month"], ["t", "today"]] });
  }

  setCursor(day, cx, item = null) {
    this.cursor = day;
    this.item = item;
    if (day.getFullYear() !== this.first.getFullYear() || day.getMonth() !== this.first.getMonth()) {
      this.first = new Date(day.getFullYear(), day.getMonth(), 1); // a day of another month shows that month (AS-CAL-4)
      this.load(cx);
    } else this.loadDay(cx);
    this.target();
    cx.notify();
  }

  open(c) {
    const [key, value, then] = opens(c);
    setShared(key, value);
    if (then) return run(then);
    call("thread.view", { thread_id: value }).then((v) => { // a Thread opens in its Status view
      const th = v.view.thread, t = th?.f ?? th;
      run(`nav.${t.status_detail === "IGNORED" ? "ignored" : { TODO: "todo", SNOOZED: "snoozed", DONE: "done" }[t.status] ?? "todo"}`);
      run("thread.show");
    }).catch((e) => toast(String(e), "error"));
  }

  command(c, cx) {
    const move = { "prev_day": -1, "next_day": 1, "prev_week": -7, "next_week": 7 }[c];
    const chips = this.items();
    if (move && this.item !== null && Math.abs(move) === 7) { // inside a day, ↑/↓ step through its items
      this.item = Math.max(0, Math.min(chips.length - 1, this.item + Math.sign(move)));
      this.target();
      return cx.notify();
    }
    if (move) return this.setCursor(addDays(this.cursor, move), cx);
    switch (c) {
      case "show": // each visit opens on today's month
        this.first = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
        this.cursor = new Date();
        this.item = null;
        return this.load(cx);
      case "prev_month": return this.setCursor(new Date(this.first.getFullYear(), this.first.getMonth() - 1, 1), cx);
      case "next_month": return this.setCursor(new Date(this.first.getFullYear(), this.first.getMonth() + 1, 1), cx);
      case "today": return this.setCursor(new Date(), cx);
      case "focus_entry": this.target(); return cx.notify();
      case "tab": return run("nav.focus_left");
      case "enter":
        if (this.item === null) { if (chips.length) this.item = 0; this.target(); return cx.notify(); }
        return this.chosen() && this.open(this.chosen());
      case "escape":
        if (this.item === null) return run("nav.back");
        this.item = null; this.target(); return cx.notify();
      case "join": {
        const ch = this.chosen() ?? chips.find((x) => x.join_url && !x.past);
        return ch?.join_url ? toast(ch.join_url, "information", 15) : toast("No join link for this.");
      }
    }
  }

  render() {
    const t = theme();
    const kind = (c) => t[KIND[c.kind]] ?? t.blue, tint = (c) => t[`${KIND[c.kind]}_bg`] ?? t.raised;
    const label = (c) => (c.kind === "promise" || c.kind === "prep" ? t.orange : t.aqua);
    const icon = (k, size, color) => svg(`icons/${ICON[k] ?? "square"}.svg`).size(size).flex_none().text_color(color);
    const cursor = iso(this.cursor);
    const select = (day, item, ev, cx) => { // cx from the click handler: render's cx is gone by click time
      setShared("focus", "detail");
      focusMain();
      this.setCursor(parse(day), cx, item);
      if (item !== null && ev?.click_count === 2) this.open(this.items()[item]);
    };
    const button = (id, text, onClick) => div().id(id).px(10).py(3).rounded(6).bg(t.raised).text_color(t.strong ?? t.foreground)
      .cursor_pointer().hover((s) => s.bg(t.accent).text_color(t.accent_foreground)).on_click(onClick).child(text);

    const chip = (cell, c, n) => {
      const on = cell.date === cursor && this.item === n;
      const ev = c.label === null;
      const time = c.time ? clock(c.time) + " " : "";
      return div().id(`c-${cell.date}-${n}`).w_full().min_w(0).px(6).py(3).rounded(4).text_size(13).cursor_pointer()
        .when(ev && !c.declined, (e) => e.bg(tint(c)).border_l(3).border_color(kind(c)))
        .when(!ev, (e) => e.border_l(3).border_color(label(c)))
        .when(ev && c.declined, (e) => e.border_1().border_color(kind(c)).border_l(3))
        .when(c.past || !cell.in_month, (e) => e.opacity(0.5)).when(c.faded && !c.past && cell.in_month, (e) => e.opacity(0.75))
        .when(on, (e) => e.bg(t.accent).text_color(t.accent_foreground))
        .hover((s) => s.bg(t.hover))
        .on_click((e, cx) => select(cell.date, n, e, cx))
        // one run of text, so a wrapped title starts at the chip's edge; two lines at most (rows grow, chips do not)
        .child(div().w_full().min_w(0).max_h(38).overflow_hidden()
          .text_color(on ? t.accent_foreground : c.declined || c.deleted ? t.muted : t.strong ?? t.foreground)
          .when(c.declined || c.deleted, (e) => e.line_through())
          .child(`${time}${ev ? "" : c.label + " "}${c.unanswered ? "?" : ""}${c.title}`));
    };

    const dayCell = (cell, col) => {
      const d = parse(cell.date), on = cell.date === cursor, weekend = col >= 5;
      // every day keeps a 2px border (the day's own ground) so the selected outline never moves its contents
      return h_flex().id(`d-${cell.date}`).flex_1().min_w(0).items_stretch().border_r(1).border_color(t.border)
        .when(weekend, (e) => e.bg(t.canvas))
        .on_click((e, cx) => select(cell.date, null, e, cx))
        .child(v_flex().flex_1().min_w(0).p(2).gap(2).rounded(6).border_2()
        .border_color(on ? t.accent : weekend ? t.canvas : t.background)
        .child(h_flex().h(20).items_center().child(cell.today
          ? div().px(6).rounded(10).bg(t.red).text_color(t.accent_foreground).font_semibold().child(dateLine(d))
          : div().px(2).font_semibold().text_color(on ? t.strong ?? t.foreground : cell.in_month ? t.muted : t.dim).child(dateLine(d))))
        // other items collapse into one "N todos" line on top until the day is entered (Jeremy, 2026-12-02)
        .when((cell.todos ?? []).length > 0, (e) => e.child(div().id(`t-${cell.date}`).px(6).py(2).rounded(4)
          .text_size(12).text_color(t.aqua).cursor_pointer().hover((s) => s.bg(t.hover))
          .when(!cell.in_month, (x) => x.opacity(0.55))
          .on_click((ev, cx) => select(cell.date, 0, ev, cx))
          .when(cell.date === cursor && this.item !== null && this.item < cell.todos.length, (x) => x.bg(t.selected))
          .child(h_flex().gap(8).flex_wrap().children(Object.entries(cell.todos.reduce((m, c) => ({ ...m, [c.kind]: (m[c.kind] ?? 0) + 1 }), {}))
            .map(([k, n]) => h_flex().gap(3).items_center().child(icon(k, 12, label({ kind: k }))).child(`${n}`))))))
        .children(cell.chips.map((c, n) => chip(cell, c, (cell.todos ?? []).length + n))));
    };

    const weeks = this.data.weeks ?? [];
    const todayCol = weeks.flat().findIndex((c) => c.today) % 7;
    const banner = this.data.banner;
    const GREY = { "#928374": "muted", "#a89984": "dim", "#7c6f64": "muted" };
    const color = (hex) => (hex ? t[GREY[hex]] ?? (hex === "#45707a" ? t.blue : hex === "#654735" ? t.foreground : hex) : t.foreground);
    // The selected day in detail, on the right (Jeremy, 2026-12-02), as Cron's day view: the day's Events on an hour
    // axis (overlaps side by side, a now line on today), all-day Events above it, and the selected item's details
    // underneath, then the day's todos. A click on a block or row selects it, a double-click opens it.
    const sel = this.cell(), items = this.items(), day = this.day?.date === sel.date ? this.day : null;
    const KINDNAME = { promise: "Promise due", prep: "Prep", snooze: "Snoozed Thread wakes", task: "Task", draft: "Draft sends",
      enrollment: "Enrollment starts", issue: "Planned Issue" };
    const indexOf = (b) => items.findIndex((c) => (b.event ? c.event?.id === b.event.id : c.ref === b.ref) && c.time === b.time);
    const HOUR = 44, AXIS = 44, W = (this.paneW ?? 360) - 24 - AXIS - 8; // px per hour; time gutter; block area width
    const blocks = (day?.blocks ?? []).filter((b) => b.label === null).map((b) => ({ ...b }));
    { // overlapping Events side by side: lane = first free column, lanes = columns in its overlap group
      let group = [], ends = [], groupEnd = -1;
      const close = () => group.forEach((g) => { g.lanes = ends.length; });
      for (const b of blocks.sort((a, c) => a.start_min - c.start_min || c.end_min - a.end_min)) {
        if (b.start_min >= groupEnd) { close(); group = []; ends = []; }
        let lane = ends.findIndex((e) => e <= b.start_min);
        if (lane < 0) { lane = ends.length; ends.push(0); }
        ends[lane] = b.end_min; b.lane = lane; group.push(b); groupEnd = Math.max(groupEnd, b.end_min);
      }
      close();
    }
    const first = Math.min(8, ...blocks.map((b) => Math.floor(b.start_min / 60)));
    const last = Math.max(20, ...blocks.map((b) => Math.ceil(b.end_min / 60)));
    const y = (min) => ((min / 60) - first) * HOUR;
    const block = (b) => {
      const n = indexOf(b), on = n >= 0 && n === this.item, w = W / b.lanes;
      return v_flex().id(`b-${b.start_min}-${b.lane}-${n}`).absolute().top(y(b.start_min) + 1).left(AXIS + b.lane * w)
        .w(w - 3).h(Math.max(18, y(b.end_min) - y(b.start_min) - 2)).overflow_hidden().rounded(4).px(6).py(2).cursor_pointer()
        .text_size(12).bg(on ? t.accent : b.declined ? t.background : tint(b)).border_l(3).border_color(kind(b))
        .when(b.declined, (e) => e.border_1().border_color(kind(b)))
        .when((b.past || b.faded) && !on, (e) => e.opacity(b.past ? 0.55 : 0.8))
        .on_click((ev, cx) => n >= 0 && select(sel.date, n, ev, cx))
        .child(h_flex().gap(4).items_start().child(div().pt(2).child(icon(b.kind, 12, on ? t.accent_foreground : kind(b))))
          .child(div().flex_1().min_w(0).font_medium().text_color(on ? t.accent_foreground : b.declined ? t.muted : t.strong ?? t.foreground)
            .when(b.declined, (x) => x.line_through()).child(`${b.unanswered ? "? " : ""}${b.title}`)))
        .when(b.end_min - b.start_min >= 45, (e) => e.child(div().text_color(on ? t.accent_foreground : t.muted)
          .child(`${clock(b.start.slice(11, 16))} to ${clock(b.end.slice(11, 16))}`)));
    };
    const hours = Array.from({ length: last - first }, (_, i) => first + i);
    const axis = div().id("axis").relative().w_full().h((last - first) * HOUR).flex_none()
      .children(hours.map((h) => h_flex().absolute().top((h - first) * HOUR).left(0).w_full().items_start()
        .child(div().w(AXIS).pr(6).text_size(11).text_color(t.muted).child(`${h}h`))
        .child(div().flex_1().h(1).bg(t.border))))
      .children(blocks.map(block))
      .when(day?.now_min != null && day.now_min >= first * 60 && day.now_min <= last * 60, (e) => e.child(
        h_flex().absolute().top(y(day.now_min)).left(AXIS - 6).w(W + 6).items_center()
          .child(div().w(8).h(8).rounded(4).bg(t.red)).child(div().flex_1().h(2).bg(t.red))));
    const allday = (day?.strip ?? []).filter((c) => c.label === null);
    const shown = this.chosen() ?? sel.chips.find((c) => !c.past && c.time) ?? sel.chips[0] ?? null;
    const detail = (c) => {
      const ev = c.label === null;
      const line = (k, v) => (v ? [h_flex().gap(8).child(div().w(64).flex_none().text_color(t.muted).child(k)).child(div().flex_1().min_w(0).child(v))] : []);
      return v_flex().gap(4).px(8).py(10).border_t(1).border_color(t.border)
        .child(h_flex().gap(6).items_center().child(icon(c.kind, 14, ev ? kind(c) : label(c)))
          .child(div().text_size(12).text_color(t.muted).child(ev ? { outside: "Outside meeting", internal: "Internal meeting", block: "Block", allday: "All day" }[c.kind] : KINDNAME[c.kind] ?? c.label)))
        .child(div().text_size(15).font_semibold().text_color(t.strong ?? t.foreground).child(c.title))
        .children(line("When", c.time ? (ev ? `${clock(c.start.slice(11, 16))} to ${clock(c.end.slice(11, 16))}` : clock(c.time)) : "All day"))
        .children(line("Answer", c.declined ? "Declined" : c.unanswered ? "Not answered yet" : ""))
        .children(line("Where", c.place))
        .children(line("People", c.people > 1 ? `${c.people}` : ""))
        .when(Boolean(c.join_url), (e) => e.child(div().id("join").mt(4).px(10).py(4).rounded(6).bg(t.raised).text_color(t.blue)
          .cursor_pointer().hover((x) => x.bg(t.hover)).on_click(() => toast(c.join_url, "information", 15)).child("Join (o)")))
        .child(div().mt(2).text_size(12).text_color(t.muted).child("Enter or double-click opens it"));
    };
    const todoRow = (c, n) => h_flex().id(`td-${n}`).gap(8).px(8).py(4).rounded(4).items_start().cursor_pointer()
      .when(this.item === n, (e) => e.bg(t.selected)).hover((x) => x.bg(t.hover))
      .on_click((ev, cx) => select(sel.date, n, ev, cx))
      .child(div().w(44).flex_none().text_size(12).text_color(t.muted).child(c.time ? clock(c.time) : ""))
      .child(div().pt(2).child(icon(c.kind, 14, label(c))))
      .child(div().flex_1().min_w(0).text_color(t.strong ?? t.foreground).child(c.title)); // wraps: the pane shows the whole item
    const meetings = sel.chips.length, todos = (sel.todos ?? []).length;
    const pane = v_flex().id("daypane").size_full().min_h(0).overflow_y_scroll().border_l(1).border_color(t.border)
      .px(12).py(14).gap(6).bg(t.background).text_size(13)
      .child(v_flex().px(8).gap(2)
        .child(div().text_size(17).font_semibold().text_color(t.strong ?? t.foreground)
          .child(`${DAYS[this.cursor.getDay()]}, ${MONTHS[this.cursor.getMonth()]} ${this.cursor.getDate()}`))
        .child(div().text_size(12).text_color(t.muted)
          .child([meetings ? `${meetings} meeting${meetings === 1 ? "" : "s"}` : "", todos ? `${todos} todo${todos === 1 ? "" : "s"}` : ""]
            .filter(Boolean).join(" and ") || "Nothing on this day")))
      .children(allday.map((c) => div().mx(8).px(6).py(2).rounded(4).bg(tint(c)).border_l(3).border_color(kind(c)).text_size(12).child(c.title)))
      .child(axis)
      .when(Boolean(shown), (e) => e.child(detail(shown)))
      .when(todos > 0, (e) => e.child(div().px(8).pt(6).text_size(12).font_semibold().text_color(t.muted).child("Todos"))
        .children(sel.todos.map((c, n) => todoRow(c, n))));
    const month = v_flex().flex_1().min_w(0).h_full().min_h(0).bg(t.background).text_size(13)
      .child(h_flex().h(48).flex_none().px(16).gap(8).items_center().border_b(1).border_color(t.border)
        .child(div().text_size(18).font_semibold().text_color(t.strong ?? t.foreground).mr(8)
          .child(`${MONTHS[this.first.getMonth()]} ${this.first.getFullYear()}`))
        .child(button("prev", "‹", (_e, cx) => this.command("prev_month", cx)))
        .child(button("today", "Today", (_e, cx) => this.command("today", cx)))
        .child(button("next", "›", (_e, cx) => this.command("next_month", cx))))
      .when(Boolean(banner), (el) => el.child(v_flex().px(16).py(6).border_b(1).border_color(t.border)
        .children((banner ?? []).map((segs) => h_flex().flex_wrap()
          .children(segs.map(([text, hex, bold]) => div().min_w(0).text_color(color(hex)).when(Boolean(bold), (d) => d.font_semibold()).child(text)))))))
      .when(Boolean(this.error), (el) => el.child(div().p(12).text_color(t.danger).child(this.error ?? "")))
      .child(h_flex().flex_none().px(8).py(6).border_b(1).border_color(t.border)
        .children(WEEKDAYS.map((w, n) => div().flex_1().px(4).text_size(12).font_semibold()
          .text_color(n === todayCol ? t.red : t.muted).child(w))))
      .child(v_flex().id("weeks").flex_1().min_h(0).overflow_y_scroll().px(8)
        .children(weeks.map((w, i) => h_flex().id(`w-${i}`).flex_none().w_full().items_stretch().min_h(96).border_b(1).border_color(t.border)
          .children(w.map(dayCell)))));
    // A narrow window drops the day pane so the month keeps room (FR-CAL-10's rule for Today's pane): the pane needs
    // 280 px beside a month of at least 700. ponytail: assumes the shipped 248 px rail, as thread/main.js narrow().
    const width = shared("width");
    if (typeof width === "number" && width - 248 - 30 < 700 + 280) return month;
    // the day pane's width drags between 280 and 560 px; the window keeps it across repaints (Jeremy, 2026-12-02)
    return h_resizable("calendar-split").size_full().min_h(0)
      .on_resize((sizes, cx) => { this.paneW = sizes[1]; cx.notify(); }) // the hour axis lays blocks out to the pane's width
      .child(resizable_panel().child(month))
      .child(resizable_panel().size(Math.max(280, Math.min(360, (width ?? 1400) - 248 - 30 - 700))).size_range(280, 560).child(pane));
  }
}
