/** An answer being worked on: what is happening now, the steps done, the text so far. */

import { length } from "../days.js";
import { make } from "../dom.js";
import { call, wait } from "../server.js";
import { markdown } from "./markdown.js";
import { stepLine } from "./steps.js";

export class Live {
  /** `moving` wraps what makes it longer, `done` gets the answer, `failed` the reason. */
  constructor(turn, { label, moving, done, failed }) {
    Object.assign(this, { turn, label, moving, done, failed });
    this.last = 0;
    this.tries = 0;
    this.text = "";
    this.since = performance.now();
    // The seconds are not for those who have it read to them: they would hear every one.
    this.words = make("span");
    this.words.setAttribute("role", "status");
    this.seconds = make("span");
    this.seconds.setAttribute("aria-hidden", "true");
    this.status = make("p", "status", make("span", "dot"), make("span", "", this.words, this.seconds));
    this.steps = make("ul", "steps");
    this.answer = make("div", "answer");
    this.element = make("div", "live", this.status, this.steps, this.answer);
    this.clock = setInterval(() => this.tick(), 500);
    this.tick();
    this.open();
  }

  open() {
    const source = new EventSource(`/api/turns/${this.turn}/events?after=${this.last}`);
    this.source = source;
    const on = (kind, act) =>
      source.addEventListener(kind, (event) => {
        this.last = Number(event.lastEventId);
        this.tries = 0;
        this.lost = false;
        this.moving(() => act(JSON.parse(event.data)));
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
    on("done", ({ message }) => this.done(message));
    on("failed", ({ error, until }) => this.failed({ error, until }));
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
    const words = this.lost ? "连接断开，正在重连" : this.label;
    if (this.words.textContent !== words) this.words.textContent = words;
    this.seconds.textContent = !this.lost && seconds >= 1 ? ` · ${length(seconds)}` : "";
  }

  close() {
    this.closed = true;
    this.source?.close();
    clearTimeout(this.again);
    clearInterval(this.clock);
  }
}
