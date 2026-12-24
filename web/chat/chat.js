/** The one long chat: its messages in order, older ones when scrolled to, and new ones sent. */

import { between } from "../days.js";
import { $, make } from "../dom.js";
import { call, worker } from "../server.js";
import { compose, writeAgain } from "./compose.js";
import { Live } from "./live.js";
import { Outbox } from "./outbox.js";
import { Row } from "./row.js";

const rows = new Map(); // message id -> Row
const scroll = $("scroll");
let outbox;
let loaded = false;
let more = false; // whether there are older ones

/** Once it is known whose chat it is. */
export function begin(account) {
  outbox = new Outbox(account, { sent: (message) => following(() => show([message]), true), waits });
  compose((message) => {
    outbox.add(message);
    toEnd();
  });
  again();
  outbox.send();
  window.addEventListener("online", () => outbox.send());
}

/** Something may have been said, here or on another device or by itself. */
export const again = worker(async () => {
  const page = await call("GET", "/messages");
  // So much was said meanwhile that some of it is missing in between: start from the end again.
  const gap = page.more && !page.messages.some((message) => rows.has(message.id));
  const anew = !loaded || gap;
  following(() => {
    if (gap) clear();
    if (anew) more = page.more;
    loaded = true;
    show(page.messages);
    if (anew) outbox.show();
  }, !loaded);
});

// ---- Messages in their order ----

const later = (a, b) => a.place[0] - b.place[0] || a.place[1] - b.place[1];
const inOrder = () => [...rows.values()].sort((a, b) => later(a.message, b.message));

/** Put messages on screen, each where it belongs. */
function show(messages) {
  // Also when only the answer to it got lost.
  outbox.drop(messages.map((message) => message.client_id).filter(Boolean));
  for (const message of messages) {
    // A message sent from here is first shown under the name this page gave it.
    const waiting = message.client_id && rows.get(message.client_id);
    if (waiting) {
      rows.delete(message.client_id);
      rows.set(message.id, waiting);
    }
    const known = rows.get(message.id);
    if (known) {
      if (known.live && ["queued", "running"].includes(message.turn?.status)) continue;
      known.end();
      known.update(message);
    } else rows.set(message.id, new Row(message, acts));
  }
  arrange();
}

let arranged = "";
function arrange() {
  $("empty").hidden = !loaded || rows.size > 0;
  let before = null;
  const order = inOrder().map((row) => {
    const when = between(before, row.message.at);
    before = row.message.at;
    return [row, when];
  });
  const now = JSON.stringify(order.map(([{ message }, when]) => [message.id, when]));
  if (now === arranged) return;
  arranged = now;
  // Only what is not where it belongs is moved: moving takes the focus and folds nothing back.
  let next = $("messages").firstElementChild;
  for (const [row, when] of order) {
    if (when) {
      if (next?.className === "when") next.textContent = when;
      else next = $("messages").insertBefore(make("p", "when", when), next);
      next = next.nextElementSibling;
    }
    while (next?.className === "when") {
      const extra = next;
      next = next.nextElementSibling;
      extra.remove();
    }
    if (next === row.element) next = next.nextElementSibling;
    else $("messages").insertBefore(row.element, next);
  }
  while (next) {
    const extra = next;
    next = next.nextElementSibling;
    extra.remove();
  }
}

function clear() {
  for (const row of rows.values()) row.end();
  rows.clear();
  arrange();
}

function waits(message, unsent) {
  const { client_id, at = new Date().toISOString() } = message;
  const shown = { ...message, at, id: client_id, role: "user", unsent, place: [Infinity, 0] };
  const row = rows.get(client_id);
  if (row) row.update(shown);
  else rows.set(client_id, new Row(shown, acts));
  arrange();
}

const acts = {
  answering(row) {
    const busy = [...rows.values()].some((other) => other !== row && other.live);
    const over = (turn, messages) => {
      Object.assign(row.message.turn, turn);
      row.end();
      row.showWork();
      show(messages);
    };
    return new Live(row.message.turn.id, {
      label: busy ? "等前面的先答完" : "已收到",
      moving: following,
      done: (message) => over({ status: "done" }, [message]),
      failed: (error) => over({ status: "failed", error }, []),
    });
  },
  async retry(row, button) {
    button.disabled = true;
    try {
      row.retried(await call("POST", `/turns/${row.message.turn.id}/retry`));
    } catch {
      button.disabled = false;
      again();
    }
  },
  edit(row) {
    const { client_id } = row.message;
    const one = outbox.find(client_id); // Another tab may have dealt with it.
    if (one && !writeAgain(one)) return;
    outbox.drop([client_id]);
    rows.delete(client_id);
    arrange();
  },
  again: (row) => outbox.again(row.message.client_id),
};

// ---- Scrolling ----

// While another page is in front there is nothing to measure: what was true before still is.
let atEnd = true;
let top = 0;
const nearEnd = () => ($("chat").hidden ? atEnd : scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80);
const toEnd = () => scroll.scrollTo({ top: scroll.scrollHeight });

/** Who is at the end stays there while something changes; who reads further up is left alone. */
function following(act, always = false) {
  const stay = always || nearEnd();
  act();
  if (stay) toEnd();
}

/** Whether it is in front. */
export function visible(on) {
  if (on === !$("chat").hidden) return;
  if (!on) [atEnd, top] = [nearEnd(), scroll.scrollTop];
  $("chat").hidden = !on;
  if (on) scroll.scrollTo({ top: atEnd ? scroll.scrollHeight : top });
}

// Beside a page it is narrower than alone, and the same words take more room. The browser moves
// what is in sight then, and tells of that first as if someone had scrolled.
let width = 0;
new ResizeObserver(() => {
  if ($("chat").hidden) return;
  width = scroll.clientWidth;
  if (atEnd) toEnd();
}).observe(scroll);

let loading = false;
async function older() {
  if (loading || !more) return;
  loading = true;
  try {
    const first = inOrder().find((row) => !row.message.unsent && !row.message.problem).message;
    const page = await call("GET", `/messages?before=${first.place.join("-")}`);
    const height = scroll.scrollHeight;
    more = page.more;
    show(page.messages);
    scroll.scrollTop += scroll.scrollHeight - height;
  } catch {
    // Scrolling again asks again.
  } finally {
    loading = false;
  }
}

scroll.addEventListener("scroll", () => {
  if ($("chat").hidden) return;
  if (scroll.clientWidth === width) atEnd = nearEnd();
  $("to-end").hidden = atEnd;
  if (scroll.scrollTop < 200) older();
});
$("to-end").onclick = toEnd;
