/** One month of the book, payment by payment. New ones are told in the chat, or come from the
 * phone or a bill. */

import { clock, sayDay, today } from "../days.js";
import { button, choice, make } from "../dom.js";
import { call } from "../server.js";
import { bars, big, cents, field, inWords, KINDS, MONEY, nameOf, nameOfMonth, yuan } from "./amounts.js";
import { records, takeIn } from "./bills.js";
import { line, nothing, Page, part } from "./page.js";

const thisMonth = () => today().slice(0, 7);

/** `ask` puts words into the message box. */
export function book(ask) {
  let month = null; // Another one than the present one, which changes by itself.
  let only = null; // The category that is looked at.
  const shown = () => month ?? thisMonth();

  const page = new Page("book", {
    title: "财务",
    under: true,
    tabs: MONEY,
    read: () => call("GET", `/money?month=${shown()}`),
    draw: (book) => {
      if (!book.entries.length) {
        const how = "说一句就行。以前的可以用微信和支付宝的账单补上，以后的付款可以自动记，在手机 app 的设置里打开。";
        const empty = nothing("这个月还没有记账", how, ["午饭 25", "工资到账 9000"], ask);
        const first = !book.bills.length && make("div", "buttons", button("导入账单", "main", bring));
        return [months(book), empty, first];
      }
      const some = only ? book.entries.filter((entry) => categoryOf(entry) === only) : book.entries;
      // The last one of it may just have been changed. Or it is another month that is on its way.
      if (!some.length && book.month === shown()) only = null;
      const all = only && make("p", "only", `只看${only}，${some.length} 笔`, button("看全部", "quiet", () => look(null)));
      return [
        months(book),
        make("div", "month", totals(book), ...bars(book.categories, { look, only })),
        all,
        ...days(book, only ? some : book.entries),
      ];
    },
  });

  const bring = () => takeIn(page, (month) => go(month), inWords);

  /** To another month, and there to one category. */
  function go(there, category = null) {
    month = there >= thisMonth() ? null : there;
    only = category;
    page.top = 0;
    page.other();
  }

  function look(category) {
    only = category === only ? null : category;
    page.redraw(true);
  }

  function months({ month: here, bills, entries }) {
    // From the one asked for last, which may not be on screen yet.
    const to = (step) => () => {
      const [year, number] = shown().split("-").map(Number);
      go(new Date(Date.UTC(year, number - 1 + step)).toISOString().slice(0, 7));
    };
    const back = button("‹", "quiet", to(-1));
    back.setAttribute("aria-label", "上个月");
    const on = button("›", "quiet", to(1));
    on.setAttribute("aria-label", "下个月");
    on.disabled = here >= thisMonth();
    const known = bills.length > 0 && button("导入记录", "quiet", () => records(page, bills, inWords));
    // In an empty book it stands below, where nobody misses it.
    const another = (known || entries.length > 0) && button("导入账单", "quiet", bring);
    const acts = make("div", "acts", ...[known, another].filter(Boolean));
    return make("div", "months", back, make("strong", "", nameOfMonth(here)), on, acts);
  }

  const days = (book, some) =>
    [...Map.groupBy(some, ({ day }) => day)].map(([day, entries]) =>
      part(sayDay(day), entries.map((entry) => entryLine(entry, book))),
    );

  function entryLine(entry, book) {
    const kind = KINDS[entry.kind];
    const about = [entry.kind === "spent" ? "" : kind.words, kind.sorted && entry.category].filter(Boolean).join("，");
    const more = entry.maybe ? "可能和另一笔是同一笔，点开看看" : about;
    const amount = make("span", kind.out ? "end" : "end in", inWords(entry).amount);
    return line(() => opened(entry, book), nameOf(entry), more, amount, { faint: Boolean(entry.maybe) });
  }

  const change = (entry, new_) => () => page.change(() => call("PATCH", `/money/entries/${entry.id}`, new_));

  function opened(entry, book) {
    if (entry.maybe) twice(entry, book.entries.find(({ id }) => id === entry.maybe));
    else edited(entry, book.all_categories);
  }

  /** It looks like another one that is in the book already. */
  function twice(entry, other) {
    page.open(`${nameOf(entry)} ${yuan(entry.cents)} 元`, (act) => {
      // The other may be in another month.
      const as = other && `可能就是${sayDay(other.day)}的“${nameOf(other)}” ${yuan(other.cents)} 元。`;
      const merge = () => page.change(() => call("POST", "/money/merge", { ids: [entry.id, other.id] }));
      return [
        make("p", "", `${as ?? "可能和另一笔是同一笔。"}现在没有算进合计。`),
        make(
          "div",
          "buttons",
          ...(other ? [button("是同一笔，合起来", "main", act(merge))] : []),
          button("不是，是另外一笔", other ? "quiet" : "main", act(change(entry, { separate: true }))),
        ),
      ];
    });
  }

  function edited(entry, categories) {
    const from = [sayDay(entry.day) + (entry.at ? ` ${clock(entry.at)}` : ""), entry.payee].filter(Boolean).join("，");
    page.open(from, (act) => {
      const text = field("是什么", { value: entry.text ?? "", maxLength: 60, placeholder: entry.payee ?? "" });
      const amount = field("多少元", {
        value: yuan(entry.cents).replaceAll(",", ""),
        inputMode: "decimal",
        maxLength: 12,
        // What was really paid stands in the notice of the payment.
        disabled: Boolean(entry.at),
      });
      const kinds = Object.entries(KINDS).filter(([key]) => key !== "received" || entry.kind === "received");
      const kind = choice("算作", "kind", kinds.map(([key, { words }]) => [key, words]), entry.kind);
      const category = choice("分类", "category", categories.map((name) => [name, name]), entry.category);
      const save = make("button", "main", "保存");
      const sort = () => page.change(() => call("POST", "/money/sort", { id: entry.id, category: changes().category }));
      const everywhere = button("", "quiet", act(sort));

      // Only what was changed here is sent: the assistant may have changed the rest meanwhile.
      const changes = () => {
        const now = new FormData(form);
        const sorted = KINDS[now.get("kind")].sorted;
        const all = {
          text: text.input.value.trim() || entry.text,
          cents: cents(amount.input.value),
          kind: now.get("kind"),
          category: sorted ? now.get("category") : entry.category,
        };
        return Object.fromEntries(Object.entries(all).filter(([key, value]) => value !== entry[key]));
      };
      const check = () => {
        const good = cents(amount.input.value) !== null;
        amount.input.setAttribute("aria-invalid", !good);
        category.hidden = !KINDS[new FormData(form).get("kind")].sorted;
        const new_ = changes();
        save.disabled = !good || !Object.keys(new_).length;
        // One shop in the wrong place is often there forty times.
        everywhere.hidden = !entry.payee || Object.keys(new_).join() !== "category";
        everywhere.textContent = `付给${entry.payee}的都算${new_.category}`;
      };
      const buttons = make("div", "buttons", save, everywhere);
      const form = make("form", "", make("div", "fields", text, amount), kind, category, buttons);
      form.addEventListener("input", check);
      form.onsubmit = act(() => change(entry, changes())());
      check();
      const remove = () => page.change(() => call("DELETE", `/money/entries/${entry.id}`));
      return [
        entry.item ? make("p", "note", `账单上写着：${entry.item}`) : "",
        form,
        button("删掉这一笔", "quiet bad", act(remove)),
        make("p", "note", `来自${entry.from.join("、")}`),
      ];
    });
  }

  return Object.assign(page, { go });
}

const categoryOf = ({ kind, category, maybe }) => (KINDS[kind].sorted && !maybe ? (category ?? "未分类") : null);

function totals({ spent, earned, received, waiting }) {
  const open = [
    received && `收到 ${yuan(received)} 元，没说是什么钱`,
    waiting && `有 ${yuan(waiting)} 元可能记重了，没有算进去`,
  ];
  return make(
    "div",
    "totals",
    big(spent),
    make("p", "note", `花掉的${earned ? ` · 收入 ${yuan(earned)} 元` : ""}`),
    ...open.filter(Boolean).map((one) => make("p", "note", one)),
  );
}
