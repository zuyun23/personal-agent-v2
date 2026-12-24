/** What was written but has not reached the server, kept here so that closing the page does not
 * lose it. Sending one twice is safe: the server knows it by its id. One the server refused
 * waits with its `problem` for the user, and holds up no other. */

import { call, Refused, wait, whyNot } from "../server.js";

const MOST_TRIES = 4;

export class Outbox {
  /** `sent` gets the message as the server has it, `waits` one with what to say about it. */
  constructor(account, { sent, waits }) {
    // One for each account, so that nothing is said in someone else's name.
    this.key = `unsent ${account.id}`;
    Object.assign(this, { sent, waits });
    this.broken = new Map();
  }

  read() {
    try {
      return JSON.parse(localStorage.getItem(this.key)) ?? [];
    } catch {
      return [];
    }
  }

  write(list) {
    localStorage.setItem(this.key, JSON.stringify(list));
  }

  add(message) {
    this.write([...this.read(), message]);
    this.waits(message, "正在发送");
    this.send();
  }

  find(id) {
    return this.read().find((one) => one.client_id === id);
  }

  /** The server has these, or they are written anew. */
  drop(ids) {
    const all = this.read();
    const left = all.filter((one) => !ids.includes(one.client_id));
    if (left.length < all.length) this.write(left);
  }

  again(id) {
    this.broken.delete(id);
    this.write(this.read().map((one) => (one.client_id === id ? { ...one, problem: undefined } : one)));
    const one = this.find(id);
    if (one) this.waits(one, "正在发送");
    this.send();
  }

  show() {
    for (const one of this.read()) this.waits(one, "还没发出去，连上以后会自动发送");
  }

  async send(tries = 0) {
    if (this.sending) return;
    this.sending = true;
    clearTimeout(this.later);
    try {
      for (let next; (next = this.read().find((one) => !one.problem)); ) await this.deliver(next);
    } catch {
      this.show();
      this.later = setTimeout(() => this.send(tries + 1), wait(tries));
    } finally {
      this.sending = false;
    }
  }

  async deliver({ client_id, text, pictures = [] }) {
    try {
      const ids = pictures.map(({ id }) => id);
      const message = await call("POST", "/messages", { client_id, text, pictures: ids });
      // In this order: seen twice for a moment is better than not at all.
      this.sent(message);
      this.drop([client_id]);
    } catch (error) {
      if (!(error instanceof Refused) || error.status === 401) throw error;
      if (error.status >= 500) {
        const times = (this.broken.get(client_id) ?? 0) + 1;
        this.broken.set(client_id, times);
        if (times < MOST_TRIES) throw error;
        // The server breaks over this one, unless nothing works; then it just waits.
        await call("GET", "/messages?limit=1");
      }
      this.setAside(client_id, error);
    }
  }

  setAside(id, error) {
    // It waited so long that the server has let go of the pictures.
    const missing = error.answer?.missing;
    const problem = missing ? "图片放太久，已经清掉了，要重新选" : whyNot(error);
    const without = (pictures) => pictures?.filter((picture) => !missing?.includes(picture.id));
    this.write(
      this.read().map((one) => (one.client_id === id ? { ...one, pictures: without(one.pictures), problem } : one)),
    );
    const one = this.find(id);
    if (one) this.waits(one);
  }
}
