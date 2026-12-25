/** How things stand with money: what there is, how this month goes, and the months side by side.
 * The payments themselves are in the book. */

import { sayDay, today } from "../days.js";
import { button, make } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../server.js";
import { bars, big, cents, field, inWords, MONEY, nameOfMonth, yuan } from "./amounts.js";
import { takeIn } from "./bills.js";
import { columns, course } from "./charts.js";
import { notesIn, notesPart, readKnown } from "./noted.js";
import { findingsPart, readFindings } from "./noticed.js";
import { area, line, nothing, Page } from "./page.js";
import { readSides } from "./placed.js";
import { EXAMPLES, howTo, plansPart, readPlans } from "./planned.js";
import { readReminders, remindersPart } from "./reminded.js";

// After so many days what somebody has may well be something else.
const OLD = 30 * 86_400_000;
// A line of a few days says nothing, unless there is another one to hold it against.
const SOME_DAYS = 7;

/** `ask` puts words into the message box, `open` shows a month of the book, or one category,
 * `handled` hears of a reminder that was dealt with here. */
export function money(ask, open, handled) {
  let chosen = null; // One of the months side by side.
  let day = null; // And one day of the month that is looked at, with that month.

  const page = new Page("money", {
    title: "财务",
    under: true,
    tabs: MONEY,
    read: async () => {
      const wanted = [call("GET", "/money/overview"), readSides(), readKnown(), readPlans(), readReminders(), readFindings()];
      const [all, sides, known, plans, reminders, seen] = await Promise.all(wanted);
      return { all, seen, sides, known, planned: { ...plans, sides }, reminders: reminders.filter(({ id }) => sides.places[id] === "money") };
    },
    draw: ({ all, seen, sides, known, planned, reminders }) => {
      const noted = [remindersPart(page, sides, reminders, handled), notesPart(page, sides, notesIn(known, sides, "money"))];
      if (!all.month && !all.places.length) {
        const how = "说一句就行。以前的可以用微信和支付宝的账单补上，以后的付款可以自动记，在手机 app 的设置里打开。";
        const examples = ["午饭 25", "工资到账 9000", "招商卡里有 32000"];
        return [nothing("还没有记过账", how, examples, ask), make("div", "buttons", button("导入账单", "main", bring)), saving(planned), ...noted];
      }
      return [figures(all), saving(planned), all.month && thisMonth(all.month), sideBySide(all), findingsPart(page, seen), ...noted];
    },
  });

  const bring = () => takeIn(page, () => (chosen = null), inWords);

  // ---- The figures ----

  function figures({ places, month, usual }) {
    const [have, owe] = [false, true].map((owed) => places.filter((place) => place.owed === owed));
    const all = [
      have.length && there("现在有", have, places),
      owe.length && there("欠着", owe, places),
      !places.length &&
        figure("现在有多少", make("p", "note", "说一句就会记在这里"), button("招商卡里有 32000", "example", () => ask("招商卡里有 32000"))),
      month && figure(`${nameOf(month.month)}花掉`, big(month.spent), ...comparing(month).map(note)),
      usual && figure(...left(usual)),
    ];
    return make("ul", "figures", ...all.filter(Boolean));
  }

  const figure = (name, ...content) => make("li", "", make("h2", "", name), ...content);

  function there(name, some, places) {
    const oldest = some.map((place) => place.day).sort()[0];
    const old = Date.parse(today()) - Date.parse(oldest) > OLD;
    const act = button("", "", () => listed(places));
    const said = `${sayDay(oldest)}说的${old ? "，可能变了" : ""}`;
    act.append(big(some.reduce((sum, one) => sum + one.cents, 0)), note(said));
    return figure(name, act);
  }

  function left({ months, spent, earned, left }) {
    const only = months.length === 1 && nameOfMonth(months[0]);
    const by = only ? "" : `按${range(months)}的账`;
    if (earned === null) {
      const more = button("工资到账 9000", "example", () => ask("工资到账 9000"));
      return [only ? `${only}花掉` : "平均每月花", big(spent), note([by, "说了收入，就能看到剩多少"].filter(Boolean).join("。")), more];
    }
    const name = left < 0 ? "多花" : "剩下";
    return [only ? `${only}${name}` : `平均每月${name}`, big(Math.abs(left)), note(`收入 ${yuan(earned)}，花掉 ${yuan(spent)}`), by && note(by)].filter(Boolean);
  }

  /** Every place there is, each to be put right. New ones are told in the chat. */
  function listed(places) {
    page.open("现在有多少，欠多少", (act) => {
      const one = (place) =>
        line(act(() => edited(place)), place.name, `${sayDay(place.day)}说的`, `${place.owed ? "欠 " : ""}${yuan(place.cents)}`);
      return [
        make("ul", "lines", ...places.map(one)),
        make("p", "note", "这些数是你说过的，花钱不会让它们自己变。多了一处，在对话里说一声。"),
      ];
    });
  }

  function edited(place) {
    page.open(place.name, (act) => {
      const amount = field(place.owed ? "现在欠多少元" : "现在有多少元", {
        value: yuan(place.cents).replaceAll(",", ""),
        inputMode: "decimal",
        maxLength: 12,
      });
      const save = make("button", "main", "保存");
      const at = `/money/places/${place.id}`;
      const drop = button("不用再记", "quiet bad", act(() => page.change(() => call("DELETE", at))));
      const form = make("form", "", amount, make("div", "buttons", save, drop));
      const typed = () => cents(amount.input.value, 0);
      const check = () => {
        amount.input.setAttribute("aria-invalid", typed() === null);
        save.disabled = typed() === null;
      };
      form.addEventListener("input", check);
      form.onsubmit = act(() => page.change(() => call("PATCH", at, { cents: typed() }), "本来就是这个数"));
      return [make("p", "note", `${sayDay(place.day)}说的`), form];
    });
  }

  /** What is counted in money, wherever it belongs. How much is left in a month stands right
   * above: what all of them take together is to be seen beside it. */
  function saving(planned) {
    const { plans, together } = planned;
    const own = plans.filter(({ id, unit }) => planned.sides.places[id] === "money" || unit === "元");
    if (!own.length) return plansPart(page, planned, [], howTo(ask, EXAMPLES.money));
    return plansPart(page, planned, own, together && note(together));
  }

  // ---- This month ----

  function thisMonth(month) {
    const name = nameOfMonth(month.month);
    const { line: sums, before, categories, received, waiting } = month;
    const worth = Math.max(...sums, ...(before ?? [])) > 0 && (before || sums.length >= SOME_DAYS);
    const picture = worth ? course(month, day?.month === month.month ? day.at : sums.length, (at) => saying(month, at)) : [];
    const kinds = bars(categories, { look: (category) => open(month.month, category) });
    const open_ = [
      received && `收到 ${yuan(received)} 元，没说是什么钱，没有算作收入`,
      waiting && `有 ${yuan(waiting)} 元可能记重了，没有算进去`,
    ];
    return make(
      "section",
      "card",
      make("h2", "", name),
      make("div", "two", ...[picture, [...kinds, ...open_.filter(Boolean).map(note)]].filter((some) => some.length).map((some) => make("div", "", ...some))),
      toBook(`${name}的账目`, month.month),
    );
  }

  /** One day of the two lines. */
  function saying({ month, line: sums, before }, at) {
    day = at === sums.length ? null : { month, at };
    const both = [["now", month, sums], before && ["before", monthBefore(month), before]].filter((one) => one && at <= one[2].length);
    // Without the cents, or it takes two lines on some days and one on others.
    const parts = both.map(([kind, which, all]) => [kind, nameOfMonth(which), yuan(100 * Math.round(all[at - 1] / 100))]);
    return {
      shown: [`到 ${at} 日`, ...parts.map(([kind, name, amount]) => make("span", "", make("i", `key ${kind}`), `${name} `, make("strong", "", amount)))],
      heard: `到${at}日，${parts.map(([, name, amount]) => `${name}花了${amount}元`).join("，")}`,
    };
  }

  // ---- The months side by side ----

  function sideBySide({ months, month }) {
    const some = months.filter(({ entries }) => entries);
    if (some.length < 2) return null;
    // What the one that is looked at has to say stands above.
    const at = some.find((one) => one.month === chosen) ?? some.findLast((one) => one.month !== month.month);
    const all = months.map((one) => ({ ...one, name: `${Number(one.month.slice(5))}月`, words: aloud(one), pale: Boolean(one.reason) && !one.fair }));
    const pick = (which) => {
      chosen = which;
      page.redraw(true);
    };
    const legend = [["spent", "支出"], ["earned", "收入"]].map(([kind, words]) => make("span", "", make("i", `key ${kind}`), words));
    return make(
      "section",
      "card",
      make("div", "title", make("h2", "", "每月收支"), make("p", "legend", ...legend)),
      columns(all, at.month, pick),
      make("p", "readout", ...inFull(at)),
      ...(at.reason ? [make("p", "note", `${at.reason}，所以没有算进平均。`, ...(at.fair ? [] : [button("导入账单", "quiet", bring)]))] : []),
      toBook(`${nameOfMonth(at.month)}的账目`, at.month),
    );
  }

  function inFull({ month, spent, earned }) {
    const rest = earned - spent;
    const amounts = [["花掉", spent], earned && ["收入", earned], earned && [rest < 0 ? "多花" : "剩下", Math.abs(rest)]];
    return [nameOfMonth(month), ...amounts.filter(Boolean).map(([words, amount]) => make("span", "", `${words} `, make("strong", "", yuan(amount))))];
  }

  const aloud = ({ month, spent, earned, entries, reason }) =>
    `${nameOfMonth(month)}：${entries ? `花掉 ${yuan(spent)} 元，收入 ${yuan(earned)} 元` : "没有账"}${reason ? `，${reason}` : ""}`;

  function toBook(words, month) {
    const link = button("", "more", () => open(month));
    link.append(words, icon("next"));
    return link;
  }

  return page;
}

const note = (words) => make("p", "note", words);

const nameOf = (month) => (month === today().slice(0, 7) ? "这个月" : nameOfMonth(month));

function monthBefore(month) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number - 2)).toISOString().slice(0, 7);
}

/** 8月到11月, or 8月、10月 when there is something missing in between. */
function range(months) {
  const names = months.map(nameOfMonth);
  const inRow = months.every((month, n) => !n || monthBefore(month) === months[n - 1]);
  return inRow && months.length > 2 ? `${names[0]}到${names.at(-1)}` : names.join("、");
}

/** Beside the month before, up to the same day, and how far what is known goes. */
function comparing({ month, compared, ends }) {
  const known = ends.map(({ app, day }) => `${app}的记录到${sayDay(day)}`);
  if (!compared) return known;
  const { day, now, before } = compared;
  const than = `比${nameOfMonth(monthBefore(month))}同期`;
  const until = ends.length ? `到${Number(day.slice(8))}日，` : "";
  const more = now - before;
  return [`${until}${more ? `${than}${more > 0 ? "多" : "少"} ${yuan(Math.abs(more))}` : `和${than.slice(1)}一样`}`, ...known];
}

export function moneyArea({ places, month }) {
  const sum = (owed) => places.filter((place) => place.owed === owed).reduce((all, { cents }) => all + cents, 0);
  const has = places.length > 0 && [`现在有 ${yuan(sum(false))} 元`, sum(true) && `欠 ${yuan(sum(true))} 元`].filter(Boolean).join(" · ");
  const content = month
    ? [big(month.spent), note(`${nameOf(month.month)}花掉的`), ...comparing(month).slice(0, 1).map(note), ...bars(month.categories, { few: 3 })]
    : [make("p", "", "还没有记过账"), note("在对话里说“午饭 25”就行，也可以导入账单")];
  return area("money", icon("money"), "财务", "#money", ...content, has && note(has));
}
