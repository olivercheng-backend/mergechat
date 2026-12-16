# mergechat

**两个 AI 编程助手，一份共享的项目记忆。** · *Two AI agents. One shared memory.* · [English](README.md)

![Python 3.14+](https://img.shields.io/badge/Python-3.14%2B-3776AB) ![MCP](https://img.shields.io/badge/MCP-stdio%20%7C%20HTTP-7451B9) ![零第三方运行依赖](https://img.shields.io/badge/runtime%20dependencies-0-147D69) [![GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-48566A)](LICENSE) [![olivercheng-backend/mergechat MCP server](https://glama.ai/mcp/servers/olivercheng-backend/mergechat/badges/score.svg)](https://glama.ai/mcp/servers/olivercheng-backend/mergechat)

[快速开始](#快速开始) · [使用场景](#试试这几句话) · [工具一览](#工具一览) · [隐私](#历史记录放在哪里) · [路线图](#路线图)

我每天都用 Codex 和 Claude Code。对我来说，**GPT 更会说，Claude 更会做。**

我习惯找 Codex 讨论方案、学新技术、写汇报，让 Claude Code 写代码、跑测试。

后来我发现，**这两个 AI 之间的通信协议，居然是我的 <kbd>Ctrl</kbd> + <kbd>C</kbd> 和 <kbd>Ctrl</kbd> + <kbd>V</kbd>。**

于是我写了 **mergechat**，一个在本机运行的 MCP 服务。Claude Code 和 Codex 都能通过它搜索、阅读对方的历史会话，接着上次的讨论往下做。

![mergechat 动画演示：Claude Code 读取 Codex 的订单重试方案并实现，Codex 再根据改动写出工作汇报](docs/mergechat.gif)

> **在 Claude Code 里**　去看我刚才和 Codex 讨论的订单重试方案，按最后定下来的结论实现第一步。

> **回到 Codex**　看看 Claude 实现时改了哪些地方。和原方案有什么出入？把原因讲给我听，再写进今天的工作汇报。

你也可以反过来分工，或者一直用同一个助手开发，到复盘时再请另一个独立写一份。**换助手，不用重讲一遍项目。**

[让 AI 帮你安装和配置](#快速开始) · 本地检索 · 无需额外的模型 API Key

<details>
<summary>真实案例 · 这份 README 就是两个助手接力改的</summary>

Claude Code 写完安装说明后，我在 Codex 里请它审稿。Codex 用 `list_sessions` 找到 Claude 的会话，再用 `pull_thread` 读到当时的改动说明，结合文档指出了一处承诺过满的地方。能否装好还取决于 Python 版本、客户端配置和权限。

</details>

## 试试这几句话

**Git 记录了代码怎么改，mergechat 帮你找回当时为什么这么改。**

### 01 · Codex 里聊定，Claude Code 里落地

> 读一下我和 Codex 关于订单重试的讨论。列出最终方案和不能破坏的约束，对照当前代码，先补一条能复现问题的测试。

### 02 · Claude 做完了，让 Codex 讲给你听

> 去看 Claude 今天在这个项目里的改动和讨论。用我能听懂的话讲一遍：改了哪几处、为什么这样设计、涉及哪些我还不熟的知识点。

学新技术、准备汇报、给别人讲清楚自己的项目，都可以从这一句开始。

### 03 · 周五了，这周到底做了什么？

> 查一下本周我在 Claude Code 和 Codex 里的开发记录，按项目归类，对照 Git 提交和测试结果，沿用我上周的周报格式写一版。区分已完成、待验证和下周计划，同一件事别算两次。

换个时间范围和读者，同一批记录也能用来整理月报、阶段汇报、项目交接材料和面试复盘。

### 04 · 两个 AI 意见不一致？让它们拿证据说话

Codex 认为加上重试就能解决超时。你担心同一笔订单会被处理两次。把这个问题交给 Claude Code。

> 去看 Codex 刚才的方案。假设服务端已经处理成功，但客户端没收到响应，再试一次会怎样？请沿着实际代码走一遍，找出能证明或推翻它的测试用例。

再回到 Codex。

> 读一下 Claude 对重试方案的质疑。逐条核对它的假设，指出哪些有代码或测试支持，哪些还需要验证。

你可以这样来回追问，不用搬运几十轮对话。mergechat 负责找出双方原话，当前助手负责分析和验证。

### 05 · 同一个项目，让两个 AI 分别交卷

哪怕过去三个月一直由一个助手独立设计和实施，你也可以邀请另一个助手从头审视这段工作。

在两边各开一个新会话，给出相同的项目目录、起止日期和要求。把截止时间定在第一次生成报告之前，避免后一份报告参考前一份答案。

> 查阅这段时间内双方关于这个项目的讨论，结合源码和提交记录，独立写一份项目复盘。列出三个最重要的技术决策、当时放弃的备选方案、已经验证的结果和仍未解决的问题。给每个结论附上依据。

把两份报告放在一起看。谁找回了被遗忘的关键约束？谁把“计划实现”写成了“已经上线”？谁能把一周的技术工作讲给业务负责人听？

**同一份项目历史，两份独立判断。你来选哪份更好。**

### 06 · 额度用完了，换个助手接着干

> 刚才的重构中断了。去读另一边最后那段会话，核对工作区里改过的文件和已跑过的测试，告诉我停在哪一步，再接着做。

### 07 · 记得踩过这个坑，忘了在哪边聊的

> 上次 WebSocket 断线重连后收到了重复消息。帮我在两边搜一下，找出当时排除过哪些原因，最后是怎么验证修复的。

记得报错、函数名或几个关键词就能开始找。想看双方当时的分歧，还可以用 `compare_views` 把两边的讨论按时间排在一起。

## 从几千轮对话里找回一句话

在作者的一次本机测试中，Claude Code 和 Codex 共积累了 **435 个主会话、5,104 轮对话**。首次全量建索引约 **70 秒**，单次关键词搜索约 **0.01 秒**。

这是本地检索耗时。助手阅读材料和生成回答还需要额外时间。实测规模和环境说明见[设计文档](docs/design.zh-CN.md)。

## 历史记录放在哪里

- **本地建索引。** mergechat 只读原始会话文件，用 SQLite FTS5 在本机检索，后台增量更新。中文按相邻两字切分。
- **按需读取。** 当前助手可以查看用户原话、回答、过程说明、工具调用和文件改动，也能读取原始记录中已有的思考文本或推理摘要。长内容可分段查看。
- **注意隐私。** mergechat 自身不调用大模型 API。工具返回的内容会进入当前助手的上下文。入库前会过滤部分常见凭据，索引仍可能包含敏感信息，删除原会话后也可能保留副本。请妥善保管索引目录。

## 工具一览

| 工具 | 作用 |
|---|---|
| `search_sessions` | 关键词搜两边历史，可限定来源（claude / codex / all）、项目、时间、是否搜思考；返回会话 id、轮次、时间和片段 |
| `list_sessions` | 按时间列出两边会话，合并成一条时间线（应对“昨天 Codex 那个”这类说法） |
| `read_session` | 分页读一次会话的精简原文，可选是否带思考和工具调用 |
| `pull_thread` | 接续的主入口：给会话 id 和轮次，或直接给关键词，拉出一段完整讨论 |
| `compare_views` | 同一组关键词分别搜两边，按来源分组对比 |
| `index_status` | 索引规模、各来源会话数和轮数、最近更新时间 |

## 快速开始

### 方式一：让 AI 帮你安装和配置

**1. 下载源码。** 在 GitHub 上下载并解压 ZIP，或运行以下命令。

```bash
git clone https://github.com/olivercheng-backend/mergechat.git
```

**2. 在项目目录里打开 Claude Code 或 Codex，发出这条指令。**

> 阅读 README.zh-CN.md 里的“给 AI 的安装说明”，帮我把 mergechat 接入 Claude Code 和 Codex。先检查环境和已有配置，装好后验证两边能否查到对方的会话。

需要 Python 3.14 或更高版本。助手可以帮你检查环境、建索引和配置客户端。是否需要确认命令或手动重启，取决于客户端设置。只使用一个客户端时，指定要接入的那一个即可。

<details>
<summary><strong>给 AI 的安装说明</strong> · 展开查看 8 个步骤</summary>

只读原始会话文件。保留用户已有的配置和说明。不要在回复里展示密钥或完整配置文件。

1. **确认安装位置。** 确认仓库绝对路径（下称 `<仓库路径>`）和要接入的客户端。虚拟环境的 Python 在 Windows 上是 `<仓库路径>\.venv\Scripts\python.exe`，在 macOS / Linux 上是 `<仓库路径>/.venv/bin/python`。目前主要在 Windows 上测试。请把所有占位符替换为实际值，包含空格的路径要按当前终端规则加引号。
2. **准备 Python 3.14+。** 先检查已有虚拟环境。需要新建时，用 `python --version`、`python3 --version` 或 Windows 上的 `py -3.14 --version` 找到合适的解释器，在仓库根目录创建虚拟环境，例如 `python -m venv .venv`（将 `python` 换成刚找到的解释器）。如果只有 uv，可用 `uv venv --python 3.14 .venv` 获取解释器并创建环境。两者都没有时，说明还缺什么，等环境就绪后继续。
3. **找到会话和索引目录。** 按[配置](#配置)中的优先级检查已有设置，确认 Claude Code 的 `projects` 目录以及 Codex 的会话库或 `sessions` 目录。找不到时先核对自定义路径。区分“要索引哪些历史”和“要注册哪些客户端”。沿用已有索引位置，首次安装默认使用 `~/.mergechat/index`。
4. **建立索引。** 自定义位置时，先设置对应的 `MERGECHAT_CLAUDE_HOME`、`MERGECHAT_CODEX_HOME` 或 `MERGECHAT_INDEX_DIR`。在仓库根目录使用虚拟环境的 Python 运行 `scripts/build_index.py`，检查索引位置、解析失败数和各来源会话数。未指定的目录沿用默认值。
5. **接入 Claude Code。** 用 `claude mcp list` 检查是否已有 `mergechat`。已有且可用就保留，需要替换时先说明差异并确认。新注册使用[手动安装第 3 步](#3-接入-claude-code)的命令。自定义路径时，在服务名 `mergechat` 之后、`--` 之前添加对应的 `-e 变量名=绝对路径`，每个变量各用一个 `-e`。
6. **接入 Codex。** 按[手动安装第 4 步](#4-接入-codex)找到 `config.toml`。已有文件先备份。已有 `[mcp_servers.mergechat]` 时核对差异，确认后只更新该段，避免重复定义。遇到自定义目录时，参考[配置示例](#配置)显式传入路径。如果正在使用 Codex 安装，请先保存配置，再提示用户完全退出、重新打开并复查设置是否保留。
7. **添加使用说明。** 询问用户是否把[手动安装第 5 步](#5-让助手知道什么时候用)的说明加到对应客户端的 `CLAUDE.md` 或 `AGENTS.md`。同意后只追加缺少的内容。
8. **验证。** 在已接入的客户端中按[验证方法](#验证安装)检查索引和检索结果。只配置了一个客户端，就在这个客户端里核对预期的数据来源。明确列出已验证的结果和重启后仍需验证的部分。

</details>

### 方式二：手动安装

#### 1. 准备环境

需要 **Python 3.14 或更高**（用到了标准库里的 `compression.zstd`）。以下命令以 Windows PowerShell 为例。将 `<仓库路径>` 换成克隆后的绝对路径。

```powershell
git clone https://github.com/olivercheng-backend/mergechat.git
cd mergechat
python -m venv .venv
```

#### 2. 建索引

```powershell
.\.venv\Scripts\python.exe scripts\build_index.py
```

检查输出中的索引位置、会话数和解析失败数。首次建索引所需时间取决于历史规模，之后服务会在后台增量更新。

#### 3. 接入 Claude Code

```powershell
claude mcp add --scope user mergechat -- "<仓库路径>\.venv\Scripts\python.exe" "<仓库路径>\scripts\serve.py" --stdio
```

使用自定义目录时，请在注册前参考[配置示例](#配置)。

#### 4. 接入 Codex

建议先完全退出 Codex，避免运行中的客户端把配置改回去。打开 `~/.codex/config.toml`（自定义位置为 `<CODEX_HOME>/config.toml`），添加下面的配置。已有同名配置段时直接更新原段。

```toml
[mcp_servers.mergechat]
command = '<仓库路径>\.venv\Scripts\python.exe'
args = ['<仓库路径>\scripts\serve.py', '--stdio']
startup_timeout_sec = 30
tool_timeout_sec = 60
```

使用默认目录时，可直接使用上面的配置。自定义路径时，建议用 `env` 显式指定，避免客户端和终端读到不同的目录。见[配置示例](#配置)。

#### 5. 让助手知道什么时候用

可选。在 Claude Code 的 `CLAUDE.md` 和 Codex 的 `AGENTS.md` 中加入下面的使用说明，告诉助手何时查询历史。

```markdown
## 查 Claude / Codex 历史会话（mergechat）

- 我说“之前聊过”“去看下 Codex（或 Claude）里关于 xxx 的聊天”“接着那次讨论”时，先用 mergechat 的工具找到原文，不凭记忆回答。
- 找会话：按内容用 `search_sessions`，按时间或项目用 `list_sessions`。
- 接着讨论：用 `pull_thread` 拉出那段讨论，读完再接着讨论；上下文不够再用 `read_session` 翻页。
- 对比两边：用 `compare_views`。
- 查历史时，跳过当前正在进行的会话。
```

### 验证安装

重启已接入的客户端，先核对路径，再试一次真实检索。

> 调用 mergechat 的 `index_status`，告诉我索引位置，以及 Claude Code 和 Codex 各有多少个会话。

两边都已接入时，核对索引路径是否一致。只接入一个客户端，也可以检索本机已建索引的另一边历史。如果缺少预期的来源，先核对[会话目录和索引目录](#配置)，再检查建索引时的失败数。

> 去查另一边最近一次讨论「订单重试」的会话，告诉我当时最后定了什么，并标出会话标题和轮次。

把「订单重试」换成你确实讨论过的关键词。核对返回的原话，就能判断助手是否找对了会话。

### 在终端里试用

建好索引后，可以先在仓库根目录试用检索工具。

```powershell
.\.venv\Scripts\python.exe scripts\search.py 关键词
.\.venv\Scripts\python.exe scripts\search.py --list --project myproject
.\.venv\Scripts\python.exe scripts\search.py --pull 关键词
.\.venv\Scripts\python.exe scripts\search.py --compare 关键词
.\.venv\Scripts\python.exe scripts\search.py --status
```

## 配置

路径优先级从左到右。`MERGECHAT_` 开头的目录变量只影响 mergechat。注册客户端时如需指定目录，请填写实际绝对路径。

| 用途 | 优先读取 | 其次读取 | 默认值 |
|---|---|---|---|
| Claude Code 数据目录 | `MERGECHAT_CLAUDE_HOME` | `CLAUDE_CONFIG_DIR` | `~/.claude` |
| Codex 数据目录 | `MERGECHAT_CODEX_HOME` | `CODEX_HOME` | `~/.codex` |
| 索引目录 | `MERGECHAT_INDEX_DIR` | — | `~/.mergechat/index` |
| HTTP 模式端口 | `MERGECHAT_PORT` | — | `47821` |

<details>
<summary>自定义目录示例 · 让两个客户端使用同一份索引</summary>

下面用 Windows 路径举例。只保留实际需要覆盖的变量。首次建索引时也要使用相同的路径。

**Claude Code** 在服务名之后、`--` 之前传入环境变量。

```powershell
claude mcp add --scope user mergechat -e "MERGECHAT_CLAUDE_HOME=D:\AI\Claude" -e "MERGECHAT_CODEX_HOME=D:\AI\Codex" -e "MERGECHAT_INDEX_DIR=D:\AI\mergechat\index" -- "<仓库路径>\.venv\Scripts\python.exe" "<仓库路径>\scripts\serve.py" --stdio
```

**Codex** 在 `[mcp_servers.mergechat]` 内加一行。已有 `env` 时把变量合并到同一行，保留其他设置。

```toml
env = { MERGECHAT_CLAUDE_HOME = 'D:\AI\Claude', MERGECHAT_CODEX_HOME = 'D:\AI\Codex', MERGECHAT_INDEX_DIR = 'D:\AI\mergechat\index' }
```

</details>

### 两种运行方式

- **stdio（推荐）**：由 Claude Code / Codex 按需拉起进程，不占端口、不走网络。上面的接入步骤用的就是这种。
- **常驻 HTTP**：`scripts\serve.py` 不带参数启动，监听 `http://127.0.0.1:47821/mcp`（Streamable HTTP）；Windows 下也可以双击 `启动.bat` 最小化运行。

## 工作原理

```
Claude Code  ~/.claude/projects/**/*.jsonl ──┐
                                             ├─► 解析 ─► 清洗 ─► SQLite + FTS5 索引 ─► MCP 工具 ─► Claude Code / Codex
Codex  ~/.codex/thread_history_*.sqlite ─────┤
       ~/.codex/sessions/**/*.jsonl(.zst) ───┘
```

1. **解析**：两种格式统一成 `Session`（会话）和 `Turn`（一轮 = 用户一问 + 助手全部回应）。Codex 以新版的 SQLite 会话库为主，旧的 rollout 文件（含 zstd 压缩）作为补充；分叉、续接复制出来的重复轮按消息 id 去重。
2. **清洗**：剔除两边注入的系统内容（system-reminder、AGENTS.md 指令、环境上下文等），去掉 base64 图片，截断过长的工具输出，过滤凭据。
3. **索引**：SQLite FTS5；中文按相邻两字切分，查询转成短语匹配，效果接近“原文里包含这串字”。
4. **服务**：MCP 协议用标准库实现，支持 stdio 和 Streamable HTTP 两种传输，后台定时增量更新。

## 路线图

- [x] 两种会话格式的解析与清洗
- [x] 关键词索引、增量更新、MCP 服务
- [x] `pull_thread`、`compare_views` 接续工具
- [ ] 语义检索：bge-m3 向量 + RRF 混合，可选 bge-reranker 重排
- [ ] Claude Code 和 Codex 互相调用

## 开发

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest
```

设计文档见 [docs/design.zh-CN.md](docs/design.zh-CN.md)。

## 支持 mergechat

如果它帮你少复制了一次长对话，欢迎给 mergechat 一个 ⭐ Star。也欢迎在 Issues 里分享你最想让两个助手接力完成的任务。

## 许可证

[GPL-3.0-or-later](LICENSE)
