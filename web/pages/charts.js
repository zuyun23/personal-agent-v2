/** The two pictures of money. Drawn by hand: what a bar is as high as, the style sheet cannot
 * know, and everything else it does. */

import { button, make } from "../dom.js";

/** Up to where it goes, and what stands beside the two lines across it. */
function scale(most) {
  const half = Math.max(most, 100) / 2;
  const ten = 10 ** Math.floor(Math.log10(half));
  const step = ten * [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((one) => one * ten >= half);
  const lines = [step, 2 * step].map((cents) => {
    const line = make("span", "across", make("span", "", short(cents)));
    line.style.bottom = `${(50 * cents) / step}%`;
    return line;
  });
  return { top: 2 * step, lines };
}

/** 500, 5,000, 1.5万: for the eye, not for the books. */
function short(cents) {
  const yuan = cents / 100;
  return yuan >= 10_000 ? `${Number((yuan / 10_000).toFixed(2))}万` : yuan.toLocaleString("en-US");
}

const share = (value, top) => `${(100 * Math.max(0, value)) / top}%`;

// So many of the months are shown where there is little room: the style sheet hides the others.
const FEW = 6;

/** What was spent and earned, month by month. `months` have a `name`, `words` for those who
 * hear it, and may be `pale`. One of them is `chosen`, and `pick` hears of another. */
export function columns(months, chosen, pick) {
  // What cannot be seen must not make the rest small.
  const [all_, few] = [months, months.slice(-FEW)].map((some) => scale(Math.max(...some.flatMap(({ spent, earned }) => [spent, earned]))));
  const all = months.map(({ month, name, words, spent, earned, entries, pale }) => {
    const rods = [["spent", spent], ["earned", earned]].map(([kind, cents]) => {
      const rod = make("span", `rod ${kind}`);
      rod.style.setProperty("--of-all", share(cents, all_.top));
      rod.style.setProperty("--of-few", share(cents, few.top));
      return rod;
    });
    const one = button("", pale ? "pillar pale" : "pillar", () => pick(month));
    one.append(make("span", "rods", ...(entries ? rods : ["–"])), make("span", "note", name));
    one.setAttribute("aria-label", words);
    one.setAttribute("aria-pressed", month === chosen);
    return one;
  });
  const grids = [make("div", "grid of-all", ...all_.lines), make("div", "grid of-few", ...few.lines)];
  return make("div", "chart months-chart", ...grids, make("div", "columns", ...all));
}

const SVG = "http://www.w3.org/2000/svg";

/** How two sums grew from day to day: `line`, up to where it is known, and `before`, all of
 * another month. `say` puts a day of it into words, for the eye and for the ear, and is asked
 * again as somebody goes along it. */
export function course({ line, before, days }, day, say) {
  const last = Math.max(days, before?.length ?? 0);
  const { top, lines } = scale(Math.max(...line, ...(before ?? [])));
  const across = (n) => (100 * (n - 1)) / (last - 1);
  const drawing = document.createElementNS(SVG, "svg");
  drawing.setAttribute("viewBox", "0 0 100 100");
  drawing.setAttribute("preserveAspectRatio", "none");
  drawing.setAttribute("aria-hidden", "true");
  for (const [kind, sums] of [["before", before], ["now", line]]) {
    if (!sums) continue;
    const path = document.createElementNS(SVG, "polyline");
    path.setAttribute("class", kind);
    path.setAttribute("points", sums.map((cents, n) => `${across(n + 1)},${100 - (100 * Math.max(0, cents)) / top}`).join(" "));
    drawing.append(path);
  }
  const mark = make("span", "mark");
  const dots = [before && ["before", before], ["now", line]].filter(Boolean).map(([kind, sums]) => ({ dot: make("span", `dot ${kind}`), sums }));
  const input = Object.assign(make("input"), { type: "range", min: 1, max: last, value: day });
  input.setAttribute("aria-label", "看到哪一天");
  const words = make("p", "readout");
  const show = () => {
    // Nobody can go where neither of them goes yet.
    const at = Math.min(Number(input.value), Math.max(line.length, before?.length ?? 0));
    input.value = at;
    mark.style.left = `${across(at)}%`;
    for (const { dot, sums } of dots) {
      dot.hidden = at > sums.length;
      dot.style.left = `${across(at)}%`;
      dot.style.bottom = share(sums[at - 1] ?? 0, top);
    }
    const { shown, heard } = say(at);
    words.replaceChildren(...shown);
    input.setAttribute("aria-valuetext", heard);
  };
  input.oninput = show;
  // A mouse need not press: it is enough to point.
  input.onpointermove = (event) => {
    if (event.pointerType !== "mouse" || event.buttons) return;
    const { left, width } = input.getBoundingClientRect();
    input.value = Math.round(1 + ((last - 1) * (event.clientX - left)) / width);
    show();
  };
  show();
  const ends = make("div", "ends", ...[1, Math.round((1 + last) / 2), last].map((n) => make("span", "", `${n}日`)));
  ends.setAttribute("aria-hidden", "true");
  const plot = make("div", "plot", drawing, mark, ...dots.map(({ dot }) => dot), input);
  return [words, make("div", "chart course", make("div", "grid", ...lines), plot, ends)];
}
