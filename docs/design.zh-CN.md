# mergechat 设计文档

> 本文记录 mergechat 的设计目标、数据来源、实现方式和关键取舍。安装和使用见 [README](../README.zh-CN.md)。
>
> 当前版本 0.3.0。文中的数据规模来自作者本机的一次全量实测（2026 年 12 月）。

## 一、要解决的问题

照常在 Claude Code 和 Codex 里聊天、干活，不额外开任何界面。在一边直接说：

> 去看下 Codex（或 Claude）里关于 xxx 的聊天，我们接着之前的讨论，接下来怎么怎么做。

这边的助手就能自己找到那段会话，读到原文和当时的思路，然后接着讨论、评判、往下做。

三层都是核心：

1. **搜得到**：两边全部历史会话可检索，可按项目、来源、时间筛选。目前是关键词检索，语义检索在规划中。
2. **读得到**：对话原文、工具调用、思考过程（原始记录里有多少就读多少）。
3. **接得上**：把找到的讨论整理成可以接着讨论或评判的格式，交给当前助手。

交接摘要只做辅助，不作为主路径。

## 二、数据来源

作者本机实测（M1 全量解析结果）：

| | Claude Code | Codex |
|---|---|---|
| 位置 | `<CLAUDE_HOME>\projects\<项目>\<会话id>.jsonl`，子代理在 `<项目>\<会话id>\subagents\*.jsonl` | 主：`<CODEX_HOME>\thread_history_1.sqlite`（条目）+ `state_5.sqlite`（标题、目录、来源）；备用：`sessions\`、`archived_sessions\` 下的 `rollout-*.jsonl` / `.jsonl.zst` |
| 保留期限 | 默认只保留 30 天，更早的会话会被 Claude Code 自动删除；可在 `<CLAUDE_HOME>\settings.json` 里设 `"cleanupPeriodDays"` 延长 | 实测保留了 8 个多月的历史 |
| 主会话 | 102 个，1868 轮 | 333 个，3236 轮 |
| 子代理 / 审查员 | 子代理 11 个 | 子代理 11 个；审查员（`guardian_review`）472 个，默认不参与搜索 |
| 思考过程 | thinking 块 6399 个，808 个有正文；带思考的轮 252 | 推理 14325 条，4611 条有摘要；带思考的轮 1354 |
| 工具调用 | 7597 次 | 18202 次 |
| 重复轮 | 24（续接 / 分叉复制），按消息 id 去重 | 817（分叉线程在 SQLite 里复制了父线程条目），按条目 id 去重 |
| 过滤凭据 | 115 处 | 1085 处 |
| 清洗后文字 | 约 830 万字 | 约 2090 万字（主会话），大头是工具输出 |

**为什么 Codex 以 SQLite 为主**：Codex 新版把会话历史迁进了 `thread_history_1.sqlite`。实测 779 个线程里，大部分的原始 jsonl 已经不在或被压缩；SQLite 里的用户消息是原话，推理摘要也在里面，并且实时更新。rollout 文件只作为补充，用来覆盖没进 SQLite 的旧会话。

两边用户消息里都混有客户端注入的内容，解析时剔除：

- **Claude**：`isMeta` 消息（图片占位、技能说明等）、`<system-reminder>`、`<local-command-caveat>`、`<ide_opened_file>`、`[Request interrupted by user]`（改为标记上一轮被打断）。斜杠命令还原成 `/命令 参数`；后台任务通知、上下文压缩摘要单独成轮。
- **Codex**：`# AGENTS.md instructions`、`<environment_context>`、`<INSTRUCTIONS>`、浏览器状态、图片标记、审查员的 `>>> ...` 段落；附件清单、引用批注后面只取 `## My request:` / `## My request for Codex:` 之后的部分（引用批注作为上下文保留 500 字）；向用户提问的回答还原成“问 / 答”；语音会话交接（`<realtime_delegation>`）、自动化任务（`<heartbeat>`）作为非用户发起的一轮保留。

## 三、产品形态

- **本地 MCP 服务**，两种传输方式：
  - **stdio（默认）**：由 Claude Code / Codex 按需拉起进程，不占端口、不走网络。
  - **常驻 HTTP（可选）**：单进程监听 `127.0.0.1`，Streamable HTTP；带 Origin 头且不是本机来源的请求一律拒绝（防 DNS 重绑定）。
- 两种方式都在后台定时增量更新索引；索引只有一个写入方。
- **不做网页**，只通过 Claude Code 和 Codex 里的对话使用。
- 原始会话文件只读，不改不复制。

## 四、数据处理

1. **解析**：两种格式统一成 `Session` 和 `Turn`。
   - `Session`：来源、会话 id、工作目录、项目、标题、起止时间、模型、类型（主会话 / 子代理 / 审查员）、父会话、分叉来源。
   - `Turn`（一轮 = 用户一问 + 助手全部回应）：用户原话、最终回答、过程说明、思考、工具调用（名称、参数摘要、结果摘要）、改动的文件、是否被打断。
   - 最终回答和过程说明：Codex 自带 `final_answer` / `commentary` 标记；Claude 按位置区分，最后一次工具调用之后的文字算最终回答，之前的算过程说明。
2. **清洗**：去掉 base64 图片和附件；过长的工具输出截断；过滤凭据、Cookie、Token、`auth.json` 内容。
3. **切段**：以一轮为单位；思考单独存一个字段，搜索时可选是否包含。
4. **索引**：SQLite + FTS5。中文按相邻两字切分（“温湿度监测” → 温湿 湿度 度监 监测），查询转成短语匹配，效果接近“原文里包含这串字”。不依赖分词库。
5. **增量**：按文件大小和修改时间（Codex SQLite 按线程指纹）发现变化，只重新解析变化的部分；分叉、续接复制出来的重复轮标记后不进全文索引。原始文件被客户端清理后，索引里的会话仍然保留。

### 索引存放和大小

- 位置：默认 `~/.mergechat/index/`，可用环境变量 `MERGECHAT_INDEX_DIR` 改；日志放在它上一级的 `logs/`。
- 实测：全量建索引约 70 秒，关键词索引约 100 MB，单次搜索约 0.01 秒，后台增量更新约 0.4 秒。索引大小随聊天量线性增长。

## 五、MCP 工具

| 工具 | 作用 |
|---|---|
| `search_sessions` | 搜两边历史。参数：query、source（claude/codex/all）、project、时间范围、是否搜思考、top_k。返回会话、第几轮、时间、片段 |
| `list_sessions` | 按项目或时间列出两边会话，合并成一条时间线（解决“昨天 Codex 那个”这类说法） |
| `read_session` | 分页读一次会话的精简原文，可选带不带思考和工具调用 |
| `pull_thread` | 接续的主入口：给会话 id 和轮次（或直接给关键词），返回“起点问题 → 逐轮讨论（用户、思考、过程说明、回答）→ 最后的结论 → 改过的文件 → 状态 → 待办线索”。起点完整给出，其余轮超长时截断；给了关键词时标出命中轮，话题转开（最后一个命中轮之后再过一轮仍没提到）就停，并列出前后其他提到这个话题的轮。待办线索是按关键词从最后两轮回答里摘的原句，不是总结 |
| `compare_views` | 同一话题两边各自怎么讨论的：同一组关键词分别搜两边，按来源分组（每个会话合成一条，带命中轮次和摘录），附两边混排的时间线 |
| `index_status` | 索引位置和大小、各来源会话数和轮数、最近更新时间 |

工具返回的都是精简文本，不是原始 JSON：模型读得快，token 也省。每条结果都带会话 id 和轮次，方便下一步精确定位。

## 六、使用流程

在 Claude Code 里说：“去看下 Codex 里视频解析那段聊天，我们接着讨论，接下来改成按章节切。”

1. Claude 调 `search_sessions(query="视频解析", source="codex")`，或者调 `list_sessions` 按时间找；
2. 调 `pull_thread` 拿到那段讨论的原文、思路、结论、没做完的事；
3. 直接接着讨论、评判，然后往下做。

在 Codex 里说“看下 Claude 里 xxx”也是同一套流程。在两边的 `CLAUDE.md` 和 `AGENTS.md` 里各加一小段说明，助手听到“去看下另一边”“之前聊过”“接着讨论”时就会主动调这些工具（说明文字见 README）。

## 七、模型和 token

- 服务本身不调用任何大模型 API，不占 Claude 和 Codex 的额度；工具返回的内容会进入当前助手的上下文。
- 工具输出有上限：`search_sessions` 默认 8 条、每条摘录约 300 字；`read_session` 每页约 6000 字；`pull_thread` 默认约 10000 字（最多 20000），一次拉完一段讨论；`compare_views` 每边默认 4 个会话（最多 10）。

## 八、思考过程

- **Claude**：有正文的 thinking 全部入库。
- **Codex**：加密推理解不开，只能读推理摘要。默认设置下很少保存摘要（作者实测 536 次思考只有 22 次留下摘要）。在 `<CODEX_HOME>\config.toml` 加 `model_reasoning_summary = "detailed"`，之后的新会话都会保存推理摘要，存储量预计每月多 1–8 MB；删掉这一行即恢复。过程说明（commentary）照常入库。

## 九、里程碑

- ✅ **M0 设计**：本文档。
- ✅ **M1 解析层**：两种解析器、统一模型、清洗、凭据过滤；用全部真实会话跑一遍，输出统计。
- ✅ **M2 索引和检索（关键词版，只用标准库）**：SQLite + FTS5，中文二字切分；增量更新；`search_sessions`、`list_sessions`、`read_session`、`index_status`；MCP 协议用标准库实现（stdio + 常驻 HTTP）。
- ✅ **M3 接续**：`pull_thread`、`compare_views`；`CLAUDE.md` / `AGENTS.md` 说明段；Codex 推理摘要配置。
- ⬜ **M2b 语义检索**：bge-m3 向量 + RRF 混合，可选 bge-reranker 重排；向量化在本机 GPU 上跑，空闲时释放显存。等关键词检索经常出现“明明聊过却搜不到”时再加。届时预计索引增加约 50 MB 向量（工具输出只进全文库、不做向量化）。
- ⬜ **M4（可选）**：Claude Code 和 Codex 互相调用（例如通过 `codex mcp-server`）。
- ⬜ **交接摘要（可选）**：`write_handoff` / `read_handoff`，由当前会话的模型写或读交接摘要，看使用情况再定。

## 十、代码结构

```
mergechat/
  config.py          路径和各项上限
  model.py           Session、Turn、ToolCall
  clean.py           去图片、截断、凭据过滤、注入内容识别
  sources/claude.py  Claude Code 会话解析
  sources/codex.py   Codex 会话解析（SQLite 主路径 + rollout 备用路径）
  sources/__init__.py 统一入口
  index/terms.py     中文二字切分、查询表达式
  index/store.py     索引库表结构、写入、去重
  index/indexer.py   增量扫描
  tools.py           六个工具的实现和描述
  server.py          MCP 协议（JSON-RPC）、HTTP 和 stdio 两种传输、后台增量更新
scripts/
  scan_stats.py      全量解析统计
  build_index.py     建索引 / 增量更新
  search.py          终端里试用各个工具（--pull、--compare 对应两个接续工具）
  serve.py           启动 MCP 服务
启动.bat             Windows 下最小化窗口启动常驻 HTTP 服务
tests/               用模拟的真实格式小样本做测试
```

## 十一、验证

- **单元测试**：两种格式的样本（含 thinking、工具调用、图片、凭据、注入内容、被打断），检查解析和过滤；共 23 个。
- **全量统计**：和第二节的实测数字对得上。
- **检索验收**：10 条真实问题，两边都要有命中，人工核对。
- **端到端**：在 Claude Code 里说“去看下 Codex 的 xxx 聊天，接着讨论”，在 Codex 里反过来说一遍，都能找对会话并接上。
- **增量**：服务开着时新聊几轮，一分钟内能搜到。

## 更新日志

- **0.3.0**：开源发布（GPL-3.0-or-later），中英双语 README，含“给 AI 的安装说明”。默认路径改为 `~/.claude`、`~/.codex`、`~/.mergechat/index`，都可用环境变量覆盖。
- **M3**：新增 `pull_thread`、`compare_views`，不新增依赖。
- **M2**：关键词检索版。为了零依赖，不用 jieba（中文改用二字切分），不用官方 mcp 包（协议用标准库实现），语义检索推迟到 M2b。默认改用 stdio 接入两边，常驻 HTTP 保留备用。
- **M1**：解析层完成。实测发现 Codex 历史主要在 `thread_history_1.sqlite`，改为 SQLite 主路径 + rollout 备用路径。
- **M0**：设计初版。
