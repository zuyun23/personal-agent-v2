/** Who the user is, as far as the assistant knows, and the sides of their life. */

import { button, make, single } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../server.js";
import { moneyArea } from "./money.js";
import { allNotes, noteLine, readKnown, source } from "./noted.js";
import { nothing, Page } from "./page.js";
import { peopleArea } from "./people.js";
import { isOwn, readSides, sideOf, toneOf } from "./placed.js";
import { EXAMPLES, howTo, plansPart, readPlans } from "./planned.js";
import { readReminders } from "./reminded.js";
import { makeTopic, topicArea } from "./topic.js";

// More of them are on their own page.
const FEW = 4;

/** `ask` puts words into the message box, `made` hears of a side of their life the user made. */
export function about(ask, made) {
  const page = new Page("about", {
    title: "关于我",
    read: async () => {
      const wanted = [readSides(), readKnown(), call("GET", "/money/overview"), readPlans(), readReminders()];
      const [sides, known, money, plans, reminders] = await Promise.all(wanted);
      return { sides, known, money, plans: { ...plans, sides }, reminders };
    },
    draw: (value) => {
      const { sides, known, money, plans } = value;
      const topics = (some) => sides.topics.filter(some).map((side) => topicArea(value, side));
      // What the user made is what they are busy with.
      const areas = [...topics(isOwn), moneyArea(money), peopleArea(known), ...topics((side) => !isOwn(side) && side.key !== "money")];
      return [...who(sides, known, allNotes(known)), planned(plans), make("ul", "areas", ...areas.filter(Boolean)), another()];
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

  function another() {
    const act = button("", "another", single(() => makeTopic(page, made)));
    act.append(make("strong", "", "新建一块"), " ", make("span", "note", "比如装修、考驾照，有关的会自己放进来"));
    return act;
  }

  function who(sides, known, all) {
    const many = all.length + known.days.length;
    if (!many && !known.people.length) {
      const examples = ["我妈妈的生日是3月8日", "最近想早点睡", "午饭 25"];
      return [nothing("我还不太了解你", "聊天时说到的要紧事，我会记下来放到这里。可以从一句话开始：", examples, ask)];
    }
    const link = make("a", "more", `全部记忆 ${many} 条`, icon("next"));
    link.href = "#memory";
    const more = many ? [make("p", "", link)] : [];
    if (!known.portrait.length) {
      const last = all.slice(0, 3).map(({ note, person }) => noteLine(page, sides, note, person, true));
      return last.length ? [make("section", "", make("h2", "", "刚记下的"), make("ul", "lines", ...last)), ...more] : more;
    }
    const notes = new Map(all.map((one) => [one.note.id, one]));
    const sentences = known.portrait.map((sentence) => {
      const from = sentence.notes.map((id) => notes.get(id));
      return button(sentence.text, `sentence ${toneOfAll(sides, from)}`, () => opened(sentence, from));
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

/** The colour of the side of life all its notes are about, if it is one. */
function toneOfAll(sides, from) {
  const tones = new Set(from.map(({ note, person }) => toneOf(sideOf(sides, note.id)) || (person ? "people" : "")));
  return tones.size === 1 ? [...tones][0] : "";
}
