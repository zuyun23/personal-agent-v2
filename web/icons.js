/** The drawings: lines in the colour of the words around them, 24 by 24. */

const LINES = {
  money: "M17 8V5H6.5a2.25 2.25 0 0 0 0 4.5H20V19H6.5a2.25 2.25 0 0 1-2.25-2.25V7.25M16.25 14.25h.01",
  health: "M12 19.5S4.5 15 4.5 9.75A4 4 0 0 1 12 7.75a4 4 0 0 1 7.5 2C19.5 15 12 19.5 12 19.5Z",
  people:
    "M9 11.75a3.25 3.25 0 1 0 0-6.5 3.25 3.25 0 0 0 0 6.5M2.75 19c.5-3 3-5 6.25-5s5.75 2 6.25 5M15.5 5.5a3.25 3.25 0 0 1 0 6M17.5 14.5c2 .6 3.4 2.2 3.75 4.5",
  next: "m9.5 5.5 6.5 6.5-6.5 6.5",
  back: "m14.5 5.5-6.5 6.5 6.5 6.5",
};

export function icon(name) {
  const make = (tag) => document.createElementNS("http://www.w3.org/2000/svg", tag);
  const drawing = make("svg");
  drawing.setAttribute("viewBox", "0 0 24 24");
  drawing.setAttribute("aria-hidden", "true");
  const line = make("path");
  line.setAttribute("d", LINES[name]);
  drawing.append(line);
  return drawing;
}
