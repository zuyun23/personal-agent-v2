/** What the assistant knows about the user and the people around them. */

import { sayDay, today } from "../days.js";
import { button, make } from "../dom.js";
import { call } from "../server.js";
import { line, nothing, Page, part } from "./page.js";

export function memory() {
  const page = new Page("memory", {
    read: () => call("GET", "/memory"),
    draw: ({ people, notes }) => {
      if (!people.length && !notes.length) {
        return nothing("还没有记下什么", "聊天时说到的要紧事，比如身边的人、习惯、正在忙的事，会自己记到这里。");
      }
      const parts = people.map((person) => part(called(person), [...person.days.map((day) => dayLine(person, day)), ...person.notes.map(noteLine)]));
      if (notes.length) parts.push(part("关于你", notes.map(noteLine)));
      return [...parts, make("p", "note foot", "哪里不对，在对话里说一声就会改。")];
    },
  });

  const noteLine = (note) => line(() => openedNote(note), note.text, stateOf(note));
  const dayLine = (person, day) =>
    line(() => openedDay(person, day), `${day.what} ${day.date}`, "", make("span", "end note", day.away));

  function openedNote({ id, text, said, quote }) {
    page.open(text, (act) => [
      make("p", "", `${sayDay(said)}说的${quote ? `：“${quote}”` : ""}`),
      make("div", "buttons", button("不用记着这条", "main", act(() => page.change(() => call("DELETE", `/memory/notes/${id}`))))),
    ]);
  }

  function openedDay({ name }, { id, what, date }) {
    page.open(`${name}的${what}：${date}`, (act) => [
      make("p", "", "到了那天会提醒你。"),
      make("div", "buttons", button("删掉这个日子", "main", act(() => page.change(() => call("DELETE", `/memory/days/${id}`))))),
    ]);
  }

  return page;
}

const called = ({ name, relation, other_names }) =>
  [name, relation].filter(Boolean).join("，") + other_names.map((other) => `，也叫${other}`).join("");

function stateOf({ doubted, until }) {
  if (doubted) return "可能已经变了";
  return until && until < today() ? `${sayDay(until)}已经过了` : "";
}
