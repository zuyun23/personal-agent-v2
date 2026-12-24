/** The account: its phones and browsers, its password, and signing out. */

import { $, button, hideSecrets, make, single } from "./dom.js";
import { call, saying, whose } from "./server.js";

const dialog = $("account");
const problem = $("account-problem");

$("open-account").onclick = () => {
  $("who").textContent = whose().name;
  $("change").elements.username.value = whose().name;
  dialog.showModal();
  saying(problem, $("open-account"), listDevices);
};
$("close-account").onclick = () => dialog.close();
dialog.addEventListener("close", () => {
  problem.textContent = "";
  $("code").hidden = true;
  $("change").hidden = true;
  $("change").reset();
  hideSecrets($("change"));
  $("open-change").hidden = false;
});

$("add-phone").onclick = () =>
  saying(problem, $("add-phone"), async () => {
    const { code, minutes } = await call("POST", "/pairing-code");
    $("code").replaceChildren(make("strong", "", code), `${minutes} 分钟内有效，只能用一次。再点一次会换一个。`);
    $("code").hidden = false;
  });

async function listDevices() {
  const devices = await call("GET", "/devices");
  $("devices").replaceChildren(
    ...devices.map(({ id, name, is_phone, last_seen_at, here }) => {
      const seen = new Date(last_seen_at).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short" });
      const line = make("li", "", make("span", "", is_phone ? `手机：${name}` : name));
      line.append(make("span", "note", here ? "正在用的这个" : `最近使用 ${seen}`));
      if (here) return line;
      let sure = false;
      const remove = button("移除", "quiet", single(() => {
        if (sure) {
          saying(problem, remove, async () => {
            await call("DELETE", `/devices/${id}`);
            await listDevices();
          });
        }
        sure = true;
        remove.textContent = "确定移除";
      }));
      line.append(remove);
      return line;
    }),
  );
}

$("open-change").onclick = () => {
  $("open-change").hidden = true;
  $("change").hidden = false;
  $("current").focus();
};
$("change").addEventListener("submit", (event) => {
  event.preventDefault();
  saying(problem, event.submitter, async () => {
    await call("POST", "/password", { current: $("current").value, new: $("new").value });
    dialog.close();
  });
});

$("sign-out").onclick = () =>
  saying(problem, $("sign-out"), async () => {
    await call("POST", "/sign-out");
    location.reload();
  });
