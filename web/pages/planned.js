/** The user's plans, wherever they are shown: how each stands, and what can be done with it.
 * What is said of them, numbers and all, comes from the server. New ones are told in the chat. */

import { dayOf, sayDay, today } from "../days.js";
import { button, make, single } from "../dom.js";
import { call, whyNot } from "../server.js";
import { close } from "../sheet.js";
import { field } from "./amounts.js";
import { line, Page } from "./page.js";
import { isOwn, placeRow, readSides, sideOf, toneOf } from "./placed.js";

export const readPlans = () => call("GET", "/plans");
export const plansIn = ({ plans }, sides, key) => plans.filter(({ id }) => sides.places[id] === key);

export const EXAMPLES = { money: "明年六月前存三万", health: "每周跑三次" };

/** The part of a page that has some of them: `more` goes below, in place of the list when there
 * is none. `all`, here and below, is what `readPlans` got, with the `sides` in it. */
export function plansPart(page, all, plans, ...more) {
  const list = plans.length > 0 && listOf(page, all, plans);
  return make("section", "", make("h2", "", "计划"), ...[list, ...more].filter(Boolean));
}

const listOf = (page, all, plans) => make("ul", "lines plans", ...plans.map((plan) => planLine(page, all, plan)));

/** Where there is none: how one comes to be there. */
export const howTo = (ask, ...examples) =>
  make("div", "examples", ...examples.map((one) => button(one, "example", () => ask(one))));

function planLine(page, all, plan) {
  const act = button("", "open", () => opened(page, all, plan));
  // Between the words, so that they are not read out as one.
  act.append(make("span", "top", make("span", "", plan.name), " ", make("span", "end", plan.figure)), " ", ...standing(all, plan));
  const side = sideOf(all.sides, plan.id);
  // One the user made has no colour that says enough by itself.
  if (side && isOwn(side) && page.which !== side.key) act.append(" ", make("span", "note", `放在“${side.name}”里`));
  return make("li", `plan ${toneOf(side)} ${plan.reached ? "reached" : ""}`, act);
}

/** The bar, or the days of this week, and what there is to say. For the eye: the words are
 * there too. */
function standing({ weekday }, { share, week, says }) {
  const dot = (done, n) => make("i", `${done ? "done" : ""} ${n === weekday ? "now" : ""}`);
  const picture = week ? make("span", "week", ...week.map(dot)) : share !== null && make("span", "track", ...(share ? [make("span", "bar")] : []));
  if (picture) picture.ariaHidden = "true";
  if (!week && share) picture.firstChild.style.width = `${100 * share}%`;
  return [picture, says && make("span", "note", says)].filter(Boolean);
}

function opened(page, all, plan) {
  const at = `/plans/${plan.id}`;
  page.open(plan.name, (act) => {
    const end = (how, words, look) => button(words, look, act(() => page.change(() => call("POST", `${at}/end`, { how }))));
    return [
      // Steps show it themselves, and are ticked off without closing this.
      !plan.steps.length && make("div", `plan ${toneOf(sideOf(all.sides, plan.id))}`, make("strong", "", plan.figure), ...standing(all, plan)),
      ...howItGoes(page, plan, act),
      placeRow(page, all.sides, plan.id, act),
      make("div", "buttons", button("改一改", "quiet", single(() => edited(page, plan))), end("done", "做到了", "quiet"), end("dropped", "不做了", "quiet bad")),
    ].filter(Boolean);
  });
}

/** What can be told of it with a hand on it. */
function howItGoes(page, plan, act) {
  const at = `/plans/${plan.id}`;
  if (plan.steps.length) return [make("ul", "lines ticks", ...plan.steps.map((step) => ticked(page, step)))];
  if (plan.follows !== null) {
    if (!plan.follows) return [make("p", "note", "它跟着的那处余额不再记了。换成哪一处，在对话里说一声。")];
    const there = make("a", "", "去财务改余额");
    there.href = "#money";
    // It may be the page that is there already.
    there.addEventListener("click", close);
    return [make("p", "note", `现在多少，看“${plan.follows}”的余额。`, there)];
  }
  const marks = plan.marks.length > 0 && [make("h2", "", "记过的"), make("ul", "lines", ...plan.marks.map((mark) => marked(page, mark, act)))];
  if (plan.week) {
    const already = plan.marks.some(({ day }) => day === today());
    const did = button(already ? "今天记过了" : "今天做了", "main", act(() => page.change(() => call("POST", `${at}/marks`, {}))));
    did.disabled = already;
    return [make("div", "buttons", did), ...(marks || [])];
  }
  if (plan.target === null) return [];
  const amount = field(`现在多少${plan.unit}`, { inputMode: "decimal", maxLength: 15, placeholder: plan.now ?? "" });
  const save = make("button", "main", "记下");
  const form = make("form", "one", amount, save);
  const check = () => (save.disabled = number(amount.input.value) === null);
  form.addEventListener("input", check);
  form.onsubmit = act(() => page.change(() => call("POST", `${at}/marks`, { now: number(amount.input.value) }), "本来就是这个数"));
  check();
  return [form, ...(marks || [])];
}

/** Stays open: who ticks one off may tick the next. */
function ticked(page, step) {
  const input = Object.assign(make("input"), { type: "checkbox", checked: step.done });
  const why = make("span", "problem");
  input.onchange = async () => {
    input.disabled = true;
    why.textContent = "";
    const done = input.checked;
    try {
      await page.change(() => call("PATCH", `/plans/steps/${step.id}`, { done }));
      step.done = done;
    } catch (error) {
      input.checked = !done;
      why.textContent = whyNot(error);
    }
    input.disabled = false;
    input.focus();
  };
  const label = make("label", "", input, make("span", "", step.text, " ", why));
  // The second half of the double click that opened it.
  label.addEventListener("click", (event) => event.detail > 1 && event.preventDefault());
  return make("li", "", label);
}

function marked(page, { id, day, what, text }, act) {
  const drop = button("去掉", "quiet bad", act(() => page.change(() => call("DELETE", `/plans/marks/${id}`))));
  drop.setAttribute("aria-label", `去掉${sayDay(day)}记的 ${what}`);
  const words = make("span", "both", what || sayDay(day));
  const more = [what && sayDay(day), text].filter(Boolean).join("，");
  if (more) words.append(make("span", "note", more));
  return make("li", "", words, drop);
}

/** Its name, its last day and its number. How it is counted is told in the chat. */
function edited(page, plan) {
  page.open(`改“${plan.name}”`, (act) => {
    const name = field("名字", { value: plan.name, maxLength: 20, required: true });
    const until = field("期限（那天也算，可以空着）", { type: "date", value: plan.until ?? "" });
    const target = plan.target !== null && field(`到多少${plan.unit}算做到`, { value: plan.target, inputMode: "decimal", maxLength: 15 });
    const save = make("button", "main", "保存");
    // What is wrong is checked below: WebKit takes offence at a day that was cleared.
    const form = Object.assign(make("form", "", ...[name, target, until].filter(Boolean), make("div", "buttons", save)), { noValidate: true });
    const wanted = () => ({
      name: name.input.value.trim(),
      until: until.input.value || null,
      ...(target && { target: number(target.input.value) }),
    });
    const check = () => {
      const now = wanted();
      save.disabled = !now.name || !until.input.validity.valid || (target && (now.target === null || (now.target === "0" && plan.target !== "0")));
    };
    form.addEventListener("input", check);
    form.onsubmit = act(() => {
      const changed = Object.entries(wanted()).filter(([key, value]) => value !== plan[key]);
      return page.change(() => call("PATCH", `/plans/${plan.id}`, Object.fromEntries(changed)), "本来就是这样");
    });
    return [form];
  });
}

/** What was typed as a number, "1234.5"; null when it is none. */
function number(typed) {
  const found = typed.trim().replaceAll(/[,，]/g, "").match(/^(\d{1,11})(?:\.(\d{1,3}))?$/);
  const rest = found?.[2]?.replace(/0+$/, "");
  return found && String(Number(found[1])) + (rest ? `.${rest}` : "");
}

/** All of them, those that have ended too. `ask` puts words into the message box. */
export function plans(ask) {
  const page = new Page("plans", {
    title: "计划",
    under: true,
    read: async () => {
      const [all, sides] = await Promise.all([readPlans(), readSides()]);
      return { ...all, sides };
    },
    draw: (all) => {
      const { plans, ended } = all;
      const how = "说定一件想做到的事，我来记进展：存钱、减重、每周做几次、分几步做完的都行。";
      const past = ended.map((plan) => line(() => over(plan), plan.name, `${plan.how === "done" ? "做到了" : "不做了"}，${sayDay(dayOf(new Date(plan.at)))}`));
      return [
        make("p", "note", plans.length ? "新的计划，在对话里说一句就行。" : how),
        plans.length ? listOf(page, all, plans) : howTo(ask, EXAMPLES.money, EXAMPLES.health, "帮我定个考驾照的计划"),
        past.length > 0 && make("section", "", make("h2", "", "结束的"), make("ul", "lines", ...past)),
      ];
    },
  });

  function over({ id, name }) {
    page.open(name, (act) => [
      make("p", "", "已经结束了。记过的进展还在。"),
      make("div", "buttons", button("重新开始", "main", act(() => page.change(() => call("POST", `/plans/${id}/reopen`))))),
    ]);
  }

  return page;
}
