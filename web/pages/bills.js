/** Bills of WeChat Pay and Alipay: taking one in, which there are, and taking one out again. */

import { sayDay } from "../days.js";
import { button, make } from "../dom.js";
import { call, Refused, whyNot } from "../server.js";
import { line } from "./page.js";

const MOST = 10_000_000;
const HOW = {
  微信: ["我 → 服务 → 钱包 → 账单", "点“常见问题” → 下载账单 → 用于个人对账", "选时间，填邮箱。密码在“微信支付”发来的消息里"],
  支付宝: ["我的 → 账单 → 右上角“···”", "开具交易流水证明 → 用于个人对账", "选时间，一次最长一年，填邮箱。密码在支付宝的消息或者申请记录里"],
};

/** `took` hears which month the newest payment is in. `entryOf` shows an entry in a few words. */
export function takeIn(page, took, entryOf) {
  page.open("导入账单", (act) => {
    const input = Object.assign(make("input"), { type: "file", hidden: true });
    const chosen = make("strong", "file");
    const pick = button("选择文件", "main", () => input.click());
    // It is no secret of the user's, and must not look like the field for one to the browser.
    const typed = Object.assign(make("input"), { type: "text", autocomplete: "off", spellcheck: false });
    const password = make("label", "", "解压密码", typed, make("span", "note", "没有密码就空着"));
    const form = make("form", "", chosen, password, make("div", "buttons", make("button", "main", "导入"), button("换一个文件", "quiet", () => input.click())));
    form.hidden = true;
    input.onchange = () => {
      const [file] = input.files;
      if (!file) return;
      chosen.textContent = file.name;
      password.hidden = !/\.zip$/i.test(file.name);
      pick.hidden = true;
      form.hidden = false;
      (password.hidden ? form.querySelector("button") : typed).focus();
    };
    const send = () => page.change(async () => {
      const answer = await sent(input.files[0], typed.value.trim());
      took(answer.month);
      const { receipt, bill } = answer;
      if (!receipt) return answer;
      // Not taken back at once, as other receipts are: first it is said what would go.
      const back = button("撤销", "quiet", () => look(page, bill, entryOf).catch((error) => page.tell(whyNot(error))));
      return { said: [receipt.text, back] };
    });
    form.onsubmit = act(send, "正在导入，要几秒钟。可以关掉这里，导完会在页面下面告诉你。");
    return [
      make("p", "note", "选微信或支付宝导出的账单，不用解压。同一笔不会记两次，导错了能撤销。"),
      input,
      make("div", "buttons", pick),
      form,
      ...Object.entries(HOW).map(([app, steps]) =>
        make("details", "how", make("summary", "", `怎么从${app}导出`), make("ol", "", ...steps.map((step) => make("li", "", step)))),
      ),
    ];
  });
}

async function sent(file, password) {
  // The server would hang up in the middle, and nobody would know why.
  if (file.size > MOST) throw new Refused(413, { detail: "文件超过 10 MB。分几段时间导出，再一份一份导入" });
  const about = { "X-Name": encodeURIComponent(file.name), "X-Password": encodeURIComponent(password) };
  try {
    return await call("POST", "/money/bills", file, about);
  } catch (error) {
    if (error instanceof Refused) throw error;
    throw new Refused(0, { detail: "没等到回应，可能已经导好了。再导一次也不会重复记" });
  }
}

/** The bills there are. */
export function records(page, bills, entryOf) {
  page.open("导入记录", (act) => {
    const one = (bill) => {
      const more = [`${bill.lines} 笔`, bill.lines > bill.in_the_book && `${bill.in_the_book} 笔在账本里`, bill.name];
      return line(act(() => look(page, bill.id, entryOf)), bill.called, more.filter(Boolean).join(" · "));
    };
    return [
      make("p", "note", "原文件没有保存，只留下每一笔。点开一份，可以整份撤销。"),
      make("ul", "lines", ...bills.map(one)),
    ];
  });
}

/** What would become of the book without it, before anything does. */
async function look(page, id, entryOf) {
  const { called, go, changed, said, others } = await call("GET", `/money/bills/${id}`);
  page.open("撤销这次导入", (act) => {
    const picks = changed.map((entry) => {
      const input = Object.assign(make("input"), { type: "checkbox", value: entry.id });
      const { name, amount } = entryOf(entry);
      return make("li", "", make("label", "", input, make("span", "both", name, make("span", "note", sayDay(entry.day))), make("span", "end", amount)));
    });
    const also = () => picks.map((pick) => pick.querySelector("input")).filter((one) => one.checked).map((one) => one.value);
    const undo = () => page.change(() => call("POST", `/money/bills/${id}/undo`, { also: also() }));
    const stay = [said && `${said} 笔你自己说过，会变回你说的样子`, others && `${others} 笔在别的账单或付款通知里也有，会留下`];
    return [
      make("p", "", called),
      make("p", "", go ? `会从账本里去掉 ${go} 笔。` : "没有哪一笔会直接去掉。"),
      ...stay.filter(Boolean).map((words) => make("p", "note", `${words}。`)),
      ...(picks.length
        ? [make("p", "", `还有 ${picks.length} 笔你后来改过，会留下。要一起去掉的，勾上：`), make("ul", "lines ticks", ...picks)]
        : []),
      make("p", "note", "以后再导入同一份文件，会重新加回来。"),
      make("div", "buttons", button("撤销这次导入", "main", act(undo))),
    ];
  });
}
