// The Context box beside a Thread, Person, Organization or Case: one box with a tab per Context source (Attio, Tana,
// Linear) instead of a box each. A source that failed stays red, as one short line; its error text lives on its Context
// source page (`details`, also in the rail's context section), never in the column. Imported by each view beside it.
import { div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { setShared, run } from "comms";

/** The tab shown: the one picked, else the first source that answered, else the first. */
export function pick(sources, picked) {
  return sources.find((s) => s.source === picked) ?? sources.find((s) => !s.failed) ?? sources[0];
}

const details = (source) => () => { setShared("push", { page: "context", source }); run("nav.push"); };

/**
 * sources: [{ source: "attio", title: "Attio", failed: bool, body: [elements] }], in the rail's order.
 * state: the view's own object; state.tab keeps the picked tab across renders.
 */
export function contextBox(id, sources, t, state) {
  if (!sources.length) return null;
  const box = v_flex().id(id).mt(12).p(8).gap(4).rounded(4).border(1).border_color(t.border);
  if (sources.every((s) => s.failed)) {
    return box.text_color(t.danger)
      .child(div().child(`${sources.map((s) => s.title).join(", ").replace(/, ([^,]*)$/, " and $1")} can't be reached`))
      .child(h_flex().gap(8).child(div().text_color(t.dim).child("details"))
        .children(sources.map((s) => div().id(`${id}-why-${s.source}`).underline().cursor_pointer().on_click(details(s.source)).child(s.source))));
  }
  const on = pick(sources, state.tab);
  return box
    .child(h_flex().gap(12).pb(2).border_b(1).border_color(t.border).text_size(11.5).children(sources.map((s) =>
      h_flex().id(`${id}-tab-${s.source}`).gap(4).items_center().pb(2).cursor_pointer()
        .text_color(s.failed ? t.danger : s === on ? t.foreground : t.dim)
        .when(s === on, (e) => e.font_semibold().border_b(2).border_color(s.failed ? t.danger : t.accent))
        .on_click((_e, cx) => { state.tab = s.source; cx.notify(); })
        .when(s.failed, (e) => e.child(div().size(6).rounded(3).bg(t.danger)))
        .child(s.title.toLowerCase()))))
    .children(on.failed
      ? [h_flex().gap(4).text_color(t.danger).child(div().child(`${on.title} can't be reached ·`))
        .child(div().id(`${id}-why`).underline().cursor_pointer().on_click(details(on.source)).child("details"))]
      : on.body);
}
