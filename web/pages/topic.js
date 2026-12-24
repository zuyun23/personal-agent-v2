/** One side of the user's life: the reminders, plans and notes that belong to it. Those the user
 * made can be called something else here, or taken away. */

import { sayMoment } from "../days.js";
import { button, make, single } from "../dom.js";
import { call } from "../server.js";
import { field } from "./amounts.js";
import { holds, notesIn, notesPart, readKnown } from "./noted.js";
import { area, nothing, Page } from "./page.js";
import { isOwn, readSides, sign, toneOf } from "./placed.js";
import { EXAMPLES, plansIn, plansPart, readPlans } from "./planned.js";
import { readReminders, remindersPart, soonest } from "./reminded.js";

const NAME = 12;

/** `ask` puts words into the message box, `handled` hears of a reminder dealt with here. */
export function topic(ask, handled) {
  const page = new Page("topic", {
    title: ({ sides }, key) => find(sides, key)?.name ?? (page.sure ? "没有这一块" : ""),
    under: true,
    read: async () => {
      const [sides, known, plans, reminders] = await Promise.all([readSides(), readKnown(), readPlans(), readReminders()]);
      return { sides, known, plans: { ...plans, sides }, reminders };
    },
    draw: ({ sides, known, plans, reminders }, key) => {
      const side = find(sides, key);
      page.element.className = toneOf(side);
      if (!side && !page.sure) {
        // It may have been made just now. When it is not there after all, that is to be said.
        page.drawn = null;
        return [make("p", "waiting", "正在读…")];
      }
      if (!side) return [nothing("可能已经去掉了", "原来放在里面的计划、提醒和记着的事都还在。")];
      const own = isOwn(side);
      const parts = [
        remindersPart(page, sides, reminders.filter(({ id }) => sides.places[id] === key), handled),
        some(plansIn(plans, sides, key), (there) => plansPart(page, plans, there)),
        notesPart(page, sides, notesIn(known, sides, key)),
      ].filter(Boolean);
      const looking = own && side.looking && make("p", "note looking", "正在从记着的事、计划和提醒里找有关的…");
      const change = own && make("div", "buttons end-of-it", button("改名、去掉", "quiet", single(() => changed(side))));
      return [...(parts.length || looking ? parts : [empty(side)]), looking, change];
    },
  });

  function empty({ name, key, number }) {
    if (number === null) {
      const examples = key === "health" ? [EXAMPLES.health, "最近想早点睡", "我对花生过敏"] : [];
      return nothing("这里还没有记下什么", "聊天时说到有关的事，会自己放到这里。", examples, ask);
    }
    const box = nothing(`还没有和“${name}”有关的事`, "在对话里说到的，聊完一两分钟会自己放到这里。");
    box.append(make("div", "examples", button("说一件有关的事", "example", () => ask(`${name}：`))));
    return box;
  }

  function changed({ key, name, about }) {
    page.open(`改“${name}”`, (act) => {
      const at = `/topics/${key}`;
      const called = field("叫什么", { value: name, maxLength: NAME, required: true });
      const within = field("放什么（名字看不出来时写，可以空着）", { value: about, maxLength: 60 });
      const save = make("button", "main", "保存");
      const form = make("form", "", called, within, make("div", "buttons", save));
      const check = () => (save.disabled = !called.input.value.trim());
      form.addEventListener("input", check);
      form.onsubmit = act(() => {
        const wanted = { name: called.input.value.trim(), about: within.input.value.trim() };
        const changed = Object.entries(wanted).filter(([key, value]) => value !== { name, about }[key]);
        return page.change(() => call("PATCH", at, Object.fromEntries(changed)), "本来就是这样");
      });
      const drop = button("不要这一块了", "quiet bad", act(() => page.change(() => call("DELETE", at))));
      return [form, make("p", "note apart", "去掉以后，里面的计划、提醒和记着的事都还在。"), make("div", "buttons", drop)];
    });
  }

  return page;
}

const find = ({ topics }, which) => topics.find(({ key }) => key === which);
const some = (list, draw) => (list.length ? draw(list) : null);

const FEW = 3;
/** What to say for it to be there. */
const EMPTY = { health: "说到睡眠、运动、过敏这些，会自己放到这里" };

/** Also when nothing is there yet: what there can be is to be seen. */
export function topicArea({ sides, known, plans, reminders }, side) {
  const { key, name, looking } = side;
  const notes = notesIn(known, sides, key);
  const planned = plansIn(plans, sides, key);
  const due = reminders.filter(({ id }) => sides.places[id] === key);
  if (!isOwn(side) && !notes.length && !planned.length && !due.length) {
    return area(toneOf(side), sign(side), name, `#topic/${key}`, make("p", "", "还没有记下什么"), make("p", "note", EMPTY[key] ?? "聊天时说到有关的事，会自己放到这里"));
  }
  const [next] = soonest(due.filter((one) => one.next));
  const fact = (words, more) => make("li", "", make("span", "", words), ...(more ? [make("span", "note", more)] : []));
  // What is next, what is known, and where that leaves room, what is planned.
  const first = next ? [fact(next.text, sayMoment(next.next))] : [];
  const facts = notes.filter(({ note }) => holds(note)).slice(0, FEW - first.length).map(({ note }) => fact(note.text));
  const room = planned.slice(0, FEW - first.length - facts.length).map((plan) => fact(plan.name, plan.figure || plan.says));
  const shown = [...first, ...facts, ...room];
  const count = (all, some, unit) => all > some && `${some ? "还有 " : ""}${all - some} ${unit}`;
  const more = [
    count(planned.length, room.length, "个计划"),
    count(due.length, first.length, "个提醒"),
    count(notes.length, facts.length, facts.length ? "条" : "条记着的事"),
  ];
  const said = more.filter(Boolean).join(" · ") || (!shown.length && (looking ? "正在找有关的事…" : "还没有东西"));
  return area(toneOf(side), sign(side), name, `#topic/${key}`, shown.length > 0 && make("ul", "facts", ...shown), said && make("p", "note", said));
}

/** Makes a new one. `made` hears its key and the receipt. */
export function makeTopic(page, made) {
  page.open("新建一块", (act) => {
    const name = field("叫什么", { maxLength: NAME, placeholder: "装修", required: true });
    const save = make("button", "main", "建好");
    const form = make("form", "one", name, save);
    const check = () => (save.disabled = !name.input.value.trim());
    form.addEventListener("input", check);
    form.onsubmit = act(async () => {
      const { key, receipt } = await call("POST", "/topics", { name: name.input.value.trim() });
      made(key, receipt);
    });
    check();
    return [make("p", "note", "有关的计划、提醒和记着的事会自己放进来，以后说到的也是。"), form];
  });
}
