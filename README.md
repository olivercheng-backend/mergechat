# mergechat

**Two AI agents. One shared memory.** · [简体中文](README.zh-CN.md)

![Python 3.14+](https://img.shields.io/badge/Python-3.14%2B-3776AB) ![MCP](https://img.shields.io/badge/MCP-stdio%20%7C%20HTTP-7451B9) ![Zero runtime dependencies](https://img.shields.io/badge/runtime%20dependencies-0-147D69) [![GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-48566A)](LICENSE) [![olivercheng-backend/mergechat MCP server](https://glama.ai/mcp/servers/olivercheng-backend/mergechat/badges/score.svg)](https://glama.ai/mcp/servers/olivercheng-backend/mergechat)

[Quick start](#quick-start) · [Use cases](#try-saying-this) · [Tools](#tools) · [Privacy](#where-does-your-history-go) · [Roadmap](#roadmap)

I use Codex and Claude Code every day. In my experience, **GPT is the better talker. Claude is the better builder.**

So I talk through designs, learn new things and write reports with Codex, and let Claude Code write the code and run the tests.

Then it hit me: **the communication protocol between these two agents was my <kbd>Ctrl</kbd> + <kbd>C</kbd> and <kbd>Ctrl</kbd> + <kbd>V</kbd>.**

So I built **mergechat**, a local MCP server. Through it, Claude Code and Codex can search and read each other's past sessions, and pick up a discussion right where it left off.

![mergechat demo: Claude Code reads the order-retry plan from Codex and implements it, then Codex reads Claude's changes and writes the work report](docs/mergechat.gif)

> **In Claude Code:** Look at the order-retry plan I just worked out with Codex, and implement the first step of what we settled on.

> **Back in Codex:** See what Claude changed while implementing it. Where did it deviate from the original plan? Explain why, then add it to today's work report.

Flip the roles if you like, or build everything with one agent and ask the other for an independent review when it's time to look back. **Switch agents without re-explaining your project.**

[Let your agent install and configure it](#quick-start) · Local search · No extra model API key

<details>
<summary>A real example · this README was revised by both agents in turn</summary>

After Claude Code wrote the installation guide, I asked Codex to review it. Codex used `list_sessions` to find Claude's session and `pull_thread` to read Claude's notes on the change, then compared them with the document and pointed out one claim that promised too much: whether the install succeeds still depends on the Python version, the client configuration and permissions.

</details>

## Try saying this

**Git records how your code changed. mergechat helps you find out why.**

### 01 · Settle it in Codex, build it in Claude Code

> Read my discussion with Codex about order retries. List the final plan and the constraints we must not break, check them against the current code, and start by adding a test that reproduces the problem.

### 02 · Claude is done. Ask Codex to explain it

> Go through Claude's changes and discussion in this project today. Explain them in plain words: what changed, why it was designed this way, and which concepts I'm not yet familiar with.

Learning a new technology, preparing a report, explaining your own project to someone else: all of these can start with this one prompt.

### 03 · It's Friday. What did I actually do this week?

> Look up my development history in Claude Code and Codex this week, group it by project, check it against the Git commits and test results, and write this week's report in the same format as last week's. Separate what's done, what still needs verification and next week's plan, and don't count the same work twice.

Change the time range and the audience, and the same history becomes a monthly report, a milestone review, a project handover or an interview retrospective.

### 04 · The agents disagree? Make them show their evidence

Codex thinks adding a retry will fix the timeout. You're worried the same order will be processed twice. Hand the question to Claude Code.

> Look at Codex's plan from just now. Suppose the server already processed the request but the client never received the response. What happens on retry? Walk through the actual code and find test cases that prove or disprove the plan.

Then go back to Codex.

> Read Claude's objections to the retry plan. Check its assumptions one by one, and say which are backed by code or tests and which still need verification.

You can go back and forth like this without hauling dozens of turns between windows. mergechat finds what each side actually said; the current agent does the analysis and verification.

### 05 · Same project, two independent reports

Even if one agent designed and built the project on its own for the past three months, you can invite the other to review that work from scratch.

Open a new session on each side with the same project directory, date range and instructions. Set the end date before the first report is generated, so the second agent can't copy the first one's answer.

> Review both agents' discussions about this project in this period, together with the source code and commit history, and independently write a project retrospective. List the three most important technical decisions, the alternatives that were rejected, the results that have been verified and the problems still open. Cite evidence for every conclusion.

Put the two reports side by side. Which one recovered a forgotten key constraint? Which one wrote "planned" as "shipped"? Which one could explain a week of technical work to a business stakeholder?

**One project history, two independent judgments. You pick the better one.**

### 06 · Out of quota? Switch agents and keep going

> The refactor just got interrupted. Read the last session on the other side, check the modified files and the tests that already ran, tell me where it stopped, then carry on.

### 07 · You remember the bug, not which agent you fixed it with

> Last time, WebSocket reconnects caused duplicate messages. Search both sides and find which causes we ruled out back then and how we verified the fix.

An error message, a function name or a few keywords are enough to start. To see where the two agents disagreed, `compare_views` lays out both discussions on one timeline.

## Find one sentence in thousands of turns

In one test on the author's machine, Claude Code and Codex had accumulated **435 main sessions and 5,104 turns**. The first full index build took about **70 seconds**, and a single keyword search about **0.01 seconds**.

These are local search times only; the agent still needs time to read the material and write its answer. For the measured scale and environment, see the [design document](docs/design.zh-CN.md) (in Chinese).

## Where does your history go?

- **Indexed locally.** mergechat only reads the original session files, searches them on your machine with SQLite FTS5 and updates the index incrementally in the background. Chinese text is indexed as overlapping two-character chunks.
- **Read on demand.** The current agent can see your original messages, answers, progress notes, tool calls and file changes, as well as any thinking text or reasoning summaries already stored in the original records. Long content can be read page by page.
- **Mind your privacy.** mergechat itself never calls an LLM API, but whatever the tools return enters the current agent's context. Common credentials are filtered before indexing, yet the index may still contain sensitive information, and copies may remain after you delete the original sessions. Keep the index directory safe.

## Tools

| Tool | What it does |
|---|---|
| `search_sessions` | Keyword search across both histories, filtered by source (claude / codex / all), project, time range and whether to search thinking; returns session ID, turn, time and a snippet |
| `list_sessions` | Lists sessions from both sides on one timeline (for requests like "that Codex session from yesterday") |
| `read_session` | Reads a condensed transcript of one session page by page, with or without thinking and tool calls |
| `pull_thread` | The main entry point for picking up a discussion: given a session ID and turn, or just keywords, it pulls out a complete discussion |
| `compare_views` | Runs the same keywords against both sides and groups the results by source for comparison |
| `index_status` | Index size, session and turn counts per source, and last update time |

Tool descriptions and output are currently in Chinese. Your agent reads them and still answers in your language.

## Quick start

### Option 1: Let your agent install and configure it

**1. Get the source.** Download and unzip the ZIP from GitHub, or run:

```bash
git clone https://github.com/olivercheng-backend/mergechat.git
```

**2. Open Claude Code or Codex in the project directory and say:**

> Read the "Installation guide for AI agents" in README.md and connect mergechat to Claude Code and Codex. Check the environment and any existing configuration first, and after installing, verify that each side can find the other's sessions.

Requires Python 3.14 or later. The agent can check your environment, build the index and configure the clients for you. Whether you need to approve commands or restart manually depends on your client settings. If you only use one client, just name that one.

<details>
<summary><strong>Installation guide for AI agents</strong> · expand to see the 8 steps</summary>

Only read the original session files. Keep the user's existing configuration and instructions. Never show secrets or whole configuration files in your replies.

1. **Confirm the location.** Determine the absolute path of this repository (`<repo>` below) and which clients to connect. The virtual environment's Python is `<repo>\.venv\Scripts\python.exe` on Windows and `<repo>/.venv/bin/python` on macOS / Linux. Testing so far has mainly been on Windows. Replace every placeholder with a real value, and quote paths containing spaces according to the current shell's rules.
2. **Prepare Python 3.14+.** Check for an existing virtual environment first. If a new one is needed, find a suitable interpreter with `python --version`, `python3 --version`, or `py -3.14 --version` on Windows, and create the environment in the repository root, e.g. `python -m venv .venv` (replace `python` with the interpreter you found). If only uv is available, `uv venv --python 3.14 .venv` fetches an interpreter and creates the environment. If neither is available, tell the user what is missing and continue once the environment is ready.
3. **Locate the session and index directories.** Check existing settings in the priority order given under [Configuration](#configuration), and confirm Claude Code's `projects` directory and Codex's session database or `sessions` directory. If they can't be found, check for custom paths first. Keep "which histories to index" separate from "which clients to register". Reuse an existing index location; a first install uses `~/.mergechat/index` by default.
4. **Build the index.** For custom locations, first set the matching `MERGECHAT_CLAUDE_HOME`, `MERGECHAT_CODEX_HOME` or `MERGECHAT_INDEX_DIR`. From the repository root, run `scripts/build_index.py` with the virtual environment's Python, then check the index location, the number of parse failures and the session count per source. Directories you don't set keep their defaults.
5. **Connect Claude Code.** Run `claude mcp list` to see whether `mergechat` already exists. If it does and works, keep it; if it needs replacing, explain the differences and get confirmation first. For a new registration, use the command from [manual step 3](#3-connect-claude-code). For custom paths, add `-e NAME=absolute-path` after the server name `mergechat` and before `--`, one `-e` per variable.
6. **Connect Codex.** Find `config.toml` as in [manual step 4](#4-connect-codex). Back up an existing file first. If `[mcp_servers.mergechat]` already exists, review the differences and, once confirmed, update only that section so it isn't defined twice. For custom directories, pass the paths explicitly as in the [configuration example](#configuration). If you are Codex doing the install, save the configuration, then ask the user to quit Codex completely, reopen it and check that the settings survived.
7. **Add usage instructions.** Ask the user whether to add the instructions from [manual step 5](#5-tell-your-agents-when-to-use-it) to the matching client's `CLAUDE.md` or `AGENTS.md`. With their consent, append only what's missing.
8. **Verify.** In each connected client, follow [Verify the installation](#verify-the-installation) to check the index and search results. If only one client is configured, check the expected data sources in that client. Clearly list what has been verified and what still needs checking after a restart.

</details>

### Option 2: Manual installation

#### 1. Prepare the environment

Requires **Python 3.14 or later** (it uses `compression.zstd` from the standard library). The commands below use Windows PowerShell. Replace `<repo>` with the absolute path of your clone.

```powershell
git clone https://github.com/olivercheng-backend/mergechat.git
cd mergechat
python -m venv .venv
```

#### 2. Build the index

```powershell
.\.venv\Scripts\python.exe scripts\build_index.py
```

Check the index location, session counts and parse failures in the output. The first build takes longer the more history you have; after that, the server keeps the index up to date in the background.

#### 3. Connect Claude Code

```powershell
claude mcp add --scope user mergechat -- "<repo>\.venv\Scripts\python.exe" "<repo>\scripts\serve.py" --stdio
```

If you use custom directories, see the [configuration example](#configuration) before registering.

#### 4. Connect Codex

Quit Codex completely first, so the running client doesn't write the old configuration back. Open `~/.codex/config.toml` (or `<CODEX_HOME>/config.toml` for a custom location) and add the section below. If a section with the same name exists, update it instead.

```toml
[mcp_servers.mergechat]
command = '<repo>\.venv\Scripts\python.exe'
args = ['<repo>\scripts\serve.py', '--stdio']
startup_timeout_sec = 30
tool_timeout_sec = 60
```

With the default directories, this configuration works as is. With custom paths, set them explicitly with `env` so the client and your terminal don't end up reading different directories. See the [configuration example](#configuration).

#### 5. Tell your agents when to use it

Optional. Add the instructions below to Claude Code's `CLAUDE.md` and Codex's `AGENTS.md` so the agents know when to look up history.

```markdown
## Claude / Codex session history (mergechat)

- When I say "we talked about this before", "check the Codex (or Claude) chat about xxx" or "let's continue that discussion", find the original conversation with the mergechat tools first instead of answering from memory.
- Finding sessions: use `search_sessions` by content, `list_sessions` by time or project.
- Continuing a discussion: use `pull_thread` to pull out that discussion and read it before continuing; if you need more context, page through it with `read_session`.
- Comparing both sides: use `compare_views`.
- When searching history, skip the session currently in progress.
```

### Verify the installation

Restart the connected clients, check the paths first, then try a real search.

> Call mergechat's `index_status` and tell me the index location and how many sessions Claude Code and Codex each have.

If both clients are connected, check that they report the same index path. With only one client connected, you can still search the other side's history as long as it's on this machine and indexed. If an expected source is missing, check the [session and index directories](#configuration), then the number of failures from the index build.

> Find the most recent session on the other side that discussed "order retries", tell me what was finally decided, and name the session title and turn.

Replace "order retries" with something you actually discussed. Check the quoted original text to confirm the agent found the right session.

### Try it in a terminal

Once the index is built, you can try the search tools from the repository root.

```powershell
.\.venv\Scripts\python.exe scripts\search.py keyword
.\.venv\Scripts\python.exe scripts\search.py --list --project myproject
.\.venv\Scripts\python.exe scripts\search.py --pull keyword
.\.venv\Scripts\python.exe scripts\search.py --compare keyword
.\.venv\Scripts\python.exe scripts\search.py --status
```

## Configuration

Paths are resolved from left to right. Directory variables starting with `MERGECHAT_` affect only mergechat. When you set directories while registering a client, use real absolute paths.

| Purpose | Read first | Then | Default |
|---|---|---|---|
| Claude Code data directory | `MERGECHAT_CLAUDE_HOME` | `CLAUDE_CONFIG_DIR` | `~/.claude` |
| Codex data directory | `MERGECHAT_CODEX_HOME` | `CODEX_HOME` | `~/.codex` |
| Index directory | `MERGECHAT_INDEX_DIR` | — | `~/.mergechat/index` |
| HTTP mode port | `MERGECHAT_PORT` | — | `47821` |

<details>
<summary>Custom directory example · make both clients share one index</summary>

The example uses Windows paths. Keep only the variables you actually need to override, and use the same paths when you first build the index.

**Claude Code:** pass the environment variables after the server name and before `--`.

```powershell
claude mcp add --scope user mergechat -e "MERGECHAT_CLAUDE_HOME=D:\AI\Claude" -e "MERGECHAT_CODEX_HOME=D:\AI\Codex" -e "MERGECHAT_INDEX_DIR=D:\AI\mergechat\index" -- "<repo>\.venv\Scripts\python.exe" "<repo>\scripts\serve.py" --stdio
```

**Codex:** add one line inside `[mcp_servers.mergechat]`. If an `env` line already exists, merge the variables into it and keep the other settings.

```toml
env = { MERGECHAT_CLAUDE_HOME = 'D:\AI\Claude', MERGECHAT_CODEX_HOME = 'D:\AI\Codex', MERGECHAT_INDEX_DIR = 'D:\AI\mergechat\index' }
```

</details>

### Two ways to run

- **stdio (recommended):** Claude Code / Codex start the process on demand. No port, no network. The steps above use this mode.
- **Resident HTTP:** start `scripts\serve.py` without arguments to listen on `http://127.0.0.1:47821/mcp` (Streamable HTTP). On Windows you can also double-click `启动.bat` to run it minimized.

## How it works

```
Claude Code  ~/.claude/projects/**/*.jsonl ──┐
                                             ├─► parse ─► clean ─► SQLite + FTS5 index ─► MCP tools ─► Claude Code / Codex
Codex  ~/.codex/thread_history_*.sqlite ─────┤
       ~/.codex/sessions/**/*.jsonl(.zst) ───┘
```

1. **Parse:** both formats are unified into `Session` and `Turn` (one turn = one user message plus everything the agent did in response). For Codex, the newer SQLite session database is the main source, with the older rollout files (including zstd-compressed ones) as a fallback. Turns duplicated by forks and resumed sessions are deduplicated by message ID.
2. **Clean:** content injected by either client (system reminders, AGENTS.md instructions, environment context and so on) is stripped, base64 images are removed, overly long tool output is truncated and credentials are filtered.
3. **Index:** SQLite FTS5. Chinese text is split into overlapping two-character chunks and queries become phrase matches, which behaves much like "the original text contains this string".
4. **Serve:** the MCP protocol is implemented with the standard library, supports both stdio and Streamable HTTP transports, and updates the index incrementally on a timer.

## Roadmap

- [x] Parsing and cleaning for both session formats
- [x] Keyword index, incremental updates, MCP server
- [x] `pull_thread` and `compare_views` for picking up discussions
- [ ] Semantic search: bge-m3 embeddings + RRF fusion, with optional bge-reranker reranking
- [ ] Claude Code and Codex calling each other

## Development

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest
```

Design document (in Chinese): [docs/design.zh-CN.md](docs/design.zh-CN.md).

## Support mergechat

If it saved you from copying one long conversation, consider giving mergechat a ⭐ Star. And tell us in Issues which task you'd most like two agents to hand off to each other.

## License

[GPL-3.0-or-later](LICENSE)
