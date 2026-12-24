/** Pictures that are to go with a message. Until it is sent they stay in the browser. */

import { newId } from "../dom.js";
import { call } from "../server.js";

export const MOST = 4;
// Enough to read what is on it. A long screenshot keeps its width.
const SHORT_SIDE = 1200;
const LONG_SIDE = 10000;

/** As it will be sent: upright, on white, no larger than reading it needs, and without what the
 * camera wrote beside it, such as the place. Its canvas is what is shown of it. */
export async function prepared(file) {
  const image = await createImageBitmap(file, { imageOrientation: "from-image" });
  const { width, height } = image;
  const scale = Math.min(1, SHORT_SIDE / Math.min(width, height), LONG_SIDE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const paper = canvas.getContext("2d");
  paper.fillStyle = "white";
  paper.fillRect(0, 0, canvas.width, canvas.height);
  paper.imageSmoothingQuality = "high";
  paper.drawImage(image, 0, 0, canvas.width, canvas.height);
  image.close();
  const blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.85));
  if (!blob) throw new Error("nothing was drawn");
  return { id: newId(), width: canvas.width, height: canvas.height, canvas, blob };
}

/** Sending one again is safe: the server knows it by its id. */
export async function upload(picture) {
  if (!picture.blob) return; // The server has it.
  await call("POST", `/pictures?id=${picture.id}`, picture.blob);
  picture.blob = null;
}
