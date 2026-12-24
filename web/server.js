/** Talking to the server, and whose page this is. */

export class Refused extends Error {
  constructor(status, answer) {
    super(typeof answer?.detail === "string" ? answer.detail : "服务器出了错，没有成功");
    this.status = status;
    this.answer = answer;
  }
}

// Whose page this is, once it is known. The tabs of a browser share one sign-in, and another
// account may have been signed in to in one of the others.
let account = null;
let nobody = () => {};

export const whose = () => account;
export const belongsTo = (who) => (account = who);
/** What to do when nobody is signed in. */
export const whenNobody = (act) => (nobody = act);

const SECONDS = { any: 30, file: 120 };

/** `body` is a file, or anything else to be sent as JSON; `about` says more in headers. */
export async function call(method, path, body, about = {}) {
  const file = body instanceof Blob;
  const headers = { ...about };
  if (body) headers["Content-Type"] = file ? body.type || "application/octet-stream" : "application/json";
  if (account) headers["X-Account"] = account.id;
  const response = await fetch(`/api${path}`, {
    method,
    headers,
    body: file ? body : body && JSON.stringify(body),
    signal: AbortSignal.timeout(1000 * (file ? SECONDS.file : SECONDS.any)),
  });
  const answer = response.status === 204 ? null : await response.json().catch(() => ({}));
  if (response.ok) return answer;
  if (response.status === 401) {
    // Begin anew, as whoever is signed in now or as nobody. What waits in the outbox is kept;
    // half a sentence is not, it must not end up in front of someone else.
    if (account) location.reload();
    else nobody();
  }
  throw new Refused(response.status, answer);
}

/** Why something was not read, or not done. An answer that got lost looks the same from here
 * as a question that never arrived. */
export const whyNot = (error, lost = "没等到服务器回应，看看改了没有") =>
  error instanceof Refused ? error.message : lost;

// Waits between tries to reach the server again, in seconds; the last one repeats.
const AGAIN = [1, 2, 4, 8, 15];
export const wait = (tries) => AGAIN[Math.min(tries, AGAIN.length - 1)] * 1000;

/** Returns a function that asks for the work to be done: one at a time, once more when asked
 * meanwhile, and again after a pause when it failed. */
export function worker(work, failed = () => {}) {
  let asked = false;
  let running = false;
  let tries = 0;
  let timer;
  async function run() {
    running = true;
    while (asked) {
      asked = false;
      try {
        await work();
        tries = 0;
      } catch (error) {
        failed(error);
        timer = setTimeout(ask, wait(tries++));
        break;
      }
    }
    running = false;
  }
  function ask() {
    asked = true;
    clearTimeout(timer);
    if (!running) run();
  }
  return ask;
}

/** Do it once however often it is clicked, and say it when it did not work. */
export async function saying(problem, button, work) {
  problem.textContent = "";
  button.disabled = true;
  try {
    await work();
  } catch (error) {
    problem.textContent = whyNot(error, "连不上服务器，没有成功");
  } finally {
    button.disabled = false;
  }
}
