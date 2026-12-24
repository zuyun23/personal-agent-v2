/** Hearing from the server that something changed: here, on another device, or in the
 * background. */

import { today } from "./days.js";
import { wait } from "./server.js";

const MINUTE = 60_000;

/** `changed` is called when something did, and on every new connection, for what was missed
 * without one; `glance` once a minute while the page is hidden. A browser allows only a few
 * open connections to one server, so a hidden page has none. */
export function listen(changed, glance) {
  let source;
  let again;
  let soon;
  function open(tries = 0) {
    source?.close();
    clearTimeout(again);
    if (document.hidden) return;
    source = new EventSource("/api/updates");
    source.onopen = () => (tries = 0);
    source.addEventListener("changed", () => {
      // Several at once are one look.
      soon ??= setTimeout(() => {
        soon = null;
        changed();
      }, 150);
    });
    source.onerror = () => {
      source.close();
      again = setTimeout(() => {
        changed();
        open(tries + 1);
      }, wait(tries));
    };
  }
  document.addEventListener("visibilitychange", () => open());
  let day = today();
  setInterval(() => {
    if (document.hidden) glance();
    else if (day !== today()) changed(); // What was tomorrow is today.
    day = today();
  }, MINUTE);
  open();
}
