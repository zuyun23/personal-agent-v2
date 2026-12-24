/** The page as a whole: who it is for, what is in front, and when to look again. */

import "./account.js";
import * as chat from "./chat/chat.js";
import { askWho } from "./door.js";
import { $, reveal } from "./dom.js";
import { listen } from "./news.js";
import { Notices } from "./notices.js";
import { memory } from "./pages/memory.js";
import { money } from "./pages/money.js";
import { end, later, reminders } from "./pages/reminders.js";
import { belongsTo, call, wait, whenNobody, whose } from "./server.js";
import { close as closeSheet } from "./sheet.js";

let notices;
const PAGES = {
  reminders: reminders((ref) => notices.handled(ref)),
  money: money(),
  memory: memory(),
};
const NOTICES = {
  reminder: {
    at: "#reminders",
    acts: {
      完成: ({ id, ref }) => end(ref, "done", { notice: id }),
      一小时后再提醒: ({ id, ref }) => later(ref, { notice: id }),
    },
  },
  day: { at: "#memory", acts: {} },
};

// ---- What is in front ----

// As in style.css: the chat with a page beside it, or one of them at a time.
const wide = matchMedia("(min-width: 900px)");
let beside = "reminders";

/** The address says it after the #, so that going back and loading again work. */
function arrange() {
  const wanted = location.hash.slice(1);
  const some = Object.hasOwn(PAGES, wanted);
  if (some) beside = wanted;
  const page = some || wide.matches ? beside : null;
  chat.visible(wide.matches || !some);
  $("side").hidden = !page;
  for (const [name, one] of Object.entries(PAGES)) one.show(name === page);
  for (const tab of $("tabs").children) {
    if (tab.hash === `#${page ?? "chat"}`) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
}

window.addEventListener("hashchange", () => {
  if (!whose()) return;
  closeSheet();
  arrange();
});
wide.addEventListener("change", () => whose() && arrange());

// ---- Coming in ----

function changed() {
  chat.again();
  notices.look();
  for (const page of Object.values(PAGES)) page.again();
}

async function begin(tries = 0) {
  let account;
  try {
    account = await call("GET", "/me");
  } catch (error) {
    if (error.status === 401) return;
    // Until it is known who this is, nothing can be written down for later.
    $("lost").hidden = false;
    setTimeout(() => begin(tries + 1), wait(tries));
    return;
  }
  if (whose()) return;
  belongsTo(account);
  $("lost").hidden = $("door").hidden = true;
  $("app").hidden = false;
  notices = new Notices(account, NOTICES);
  notices.look();
  arrange();
  chat.begin(account);
  listen(changed, notices.look);
  // On a phone this would bring up the keyboard before anyone asked for it.
  if (matchMedia("(pointer: fine)").matches && !$("chat").hidden) $("text").focus();
}

whenNobody(() => {
  $("lost").hidden = true;
  askWho();
});
for (const button of document.querySelectorAll(".secret button")) {
  button.onclick = () => reveal(button, button.previousElementSibling.type === "password");
}
document.addEventListener("visibilitychange", () => {
  // Someone may have signed in, in another tab.
  if (!document.hidden && !$("door").hidden) begin();
});

begin();
