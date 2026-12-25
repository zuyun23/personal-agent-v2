/** One thing opened to be looked at or changed, on top of the page it is on. */

import { $, button, make } from "./dom.js";
import { whyNot } from "./server.js";

const dialog = $("sheet");
let from;

/** `contentOf` gets `act`, to make a button or a form of it do something: meanwhile nothing else
 * in it can be touched, then it closes, and stays open with the reason when it did not work.
 * `busy` is said while it lasts, when it lasts. What is done may open the next one in its place.
 * `late` gets the reason when the user has closed it by then. */
export function open(title, contentOf, late) {
  const problem = make("p", "problem");
  problem.setAttribute("role", "alert");
  const doing = make("p", "note");
  doing.setAttribute("role", "status");
  const content = make("div");
  const act = (work, busy = "") => async (event) => {
    event.preventDefault();
    // The second half of the double click that opened it.
    if (event.detail > 1) return;
    const at = document.activeElement;
    problem.textContent = "";
    doing.textContent = busy;
    content.inert = true;
    try {
      await work();
      // By now it may be another one.
      if (content.isConnected) dialog.close();
    } catch (error) {
      if (!content.isConnected) return late(error);
      problem.textContent = whyNot(error);
      doing.textContent = "";
      content.inert = false;
      at.focus();
    }
  };
  content.append(...contentOf(act));
  const name = make("strong", "", title);
  name.id = "sheet-name";
  const shut = button("关闭", "quiet", close);
  dialog.replaceChildren(make("header", "", name, shut), content, doing, problem);
  if (dialog.open) return shut.focus();
  from = document.activeElement;
  dialog.showModal();
}

export const close = () => dialog.close();

dialog.addEventListener("close", () => {
  // It is told a moment later. Opened again by then, what is in it is new.
  if (dialog.open) return;
  dialog.replaceChildren();
  // The line it was opened from may be gone.
  if (!from?.isConnected) $("side").focus();
});

/** Beside it is out. But only when the press began there: marking words may end outside. */
for (const one of document.querySelectorAll("dialog")) {
  let outside = false;
  one.addEventListener("pointerdown", (event) => (outside = event.target === one));
  one.addEventListener("click", (event) => {
    if (outside && event.target === one && event.detail < 2) one.close();
  });
}
