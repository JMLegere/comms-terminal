// Calendar, as the Console's CalendarPage (ADR 0005, FR-CAL-1..17): the month at the page's full width, Monday to
// Sunday, laid out by the core (calendar.month), so the App and the Console draw the same chips. A week grows to fit
// its busiest day. Chips show their kind (outside meeting, internal meeting, Block, all-day) by colour and bar;
// repeats and items already over are faded, declined ones struck, unanswered ones marked ?; other items carry a
// label (task, wakes, sends, starts, issue, due, prep). ←/→ move a day, ↑/↓ a week, both across months; { } a
// month; t today. Enter steps into the day so ↑/↓ pick its items, Enter opens one and esc steps back out; o joins.
// A click selects a day or a chip, a double-click opens the chip. Element focus: the selected day (or chip) names
// itself in the bar.
import { View, div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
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
        this.target();
      } catch (e) {
        this.error = String(e);
      }
      cx.notify();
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
    }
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

  render(cx) {
    const t = theme();
    const kind = (c) => t[KIND[c.kind]] ?? t.blue, tint = (c) => t[`${KIND[c.kind]}_bg`] ?? t.raised;
    const label = (c) => (c.kind === "promise" || c.kind === "prep" ? t.orange : t.aqua);
    const cursor = iso(this.cursor);
    const open = (cell) => cell.date === cursor && this.item !== null; // an entered day lists its todos
    const select = (day, item, ev) => {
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
        .on_click((e) => select(cell.date, n, e))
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
        .on_click(() => select(cell.date, null))
        .child(v_flex().flex_1().min_w(0).p(2).gap(2).rounded(6).border_2()
        .border_color(on ? t.accent : weekend ? t.canvas : t.background)
        .child(h_flex().h(20).items_center().child(cell.today
          ? div().px(6).rounded(10).bg(t.red).text_color(t.accent_foreground).font_semibold().child(dateLine(d))
          : div().px(2).font_semibold().text_color(on ? t.strong ?? t.foreground : cell.in_month ? t.muted : t.dim).child(dateLine(d))))
        // other items collapse into one "N todos" line on top until the day is entered (Jeremy, 2026-12-02)
        .when(!open(cell) && (cell.todos ?? []).length > 0, (e) => e.child(div().id(`t-${cell.date}`).px(6).py(2).rounded(4)
          .text_size(12).text_color(t.aqua).cursor_pointer().hover((s) => s.bg(t.hover))
          .when(!cell.in_month, (x) => x.opacity(0.55))
          .on_click((ev) => select(cell.date, 0, ev))
          .child(`${cell.todos.length} todo${cell.todos.length === 1 ? "" : "s"}`)))
        .when(open(cell), (e) => e.children((cell.todos ?? []).map((c, n) => chip(cell, c, n))))
        .children(cell.chips.map((c, n) => chip(cell, c, (cell.todos ?? []).length + n))));
    };

    const weeks = this.data.weeks ?? [];
    const todayCol = weeks.flat().findIndex((c) => c.today) % 7;
    const banner = this.data.banner;
    const GREY = { "#928374": "muted", "#a89984": "dim", "#7c6f64": "muted" };
    const color = (hex) => (hex ? t[GREY[hex]] ?? (hex === "#45707a" ? t.blue : hex === "#654735" ? t.foreground : hex) : t.foreground);
    // The selected day in detail, on the right (Jeremy, 2026-12-02): its todos, then its Events with their times,
    // place, people and join link. A click selects an item, a double-click opens it.
    const sel = this.cell(), items = this.items(), nTodos = (sel.todos ?? []).length;
    const when = (c) => (c.time ? `${clock(c.start.slice(11, 16))}–${clock(c.end.slice(11, 16))}` : "all day");
    const row = (c, n, body) => v_flex().id(`p-${n}`).px(10).py(8).gap(2).rounded(6).cursor_pointer()
      .when(this.item === n, (e) => e.bg(t.selected).border_l(3).border_color(t.accent))
      .hover((s) => s.bg(t.hover))
      .on_click((ev) => select(sel.date, n, ev))
      .children(body);
    const section = (title, count) => div().pt(6).text_size(12).font_semibold().text_color(t.muted).child(`${title} · ${count}`);
    const pane = v_flex().id("daypane").w(340).flex_none().h_full().min_h(0).overflow_y_scroll().border_l(1).border_color(t.border)
      .p(16).gap(4).bg(t.background).text_size(13)
      .child(div().text_size(16).font_semibold().text_color(t.strong ?? t.foreground)
        .child(`${DAYS[this.cursor.getDay()]}, ${MONTHS[this.cursor.getMonth()]} ${this.cursor.getDate()}`))
      .when(!items.length, (e) => e.child(div().pt(8).text_color(t.muted).child("Nothing on this day.")))
      .when(nTodos > 0, (e) => e.child(section("Todos", nTodos)).children(sel.todos.map((c, n) => row(c, n, [
        h_flex().gap(6).child(div().font_semibold().text_color(label(c)).child(c.label))
          .when(Boolean(c.time), (x) => x.child(div().text_color(t.muted).child(clock(c.time)))),
        div().max_h(66).overflow_hidden().text_color(t.strong ?? t.foreground).child(c.title)])))) // three lines; enter opens the rest
      .when(sel.chips.length > 0, (e) => e.child(section("Meetings", sel.chips.length)).children(sel.chips.map((c, k) => row(c, nTodos + k, [
        h_flex().gap(6).items_center().child(div().w(8).h(8).rounded(4).bg(kind(c))).child(div().text_color(t.muted).child(when(c)))
          .when(c.declined, (x) => x.child(div().text_color(t.muted).child("declined")))
          .when(c.unanswered, (x) => x.child(div().text_color(t.orange).child("unanswered"))),
        div().font_semibold().text_color(c.declined ? t.muted : t.strong ?? t.foreground).when(c.declined, (x) => x.line_through()).child(c.title),
        ...(c.place || c.people > 1 ? [div().text_size(12).text_color(t.muted)
          .child([c.place, c.people > 1 ? `${c.people} people` : ""].filter(Boolean).join(" · "))] : []),
        ...(c.join_url ? [div().id(`j-${k}`).text_size(12).text_color(t.blue).underline().cursor_pointer()
          .on_click(() => toast(c.join_url, "information", 15)).child("Join link (o)")] : [])]))));
    const month = v_flex().flex_1().min_w(0).h_full().min_h(0).bg(t.background).text_size(13)
      .child(h_flex().h(48).flex_none().px(16).gap(8).items_center().border_b(1).border_color(t.border)
        .child(div().text_size(18).font_semibold().text_color(t.strong ?? t.foreground).mr(8)
          .child(`${MONTHS[this.first.getMonth()]} ${this.first.getFullYear()}`))
        .child(button("prev", "‹", () => this.command("prev_month", cx)))
        .child(button("today", "Today", () => this.command("today", cx)))
        .child(button("next", "›", () => this.command("next_month", cx))))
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
    return h_flex().size_full().min_h(0).child(month).child(pane);
  }
}
