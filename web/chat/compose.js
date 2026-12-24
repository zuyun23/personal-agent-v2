/** Where a message is written: its words and pictures, until it is complete and handed on. */

import { $, button, make, newId } from "../dom.js";
import { whyNot } from "../server.js";
import { MOST, prepared, upload } from "./pictures.js";

const text = $("text");
let chosen = [];
let preparing = null; // Pictures not ready yet; says whether all of them could be read.
let busy = false;

/** `send` gets the message once the server has its pictures. */
export function compose(send) {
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
    submit(send);
  });
  $("choose").onclick = () => $("file").click();
  // All of the box is the field.
  $("say").querySelector(".box").addEventListener("click", (event) => event.target.closest("button") || text.focus());
  $("file").onchange = () => {
    add([...$("file").files]);
    $("file").value = "";
  };
  text.addEventListener("paste", (event) => {
    const files = [...event.clipboardData.files];
    const words = event.clipboardData.getData("text/plain");
    // What is copied from a document has both, and the words are meant. With a file its name.
    if (!files.length || (words && !files.some(({ name }) => words.includes(name)))) return;
    event.preventDefault();
    add(files);
  });
  // Anywhere on the page, or a drop that missed would open the picture in place of the page.
  const files = (event) => event.dataTransfer.types.includes("Files");
  window.addEventListener("dragover", (event) => files(event) && event.preventDefault());
  window.addEventListener("drop", (event) => {
    if (!files(event)) return;
    event.preventDefault();
    if ($("chat").hidden || document.querySelector("dialog[open]")) return;
    add([...event.dataTransfer.files]);
  });
  fit(); // The browser may have kept what was in it.
}

/** Back from the outbox, before what is being written now. False when there is no room. */
export function writeAgain({ text: words, pictures = [] }) {
  if (busy) return false;
  if (pictures.length + chosen.length > MOST) {
    say(`一条消息最多 ${MOST} 张图片，先把正在写的发掉`);
    return false;
  }
  text.value = [words, text.value].filter((one) => one.trim()).join("\n");
  chosen = [...pictures, ...chosen];
  draw();
  text.focus();
  return true;
}

/** An example to go on from. What is being written is worth more. */
export function suggest(words) {
  if (busy) return;
  if (!text.value.trim()) text.value = words;
  draw();
  text.focus();
}

function say(problem = "") {
  $("say-problem").textContent = problem;
}

function fit() {
  text.style.height = "auto";
  text.style.height = `${text.scrollHeight}px`;
  // A scrollbar only when there is more than fits, not for the half pixel of a zoomed screen.
  text.classList.toggle("long", text.scrollHeight > text.clientHeight + 1);
  text.disabled = busy;
  $("choose").disabled = busy;
  $("send").disabled = busy || (!text.value.trim() && !chosen.length);
}

function draw() {
  $("chosen").replaceChildren(...chosen.map(preview));
  fit();
}

function preview(picture) {
  if (!picture.canvas) {
    // Written before, and the server has it.
    picture.canvas = make("img");
    Object.assign(picture.canvas, { src: `/api/pictures/${picture.id}`, alt: "" });
  }
  const remove = button("×", "", () => {
    chosen = chosen.filter((one) => one !== picture);
    say();
    draw();
  });
  remove.setAttribute("aria-label", "不发这张图");
  remove.disabled = busy;
  return make("li", "", picture.canvas, remove);
}

async function add(files) {
  if (busy) return;
  say();
  // One batch after the other, in the order in which they came.
  const before = preparing;
  const mine = (async () => {
    const good = (await before) !== false;
    return (await take(files)) && good;
  })();
  preparing = mine;
  await mine;
  if (preparing === mine) preparing = null;
  if (!busy) text.focus();
}

async function take(files) {
  let all = true;
  for (const file of files) {
    if (chosen.length >= MOST) {
      say(`一条消息最多 ${MOST} 张图片`);
      return false;
    }
    try {
      const picture = await prepared(file);
      if (chosen.length < MOST) chosen.push(picture);
    } catch {
      say(`“${file.name}”打不开。图片要是 JPG、PNG 或 WebP`);
      all = false;
    }
    draw();
  }
  return all;
}

async function submit(send) {
  if (busy || (!text.value.trim() && !chosen.length)) return;
  say();
  if ((chosen.length || preparing) && !(await withPictures())) return;
  const pictures = chosen.map(({ id, width, height }) => ({ id, width, height }));
  const message = { client_id: newId(), text: text.value.trim(), pictures, at: new Date().toISOString() };
  try {
    send(message);
  } catch {
    return say("浏览器里存不下这条消息，没有发出去");
  }
  text.value = "";
  chosen = [];
  draw();
}

/** Whether the server has all of them. Meanwhile nothing can be changed. */
async function withPictures() {
  busy = true;
  draw();
  try {
    if ((await preparing) === false) return false; // It is said why.
    for (const [index, picture] of chosen.entries()) {
      say(`正在传图片（${index + 1}/${chosen.length}）…`);
      await upload(picture);
    }
    say();
    return true;
  } catch (error) {
    say(whyNot(error, "图片没有传上去，连上以后再点一次发送"));
    return false;
  } finally {
    busy = false;
    draw();
    text.focus();
  }
}
