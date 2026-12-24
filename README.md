# Personal Agent

一个懂你、会主动帮你的个人助手，部署在自己的服务器上，主要在安卓手机上用。

**还在做。** 网页能用；安卓 app 写好了，在模拟环境里测过，还没有在真手机上长期用过。已经有：一个连续的对话（联网搜索，等回复时看得到它正在做什么、做完了哪几步，断网、换设备或服务器中途重启都能接着看）；自动整理的记忆和身边的人；提醒、待办和定时任务；记账，能导入微信和支付宝的账单，同一笔钱说过、收到付款通知、账单里又有，也只记一次，还有一页总览，看得到现在有多少、这个月花得比上个月快还是慢、平均每月剩多少；计划，存钱、减重、每周跑几次、考驾照都行，说一句就定下来，进度由程序算；还可以给正在忙的一件事单独建一块，比如装修，有关的计划、提醒和说过的事会自己放进去；偶尔主动问一句，一天最多一句。每次改动都有回执，可以撤销。网页和手机上都能发图片，都能看提醒、账目和记忆；网页上有一页“关于我”，用几句话说说它了解的你，每一句都能点开看出处。手机上另有：通知（可以直接在通知里回复、完成、推迟），微信和支付宝的付款通知自动记账。做法和顺序见[设计文档](docs/design.zh-CN.md)。

## 运行

需要 Docker，以及一个兼容 OpenAI chat completions 的模型服务。目前只在 DeepSeek 的模型上试过。

```bash
cp .env.example .env    # 填数据库密码、模型的地址和 key；搜索的 key 可以不填
docker compose up -d --build
```

打开 <http://127.0.0.1:8100>，注册一个账号。可以有多个账号，数据完全分开；想在一个浏览器里同时开两个，一个用 `127.0.0.1` 打开，一个用 `localhost` 打开。

忘了密码，在服务器上重设。`python -m app.cli -h` 列出其他命令。

```bash
docker compose exec app python -m app.cli password 用户名
```

它只监听本机。装在远程服务器上时，在自己的电脑上开一条 SSH 隧道再打开上面的地址：

```bash
ssh -N -L 8100:127.0.0.1:8100 用户名@服务器
```

不要直接把端口开到公网。用 HTTPS 反向代理时，在 `.env` 里设 `AGENT_ALLOWED_HOSTS=["你的域名","127.0.0.1"]` 和 `AGENT_COOKIE_SECURE=true`。这样设以后就不再开放注册，账号用命令建：`docker compose exec app python -m app.cli add 用户名`。

对话内容存在自己的数据库里。为了回答，最近的对话会发给所填的模型服务；搜索时，关键词会发给搜索服务。

## 手机

需要安卓 8 以上，和服务器上一个能用的 SSH 端口。app 经 SSH 连回服务器，不用开别的端口，也不经过任何推送服务。

```bash
android/build.sh assembleRelease    # 在 Docker 里编译，不用装 Android 工具
```

把 `android/app/build/outputs/apk/release/app-release.apk` 传到手机上安装，然后照 app 里的三步做：

1. app 显示一行命令，在服务器的项目目录里运行。它让这台手机的钥匙只能连到助手的端口，不能登录，也到不了别处（[脚本](scripts/allow-phone.sh)）。
2. 填服务器地址，核对指纹。
3. 在网页上点“账号”、“添加手机”，把显示的配对码填进 app。

以后用 `android/release.sh` 发布新版本，手机会自己发现、下载，再问你要不要装。签名的钥匙在 Docker 卷 `personal-agent-key` 里，要备份：丢了它，手机上的 app 就不能再更新，只能卸载重装。

要准时收到提醒，需要允许通知和后台运行；设置页会列出还差什么，也看得到过去 24 小时断开了多久。

付款自动记账默认关着。打开后要允许“读取所有通知”，安卓没有更小的权限。app 只看微信支付和支付宝的付款通知，发给服务器的只有金额、时间和商家名。

## 开发

后端是 Python 3.13、FastAPI 和 Postgres，用 [uv](https://docs.astral.sh/uv/) 管理。网页是几个静态文件，不用构建。手机 app 是 Kotlin 和 Compose，在 Docker 里编译和测试。

```bash
docker compose up -d db
cd backend
uv run pytest                  # 用真的 Postgres 和假的模型；没有浏览器时跳过网页的测试
uv run ruff check . && uv run ruff format --check .
../scripts/test-page.sh        # 在带浏览器的容器里测网页
../android/build.sh            # 手机 app 的单元测试，每个页面画成图片，再编译一个试用版
../scripts/test-phone.sh       # 整个 app 经过真的 SSH 连到真的后端
```

| 位置 | 内容 |
|---|---|
| `backend/app/chat/` | 对话和图片：`turn.py` 是主线，`runner.py` 管排队和重启，`events.py` 把过程推给设备 |
| `backend/app/domains/` | 各个领域：记忆和人物、提醒、记账、主动找你、联网搜索 |
| `backend/app/llm/` | 调用模型 |
| `backend/app/accounts/` | 账号、密码、配对码、设备 |
| `backend/evals/` | 用真模型做的测量，要花钱，不在自动测试里 |
| `backend/app/phone/` | 手机 app 自己要的：新版本、崩溃记录 |
| `web/` | 网页：对话、提醒、关于我 |
| `android/` | 手机 app |

## 来历

重新设计的一版，会有一部分代码整理自作者之前写的个人助手。开发中使用了 AI 编程工具（Claude Code）。

## 许可证

[MIT](LICENSE)
