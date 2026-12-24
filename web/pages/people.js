/** The people around the user: their days, and what was said about them. */

import { daysTo } from "../days.js";
import { button, face, make } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../server.js";
import { holds, noteLine, readKnown } from "./noted.js";
import { area, line, nothing, Page } from "./page.js";
import { readSides } from "./placed.js";

/** Whose day comes next is first. Days stand in the order in which they come. */
const inOrder = (people) => [...people].sort((a, b) => (a.days[0]?.next ?? "9").localeCompare(b.days[0]?.next ?? "9"));

/** `ask` puts words into the message box. */
export function people(ask) {
  const page = new Page("people", {
    title: "身边的人",
    under: true,
    read: async () => {
      const [known, sides] = await Promise.all([readKnown(), readSides()]);
      return { known, sides };
    },
    draw: ({ known, sides }) =>
      known.people.length
        ? inOrder(known.people).map((person) => {
            const more = [person.relation, person.other_names.length && `也叫${person.other_names.join("、")}`].filter(Boolean).join("，");
            const lines = [...person.days.map((day) => dayLine(person, day)), ...person.notes.map((note) => noteLine(page, sides, note, person))];
            return make("section", "", make("h2", "person", face(person.name), person.name, make("span", "note", more)), make("ul", "lines", ...lines));
          })
        : [nothing("还没有记下谁", "说到谁是谁、生日是哪天，会记到这里，到了那天提醒你。", ["我妈妈的生日是3月8日"], ask)],
  });

  const dayLine = (person, day) => line(() => openedDay(person, day), `${day.what} ${day.date}`, "", make("span", "end note", day.away));

  function openedDay({ name }, { id, what, date }) {
    page.open(`${name}的${what}：${date}`, (act) => [
      make("p", "", "到了那天会提醒你。"),
      make("div", "buttons", button("删掉这个日子", "quiet bad", act(() => page.change(() => call("DELETE", `/memory/days/${id}`))))),
    ]);
  }

  return page;
}

export function peopleArea({ people }) {
  if (!people.length) {
    return area("people", icon("people"), "身边的人", "#people", make("p", "", "还没有记下谁"), make("p", "note", "说到家人朋友、谁的生日，会记到这里，到了那天提醒你"));
  }
  const sorted = inOrder(people);
  const [first] = sorted;
  const [day] = first.days;
  const content = [];
  if (day) {
    const left = daysTo(day.next);
    const near = { 0: "今天", 1: "明天", 2: "后天" }[left];
    const words = `${near ? "" : "天后"}是${first.name}的${day.what}`;
    content.push(make("p", "big", String(near ?? left), make("small", "", words)), make("p", "note", day.date));
  }
  const facts = sorted.map(({ name, relation, notes }) => [name, notes.find(holds)?.text ?? relation]).filter(([, text]) => text);
  content.push(make("ul", "facts", ...facts.slice(0, day ? 2 : 3).map(([name, text]) => make("li", "", make("span", "", make("strong", "", name), ` ${text}`)))));
  return area("people", icon("people"), "身边的人", "#people", ...content);
}
