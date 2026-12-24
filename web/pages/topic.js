/** One side of the user's life that has nothing but what the assistant noted about it. */

import { make } from "../dom.js";
import { holds, noteLine, readKnown, under } from "./noted.js";
import { area, nothing, Page, part } from "./page.js";

const nameOf = ({ topics }, key) => topics.find((topic) => topic.key === key)?.name ?? "没有这个方面";

/** `ask` puts words into the message box. */
export function topic(ask) {
  const page = new Page("topic", {
    title: nameOf,
    under: true,
    read: readKnown,
    draw: (known, key) => {
      const notes = under(known, key);
      if (!notes.length) return [nothing("这里还没有记下什么", "聊天时说到有关的事，会自己放到这里。", key === "health" ? ["最近想早点睡", "我对花生过敏"] : [], ask)];
      return [part("记着的事", notes.map((note) => noteLine(page, known, note)))];
    },
  });
  return page;
}

const FEW = 3;

export function topicArea(known, { key, name }) {
  const notes = under(known, key);
  if (!notes.length) return null;
  const facts = notes.filter(holds).slice(0, FEW);
  const rest = notes.length - facts.length;
  const more = rest > 0 && make("p", "note", `${facts.length ? "还有" : "记着"} ${rest} 条`);
  return area(key, name, `#topic/${key}`, make("ul", "facts", ...facts.map(({ text }) => make("li", "", make("span", "", text)))), more);
}
