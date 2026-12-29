# Personal Agent

一个懂你、会主动帮你的个人助手，部署在自己的服务器上，主要在安卓手机上用。

*A personal assistant you host yourself: one continuous chat with memory, reminders, bookkeeping and plans, on the web and on Android. The interface and the documents are in Chinese.*

![网页上的“关于我”：它用几句话说说了解的你，下面是计划、财务和身边的人](docs/pictures/about.png)

## 它能做什么

- **一个连续的对话。** 不用开新话题，以前说过的它找得到。会联网搜索，看得懂你发的图片。等回复时看得到它正在做什么、做完了哪几步；断网、换设备、服务器中途重启，都能接着看。
- **记得你说过的事。** 聊完以后自己整理成一条条笔记，每条留着你的原话；事情变了会跟着改。身边的人、他们的生日和纪念日也一样。
- **提醒和定时任务。** 说一句就设好，也可以让它定时替你做点什么，比如每周五查周末的天气。
- **记账。** 说一句记一笔，也能导入微信和支付宝的账单。同一笔钱，你说过、手机收到付款通知、账单里又有，只算一次。总览里有现在有多少、这个月花得比上个月快还是慢、平均每月剩多少。
- **计划。** 存钱、减重、每周跑几次、考驾照都行，说一句就定下来，进度由程序算。
- **给一件事单独建一块。** 比如“装修”，有关的计划、提醒和说过的事会自己放进去。
- **偶尔主动问一句。** 一天最多一句，没什么要说的就不说。只对配对了手机的账号这样做。

它替你改了什么，都有一行回执，大多能撤销。

![手机上：回答前做了哪几步、为装修单独建的一块、财务总览](docs/pictures/phone.png)

网页和手机能做的几乎一样。导入账单、改密码、管理设备只在网页上做；通知（可以直接在通知里回复、完成、推迟）和按付款通知自动记账只有手机有。

图里的人和数字都是编的。

## 怎么做的

- **领域互不认识。** 记忆、提醒、记账、计划各是一个文件夹，自带数据表、工具、提示词和接口。引用只能往下，不能往旁边，也不能成环，由[测试](backend/tests/test_architecture.py)检查。加一个领域，就是加一个文件夹、一次迁移，再在 [`areas.py`](backend/app/areas.py) 里加一行。
- **模型说“记好了”不算数。** 回执由程序在真正写入时留下。模型说做了却没有调用工具，程序会追问一次，还没做成就在回复后面注明。
- **每一步先存再发。** 服务器中途重启，从断掉的地方接着做；写数据和“这一步做过了”在同一个事务里，所以不会记两次账。
- **记忆要有出处。** 整理分两步：先找，再逐条核对是谁说的。原话里找不到依据的、只有助手自己说过的，都不记。
- **没人看着时只能查，不能改。** 定时任务会读网页，网页里的话支使不了它去动你的数据。
- **能算的不问模型。** 合计、进度、日期、哪几个月能比，都由程序算。

更细的取舍见[设计](docs/design.zh-CN.md)和[架构](docs/architecture.zh-CN.md)，里面也写了哪些做法讨论过、没有采用。发现了还没改的问题记在[这里](docs/problems.zh-CN.md)。

## 现在到哪了

网页能用了。安卓 app 刚开始在真手机上用；各家手机怎么省电、付款通知怎么写，见过的还不多。

- 微信和支付宝的账单是照着已知的格式和编的样本做的，还缺真实导出文件的核对。
- 只在 DeepSeek 的模型上试过。模型有时会说错细节，数据以回执和页面为准。
- 界面和提示词只有中文。
- 一个进程跑全部，适合自己和家里人用，不是给很多人用的服务。

## 运行

需要 Docker，以及一个兼容 OpenAI chat completions 的模型服务。

```bash
git clone https://github.com/zuyun23/personal-agent-v2.git && cd personal-agent-v2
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

**可选：按意思找笔记和旧对话。** 笔记有四百来条以后放不下，要挑和这句话有关的；很久以前的对话要查才看得到。默认都按字面找；下载一个 92 MB 的小模型后也按意思找，“我娘”也能找到写着“妈”的那条。第一次开着时，后台会花几分钟读一遍以前的对话。它在本机跑，不联网、不花钱，用到时约多占 110 MB 内存：

```bash
scripts/get-meanings.sh && docker compose up -d --force-recreate app
```

不要直接把端口开到公网。用 HTTPS 反向代理时，在 `.env` 里设 `AGENT_ALLOWED_HOSTS=["你的域名","127.0.0.1"]` 和 `AGENT_COOKIE_SECURE=true`。这样设以后就不再开放注册，账号用命令建：`docker compose exec app python -m app.cli add 用户名`。

更新时拉下新代码再启动一次，数据库会自己升级：

```bash
git pull && docker compose up -d --build
```

要退回以前的版本，先备份，再用现在这一版把数据库退回去，然后才换回旧代码：旧版不认识后来的步骤，会起不来。退到哪一步，看旧版 `backend/alembic/versions/` 里最后一个编号：

```bash
docker compose stop app && docker compose run --rm app alembic downgrade 0013
```

数据都在 Docker 卷 `personal-agent_db` 里。备份一次，存到 `~/backups/` 下和项目文件夹同名的地方，超过 14 天的自动删掉：

```bash
scripts/backup.sh
```

要每天自动备份，用 `crontab -e` 加一行，时间按服务器的时区：

```text
10 3 * * * /项目的完整路径/scripts/backup.sh >> /想放日志的地方/backup.log 2>&1
```

恢复分两种。不带 `--replace` 只是试一遍，看备份是不是好的、和现在差多少；带上才会换掉现在的数据，换之前会再问一次，原来的那份也还留着：

```bash
scripts/restore.sh 备份文件
```

```bash
scripts/restore.sh 备份文件 --replace
```

在一台新机器上，照上面填好 `.env`，先 `docker compose up -d --wait db`，再用第二种。备份里有全部对话和账目，没有加密，也不含 `.env`；它和数据在同一台服务器上，防不了整台服务器坏掉，要另外抄一份到别处。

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

以后用 `android/release.sh` 发布新版本，手机会自己发现、下载，再问你要不要装。签名的钥匙在 Docker 卷 `personal-agent-key` 里，第一次编译时生成，要备份：丢了它，手机上的 app 就不能再更新，只能卸载重装。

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
../scripts/test-clean.sh       # 像 GitHub 上那样测：只有仓库里的文件，没有 .env；推送前跑
../android/build.sh            # 手机 app 的单元测试，每个页面画成图片，再编译一个试用版
../scripts/test-phone.sh       # 整个 app 经过真的 SSH 连到真的后端
```

| 位置 | 内容 |
|---|---|
| `backend/app/chat/` | 对话和图片：`turn.py` 是主线，`runner.py` 管排队和重启，`events.py` 把过程推给设备 |
| `backend/app/domains/` | 各个领域：记忆和人物、提醒、记账、计划、单独建的一块、主动找你、联网搜索 |
| `backend/app/llm/` | 调用模型 |
| `backend/app/accounts/` | 账号、密码、配对码、设备 |
| `backend/evals/` | 用真模型做的测量，要花钱，不在自动测试里 |
| `backend/app/phone/` | 手机 app 自己要的：新版本、崩溃记录 |
| `web/` | 网页：对话、提醒、关于我 |
| `android/` | 手机 app |

## 来历

重新设计的一版，一部分代码整理自作者之前写的个人助手。开发中使用了 AI 编程工具（Claude Code）。

## 许可证

[MIT](LICENSE)
