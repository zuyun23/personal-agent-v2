/** Signing in and up. */

import { $, hideSecrets } from "./dom.js";
import { call, saying } from "./server.js";

let signingUp = false;

export function askWho() {
  if (!$("door").hidden) return;
  $("door").hidden = false;
  $("name").focus();
}

$("switch").onclick = () => {
  signingUp = !signingUp;
  $("enter-go").textContent = signingUp ? "注册" : "登录";
  $("other-way").textContent = signingUp ? "已经有账号？" : "还没有账号？";
  $("switch").textContent = signingUp ? "登录" : "注册";
  $("enter-hint").textContent = signingUp ? "密码至少 8 位。这里不留邮箱，忘了密码要到服务器上重设。" : "";
  $("password").autocomplete = signingUp ? "new-password" : "current-password";
  $("password").minLength = signingUp ? 8 : 0;
  $("enter-problem").textContent = "";
  $("name").focus();
};

$("enter").addEventListener("submit", async (event) => {
  event.preventDefault();
  await saying($("enter-problem"), $("enter-go"), async () => {
    const who = { name: $("name").value, password: $("password").value, device_name: browserName() };
    if (signingUp) who.timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    await call("POST", signingUp ? "/sign-up" : "/sign-in", who);
    // A browser fills in again what was in a form, but not a password.
    hideSecrets($("enter"));
    location.reload();
  });
});

function browserName() {
  const agent = navigator.userAgent;
  const name = [["Edg/", "Edge"], ["Firefox/", "Firefox"], ["Chrome/", "Chrome"], ["Safari/", "Safari"]].find(([mark]) => agent.includes(mark));
  return `网页（${name?.[1] ?? "浏览器"}）`;
}
