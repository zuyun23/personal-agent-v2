/** The sides of the user's life, those they made themselves too, and what is where. */

import { button, make } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../server.js";

/** `sides`, here and elsewhere, is what this got. */
export const readSides = () => call("GET", "/topics");

export const isOwn = ({ number }) => number !== null;

/** Which one a thing is in, by its id: n12, g3, r5. */
export const sideOf = ({ topics, places }, id) => topics.find(({ key }) => key === places[id]);

// There are only so many colours that can be told apart. The name always stands beside them.
const TONES = 3;
/** The class that gives something the colour of a side. */
export const toneOf = (side) => (side ? (isOwn(side) ? `own-${side.number % TONES}` : side.key) : "");

/** What stands before its name. */
export function sign(side) {
  if (!isOwn(side)) return icon(side.key);
  const sign = make("span", "sign");
  sign.dataset.first = [...side.name][0];
  return sign;
}

/** In the sheet of a thing: where it is, and, once touched, where else it could be. What is
 * about someone else can only be in one the user made. */
export function placeRow(page, sides, id, act, { others = false } = {}) {
  const now = sideOf(sides, id);
  const open = sides.topics.filter((side) => isOwn(side) || !others);
  if (!open.length) return null;
  const row = make("div", "place");
  const to = (key, words, before) => {
    const one = button("", "open", act(() => page.change(() => call("PUT", `/topics/things/${id}`, { topic: key }))));
    one.append(before, make("span", "both", words));
    if (key === (now?.key ?? null)) {
      one.setAttribute("aria-current", "true");
      one.append(make("span", "end note", "在这里"));
    }
    return make("li", toneOf(open.find((side) => side.key === key)), one);
  };
  const show = button("", "quiet", () => {
    const all = open.map((side) => to(side.key, side.name, sign(side)));
    row.replaceChildren(make("h2", "", "放在"), make("ul", "lines", ...all, to(null, "哪儿也不放", make("span", "sign"))));
    row.querySelector("button").focus();
  });
  show.append(`放在：${now?.name ?? "没有放在哪儿"}`, icon("next"));
  row.append(show);
  return row;
}
