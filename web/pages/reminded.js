/** Reminders and tasks, wherever they are shown: their line, and what can be done with them.
 * New ones are made in the chat. */

import { clock, sayMoment } from "../days.js";
import { button, make, single } from "../dom.js";
import { call } from "../server.js";
import { line, part } from "./page.js";
import { placeRow } from "./placed.js";

export const readReminders = async () => (await call("GET", "/reminders")).reminders;

// `seen` is what was on screen when something was done with it: the notice, or when it was told
// last, exactly as the server wrote it. It may be yesterday's, or the same button once more
// after an answer that got lost; the server then says so.
export const end = (id, why, seen) => call("POST", `/reminders/${id}/end`, { why, ...seen });
export const later = (id, seen) => call("POST", `/reminders/${id}/later`, { minutes: 60, ...seen });

export const waits = ({ told, kind }) => told && kind !== "task";
// Before its time a repeating one has nothing to tick off.
const canBeDone = (reminder) => reminder.kind !== "task" && (waits(reminder) || !reminder.repeats);

export const soonest = (reminders) => [...reminders].sort((a, b) => new Date(a.next ?? 0) - new Date(b.next ?? 0));

/** `handled` hears of one that was dealt with here, by its id. `dated`: the day is not said
 * above it. */
export function reminderLine(page, sides, reminder, handled, dated = false) {
  const { id, kind, text, instruction, repeats, next, told } = reminder;

  const did = async (work) => {
    await page.change(work);
    handled(id);
  };
  const ending = (why) => () => did(() => end(id, why, { told }));

  function opened() {
    page.open(text, (act) => {
      const lines = [instruction, repeats, next && `下次：${sayMoment(next)}`, "要改时间或内容，在对话里说。"];
      const buttons = [];
      if (canBeDone(reminder)) buttons.push(button(repeats ? "这次做完了" : "做完了", "main", act(ending("done"))));
      if (waits(reminder)) buttons.push(button("一小时后再提醒", "quiet", act(() => did(() => later(id, { told })))));
      buttons.push(button(repeats ? "以后都不用了" : "取消", "quiet bad", act(ending("cancelled"))));
      const place = placeRow(page, sides, id, act);
      return [...lines.filter(Boolean).map((one) => make("p", "", one)), place, make("div", "buttons", ...buttons)];
    });
  }

  function more() {
    if (waits(reminder)) return `${sayMoment(told)} 提醒的`;
    if (kind === "task") return [repeats, next && `下次 ${sayMoment(next)}`].filter(Boolean).join("，");
    return [repeats, dated && next && sayMoment(next)].filter(Boolean).join("，");
  }

  const before = [];
  if (canBeDone(reminder)) {
    const circle = button("", "circle", single(async () => {
      // It stays where it is until the list is read again, so that nothing moves under the mouse.
      row.inert = true;
      try {
        await ending("done")();
      } catch (error) {
        row.inert = false;
        page.sorry(error);
      }
    }));
    circle.setAttribute("aria-label", `完成：${text}`);
    before.push(circle);
  }
  const row = line(opened, text, more(), dated || kind === "task" || waits(reminder) || !next ? "" : clock(next), { before });
  return row;
}

/** The part of a page that has some of them: what waits to be ticked off, then as they come,
 * then what has no time. Nothing where there is none. */
export function remindersPart(page, sides, reminders, handled) {
  const rank = (one) => (waits(one) ? 0 : one.next ? 1 : 2);
  const sorted = soonest(reminders).sort((a, b) => rank(a) - rank(b));
  return sorted.length > 0 && part("提醒", sorted.map((one) => reminderLine(page, sides, one, handled, true)));
}
