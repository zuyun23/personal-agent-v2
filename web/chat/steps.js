/** What the assistant did on the way to an answer. */

import { length } from "../days.js";
import { make } from "../dom.js";
import { link } from "./markdown.js";

const did = (verb) => `${verb[0]}了${verb.slice(1)}`;

export function stepLine(step) {
  const what = (step.ok ? did(step.verb) : step.verb) + (step.about ? `：${step.about}` : "");
  const line = make("li", step.ok ? "ok" : "failed", what);
  if (step.note) line.append(make("span", "note", `（${step.note}）`));
  if (step.links?.length) {
    const links = step.links.map(({ title, url }) => {
      const item = make("li");
      link(item, url).textContent = title;
      return item;
    });
    line.append(make("ul", "links", ...links));
  }
  return line;
}

/** The steps of a finished answer, folded into one line. */
export function trail({ steps, seconds }) {
  if (!steps?.length) return [];
  const counts = new Map();
  for (const step of steps) if (step.ok) counts.set(step.verb, (counts.get(step.verb) ?? 0) + 1);
  const parts = [`用时 ${length(seconds)}`];
  for (const [verb, n] of counts) parts.push(did(verb) + (n > 1 ? ` ${n} 次` : ""));
  const failed = steps.filter((step) => !step.ok).length;
  if (failed) parts.push(`${failed} 步没有成功`);
  const details = make("details", "trail", make("summary", "", parts.join(" · ")));
  details.append(make("ul", "steps", ...steps.map(stepLine)));
  return [details];
}
