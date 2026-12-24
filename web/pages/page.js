/** What every page beside the chat does: it shows what the server has, reads it again when
 * something changed, and makes changes that leave a receipt. What was read stays on screen
 * while the server is away. */

import { today } from "../days.js";
import { $, button, make } from "../dom.js";
import { icon } from "../icons.js";
import { receiptList } from "../receipts.js";
import { whyNot, worker } from "../server.js";
import { open } from "../sheet.js";

export class Page {
  /** `read` gets it from the server, `draw` makes the elements of it. Both `title` and `draw`
   * may need to know `which`: what stands behind the name in the address, "health" in
   * #topic/health. `under` is for a page that belongs to 关于我 and leads back there. `tabs` are
   * the names and addresses of the pages that make up one side of it, this one among them. */
  constructor(id, { title, under = false, tabs = [], read, draw }) {
    this.name = make("h1", "", typeof title === "string" ? title : "");
    this.name.tabIndex = -1;
    const head = make("div", "head", this.name);
    if (under) {
      const back = make("a", "back", icon("back"), "关于我");
      back.href = "#about";
      head.prepend(back);
    }
    this.tabs = tabs.map(([words, at]) => Object.assign(make("a", "", words), { href: at }));
    // Where they all have the same heading, it is the tab that says which page this is.
    this.tab = this.tabs.find(({ hash }) => hash === `#${id}`);
    if (this.tab) {
      this.tab.setAttribute("aria-current", "page");
      const bar = make("nav", "sides", ...this.tabs);
      bar.setAttribute("aria-label", title);
      head.append(bar);
    }
    this.problem = make("p", "note");
    this.body = make("div", "body", make("p", "waiting", "正在读…"));
    this.content = make("div", "content", make("div", "column", head, this.problem, this.body));
    this.said = make("div", "told");
    this.said.setAttribute("role", "status");
    // What was done is said below the list: above it, every line would move under the mouse.
    this.element = make("section", "", this.content, this.said);
    this.element.id = id;
    this.element.hidden = true;
    $("side").append(this.element);
    Object.assign(this, { title, under, read, draw });
    this.subject = 0;
    this.top = 0;
    this.visible = false;
    this.stale = true;
    // Whether what is shown is what the server has now, as far as this page has heard.
    this.sure = false;
    this.look = worker(
      () => this.once(),
      (error) => (this.problem.textContent = whyNot(error, "连不上服务器，正在重试")),
    );
  }

  show(on, which) {
    // Going back finds the page where it was; going in begins at the top.
    const stays = !this.under || this.tabs.some(({ hash }) => location.hash.split("/")[0] === hash);
    if (!on && !stays) this.top = 0;
    else if (!on && this.visible) this.top = this.content.scrollTop;
    const enters = on && !this.visible;
    this.visible = on;
    this.element.hidden = !on;
    if (!on) return this.tell();
    if (which !== this.which) this.drawn = null;
    this.which = which;
    this.element.dataset.which = which ?? "";
    this.redraw();
    if (enters) this.content.scrollTop = this.top;
    if (this.stale) this.look();
  }

  /** For those who hear the page: where they are now. It may not be known yet what it is called. */
  focus() {
    this.unsaid = !this.name.textContent;
    if (!this.unsaid) (this.tab ?? this.name).focus({ preventScroll: true });
  }

  /** What is shown may be old. Read when it is seen, not before. */
  again() {
    this.stale = true;
    this.sure = false;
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
      this.sure = !this.stale;
      this.problem.textContent = "";
      this.redraw();
    } catch (error) {
      this.stale = true;
      throw error;
    }
  }

  /** Only when it would look different: today is another day tomorrow. `anyway`: the page has
   * changed its mind about what to show of it. */
  redraw(anyway = false) {
    if (this.value === undefined) return;
    const now = JSON.stringify([this.value, this.which, today()]);
    if (now === this.drawn && !anyway) return;
    this.drawn = now;
    const places = () => [...this.body.querySelectorAll("button, a, input")];
    const called = (place) => place?.getAttribute("aria-label") ?? place?.textContent;
    const before = places();
    const at = before.indexOf(document.activeElement);
    const elsewhere = this.which !== this.shown;
    this.shown = this.which;
    if (typeof this.title === "function") this.name.textContent = this.title(this.value, this.which);
    this.body.replaceChildren(...this.draw(this.value, this.which).filter(Boolean));
    if (this.unsaid && this.visible && document.activeElement === document.body) this.focus();
    if (at < 0) return;
    // Who works with the keyboard goes on where they were: at the same button of another month,
    // or, when what they were at has gone, at what took its place.
    const after = places();
    const next = after[Math.min(at, after.length - 1)];
    const same = [next, ...after].find((place) => called(place) === called(before[at]));
    (same ?? (elsewhere ? null : next) ?? this.name).focus({ preventScroll: true });
  }

  /** `work` changes something on the server and returns its answer. `done`, or what the answer
   * says itself, says so where the change leaves no receipt. */
  async change(work, done) {
    try {
      const { receipt, said = done } = await work();
      this.tell(receipt ? receiptList([receipt]) : said && make("span", "", ...[said].flat()));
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

/** Nothing there yet: how it comes to be there. `examples` are put into the message box when
 * they are clicked, for `ask` to finish and send. */
export function nothing(words, more, examples = [], ask) {
  const chips = examples.map((one) => button(one, "example", () => ask(one)));
  return make("div", "nothing", words, make("span", "note", more), ...(chips.length ? [make("div", "examples", ...chips)] : []));
}

/** What 关于我 shows of one side of the user's life, in its colour and with its sign. All of it
 * leads to its page. */
export function area(tone, sign, name, at, ...content) {
  const link = make("a", "", sign, name);
  link.href = at;
  return make("li", `area ${tone}`, make("h2", "", link, icon("next")), ...content.filter(Boolean));
}
