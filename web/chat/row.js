/** One message on screen, and for a question also the work of answering it. */

import { sayMoment } from "../days.js";
import { button, make } from "../dom.js";
import { receiptList } from "../receipts.js";
import { markdown } from "./markdown.js";
import { trail } from "./steps.js";

const FAILURES = {
  model: "模型一直没有回应",
  refused: "模型没有接受这次请求",
  internal: "服务器出了错",
};

const whyFailed = ({ error, until }) =>
  until ? `模型额度用完了，${sayMoment(until)} 恢复` : (FAILURES[error] ?? FAILURES.internal);

/** The same for the same content: a message kept by the database comes with its keys in another
 * order than one just made. */
const written = (message) =>
  JSON.stringify(message, (_, one) =>
    one?.constructor === Object ? Object.fromEntries(Object.entries(one).sort(([a], [b]) => (a < b ? -1 : 1))) : one,
  );

export class Row {
  /** What can be done from it: `answering`, `retry`, `edit` and `again`, each with the row. */
  constructor(message, acts) {
    this.acts = acts;
    this.element = make("article", message.role);
    this.update(message);
  }

  update(message) {
    // Read again without a change: leave it, the user may have opened something in it.
    const now = written(message);
    if (now === this.shown) return;
    this.shown = now;
    this.message = message;
    const receipts = message.receipts?.length ? [receiptList(message.receipts)] : [];
    if (message.role === "assistant") {
      this.element.replaceChildren(
        ...(message.title ? [make("p", "title", message.title)] : []),
        ...trail(message),
        make("div", "answer", markdown(message.text)),
        ...receipts,
      );
      return;
    }
    this.element.replaceChildren(
      ...pictures(message),
      ...(message.text ? [make("p", "said", message.text)] : []),
      ...receipts,
    );
    this.showWork();
  }

  /** Whatever comes of it is to be shown, also when it is the same as before. */
  retried(turn) {
    this.message.turn = turn;
    this.shown = null;
    this.showWork();
  }

  showWork() {
    this.work?.remove();
    this.work = this.workOf(this.message);
    if (this.work) this.element.append(this.work);
  }

  workOf({ turn, unsent, problem, text, pictures }) {
    if (problem) {
      const edit = button("改一改", "quiet", () => this.acts.edit(this));
      const again = button("再发一次", "quiet", () => this.acts.again(this));
      const left = text || pictures?.length; // Nothing, when it was a picture that is gone.
      return make("p", "problem", `没有发出去：${problem}`, edit, ...(left ? [again] : []));
    }
    if (unsent) return make("p", "unsent", unsent);
    if (turn.status === "failed") {
      const again = button("重试", "quiet", () => this.acts.retry(this, again));
      return make("p", "problem", `没有完成：${whyFailed(turn)}。`, again);
    }
    if (turn.status === "done") return null;
    this.live ??= this.acts.answering(this);
    return this.live.element;
  }

  end() {
    this.live?.close();
    this.live = null;
  }
}

/** A click opens it whole. */
function pictures({ pictures: list }) {
  if (!list?.length) return [];
  const links = list.map(({ id, width, height }) => {
    const image = make("img");
    Object.assign(image, { src: `/api/pictures/${id}`, width, height, loading: "lazy", alt: "发出的图片" });
    const open = make("a", "", image);
    Object.assign(open, { href: image.src, target: "_blank", rel: "noopener" });
    return open;
  });
  return [make("div", "pictures", ...links)];
}
