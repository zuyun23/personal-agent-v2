/** What was stored for the user, each with a way back. Written by the server, not the model. */

import { button, make } from "./dom.js";
import { call, whyNot } from "./server.js";

export function receiptLine(receipt) {
  const line = make("li", receipt.undone ? "undone" : "", make("span", "", receipt.text));
  if (receipt.undone) line.append(make("span", "note", "已撤销"));
  if (receipt.can_undo) {
    const back = button("撤销", "quiet", () => undo(receipt, line, back));
    back.setAttribute("aria-label", `撤销：${receipt.text}`);
    line.append(back);
  }
  return line;
}

export const receiptList = (receipts) => make("ul", "receipts", ...receipts.map(receiptLine));

async function undo(receipt, line, back) {
  back.disabled = true;
  try {
    Object.assign(receipt, await call("POST", `/changes/${receipt.id}/undo`));
    line.replaceWith(receiptLine(receipt));
  } catch (error) {
    back.disabled = false;
    line.querySelector(".problem")?.remove();
    line.append(make("span", "problem", whyNot(error, "连不上服务器")));
  }
}
