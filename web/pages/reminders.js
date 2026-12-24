/** What is to come and what waits to be ticked off. New ones are made in the chat. */

import { clock, dayOf, sayDay, sayMoment } from "../days.js";
import { button, make, single } from "../dom.js";
import { call } from "../server.js";
import { line, nothing, Page, part } from "./page.js";

// `seen` is what was on screen when something was done with it: the notice, or when it was told
// last, exactly as the server wrote it. It may be yesterday's, or the same button once more
// after an answer that got lost; the server then says so.
export const end = (id, why, seen) => call("POST", `/reminders/${id}/end`, { why, ...seen });
export const later = (id, seen) => call("POST", `/reminders/${id}/later`, { minutes: 60, ...seen });

/** `handled` hears of one that was dealt with here, by its id. `ask` puts words into the message
 * box. */
export function reminders(handled, ask) {
  const page = new Page("reminders", {
    title: "提醒",
    read: async () => (await call("GET", "/reminders")).reminders,
    draw: (all) =>
      all.length
        ? sorted(all).map(([title, rows]) => part(title, rows.map(lineOf)))
        : [nothing("没有要提醒的事", "在对话里说一句就行：", ["明天下午三点提醒我交房租", "每周日晚上帮我看看下周天气"], ask)],
  });

  const did = async (reminder, work) => {
    await page.change(work);
    handled(reminder.id);
  };
  const ending = (reminder, why) => () => did(reminder, () => end(reminder.id, why, { told: reminder.told }));

  function lineOf(reminder) {
    const before = [];
    if (canBeDone(reminder)) {
      const circle = button("", "circle", single(async () => {
        // It stays where it is until the list is read again, so that nothing moves under the mouse.
        row.inert = true;
        try {
          await ending(reminder, "done")();
        } catch (error) {
          row.inert = false;
          page.sorry(error);
        }
      }));
      circle.setAttribute("aria-label", `完成：${reminder.text}`);
      before.push(circle);
    }
    const next = reminder.kind === "task" || waits(reminder) || !reminder.next ? "" : clock(reminder.next);
    const row = line(() => opened(reminder), reminder.text, moreOf(reminder), next, { before });
    return row;
  }

  function opened(reminder) {
    const { text, instruction, repeats, next } = reminder;
    page.open(text, (act) => {
      const lines = [instruction, repeats, next && `下次：${sayMoment(next)}`, "要改时间或内容，在对话里说。"];
      const buttons = [];
      if (canBeDone(reminder)) buttons.push(button(repeats ? "这次做完了" : "做完了", "main", act(ending(reminder, "done"))));
      if (waits(reminder)) {
        const put = () => did(reminder, () => later(reminder.id, { told: reminder.told }));
        buttons.push(button("一小时后再提醒", "quiet", act(put)));
      }
      buttons.push(button(repeats ? "以后都不用了" : "取消", "quiet bad", act(ending(reminder, "cancelled"))));
      return [...lines.filter(Boolean).map((one) => make("p", "", one)), make("div", "buttons", ...buttons)];
    });
  }

  return page;
}

const waits = ({ told, kind }) => told && kind !== "task";
// Before its time a repeating one has nothing to tick off.
const canBeDone = (reminder) => reminder.kind !== "task" && (waits(reminder) || !reminder.repeats);

function moreOf(reminder) {
  const { kind, told, repeats, next } = reminder;
  if (waits(reminder)) return `${sayMoment(told)} 提醒的`;
  if (kind === "task") return [repeats, next && `下次 ${sayMoment(next)}`].filter(Boolean).join("，");
  return repeats;
}

/** In the order in which they matter: what waits to be ticked off, then day by day, then what
 * has no time, then what the assistant does by itself. */
function sorted(all) {
  const soon = [...all].sort((a, b) => new Date(a.next ?? 0) - new Date(b.next ?? 0));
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
