/** Everything the assistant noted, about the user and about others. */

import { button, make } from "../dom.js";
import { allNotes, dayLine, noteLine, readKnown } from "./noted.js";
import { interestsPart, readInterests } from "./noticed.js";
import { nothing, Page } from "./page.js";
import { readSides } from "./placed.js";

const ALL = "all";
const REST = "";

/** `ask` puts words into the message box. */
export function memory(ask) {
  let only = ALL;
  const page = new Page("memory", {
    title: "全部记忆",
    under: true,
    read: async () => {
      const [known, sides, talked] = await Promise.all([readKnown(), readSides(), readInterests()]);
      return { known, sides, talked };
    },
    draw: ({ known, sides, talked }) => {
      const all = allNotes(known);
      const own = known.days.length > 0 && make("section", "", make("h2", "", "你的日子"), make("ul", "lines", ...known.days.map((day) => dayLine(page, day, "你"))));
      if (!all.length) {
        const more = interestsPart(page, talked);
        if (own) return [own, more];
        return [nothing("还没有记下什么", "聊天时说到的要紧事，比如习惯、正在忙的事，会自己记到这里。", ["我不吃香菜", "最近在学游泳"], ask), more];
      }
      // What is about someone can be in one that the user made as well.
      const keys = sides.topics.map(({ key }) => key);
      const placed = ({ note, person }) => [keys.includes(sides.places[note.id]) && sides.places[note.id], person && "people"].filter(Boolean);
      const isIn = (one, key) => (key === REST ? !placed(one).length : placed(one).includes(key));
      const places = [...sides.topics.map(({ key, name }) => [key, name]), ["people", "身边的人"], [REST, "其他"]];
      const filled = places.filter(([key]) => all.some((one) => isIn(one, key)));
      if (!filled.some(([key]) => key === only)) only = ALL;
      const shown = all.filter((one) => only === ALL || isIn(one, only));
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
        own,
        interestsPart(page, talked),
        make("h2", "", "记着的事"),
        filled.length > 1 && make("div", "picks", ...choices),
        make("ul", "lines", ...shown.map(({ note, person }) => noteLine(page, sides, note, person, only === ALL || Boolean(person)))),
      ];
    },
  });
  return page;
}
