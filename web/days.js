/** Days and times as people say them, by the clock of this device. */

const WEEK = "日一二三四五六";
const two = (number) => String(number).padStart(2, "0");

/** A day by itself: "2026-12-24". */
export const dayOf = (date) => `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
export const today = () => dayOf(new Date());

const clockOf = (date) => `${two(date.getHours())}:${two(date.getMinutes())}`;
export const clock = (at) => clockOf(new Date(at));

const number = (day) => Date.parse(`${day}T00:00Z`) / 86_400_000;

export const daysTo = (day) => number(day) - number(today());

/** 今天, 昨天, 明天, 周五（12月25日）, 12月9日, 2025年12月9日. */
export function sayDay(day, now = today()) {
  const [year, month, date] = day.split("-").map(Number);
  const away = number(day) - number(now);
  const near = { 0: "今天", 1: "明天", 2: "后天", "-1": "昨天" }[away];
  if (near) return near;
  if (away > 2 && away < 7) return `周${WEEK[new Date(`${day}T00:00Z`).getUTCDay()]}（${month}月${date}日）`;
  const sameYear = day.slice(0, 4) === now.slice(0, 4) || (away > 0 && away <= 180);
  return `${sameYear ? "" : `${year}年`}${month}月${date}日`;
}

export function sayMoment(at, now = today()) {
  const date = new Date(at);
  return `${sayDay(dayOf(date), now)} ${clockOf(date)}`;
}

/** Between two messages, when enough time went by to be worth saying. */
export function between(before, at) {
  const [then, now] = [new Date(before ?? 0), new Date(at)];
  return now - then < 3_600_000 && dayOf(then) === dayOf(now) ? "" : sayMoment(at);
}

export const length = (seconds) =>
  seconds < 60 ? `${Math.max(1, seconds)} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
