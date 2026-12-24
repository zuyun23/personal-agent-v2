/** One side of the user's life: the plans that belong to it, and what the assistant noted. */

import { make } from "../dom.js";
import { holds, noteLine, readKnown, under } from "./noted.js";
import { area, nothing, Page, part } from "./page.js";
import { EXAMPLES, plansPart, readPlans } from "./planned.js";

const nameOf = ({ topics }, key) => topics.find((topic) => topic.key === key)?.name ?? "没有这个方面";

/** `ask` puts words into the message box. */
export function topic(ask) {
  const page = new Page("topic", {
    title: ({ known }, key) => nameOf(known, key),
    under: true,
    read: async () => {
      const [known, all] = await Promise.all([readKnown(), readPlans()]);
      return { known, all };
    },
    draw: ({ known, all }, key) => {
      const notes = under(known, key);
      const own = all.plans.filter((plan) => plan.topic === key);
      if (!notes.length && !own.length) return [nothing("这里还没有记下什么", "聊天时说到有关的事，会自己放到这里。", key === "health" ? [EXAMPLES.health, "最近想早点睡", "我对花生过敏"] : [], ask)];
      return [
        own.length > 0 && plansPart(page, all, own),
        notes.length > 0 && part("记着的事", notes.map((note) => noteLine(page, known, note))),
      ];
    },
  });
  return page;
}

const FEW = 3;

export function topicArea(known, { key, name }, plans) {
  const notes = under(known, key);
  const own = plans.filter((plan) => plan.topic === key).length;
  if (!notes.length && !own) return null;
  const facts = notes.filter(holds).slice(0, FEW);
  const rest = notes.length - facts.length;
  const more = [own && `${own} 个计划`, rest > 0 && `${facts.length ? "还有" : "记着"} ${rest} 条`].filter(Boolean).join(" · ");
  const list = facts.length > 0 && make("ul", "facts", ...facts.map(({ text }) => make("li", "", make("span", "", text))));
  return area(key, name, `#topic/${key}`, list, more && make("p", "note", more));
}
