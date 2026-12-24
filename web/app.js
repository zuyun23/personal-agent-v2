import { link, markdown } from "./markdown.js";

const $ = (id) => document.getElementById(id);
const make = (name, className = "", ...children) => {
  const element = document.createElement(name);
  if (className) element.className = className;
  element.append(...children);
  return element;
};

const FAILURES = {
  model: "模型一直没有回应",
  refused: "模型没有接受这次请求",
  internal: "服务器出了错",
};
// Waits between tries to reach the server again, in seconds; the last one repeats.
const AGAIN = [1, 2, 4, 8, 15];
const wait = (tries) => AGAIN[Math.min(tries, AGAIN.length - 1)] * 1000;

// ---- Talking to the server ----

class Refused extends Error {
  constructor(status, detail) {
    super(typeof detail === "string" ? detail : "没有成功");
    this.status = status;
  }
}

// Whose page this is, once it is known. The tabs of a browser share one sign-in, and another
// account may have been signed in to in one of the others.
let account = null;

async function call(method, path, body) {
  const headers = {};
  if (body) headers["Content-Type"] = "application/json";
  if (account) headers["X-Account"] = account.id;
  const response = await fetch(`/api${path}`, { method, headers, body: body && JSON.stringify(body) });
  const answer = response.status === 204 ? null : await response.json().catch(() => ({}));
  if (response.ok) return answer;
  if (response.status === 401) {
    // Begin anew, as whoever is signed in now or as nobody. What waits in the outbox is kept;
    // half a sentence is not, it must not end up in front of someone else.
    if (account) location.reload();
    else askWho();
  }
  throw new Refused(response.status, answer?.detail);
}

// ---- The chat on screen ----

const rows = new Map(); // message id -> Row
let more = false;

/** One message on screen, and for a question also the work of answering it. */
class Row {
  constructor(message) {
    this.element = make("article", message.role);
    this.update(message);
  }

  update(message) {
    // Read again without a change: leave it, the user may have opened something in it.
    const now = JSON.stringify(message);
    if (now === this.shown) return;
    this.shown = now;
    this.message = message;
    if (message.role === "assistant") {
      this.element.replaceChildren(
        ...(message.title ? [make("p", "title", message.title)] : []),
        ...trail(message),
        make("div", "answer", markdown(message.text)),
        ...receipts(message),
      );
      return;
    }
    this.element.replaceChildren(
      ...pictures(message),
      ...(message.text ? [make("p", "said", message.text)] : []),
      ...receipts(message),
    );
    this.showWork();
  }

  showWork() {
    const { turn, unsent } = this.message;
    this.work?.remove();
    this.work = null;
    if (unsent) this.element.append((this.work = make("p", "unsent", unsent)));
    else if (turn.status === "failed") {
      const again = make("button", "quiet", "重试");
      again.type = "button";
      again.onclick = () => retry(this, again);
      const reason = FAILURES[turn.error] ?? FAILURES.internal;
      this.element.append((this.work = make("p", "problem", `没有完成：${reason}。`, again)));
    } else if (turn.status !== "done") {
      this.live ??= new Live(this);
      this.element.append((this.work = this.live.element));
    }
  }

  end() {
    this.live?.close();
    this.live = null;
  }
}

/** What was sent from the phone. A click opens it whole. */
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

/** The steps of a finished answer, folded into one line. */
function trail({ steps, seconds }) {
  if (!steps?.length) return [];
  const counts = new Map();
  for (const step of steps) if (step.ok) counts.set(step.verb, (counts.get(step.verb) ?? 0) + 1);
  const parts = [`用时 ${duration(seconds)}`];
  for (const [verb, n] of counts) parts.push(did(verb) + (n > 1 ? ` ${n} 次` : ""));
  const failed = steps.filter((step) => !step.ok).length;
  if (failed) parts.push(`${failed} 步没有成功`);
  const details = make("details", "trail", make("summary", "", parts.join(" · ")));
  details.append(make("ul", "steps", ...steps.map(stepLine)));
  return [details];
}

/** What was stored for the user, each with a way back. Written by the server, not the model. */
const receipts = ({ receipts: list }) =>
  list?.length ? [make("ul", "receipts", ...list.map(receiptLine))] : [];

function receiptLine(receipt) {
  const line = make("li", receipt.undone ? "undone" : "", make("span", "", receipt.text));
  if (receipt.undone) line.append(make("span", "note", "已撤销"));
  if (receipt.can_undo) {
    const button = make("button", "quiet", "撤销");
    button.type = "button";
    button.setAttribute("aria-label", `撤销：${receipt.text}`);
    button.onclick = () => undo(receipt, line, button);
    line.append(button);
  }
  return line;
}

async function undo(receipt, line, button) {
  button.disabled = true;
  try {
    Object.assign(receipt, await call("POST", `/changes/${receipt.id}/undo`));
    line.replaceWith(receiptLine(receipt));
  } catch (error) {
    button.disabled = false;
    line.querySelector(".problem")?.remove();
    line.append(make("span", "problem", error instanceof Refused ? error.message : "连不上服务器"));
  }
}

const did = (verb) => `${verb[0]}了${verb.slice(1)}`;
const duration = (seconds) => (seconds < 60 ? `${Math.max(1, seconds)} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`);

function stepLine(step) {
  const what = (step.ok ? did(step.verb) : step.verb) + (step.about ? `：${step.about}` : "");
  const line = make("li", step.ok ? "ok" : "failed", what);
  if (step.note) line.append(make("span", "note", `（${step.note}）`));
  if (step.links?.length) {
    const links = step.links.map(({ title, url }) => {
      const item = make("li");
      link(item, url).textContent = title;
      return item;
    });
    line.append(make("ul", "links", ...links));
  }
  return line;
}

/** An answer being worked on: what is happening now, the steps done, the text so far. */
class Live {
  constructor(row) {
    this.row = row;
    this.last = 0;
    this.tries = 0;
    this.text = "";
    const waiting = [...rows.values()].some((other) => other !== row && other.live);
    this.label = waiting ? "等前面的先答完" : "已收到";
    this.since = performance.now();
    this.dot = make("span", "dot");
    this.words = make("span");
    this.status = make("p", "status", this.dot, this.words);
    this.status.setAttribute("role", "status");
    this.steps = make("ul", "steps");
    this.answer = make("div", "answer");
    this.element = make("div", "live", this.status, this.steps, this.answer);
    this.clock = setInterval(() => this.tick(), 500);
    this.tick();
    this.open();
  }

  open() {
    const source = new EventSource(`/api/turns/${this.row.message.turn.id}/events?after=${this.last}`);
    this.source = source;
    const on = (kind, act) =>
      source.addEventListener(kind, (event) => {
        this.last = Number(event.lastEventId);
        this.tries = 0;
        this.lost = false;
        const following = nearEnd();
        act(JSON.parse(event.data));
        if (following) toEnd();
      });
    source.onopen = () => {
      this.lost = false;
      this.tick();
    };
    on("status", ({ label, age }) => {
      this.label = label;
      this.since = performance.now() - age;
      this.tick();
    });
    on("step", (step) => this.steps.append(stepLine(step)));
    on("text", ({ add }) => this.write(this.text + add));
    on("text_is", ({ text }) => this.write(text));
    on("done", ({ message }) => {
      this.row.message.turn.status = "done";
      this.row.end();
      this.row.showWork();
      show([message]);
    });
    on("failed", ({ error }) => {
      Object.assign(this.row.message.turn, { status: "failed", error });
      this.row.end();
      this.row.showWork();
    });
    source.onerror = () => {
      // The browser would try again by itself, but from the start and without saying so.
      source.close();
      if (this.closed) return;
      this.lost = true;
      this.tick();
      this.again = setTimeout(async () => {
        await call("GET", "/me").catch(() => {});
        if (!this.closed) this.open();
      }, wait(this.tries++));
    };
  }

  write(text) {
    this.text = text;
    this.answer.replaceChildren(markdown(text));
  }

  tick() {
    const seconds = Math.floor((performance.now() - this.since) / 1000);
    this.status.classList.toggle("lost", Boolean(this.lost));
    const words = this.lost ? "连接断开，正在重连" : this.label + (seconds >= 1 ? ` · ${duration(seconds)}` : "");
    if (this.words.textContent !== words) this.words.textContent = words;
  }

  close() {
    this.closed = true;
    this.source?.close();
    clearTimeout(this.again);
    clearInterval(this.clock);
  }
}

const later = (a, b) => a.place[0] - b.place[0] || a.place[1] - b.place[1];

/** Put messages on screen, each where it belongs in the chat. */
function show(messages) {
  for (const message of messages) {
    // A message sent from here is first shown under the name this page gave it.
    const waiting = message.client_id && rows.get(message.client_id);
    if (waiting) {
      rows.delete(message.client_id);
      rows.set(message.id, waiting);
    }
    const known = rows.get(message.id);
    if (known) {
      if (known.live && message.turn && ["queued", "running"].includes(message.turn.status)) continue;
      if (!message.turn || ["done", "failed"].includes(message.turn.status)) known.end();
      known.update(message);
    } else rows.set(message.id, new Row(message));
    place(rows.get(message.id));
  }
}

function place(row) {
  const after = [...rows.values()]
    .filter((other) => other !== row && other.element.isConnected && later(other.message, row.message) > 0)
    .sort((a, b) => later(a.message, b.message))[0];
  $("messages").insertBefore(row.element, after?.element ?? null);
}

// ---- Scrolling ----

const scroll = $("scroll");
const nearEnd = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
const toEnd = () => scroll.scrollTo({ top: scroll.scrollHeight });

let loading = false;
async function older() {
  if (loading || !more) return;
  loading = true;
  try {
    const first = [...rows.values()].map((row) => row.message).filter((m) => !m.unsent).sort(later)[0];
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
  $("to-end").hidden = nearEnd();
  if (scroll.scrollTop < 200) older();
});
$("to-end").onclick = toEnd;

// ---- Saying something ----

// What was written but has not reached the server, kept here so that closing the page does not
// lose it. Sending one twice is safe: the server knows it by its id.
const outbox = {
  key: "", // One for each account, so that nothing is said in someone else's name.
  read() {
    try {
      return JSON.parse(localStorage.getItem(this.key)) ?? [];
    } catch {
      return [];
    }
  },
  write(list) {
    localStorage.setItem(this.key, JSON.stringify(list));
  },
};

function showUnsent({ client_id, text }, unsent) {
  const message = { id: client_id, client_id, role: "user", text, unsent, place: [Infinity, 0] };
  const row = rows.get(client_id);
  if (row) row.update(message);
  else rows.set(client_id, new Row(message));
  if (!row) $("messages").append(rows.get(client_id).element);
}

let sending = false;
let resend;
async function sendAll(tries = 0) {
  if (sending) return;
  sending = true;
  clearTimeout(resend);
  try {
    for (let next; (next = outbox.read()[0]); ) {
      try {
        const message = await call("POST", "/messages", next);
        show([message]);
        toEnd();
      } catch (error) {
        if (error instanceof Refused && error.status !== 401 && error.status < 500) {
          showUnsent(next, `没有发出去：${error.message}`);
          rows.get(next.client_id).work.className = "problem";
        } else {
          for (const one of outbox.read()) showUnsent(one, "还没发出去，连上以后会自动发送");
          resend = setTimeout(() => sendAll(tries + 1), wait(tries));
          return;
        }
      }
      outbox.write(outbox.read().filter((one) => one.client_id !== next.client_id));
    }
  } finally {
    sending = false;
  }
}

function newId() {
  // crypto.randomUUID exists only on HTTPS and localhost.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, "$1-$2-$3-$4-$5");
}

async function retry(row, button) {
  button.disabled = true;
  try {
    row.message.turn = await call("POST", `/turns/${row.message.turn.id}/retry`);
    row.showWork();
  } catch {
    button.disabled = false;
    refresh();
  }
}

const text = $("text");
function fit() {
  text.style.height = "auto";
  text.style.height = `${text.scrollHeight}px`;
  $("send").disabled = !text.value.trim();
}
text.addEventListener("input", fit);
text.addEventListener("keydown", (event) => {
  // Enter also confirms a word in a Chinese keyboard; that one is not for us.
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    $("say").requestSubmit();
  }
});
$("say").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!text.value.trim()) return;
  const message = { client_id: newId(), text: text.value.trim() };
  outbox.write([...outbox.read(), message]);
  showUnsent(message, "正在发送");
  text.value = "";
  fit();
  toEnd();
  sendAll();
});

// ---- Coming in ----

/** The server says when something changed, here or on another device or in the background. Not
 * while the page is hidden: a browser allows only a few open connections to one server. */
const news = {
  open(tries = 0) {
    this.close();
    if (document.hidden || $("chat").hidden) return;
    const source = new EventSource("/api/updates");
    this.source = source;
    source.onopen = () => (tries = 0);
    source.addEventListener("changed", () => {
      // Several at once are one look.
      this.soon ??= setTimeout(() => {
        this.soon = null;
        refresh().catch(() => {});
      }, 150);
    });
    source.onerror = () => {
      source.close();
      this.again = setTimeout(() => {
        refresh().catch(() => {});
        this.open(tries + 1);
      }, wait(tries));
    };
  },
  close() {
    this.source?.close();
    clearTimeout(this.again);
  },
};

// ---- Reminders and other news ----

/** What the server tells unasked. A phone shows it as a notification; here it is a line on top
 * that stays until it is closed. */
const notices = {
  key: "", // One for each account.
  looking: Promise.resolve(),
  look() {
    // One look after the other, so that none of them shows what another one showed.
    this.looking = this.looking.then(() => this.read()).catch(() => {});
  },
  /** The number of the last one, and those not closed yet. The same for all tabs. */
  get state() {
    try {
      return JSON.parse(localStorage.getItem(this.key)) ?? { open: [] };
    } catch {
      return { open: [] };
    }
  },
  set state(state) {
    localStorage.setItem(this.key, JSON.stringify(state));
    this.show();
  },
  async read() {
    const { last } = this.state;
    const told = await call("GET", last === undefined ? "/notices" : `/notices?after=${last}`);
    // What a task wrote is on this page anyway. Another tab may have been here first.
    const known = new Set(this.state.open.map((notice) => notice.id));
    const fresh = told.notices.filter(({ id, kind }) => kind !== "chat" && !known.has(id));
    this.state = { last: told.last, open: [...this.state.open, ...fresh] };
    if (told.notices.length) await this.read();
  },
  show() {
    const lines = this.state.open.map(({ id, title, body }) => {
      const line = make("li", "", make("strong", "", title));
      if (body) line.append(make("span", "note", body));
      const close = make("button", "quiet", "知道了");
      close.type = "button";
      close.onclick = () => {
        const { last, open } = this.state;
        this.state = { last, open: open.filter((notice) => notice.id !== id) };
      };
      line.append(close);
      return line;
    });
    $("notices").replaceChildren(...lines);
  },
};

window.addEventListener("storage", ({ key }) => key === notices.key && notices.show());

async function refresh() {
  notices.look();
  const page = await call("GET", "/messages");
  // So much was said meanwhile that some of it is missing in between: start from the end again.
  if (page.more && !page.messages.some((message) => rows.has(message.id))) clear();
  const following = !rows.size || nearEnd();
  if (!rows.size) more = page.more;
  show(page.messages);
  if (following) toEnd();
}

function clear() {
  for (const row of rows.values()) row.end();
  rows.clear();
  $("messages").replaceChildren();
}

async function begin(tries = 0) {
  try {
    account ??= await call("GET", "/me");
    $("lost").hidden = $("door").hidden = true;
    outbox.key = `unsent ${account.id}`;
    notices.key = `notices ${account.id}`;
    notices.show();
    $("chat").hidden = false;
    await refresh();
    news.open();
    toEnd();
    // On a phone this would bring up the keyboard before anyone asked for it.
    if (matchMedia("(pointer: fine)").matches) text.focus();
    sendAll();
  } catch (error) {
    if (error.status === 401) return;
    // Until it is known who this is, nothing can be written down for later.
    $("lost").hidden = account !== null;
    setTimeout(() => begin(tries + 1), wait(tries));
  }
}

// ---- Signing in and up ----

let signingUp = false;

function askWho() {
  $("lost").hidden = true;
  if (!$("door").hidden) return;
  $("door").hidden = false;
  $("name").focus();
}

$("switch").onclick = () => {
  signingUp = !signingUp;
  $("enter-go").textContent = signingUp ? "注册" : "登录";
  $("other-way").textContent = signingUp ? "已经有账号？" : "还没有账号？";
  $("switch").textContent = signingUp ? "登录" : "注册";
  $("enter-hint").textContent = signingUp ? "密码至少 8 位。这里不留邮箱，忘了密码要到服务器上重设。" : "";
  $("password").autocomplete = signingUp ? "new-password" : "current-password";
  $("password").minLength = signingUp ? 8 : 0;
  $("enter-problem").textContent = "";
  $("name").focus();
};

$("enter").addEventListener("submit", async (event) => {
  event.preventDefault();
  await saying($("enter-problem"), $("enter-go"), async () => {
    const who = { name: $("name").value, password: $("password").value, device_name: browserName() };
    if (signingUp) who.timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    await call("POST", signingUp ? "/sign-up" : "/sign-in", who);
    // A browser fills in again what was in a form, but not a password.
    hide($("enter"));
    location.reload();
  });
});

/** Do it once however often it is clicked, and say it when it did not work. */
async function saying(problem, button, work) {
  problem.textContent = "";
  button.disabled = true;
  try {
    await work();
  } catch (error) {
    problem.textContent = error instanceof Refused ? error.message : "连不上服务器，没有成功";
  } finally {
    button.disabled = false;
  }
}

function reveal(button, shown) {
  button.previousElementSibling.type = shown ? "text" : "password";
  button.textContent = shown ? "隐藏" : "显示";
  button.setAttribute("aria-pressed", shown);
}
const secrets = (form) => form.querySelectorAll(".secret button");
const hide = (form) => secrets(form).forEach((button) => reveal(button, false));
for (const button of secrets(document)) {
  button.onclick = () => reveal(button, button.previousElementSibling.type === "password");
}

function browserName() {
  const agent = navigator.userAgent;
  const name = [["Edg/", "Edge"], ["Firefox/", "Firefox"], ["Chrome/", "Chrome"], ["Safari/", "Safari"]].find(([mark]) => agent.includes(mark));
  return `网页（${name?.[1] ?? "浏览器"}）`;
}

// ---- The account ----

const dialog = $("account");
const problem = $("account-problem");

$("open-account").onclick = () => {
  $("who").textContent = account.name;
  $("change").elements.username.value = account.name;
  dialog.showModal();
  saying(problem, $("open-account"), listDevices);
};
$("close-account").onclick = () => dialog.close();
dialog.addEventListener("close", () => {
  problem.textContent = "";
  $("code").hidden = true;
  $("change").hidden = true;
  $("change").reset();
  hide($("change"));
  $("open-change").hidden = false;
});

$("add-phone").onclick = () =>
  saying(problem, $("add-phone"), async () => {
    const { code, minutes } = await call("POST", "/pairing-code");
    $("code").replaceChildren(make("strong", "", code), `${minutes} 分钟内有效，只能用一次。再点一次会换一个。`);
    $("code").hidden = false;
  });

async function listDevices() {
  const devices = await call("GET", "/devices");
  $("devices").replaceChildren(
    ...devices.map(({ id, name, is_phone, last_seen_at, here }) => {
      const seen = new Date(last_seen_at).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short" });
      const line = make("li", "", make("span", "", is_phone ? `手机：${name}` : name));
      line.append(make("span", "note", here ? "正在用的这个" : `最近使用 ${seen}`));
      if (here) return line;
      const remove = make("button", "quiet", "移除");
      let sure = false;
      remove.onclick = ({ detail }) => {
        if (detail > 1) return; // The second half of a double click agrees to nothing.
        if (sure) {
          saying(problem, remove, async () => {
            await call("DELETE", `/devices/${id}`);
            await listDevices();
          });
        }
        sure = true;
        remove.textContent = "确定移除";
      };
      line.append(remove);
      return line;
    }),
  );
}

$("open-change").onclick = () => {
  $("open-change").hidden = true;
  $("change").hidden = false;
  $("current").focus();
};
$("change").addEventListener("submit", (event) => {
  event.preventDefault();
  saying(problem, event.submitter, async () => {
    await call("POST", "/password", { current: $("current").value, new: $("new").value });
    dialog.close();
  });
});

$("sign-out").onclick = () =>
  saying(problem, $("sign-out"), async () => {
    await call("POST", "/sign-out");
    location.reload();
  });
// Something may have been said on another device meanwhile.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("chat").hidden) refresh().catch(() => {});
  // Or someone has signed in, in another tab.
  if (!document.hidden && !$("door").hidden) begin();
  news.open();
});
window.addEventListener("online", () => sendAll());

begin();
