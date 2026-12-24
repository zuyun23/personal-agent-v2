/** Everything the assistant noted, about the user and about others. */

import { button, make } from "../dom.js";
import { allNotes, noteLine, readKnown } from "./noted.js";
import { nothing, Page } from "./page.js";

const ALL = "all";
const REST = "";

/** `ask` puts words into the message box. */
export function memory(ask) {
  let only = ALL;
  const page = new Page("memory", {
    title: "全部记忆",
    under: true,
    read: readKnown,
    draw: (known) => {
      const all = allNotes(known);
      if (!all.length) {
        return [nothing("还没有记下什么", "聊天时说到的要紧事，比如习惯、正在忙的事，会自己记到这里。", ["我不吃香菜", "最近在学游泳"], ask)];
      }
      const keyOf = ({ note, person }) => (person ? "people" : (note.topic ?? REST));
      const places = [...known.topics.map(({ key, name }) => [key, name]), ["people", "身边的人"], [REST, "其他"]];
      const filled = places.filter(([key]) => all.some((one) => keyOf(one) === key));
      if (!filled.some(([key]) => key === only)) only = ALL;
      const shown = all.filter((one) => only === ALL || keyOf(one) === only);
      const choices = [[ALL, "全部"], ...filled].map(([key, name]) => {
        const one = button(name, "pick", () => {
          only = key;
          page.drawn = null;
          page.redraw();
        });
        one.setAttribute("aria-pressed", key === only);
        return one;
      });
      return [
        make("p", "note", "聊天时说到的要紧事都在这里，财务、健康这些页面里看到的也是它们。哪里不对，在对话里说一声就会改。"),
        filled.length > 1 && make("div", "picks", ...choices),
        make("ul", "lines", ...shown.map(({ note, person }) => noteLine(page, known, note, person, only === ALL || only === "people"))),
      ];
    },
  });
  return page;
}
