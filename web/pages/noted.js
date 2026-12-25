/** What the assistant noted, wherever it is shown: its line, and what can be done with it. The
 * same for yearly days. */

import { sayDay, today } from "../days.js";
import { button, make } from "../dom.js";
import { call } from "../server.js";
import { line } from "./page.js";
import { placeRow, sideOf } from "./placed.js";

const MANY = 12;

export const readKnown = () => call("GET", "/memory");

/** All of them, the newest first, each with whom it is about. */
export const allNotes = ({ people, notes }) =>
  [...notes.map((note) => ({ note })), ...people.flatMap((person) => person.notes.map((note) => ({ note, person })))].sort(
    (a, b) => Number(b.note.id.slice(1)) - Number(a.note.id.slice(1)),
  );

/** Those in one side of the user's life, about others too. */
export const notesIn = (known, sides, key) => allNotes(known).filter(({ note }) => sides.places[note.id] === key);

/** Whether there is no question about it. */
export const holds = ({ until, doubted }) => !doubted && !(until && until < today());

const stateOf = ({ until, doubted, idea }) =>
  [idea && "随口说的，没定", doubted && "可能已经变了", until && (until < today() ? `${sayDay(until)}已经过了` : `到${sayDay(until)}`)].filter(Boolean).join("，");

export const source = ({ said, quote }) => `${sayDay(said)}说的${quote ? `：“${quote}”` : ""}`;

/** `where` says it is a list of notes from everywhere, so that each says where it belongs. */
export function noteLine(page, sides, note, person, where = false) {
  const place = person?.name ?? sideOf(sides, note.id)?.name;
  return line(() => opened(page, sides, note, person), note.text, stateOf(note), where && place && make("span", "end note", place));
}

function opened(page, sides, note, person) {
  page.open(note.text, (act) => [
    make("p", "", source(note)),
    placeRow(page, sides, note.id, act, { others: Boolean(person) }),
    make(
      "div",
      "buttons",
      note.doubted && button("还是这样", "", act(() => page.change(() => call("POST", `/memory/notes/${note.id}/still`)))),
      button("不用记着这条", "quiet bad", act(() => page.change(() => call("DELETE", `/memory/notes/${note.id}`)))),
    ),
  ]);
}

/** A day that comes back every year, of `whose`: a name, or 你. */
export const dayLine = (page, { id, what, date, away }, whose) =>
  line(
    () =>
      page.open(`${whose}的${what}：${date}`, (act) => [
        make("p", "", "到了那天会提醒你。"),
        make("div", "buttons", button("删掉这个日子", "quiet bad", act(() => page.change(() => call("DELETE", `/memory/days/${id}`))))),
      ]),
    `${what} ${date}`,
    "",
    make("span", "end note", away),
  );

/** The part of a page that has some of them, first only so many. Nothing where there is none.
 * `some` as from `allNotes`. */
export function notesPart(page, sides, some, title = "记着的事") {
  if (!some.length) return null;
  const list = make("ul", "lines");
  // Whoever goes through a long list has it open until they leave this page for another.
  const here = `${page.which} ${title}`;
  const lines = (few) => few.map(({ note, person }) => noteLine(page, sides, note, person, Boolean(person)));
  const many = page.wide === here ? some.length : MANY;
  list.append(...lines(some.slice(0, many)));
  const rest = some.slice(many);
  const more = rest.length > 0 && button(`还有 ${rest.length} 条`, "quiet", () => {
    page.wide = here;
    const added = lines(rest);
    list.append(...added);
    more.remove();
    added[0].querySelector("button").focus();
  });
  return make("section", "", make("h2", "", title), list, ...(more ? [more] : []));
}
