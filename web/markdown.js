// Turns the Markdown the assistant writes into page elements. It only ever creates elements and
// text, never HTML from a string, so nothing in an answer can become part of the page's code.

export function markdown(source) {
  const page = document.createDocumentFragment();
  blocks(source.replace(/\r\n?/g, "\n").split("\n"), page);
  return page;
}

const RULE = /^ {0,3}([-*_])(?: *\1){2,} *$/;
const ITEM = /^( *)([-*+]|\d{1,9}[.)]) +(.*)$/;
const HEADING = /^ {0,3}(#{1,6}) +(.*?)(?: +#+)? *$/;
const FENCE = /^ {0,3}(```+|~~~+)/;
const TABLE_RULE = /^ *\|? *:?-+:? *(\| *:?-+:? *)*\|? *$/;

function blocks(lines, into) {
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let match;
    if (!line.trim()) {
      i++;
    } else if ((match = FENCE.exec(line))) {
      const end = match[1];
      const code = [];
      for (i++; i < lines.length && !lines[i].trim().startsWith(end); i++) code.push(lines[i]);
      i++;
      const pre = add(into, "pre");
      add(pre, "code").textContent = code.join("\n");
    } else if ((match = HEADING.exec(line))) {
      // The page has its own top headings; an answer's start below them.
      inline(match[2], add(into, `h${Math.min(6, match[1].length + 2)}`));
      i++;
    } else if (RULE.test(line)) {
      add(into, "hr");
      i++;
    } else if (/^ {0,3}>/.test(line)) {
      const quoted = [];
      for (; i < lines.length && /^ {0,3}>/.test(lines[i]); i++) quoted.push(lines[i].replace(/^ {0,3}> ?/, ""));
      blocks(quoted, add(into, "blockquote"));
    } else if (ITEM.test(line)) {
      i = list(lines, i, into);
    } else if (line.includes("|") && TABLE_RULE.test(lines[i + 1] ?? "") && lines[i + 1].includes("-")) {
      i = table(lines, i, into);
    } else {
      const words = [];
      while (i < lines.length && lines[i].trim() && !starts(lines, i, words.length > 0)) words.push(lines[i++].trim());
      const p = add(into, "p");
      words.forEach((text, n) => {
        if (n) add(p, "br");
        inline(text, p);
      });
    }
  }
}

// Whether something other than a paragraph begins here.
function starts(lines, i, within) {
  if (!within) return false;
  const line = lines[i];
  return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || /^ {0,3}>/.test(line) || ITEM.test(line);
}

function list(lines, i, into) {
  const [, indent, mark] = ITEM.exec(lines[i]);
  const ordered = /\d/.test(mark);
  const element = add(into, ordered ? "ol" : "ul");
  if (ordered && parseInt(mark) !== 1) element.start = parseInt(mark);
  while (i < lines.length) {
    const match = ITEM.exec(lines[i]);
    if (!match || match[1].length !== indent.length || /\d/.test(match[2]) !== ordered) break;
    const inside = [match[3]];
    const depth = indent.length + match[2].length + 1;
    for (i++; i < lines.length; i++) {
      const line = lines[i];
      const space = line.length - line.trimStart().length;
      if (!line.trim()) {
        // A blank line belongs to the item only if the item goes on after it.
        const next = lines[i + 1] ?? "";
        if (!next.trim() || next.length - next.trimStart().length < Math.min(depth, indent.length + 2)) break;
        inside.push("");
      } else if (space > indent.length) {
        inside.push(line.slice(Math.min(space, depth)));
      } else if (ITEM.test(line) || starts(lines, i, true)) {
        break;
      } else {
        inside.push(line);
      }
    }
    const item = add(element, "li");
    blocks(inside, item);
    // An item of one paragraph is just its text.
    if (item.firstChild?.nodeName === "P") item.firstChild.replaceWith(...item.firstChild.childNodes);
    while (i < lines.length && !lines[i].trim() && ITEM.exec(lines[i + 1] ?? "")?.[1].length === indent.length) i++;
  }
  return i;
}

function table(lines, i, into) {
  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());
  const wide = add(into, "div");
  wide.className = "wide";
  const element = add(wide, "table");
  const head = add(add(element, "thead"), "tr");
  const names = cells(lines[i]);
  names.forEach((name) => inline(name, add(head, "th")));
  const body = add(element, "tbody");
  for (i += 2; i < lines.length && lines[i].includes("|"); i++) {
    const row = add(body, "tr");
    const values = cells(lines[i]);
    names.forEach((_, n) => inline(values[n] ?? "", add(row, "td")));
  }
  return i;
}

const INLINE =
  /(`+)(.+?)\1|\*\*(?=\S)(.+?)\*\*|(?<![\w*])\*(?=[^\s*])([^*]+?)\*(?![\w*])|\[([^\]]+)\]\(<?(https?:\/\/[^\s<>()]*(?:\([^\s()]*\)[^\s<>()]*)*)>?\)|(https?:\/\/[^\s<>()\[\]（）“”，。、；：！？]+)/g;

function inline(text, into) {
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    into.append(text.slice(last, match.index));
    last = match.index + match[0].length;
    const [, , code, bold, italic, label, address, bare] = match;
    if (code !== undefined) add(into, "code").textContent = code.trim() || code;
    else if (bold !== undefined) inline(bold, add(into, "strong"));
    else if (italic !== undefined) inline(italic, add(into, "em"));
    else if (address !== undefined) inline(label, link(into, address));
    else link(into, bare).textContent = bare;
  }
  into.append(text.slice(last));
}

export function link(into, address) {
  const element = add(into, "a");
  element.href = address;
  element.target = "_blank";
  element.rel = "noopener noreferrer";
  return element;
}

function add(into, name) {
  return into.appendChild(document.createElement(name));
}
