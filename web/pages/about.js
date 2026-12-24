/** Who the user is, as far as the assistant knows, and the sides of their life. */

import { button, make } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../server.js";
import { moneyArea } from "./money.js";
import { allNotes, noteLine, readKnown, source } from "./noted.js";
import { nothing, Page } from "./page.js";
import { peopleArea } from "./people.js";
import { EXAMPLES, howTo, plansPart, readPlans } from "./planned.js";
import { topicArea } from "./topic.js";

// More of them are on their own page.
const FEW = 4;

/** `ask` puts words into the message box. */
export function about(ask) {
  const page = new Page("about", {
    title: "关于我",
    read: async () => {
      const [known, money, plans] = await Promise.all([readKnown(), call("GET", "/money/overview"), readPlans()]);
      return { known, money, plans };
    },
    draw: ({ known, money, plans }) => {
      const all = allNotes(known);
      const topics = known.topics.filter(({ key }) => key !== "money");
      const areas = [moneyArea(money), peopleArea(known), ...topics.map((topic) => topicArea(known, topic, plans.plans))];
      return [...who(known, all), planned(plans), make("ul", "areas", ...areas.filter(Boolean))];
    },
  });

  /** The nearest first, as they come. */
  function planned(all) {
    const { plans, ended } = all;
    const link = make("a", "more", plans.length ? `全部计划 ${plans.length} 个` : "结束的计划", icon("next"));
    link.href = "#plans";
    const more = (plans.length > 0 || ended.length > 0) && make("p", "", link);
    return plansPart(page, all, plans.slice(0, FEW), !plans.length && howTo(ask, EXAMPLES.money, EXAMPLES.health), more);
  }

  function who(known, all) {
    if (!all.length && !known.people.length) {
      const examples = ["我妈妈的生日是3月8日", "最近想早点睡", "午饭 25"];
      return [nothing("我还不太了解你", "聊天时说到的要紧事，我会记下来放到这里。可以从一句话开始：", examples, ask)];
    }
    const link = make("a", "more", `全部记忆 ${all.length} 条`, icon("next"));
    link.href = "#memory";
    const more = all.length ? [make("p", "", link)] : [];
    if (!known.portrait.length) {
      const last = all.slice(0, 3).map(({ note, person }) => noteLine(page, known, note, person, true));
      return last.length ? [make("section", "", make("h2", "", "刚记下的"), make("ul", "lines", ...last)), ...more] : [];
    }
    const notes = new Map(all.map((one) => [one.note.id, one]));
    const sentences = known.portrait.map((sentence) => {
      const from = sentence.notes.map((id) => notes.get(id));
      return button(sentence.text, `sentence ${sideOf(from)}`, () => opened(sentence, from));
    });
    // Words with a space between them, so that a line begins where the others do.
    const words = sentences.flatMap((one) => [one, " "]);
    return [make("p", "portrait", ...words), make("p", "note", "点一句，看我是从哪里知道的"), ...more];
  }

  function opened({ text }, from) {
    page.open(text, () => [
      make("h2", "", "这句话来自"),
      make("ul", "sources", ...from.map(({ note }) => make("li", "", note.text, make("span", "note", source(note))))),
      make("p", "note", "哪里不对，在对话里说一声就会改。"),
    ]);
  }

  return page;
}

/** The side of life all its notes are about, if it is one. */
function sideOf(from) {
  const sides = new Set(from.map(({ note, person }) => (person ? "people" : note.topic)));
  return sides.size === 1 ? ([...sides][0] ?? "") : "";
}
