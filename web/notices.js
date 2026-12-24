/** What the server tells unasked. A phone shows it as a notification; here it is a line on top
 * that stays until it is dealt with or closed. */

import { $, button, make, single } from "./dom.js";
import { receiptList } from "./receipts.js";
import { call, Refused, whyNot, worker } from "./server.js";

const NAME = document.title;

export class Notices {
  /** `kinds` says of each kind which page it is about, `at`, and what can be done right away:
   * `acts`, by what they are called, each gets the notice and returns the server's answer. */
  constructor(account, kinds) {
    this.kinds = kinds;
    this.key = `notices ${account.id}`;
    this.unseen = 0;
    this.all = false;
    this.about = new Map(); // By number: what is being done with it, or why that went wrong.
    window.addEventListener("storage", ({ key }) => key === this.key && this.show());
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) this.unseen = 0;
      this.count();
    });
    this.look = worker(() => this.read());
    this.show();
  }

  /** The number of the last one, and those not closed yet. The same for all tabs. */
  get state() {
    try {
      return JSON.parse(localStorage.getItem(this.key)) ?? { open: [] };
    } catch {
      return { open: [] };
    }
  }

  set state(state) {
    localStorage.setItem(this.key, JSON.stringify(state));
    this.show();
  }

  async read() {
    const { last } = this.state;
    const told = await call("GET", last === undefined ? "/notices" : `/notices?after=${last}`);
    // Another tab may have been here first, and what it showed may be closed already.
    const { open, last: now = -1 } = this.state;
    const fresh = told.notices.filter(({ id }) => id > now);
    const lines = fresh.filter(({ kind }) => this.kinds[kind]);
    // What a task wrote is in the chat. Only who is elsewhere has to be told.
    if (document.hidden) this.unseen += fresh.length - lines.length;
    // Told once more: the earlier line can do nothing any more.
    const again = new Set(lines.map(({ ref }) => ref).filter(Boolean));
    this.state = { last: Math.max(now, told.last), open: [...open.filter(({ ref }) => !again.has(ref)), ...lines] };
    if (told.notices.length) await this.read();
  }

  /** Whatever it is about was dealt with elsewhere on this page. */
  handled(ref) {
    this.close((notice) => notice.ref === ref);
  }

  close(which) {
    const { last, open } = this.state;
    this.state = { last, open: open.filter((notice) => !which(notice)) };
  }

  show() {
    const { open } = this.state;
    // Only when it is different: a button may have the focus, and changes are read out.
    const now = JSON.stringify([open, this.all, [...this.about]]);
    if (now === this.shown) return;
    this.shown = now;
    // The newest is what it is about now; the others must not push away the chat.
    const newest = [...open].reverse();
    const lines = (this.all ? newest : newest.slice(0, 1)).map((notice) => this.line(notice));
    if (this.said) {
      const close = make("span", "acts", button("知道了", "quiet", () => this.tell(null)));
      lines.unshift(make("li", "", this.said, close));
    }
    if (open.length > 1) {
      const more = button(this.all ? "收起" : `还有 ${open.length - 1} 条`, "quiet", () => {
        this.all = !this.all;
        this.show();
      });
      lines.at(-1).lastChild.prepend(more);
    }
    $("notices").replaceChildren(...lines);
    this.count();
  }

  count() {
    const all = this.state.open.length + this.unseen;
    document.title = all ? `(${all}) ${NAME}` : NAME;
  }

  /** What came of a button, in the place of its line. */
  tell(said) {
    this.said = said;
    this.shown = null;
    this.show();
  }

  line(notice) {
    const { id, kind, title, body } = notice;
    const { at, acts } = this.kinds[kind];
    const name = make("a", "", title);
    name.href = at;
    const buttons = Object.entries(acts).map(([words, act]) =>
      button(words, "quiet", single(() => this.act(notice, act))),
    );
    buttons.push(button("知道了", "quiet", single(() => this.close((one) => one.id === id))));
    const words = make("span", "words", name, ...(body ? [make("span", "note", body)] : []));
    const line = make("li", "", words, make("span", "acts", ...buttons));
    const { busy = false, problem } = this.about.get(id) ?? {};
    line.inert = busy;
    if (problem) line.append(make("span", "problem", problem));
    return line;
  }

  async act(notice, act) {
    const { id } = notice;
    const now = (about) => {
      this.about.set(id, about);
      this.show();
    };
    now({ busy: true });
    try {
      const { receipt } = await act(notice);
      this.said = receipt && receiptList([receipt]);
    } catch (error) {
      const problem = whyNot(error, "没等到服务器回应，可以再点一次");
      if (!(error instanceof Refused) || error.status >= 500) return now({ problem });
      this.said = make("span", "problem", problem);
    }
    this.about.delete(id);
    this.shown = null;
    this.close((one) => one.id === id);
  }
}
