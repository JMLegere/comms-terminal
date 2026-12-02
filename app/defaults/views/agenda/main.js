// The Calendar pane on Today (FR-CAL-10): a third column right of the Detail, hidden on a narrow window (the layout's
// min_width). On top, the next Event (the bottom bar's next, FR-CAL-14) with its time, how long until it starts, place,
// people and a Join button; under it today and tomorrow on an hour axis, Events coloured by kind, overlaps side by side,
// all-day Events above each axis and a now line on today. A click on an Event opens its Event page. Data: today.calendar.
import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { call, nextEvent, nextCommand, theme, shared, setShared, run, toast } from "comms";

const KIND = { outside: "event_outside", internal: "event_internal", block: "event_block", allday: "event_allday" };
const ICON = { outside: "users", internal: "users", block: "hourglass", allday: "calendar-days" };
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** 10:00 -> 10h, 09:30 -> 9h30, as the Calendar's clock. */
export const clock = (hhmm) => { const [h, m] = hhmm.split(":"); return `${Number(h)}h${m === "00" ? "" : m}`; };

/** "in 24 min", "in 2h10", or "now" for the next Event's countdown. */
export const left = (min) => (min <= 0 ? "now" : min < 60 ? `in ${min} min` : `in ${Math.floor(min / 60)}h${min % 60 ? String(min % 60).padStart(2, "0") : ""}`);

/** Lanes for overlapping Events: lane = the first free column, lanes = columns in its overlap group. */
export function lanes(blocks) {
  let group = [], ends = [], groupEnd = -1;
  const close = () => group.forEach((g) => { g.lanes = ends.length; });
  for (const b of blocks.sort((a, c) => a.start_min - c.start_min || c.end_min - a.end_min)) {
    if (b.start_min >= groupEnd) { close(); group = []; ends = []; }
    let lane = ends.findIndex((e) => e <= b.start_min);
    if (lane < 0) { lane = ends.length; ends.push(0); }
    ends[lane] = b.end_min; b.lane = lane; group.push(b); groupEnd = Math.max(groupEnd, b.end_min);
  }
  close();
  return blocks;
}

export default class Agenda extends View {
  init(_props, cx) {
    this.data = null;
    this.load(cx);
    cx.spawn(async (cx) => {
      while (true) if ((await nextEvent()).kind === "rows" && shared("page") === "today") this.load(cx);
    });
    cx.spawn(async (cx) => {
      while (true) { const c = await nextCommand(); if (c === "show") this.load(cx); }
    });
    const tick = (cx) => { this.load(cx); cx.timer.after(60000, tick); }; // the now line and the countdown move each minute
    cx.timer.after(60000, tick);
  }

  load(cx) {
    cx.spawn(async (cx) => {
      try {
        this.data = await call("today.calendar", {});
        this.error = null;
      } catch (e) {
        this.error = String(e);
      }
      cx.notify();
    });
  }

  open(c) {
    if (!c?.event) return;
    setShared("push", { page: "event", event: c.event });
    run("nav.push");
  }

  render() {
    const t = theme();
    const kind = (c) => t[KIND[c.kind]] ?? t.blue, tint = (c) => t[`${KIND[c.kind]}_bg`] ?? t.raised;
    const icon = (k, size, color) => svg(`icons/${ICON[k] ?? "calendar"}.svg`).size(size).flex_none().text_color(color);
    const W = 340 - 24, AXIS = 36, BW = W - AXIS - 4;
    // No scrolling (Jeremy, 2026-12-02): each day's axis takes its share of the pane's height, measured as it draws.
    const axis = (day) => {
      const blocks = lanes((day.blocks ?? []).filter((b) => b.label === null).map((b) => ({ ...b })));
      const first = Math.min(8, ...blocks.map((b) => Math.floor(b.start_min / 60)));
      const last = Math.max(20, ...blocks.map((b) => Math.ceil(b.end_min / 60)));
      const HOUR = Math.max(10, ((this.heights ?? {})[day.date] ?? 300) / (last - first));
      const y = (min) => ((min / 60) - first) * HOUR;
      const hours = Array.from({ length: last - first }, (_, i) => first + i);
      return div().id(`ax-${day.date}`).relative().w_full().flex_1().min_h(0).overflow_hidden()
        .on_size_change((size, cx) => {
          if (Math.abs(((this.heights ?? {})[day.date] ?? 0) - size.height) > 1) {
            this.heights = { ...(this.heights ?? {}), [day.date]: size.height };
            cx.notify();
          }
        })
        .children(hours.map((h) => h_flex().absolute().top((h - first) * HOUR).left(0).w_full().items_start()
          .child(div().w(AXIS).pr(4).text_size(10).text_color(t.muted).child(`${h}h`))
          .child(div().flex_1().h(1).bg(t.border))))
        .children(blocks.map((b, i) => v_flex().id(`a-${day.date}-${i}`).absolute().top(y(b.start_min) + 1)
          .left(AXIS + b.lane * (BW / b.lanes)).w(BW / b.lanes - 3).h(Math.max(16, y(b.end_min) - y(b.start_min) - 2))
          .overflow_hidden().rounded(4).px(4).text_size(11).cursor_pointer()
          .bg(b.declined ? t.background : tint(b)).border_l(3).border_color(kind(b))
          .when(b.declined, (e) => e.border_1().border_color(kind(b)))
          .when(b.past || b.faded, (e) => e.opacity(b.past ? 0.55 : 0.8))
          .hover((s) => s.bg(t.hover))
          .on_click(() => this.open(b))
          .child(h_flex().gap(3).items_start().child(div().pt(1).child(icon(b.kind, 10, kind(b))))
            .child(div().flex_1().min_w(0).text_color(b.declined ? t.muted : t.strong ?? t.foreground)
              .when(b.declined, (x) => x.line_through()).child(`${b.unanswered ? "? " : ""}${b.title}`)))))
        .when(day.now_min != null && day.now_min >= first * 60 && day.now_min <= last * 60, (e) => e.child(
          h_flex().absolute().top(y(day.now_min)).left(AXIS - 5).w(BW + 5).items_center()
            .child(div().w(7).h(7).rounded(4).bg(t.red)).child(div().flex_1().h(2).bg(t.red))));
    };
    const dayBlock = (day, name) => {
      const d = new Date(`${day.date}T12:00:00`);
      const allday = (day.strip ?? []).filter((c) => c.label === null);
      return v_flex().flex_1().min_h(0).gap(4)
        .child(div().pt(8).text_size(12).font_semibold().text_color(t.muted).child(`${name} · ${DAYS[d.getDay()]}`))
        .children(allday.map((c) => div().px(6).py(1).rounded(4).bg(tint(c)).border_l(3).border_color(kind(c)).text_size(11).child(c.title)))
        .child(axis(day));
    };
    const n = this.data?.next;
    const card = n && v_flex().id("next").gap(3).p(10).rounded(8).bg(tint(n)).border_l(3).border_color(kind(n)).cursor_pointer()
      .on_click(() => this.open(n))
      .child(h_flex().gap(6).items_center().child(icon(n.kind, 12, kind(n)))
        .child(div().text_size(11).text_color(t.muted).child(`Next · ${left(n.left)}`)))
      .child(div().text_size(14).font_semibold().text_color(t.strong ?? t.foreground).child(n.title))
      .child(div().text_size(12).text_color(t.muted).child([`${clock(n.start.slice(11, 16))} to ${clock(n.end.slice(11, 16))}`,
        n.place, n.people > 1 ? `${n.people} people` : ""].filter(Boolean).join(", ")))
      .when(Boolean(n.join_url), (e) => e.child(div().id("join").mt(4).px(10).py(3).rounded(6).bg(t.background).text_color(t.blue)
        .cursor_pointer().hover((x) => x.bg(t.hover)).on_click(() => toast(n.join_url, "information", 15)).child("Join")));
    const days = this.data?.days ?? [];
    return v_flex().id("agenda").size_full().min_h(0).overflow_hidden().px(12).py(12).gap(6).bg(t.background).text_size(13)
      .child(div().text_size(15).font_semibold().text_color(t.strong ?? t.foreground).child("Calendar"))
      .when(Boolean(this.error), (el) => el.child(div().text_color(t.danger).child(this.error ?? "")))
      .when(Boolean(card), (el) => el.child(card))
      .when(!n && Boolean(this.data), (el) => el.child(div().text_color(t.muted).child("Nothing else on the calendar.")))
      .children(days.map((d, i) => dayBlock(d, i === 0 ? "Today" : "Tomorrow")));
  }
}
