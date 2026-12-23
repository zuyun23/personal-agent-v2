# Personal Agent

一个懂你、会主动帮你的个人助手，部署在自己的服务器上，主要在安卓手机上用。

**还在做，现在能在网页上用。** 已经有：一个连续的对话（联网搜索，等回复时看得到它正在做什么、做完了哪几步，断网、换设备或服务器中途重启都能接着看）；自动整理的记忆和身边的人；提醒、待办和定时任务；记账，同一笔钱说了又收到付款通知也只记一次；偶尔主动问一句，一天最多一句。每次改动都有回执，可以撤销。还没有：手机 app，顺序见[设计文档](docs/design.zh-CN.md)。

## 运行

需要 Docker，以及一个兼容 OpenAI chat completions 的模型服务。目前只在 DeepSeek 的模型上试过。

```bash
cp .env.example .env    # 填数据库密码、模型的地址和 key；搜索的 key 可以不填
docker compose up -d --build
docker compose exec app python -m app.cli add 小林     # 建账号
docker compose exec app python -m app.cli pair 小林    # 生成配对码
```

打开 <http://127.0.0.1:8100>，填配对码。

它只监听本机。装在远程服务器上时，在自己的电脑上开一条 SSH 隧道再打开上面的地址：

```bash
ssh -N -L 8100:127.0.0.1:8100 用户名@服务器
```

不要直接把端口开到公网。用 HTTPS 反向代理时，在 `.env` 里设 `AGENT_ALLOWED_HOSTS=["你的域名","127.0.0.1"]` 和 `AGENT_COOKIE_SECURE=true`。

对话内容存在自己的数据库里。为了回答，最近的对话会发给所填的模型服务；搜索时，关键词会发给搜索服务。

## 开发

后端是 Python 3.13、FastAPI 和 Postgres，用 [uv](https://docs.astral.sh/uv/) 管理。网页是几个静态文件，不用构建。

```bash
docker compose up -d db
cd backend
uv run pytest                  # 用真的 Postgres 和假的模型；没有浏览器时跳过网页的测试
uv run ruff check . && uv run ruff format --check .
../scripts/test-page.sh        # 在带浏览器的容器里测网页
```

| 位置 | 内容 |
|---|---|
| `backend/app/chat/` | 对话：`turn.py` 是主线，`runner.py` 管排队和重启，`events.py` 把过程推给设备 |
| `backend/app/domains/` | 各个领域：记忆和人物、提醒、记账、主动找你、联网搜索 |
| `backend/app/llm/` | 调用模型 |
| `backend/app/accounts/` | 账号、配对码、设备 |
| `backend/evals/` | 用真模型做的测量，要花钱，不在自动测试里 |
| `web/` | 网页对话页 |

## 来历

重新设计的一版，会有一部分代码整理自作者之前写的个人助手。开发中使用了 AI 编程工具（Claude Code）。

## 许可证

[MIT](LICENSE)
