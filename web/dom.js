/** Making and finding what is on screen. Knows nothing of the server. */

export const $ = (id) => document.getElementById(id);

export function make(name, className = "", ...children) {
  const element = document.createElement(name);
  if (className) element.className = className;
  element.append(...children);
  return element;
}

export function button(text, className, act) {
  const element = make("button", className, text);
  element.type = "button";
  element.onclick = act;
  return element;
}

/** For what cannot be meant twice: the second half of a double click agrees to nothing. What it
 * hits may only just have come to lie under the mouse. */
export const single = (act) => (event) => event.detail > 1 || act(event);

/** Somebody's name begins with it. Drawn, not written: it would be read out before the name. */
export function face(name) {
  const face = make("span", "face");
  face.dataset.first = [...name][0];
  return face;
}

/** One of a few, all in sight. */
export function choice(title, name, options, chosen) {
  const all = options.map(([value, words]) => {
    const input = Object.assign(make("input"), { type: "radio", name, value, checked: value === chosen });
    return make("label", "", input, make("span", "", words));
  });
  return make("fieldset", "", make("legend", "", title), ...all);
}

export function newId() {
  // crypto.randomUUID exists only on HTTPS and localhost.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, "$1-$2-$3-$4-$5");
}

/** What was typed as a password, readable or not. */
export function reveal(button, shown) {
  button.previousElementSibling.type = shown ? "text" : "password";
  button.textContent = shown ? "隐藏" : "显示";
  button.setAttribute("aria-pressed", shown);
}

export const hideSecrets = (form) => form.querySelectorAll(".secret button").forEach((one) => reveal(one, false));
