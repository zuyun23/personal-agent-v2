/** What is to come and what waits to be ticked off. New ones are made in the chat. */

import { dayOf, sayDay } from "../days.js";
import { nothing, Page, part } from "./page.js";
import { readSides } from "./placed.js";
import { readReminders, reminderLine, soonest, waits } from "./reminded.js";

/** `handled` hears of one that was dealt with here, by its id. `ask` puts words into the message
 * box. */
export function reminders(handled, ask) {
  const page = new Page("reminders", {
    title: "提醒",
    read: async () => {
      const [all, sides] = await Promise.all([readReminders(), readSides()]);
      return { all, sides };
    },
    draw: ({ all, sides }) =>
      all.length
        ? sorted(all).map(([title, rows]) => part(title, rows.map((one) => reminderLine(page, sides, one, handled))))
        : [nothing("没有要提醒的事", "在对话里说一句就行：", ["明天下午三点提醒我交房租", "每周日晚上帮我看看下周天气"], ask)],
  });
  return page;
}

/** In the order in which they matter: what waits to be ticked off, then day by day, then what
 * has no time, then what the assistant does by itself. */
function sorted(all) {
  const soon = soonest(all);
  const tasks = soon.filter(({ kind }) => kind === "task");
  const own = soon.filter(({ kind }) => kind !== "task");
  const open = own.filter((one) => !waits(one));
  const days = Map.groupBy(open.filter(({ next }) => next), ({ next }) => dayOf(new Date(next)));
  return [
    ["提醒过了，还没完成", own.filter(waits)],
    ...[...days].map(([day, rows]) => [sayDay(day), rows]),
    ["没有定时间", open.filter(({ next }) => !next)],
    ["助手定时做的事", tasks],
  ].filter(([, rows]) => rows.length);
}
