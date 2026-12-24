/** What every page beside the chat does: it shows what the server has, reads it again when
 * something changed, and makes changes that leave a receipt. What was read stays on screen
 * while the server is away. */

import { today } from "../days.js";
import { $, button, make } from "../dom.js";
import { receiptList } from "../receipts.js";
import { whyNot, worker } from "../server.js";
import { open } from "../sheet.js";

export class Page {
  /** `read` gets it from the server, `draw` makes the elements of it. */
  constructor(id, { read, draw }) {
    this.element = $(id);
    this.element.tabIndex = -1;
    this.said = make("div", "told");
    this.said.setAttribute("role", "status");
    this.problem = make("p", "note");
    this.content = make("div", "content", make("p", "nothing", "正在读…"));
    // What was done is said below the list: above it, every line would move under the mouse.
    this.element.append(this.problem, this.content, this.said);
    Object.assign(this, { read, draw });
    this.subject = 0;
    this.visible = false;
    this.stale = true;
    this.look = worker(
      () => this.once(),
      (error) => (this.problem.textContent = whyNot(error, "连不上服务器，正在重试")),
    );
  }

  show(on) {
    this.visible = on;
    this.element.hidden = !on;
    if (!on) this.tell();
    if (on && this.stale) this.look();
    else if (on) this.redraw();
  }

  /** What is shown may be old. Read when it is seen, not before. */
  again() {
    this.stale = true;
    if (this.visible) this.look();
  }

  /** Something else is to be shown: what is just being read does not belong to it. */
  other() {
    this.subject += 1;
    this.again();
  }

  async once() {
    const about = this.subject;
    this.stale = false;
    try {
      const value = await this.read();
      if (about !== this.subject) return;
      this.value = value;
      this.problem.textContent = "";
      this.redraw();
    } catch (error) {
      this.stale = true;
      throw error;
    }
  }

  /** Only when it would look different: today is another day tomorrow. */
  redraw() {
    if (this.value === undefined) return;
    const now = JSON.stringify([this.value, today()]);
    if (now === this.drawn) return;
    this.drawn = now;
    const buttons = () => [...this.content.querySelectorAll("button")];
    const at = buttons().indexOf(document.activeElement);
    this.content.replaceChildren(...this.draw(this.value));
    // Who works with the keyboard goes on where they were.
    if (at >= 0) (buttons()[Math.min(at, buttons().length - 1)] ?? this.element).focus({ preventScroll: true });
  }

  /** `work` changes something on the server and returns its answer. */
  async change(work) {
    try {
      const { receipt } = await work();
      this.tell(receipt && receiptList([receipt]));
    } finally {
      // Also when it went wrong: what was on screen may have been old, or the answer got lost.
      // And also when nothing is different in the end: the lines may have been touched.
      this.drawn = null;
      this.again();
    }
  }

  /** One of its things, on top of it. */
  open(title, contentOf) {
    open(title, contentOf, (error) => this.sorry(error));
  }

  sorry(error) {
    this.tell(make("p", "problem", whyNot(error)));
  }

  tell(what) {
    const close = () => button("知道了", "quiet", () => this.tell());
    this.said.replaceChildren(...(what ? [what, close()] : []));
  }
}

/** One line of a list: opens something, and may have more beside its words. */
export function line(act, words, more, end, { before = [], faint = false } = {}) {
  const both = make("span", "both", make("span", faint ? "faint" : "", words));
  if (more) both.append(make("span", "note", more));
  const open = button("", "open", act);
  open.append(both);
  if (end) open.append(typeof end === "string" ? make("span", "end", end) : end);
  return make("li", "", ...before, open);
}

export const part = (title, lines) => make("section", "", make("h2", "", title), make("ul", "lines", ...lines));

export const nothing = (words, more) => [make("p", "nothing", words, make("span", "note", more))];
