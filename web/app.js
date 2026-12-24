/** The page as a whole: who it is for, what is in front, and when to look again. */

import "./account.js";
import * as chat from "./chat/chat.js";
import { suggest } from "./chat/compose.js";
import { askWho } from "./door.js";
import { $, face, make, reveal } from "./dom.js";
import { listen } from "./news.js";
import { Notices } from "./notices.js";
import { about } from "./pages/about.js";
import { book } from "./pages/book.js";
import { memory } from "./pages/memory.js";
import { money } from "./pages/money.js";
import { people } from "./pages/people.js";
import { plans } from "./pages/planned.js";
import { end, later } from "./pages/reminded.js";
import { reminders } from "./pages/reminders.js";
import { topic } from "./pages/topic.js";
import { receiptList } from "./receipts.js";
import { belongsTo, call, wait, whenNobody, whose } from "./server.js";
import { close as closeSheet } from "./sheet.js";

let notices;
const entries = book(ask);
const handled = (ref) => notices.handled(ref);
// By their name in the address. All but the reminders belong to 关于我.
const PAGES = {
  reminders: reminders(handled, ask),
  about: about(ask, (key, receipt) => {
    PAGES.topic.other();
    location.hash = `#topic/${key}`;
    arrange();
    PAGES.topic.tell(receiptList([receipt]));
  }),
  money: money(
    ask,
    (month, category) => {
      entries.go(month, category);
      location.hash = "#book";
    },
    handled,
  ),
  book: entries,
  people: people(ask),
  topic: topic(ask, handled),
  plans: plans(ask),
  memory: memory(ask),
};
const NOTICES = {
  reminder: {
    at: "#reminders",
    acts: {
      完成: ({ id, ref }) => end(ref, "done", { notice: id }),
      一小时后再提醒: ({ id, ref }) => later(ref, { notice: id }),
    },
  },
  day: { at: "#people", acts: {} },
};

// ---- What is in front ----

// As in style.css: where there is room, the chat stays beside a page.
const roomy = matchMedia("(min-width: 1200px)");

/** The address says it after the #, so that going back and loading again work. */
function arrange() {
  const [wanted, which] = location.hash.slice(1).split("/");
  const page = Object.hasOwn(PAGES, wanted) ? wanted : null;
  chat.visible(!page || roomy.matches);
  // Hidden last and shown first: a page that is not laid out does not know how far it was read.
  if (page) $("side").hidden = false;
  for (const [name, one] of Object.entries(PAGES)) one.show(name === page, which);
  $("side").hidden = !page;
  const tab = page && page !== "reminders" ? "about" : (page ?? "chat");
  for (const link of $("tabs").children) {
    if (link.hash === `#${tab}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  return PAGES[page];
}

// On a phone this would bring up the keyboard before anyone asked for it.
const write = () => matchMedia("(pointer: fine)").matches && $("text").focus();

window.addEventListener("hashchange", () => {
  if (!whose()) return;
  closeSheet();
  const page = arrange();
  if (page) page.focus();
  else write();
});
roomy.addEventListener("change", () => whose() && arrange());

/** Words to begin with, in the message box. */
function ask(words) {
  if ($("chat").hidden) {
    location.hash = "#chat";
    arrange();
  }
  suggest(words);
}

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
  $("open-account").replaceChildren(face(account.name), make("span", "words", account.name));
  $("open-account").setAttribute("aria-label", `账号：${account.name}`);
  notices = new Notices(account, NOTICES);
  notices.look();
  const page = arrange();
  chat.begin(account);
  listen(changed, notices.look);
  if (!page) write();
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
