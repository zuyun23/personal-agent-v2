/** What the assistant noticed by itself, in the payments and in what the user talks about. Nobody
 * said it, so it stands apart from the notes, says what it rests on, and is off at first. */

import { sayDay } from "../days.js";
import { button, make } from "../dom.js";
import { call } from "../server.js";
import { field, yuan } from "./amounts.js";
import { line } from "./page.js";

const note = (words) => make("p", "note", words);

export const readFindings = () => call("GET", "/money/findings");
export const readInterests = () => call("GET", "/memory/interests");

/** `what` it does when it is on, `none` while there is nothing yet. */
function part(page, title, at, on, lines, { what, none }) {
  const turn = (to) => () => page.change(() => call("PUT", at, { on: to }), to ? "打开了" : "关掉了").catch((error) => page.sorry(error));
  if (!on) {
    // What the user said themselves stays, also when it is off.
    const list = lines.length ? [make("ul", "lines", ...lines)] : [];
    return make("section", "", make("h2", "", title), ...list, note(what), button("打开", "", turn(true)));
  }
  const list = lines.length ? make("ul", "lines", ...lines) : note(none);
  return make("section", "", make("h2", "", title), list, button("关掉", "quiet", turn(false)));
}

export const findingsPart = (page, { on, findings }) =>
  part(page, "看出来的", "/money/findings", on, findings.map((one) => line(() => found(page, one), one.text, one.said ?? one.figures, one.confirmed ? make("span", "end note", "你确认过") : "")), {
    what: "打开以后，导入账单时会看看花钱有什么习惯和变化，推荐东西时用得上。看病、借贷和转给个人的钱不会拿去看。",
    none: "还没有看出什么。导入账单以后过几分钟再来看。",
  });

function found(page, { id, text, figures, said, confirmed, entries }) {
  const at = `/money/findings/${id}`;
  page.open(text, (act) => {
    const what = field("是什么（可以不写）", { value: said ?? "", maxLength: 60, placeholder: "比如：房租" });
    const yes = make("button", "main", confirmed ? "保存" : "对，是这样");
    const no = button("不用留意这个", "quiet bad", act(() => page.change(() => call("DELETE", at))));
    const form = make("form", "", what, make("div", "buttons", yes, no));
    form.onsubmit = act(() => page.change(() => call("POST", `${at}/confirm`, { said: what.input.value })));
    const rows = entries.map(({ day, payee, text, cents }) =>
      make("li", "", `${sayDay(day)} ${[payee, text].filter(Boolean).join(" ") || "没写"} ${yuan(cents)}`),
    );
    return [
      note(confirmed ? figures : `这是从账单里看出来的，你没有说过。${figures}`),
      form,
      make("h2", "", `来自这 ${entries.length} 笔`),
      make("ul", "sources", ...rows),
    ];
  });
}

export const interestsPart = (page, { on, interests }) =>
  part(page, "常聊到的", "/memory/interests", on, interests.map((one) => line(() => talked(page, one), one.name, one.things.slice(0, 4).map(({ name }) => name).join("、"), make("span", "end note", `${one.days} 天`))), {
    what: "打开以后，会数一数你常聊哪些吃的、股票、书和电影，推荐东西时用得上。身体、感情和欠债的事不会数。",
    none: "还没有。同一方面在三个月里聊到过几天，才会出现在这里。",
  });

function talked(page, { id, name, days, last, things, said }) {
  const at = `/memory/interests/${id}`;
  page.open(name, (act) => {
    const leave = (thing) => act(() => page.change(() => call("DELETE", thing ? `${at}?thing=${encodeURIComponent(thing)}` : at)));
    const one = (thing) => {
      const row = line(leave(thing.name), thing.name, `${thing.days} 天`, make("span", "end note", "不用留意"));
      row.querySelector("button").setAttribute("aria-label", `不用留意${thing.name}`);
      return row;
    };
    return [
      note(`这是数出来的，不代表你说过喜欢。近 90 天有 ${days} 天聊到，最近是${sayDay(last)}。`),
      ...(things.length ? [make("ul", "lines", ...things.map(one))] : []),
      make("div", "buttons", button(`${name}都不用留意`, "quiet bad", leave())),
      make("h2", "", "你当时说的"),
      make("ul", "sources", ...said.map(({ day, quote }) => make("li", "", `“${quote}”`, make("span", "note", sayDay(day))))),
    ];
  });
}
