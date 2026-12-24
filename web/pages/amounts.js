/** Amounts as people read and write them, and what an entry of the book is called. */

import { today } from "../days.js";
import { button, make } from "../dom.js";

// The two pages of it.
export const MONEY = [
  ["总览", "#money"],
  ["账目", "#book"],
];

// What each is called, whether the money went out, and whether it goes with a category.
export const KINDS = {
  spent: { words: "支出", out: true, sorted: true },
  refund: { words: "退款", sorted: true },
  earned: { words: "收入" },
  moved_out: { words: "转出", out: true },
  moved_in: { words: "转入" },
  received: { words: "收到" },
};

/** 12月, or 2025年12月. */
export function nameOfMonth(month) {
  const [year, number] = month.split("-");
  return `${year === today().slice(0, 4) ? "" : `${year}年`}${Number(number)}月`;
}

export const nameOf = ({ text, payee }) => text ?? payee ?? "没说明的一笔";

export const inWords = (entry) => ({ name: nameOf(entry), amount: (KINDS[entry.kind].out ? "" : "+") + yuan(entry.cents) });

export function big(cents) {
  const [whole, rest] = yuan(cents).split(".");
  return make("p", "big", whole, ...(rest ? [make("span", "", `.${rest}`)] : []), make("small", "", "元"));
}

/** `look` shows only one of them. */
export function bars(categories, { few = Infinity, look, only } = {}) {
  if (categories.length < 2) return [];
  const most = Math.max(1, ...categories.map(({ cents }) => cents));
  const lines = categories.filter(({ cents }) => cents > 0).slice(0, few).map(({ name, cents }) => {
    const bar = make("span", "bar");
    bar.style.width = `${(100 * cents) / most}%`;
    const all = [make("span", "note", name), make("span", "track", bar), make("span", "end", yuan(cents))];
    if (!look) return make("li", "", ...all);
    const act = button("", "", () => look(name));
    act.append(...all);
    if (only !== undefined) act.setAttribute("aria-pressed", name === only);
    return make("li", "", act);
  });
  return [make("ul", "bars", ...lines)];
}

export function field(words, properties) {
  const input = Object.assign(make("input"), properties);
  return Object.assign(make("label", "", words, input), { input });
}

/** 1,234.50; whole amounts without the cents. */
export function yuan(cents) {
  const all = Math.abs(cents);
  const whole = Math.trunc(all / 100).toLocaleString("en-US");
  return (cents < 0 ? "−" : "") + (all % 100 ? `${whole}.${String(all % 100).padStart(2, "0")}` : whole);
}

/** What was typed as an amount, in cents; null when it is none. */
export function cents(typed, least = 1) {
  const found = typed.trim().replaceAll(/[,，]/g, "").match(/^(\d{1,9})(?:\.(\d{1,2}))?$/);
  const all = found && Number(found[1]) * 100 + Number((found[2] ?? "").padEnd(2, "0"));
  return all !== null && all >= least ? all : null;
}
