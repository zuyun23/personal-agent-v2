/** What the assistant noted, wherever it is shown: its line, and what can be done with it. */

import { sayDay, today } from "../days.js";
import { button, choice, make } from "../dom.js";
import { call } from "../server.js";
import { line } from "./page.js";

export const readKnown = () => call("GET", "/memory");

/** All of them, the newest first, each with whom it is about. */
export const allNotes = ({ people, notes }) =>
  [...notes.map((note) => ({ note })), ...people.flatMap((person) => person.notes.map((note) => ({ note, person })))].sort(
    (a, b) => Number(b.note.id.slice(1)) - Number(a.note.id.slice(1)),
  );

export const under = ({ notes }, topic) => notes.filter((note) => note.topic === topic);

/** Whether there is no question about it. */
export const holds = ({ until, doubted }) => !doubted && !(until && until < today());

const stateOf = ({ until, doubted }) =>
  [doubted && "可能已经变了", until && (until < today() ? `${sayDay(until)}已经过了` : `到${sayDay(until)}`)].filter(Boolean).join("，");

export const source = ({ said, quote }) => `${sayDay(said)}说的${quote ? `：“${quote}”` : ""}`;

/** `where` says it is a list of notes from everywhere, so that each says where it belongs. */
export function noteLine(page, { topics }, note, person, where = false) {
  const place = person?.name ?? topics.find(({ key }) => key === note.topic)?.name;
  return line(() => opened(page, topics, note, person), note.text, stateOf(note), where && place && make("span", "end note", place));
}

function opened(page, topics, note, person) {
  const at = `/memory/notes/${note.id}`;
  page.open(note.text, (act) => {
    const drop = button("不用记着这条", "quiet bad", act(() => page.change(() => call("DELETE", at))));
    if (person) return [make("p", "", source(note)), make("div", "buttons", drop)];
    const places = [...topics.map(({ key, name }) => [key, name]), ["", "不归类"]];
    const place = choice("放在", "topic", places, note.topic ?? "");
    const save = make("button", "main", "移过去");
    const form = make("form", "", place, make("div", "buttons", save, drop));
    const chosen = () => new FormData(form).get("topic");
    const check = () => (save.hidden = chosen() === (note.topic ?? ""));
    form.addEventListener("change", check);
    form.onsubmit = act(() => {
      const topic = chosen() || null;
      const [, name] = places.find(([key]) => key === (topic ?? ""));
      return page.change(() => call("PATCH", at, { topic }), topic ? `已经放到“${name}”里` : "已经不归在哪个方面了");
    });
    check();
    return [make("p", "", source(note)), form];
  });
}
