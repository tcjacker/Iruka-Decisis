# Decisis · 判例

给 agent 和人共用的**决策上下文**层。Git 记录「世界发生了什么变化」，这里记录「为什么必须这样变」。

名字取自 **stare decisis**（遵循先例）：已决之事对后来者有约束力。这套系统的全部词汇本来就是
判例法的词汇 —— `invariant` 是成文法条，`refutation` 是负面判例，`adjudicate` 是裁决，
`supersedes` 是废止但留档，append-only 是判决不可篡改。

支持 Claude Code / Codex / Cursor 三端，零第三方依赖（Python 3.11+ 标准库）。

> **状态**：早期，正在自举 —— 这个仓库用它自己记录自己的设计决策（`.decisions/` 里 15 条不是
> 示例数据，是真实的）。原本是内部工具，因为可能对别人有用而开源。接口会变。

<details>
<summary><b>English</b></summary>

**Decisis** is a decision-context layer shared by humans and coding agents. Git records *what*
changed; Decisis records *why it had to*.

Named after *stare decisis* — the doctrine that settled matters bind those who come after. The
vocabulary is deliberately that of case law: `invariant` = statute, `refutation` = a negative
precedent (tried, failed, don't retry), `adjudicate`/`verdict` = resolving conflicting rules,
`supersedes` = repeal-but-retain, append-only = judgments are never rewritten.

The core claim: the scarce resource is **the attention budget of whoever comes next**, not disk.
Agents produce rationale at near-zero marginal cost, so recording everything destroys the
signal-to-noise ratio. Decisis therefore optimises for curation and retrieval, not capture:

- **Records are append-only.** Wrong decisions get superseded, never edited — "why we believed
  this at the time" is exactly what the next team needs.
- **No evidence, no record.** Every entry must link a verifiable artifact (issue, incident,
  benchmark, reverted commit). This is the anti-hallucination gate. No self-reported confidence
  scores — an uncalibrated number just launders a fabricated rationale.
- **Constraints are pushed, not pulled.** On Claude Code a `PreToolUse` hook injects the
  constraints for the file about to be edited, hard-capped at 1 KB. Agents skip optional tools
  under context pressure; this one they cannot skip.
- **Contradictions are detected deterministically.** Two rules asserting opposite polarity on the
  same subject and overlapping anchors fail CI. No LLM in the gate — a gate that flickers is not
  a gate. Semantic judgment happens once, in a recorded human adjudication.
- **Anchors must be falsifiable.** Path globs that no longer resolve fail CI, which is the point;
  natural-language anchors never break and therefore never warn.

Zero third-party dependencies (Python 3.11+ stdlib only). Docs are currently Chinese; the CLI and
data format are English. Apache-2.0.

</details>

## 分层

| 层 | 是什么 | 注入策略 |
|---|---|---|
| `invariant` | 必须遵守的约束 | **热区** —— 编辑前强制注入 |
| `refutation` | 已验证的死路（试过、不行、别再试） | **热区** —— 强制注入 |
| `decision` | 选了什么 / 否了什么 / 证据 | 冷区 —— 按需查询 |

每条记录都带 `intent.invalidates_when` —— **这是它未来唯一的自动过期依据**。
Decision 永远为真所以永远不过期，这正是 ADR 仓库最终变成坟场的机制性原因。

## 三端的能力差异（重要）

只有 Claude Code 支持「agent 没有选择权」的编辑前注入：

| | 编辑前强制注入 | MCP 自愿查询 | commit/CI 硬闸门 |
|---|---|---|---|
| Claude Code | ✅ PreToolUse hook | ✅ CLI `dcs before-change` | ✅ |
| Codex | ❌ 无等价 hook | ✅ CLI + skill 提示（[实测会调](docs/verification/2026-08-23-codex-mcp.md)） | ✅ |
| Cursor | ❌ 无等价 hook | ✅ CLI + rules 提示 | ✅ |

所以**真正的保证在 commit-msg hook + CI**（三端必经），编辑前注入是 Claude Code 上的额外增益。

Codex 侧做过[实测](docs/verification/2026-08-23-codex-mcp.md)：在完全不提示 decisis 的情况下，
两轮任务它都主动调用了 `before_change`，并在任务违反已记录 refutation 时拒绝执行、要求补证据和
superseding 记录。**但这仍是自愿路径**——两轮成功不构成任何轮次都会调用的保证，结构性差异未变。

## 安装

**需要 Python 3.11+**（标准库 `tomllib`）。macOS 自带的 `/usr/bin/python3` 是 3.9，不满足；
`tools/dcs` 会自动在 PATH 上挑选合适的解释器，找不到时给出明确提示而不是 traceback。

```
sh tools/install.sh
```

Claude Code hook 与 `.mcp.json` 随 repo 提交，clone 即生效。Codex 需手动加 MCP（install.sh 会打印配置）。

## 作为插件安装

插件带 **hook**（编辑前强制注入，仅 Claude Code）和 **skill**（查询与记录规则，两端）。
两端的清单并存在同一个仓库里，互不干扰。

**Claude Code**（`/plugin` 是交互式命令，需在终端 `claude` 会话里执行）：

```
/plugin marketplace add tcjacker/Iruka-Decisis
/plugin install decisis@decisis
```

**Codex**：

```bash
codex plugin marketplace add /absolute/path/to/Iruka-Decisis
codex plugin marketplace list
codex plugin list --available --json
codex plugin add decisis@decisis
```

装完把 `dcs` 链进 PATH：`sh tools/install.sh`。目标仓库那边只需要 `.decisions/`。

清单分布（两端的 marketplace 清单位置不同，容易搞混）：

| 文件 | 作用 | 端 |
|---|---|---|
| `.claude-plugin/plugin.json` | 插件清单（skills + hooks） | Claude Code |
| `.claude-plugin/marketplace.json` | marketplace 清单 | Claude Code |
| `.codex-plugin/plugin.json` | 插件清单（skills） | Codex |
| `.agents/plugins/marketplace.json` | marketplace 清单 | Codex |

## 接入另一个仓库

```bash
cd /path/to/your-repo
python3 /path/to/Iruka-Decisis/tools/decisis.py init
```

会创建 `.decisions/`、把引擎复制进 `tools/decisis/`、装 commit-msg hook，并把 Claude Code hook
与 MCP 配置**合并**进目标仓库已有的 `.claude/settings.json` / `.mcp.json` / `AGENTS.md` / `.gitignore`。

**只合并，不覆盖。** 目标仓库已有的钩子、env、MCP server、AGENTS.md 正文一律保留；
已存在的非 Decisis `commit-msg` hook 只提示不改写。可重复执行，不会重复写入。

`--link` 用绝对路径指向引擎而不复制，**仅供单人试用**——队友 clone 目标仓库后那个路径不存在。

## 命令

> 下面的 `dcs` 需要先跑 `sh tools/install.sh` 链接进 PATH。未安装时用 `python3 tools/decisis.py <命令>` 等价替代。

```
dcs why <path>          这块为什么这么写（人用，onboarding / review）
dcs constraints <path>  只出热区，带 1KB 上限（机器用）
dcs new                 从 stdin 读 JSON 起草记录（agent 用）
dcs check [--strict]    CI 闸门
dcs stats               命中排行 + 冷记录（周会 review 用）
dcs doctor <path>       看 agent 实际会收到什么
dcs conflicts           未裁决的约束冲突
dcs adjudicate A B V 理由   裁决一对冲突
dcs vocab               在用的 claim subject / predicate
dcs stale [--days=N]    归档候选
dcs archive <id> 理由    冷藏 · unarchive <id> 理由 召回
dcs before-change <p>   编辑前必调：这个文件受什么约束（agent 用）
dcs history <id>        完整生命周期：状态迁移事件 + 引用它的提交 + 参与过的裁决
dcs symbols <file>      该文件里可作为锚点的符号
```

## 锚点：文件级与符号级

```toml
[anchor]
paths   = ["tools/ledger.py"]
symbols = ["render_injection", "injection_for"]   # 留空 = 整个文件
```

`symbols` 非空时，只有当改动**落在这些符号上**才会命中。改动区域取自 Edit 工具的
`old_string`，用标准库 `ast` 解析行范围后取交集。`dcs why path.py:symbol` 可按符号查询。

**不确定时一律 fail open**（退回文件级、显示全部）：文件不可解析、语法错误、`old_string`
定位不到、Write 整文件替换、**改动落在模块级导致交集为空（通常是新增函数）**。
最后一条最关键——新增代码时把约束全过滤掉是最危险的方向。

**收窄要克制。** 只有 hot 层会被注入，所以减噪必须收窄 invariant/refutation，
而那恰恰是漏掉代价最大的一类。原则：只在约束确实是函数局部时收窄
（例如「append-only」收窄到写入面，只读命令不需要），泛化的原则性约束保持文件级。

实测效果与负向测试见 [docs/verification/2026-08-23-symbol-anchors.md](docs/verification/2026-08-23-symbol-anchors.md)
——只读命令的注入从 1018 字节降到 0，写入面仍拿到全部相关约束。

## 三种状态

| status | 含义 | 注入 | 冲突检测 | `dcs why` |
|---|---|---|---|---|
| `active` | 生效中 | ✅ | ✅ | ✅ |
| `superseded` | 被新记录取代（它错了） | ✗ | ✗ | ✗ |
| `archived` | 没错，只是不再承重 | ✗ | ✗ | ✅ 降级显示 |

`superseded` 是终态、一次性、幂等，用记录里的字段表示无损。
`archived ↔ active` 是**可重复的循环**，字段表示会覆盖上一次的原因和日期，所以它由
`.decisions/events/<ulid>.toml` 的 append-only 事件流派生 —— 一事件一文件，并发下不冲突，
`dcs history <id>` 可查完整迁移史。记录文件里写 `status = "archived"` 会被 `dcs check` 拒绝。

`dcs archive` 在目标是**未裁决 tier-1 冲突当事方**时会拒绝执行 —— 否则归档就成了矛盾检测的后门
（比伪造 verdict 还省事）。

归档是**锚点腐烂的正当出口**。代码删了之后，记录不该让 CI 一直红（改记录违反 append-only，
写 `allow_unresolved` 是撒谎），也不该被删掉（历史仍有价值）。`dcs check` 因此对归档记录豁免锚点校验，
并在报错时直接提示用 `dcs archive`。

`dcs stale` 给出客观的归档候选信号——锚点全部腐烂、或创建超过 60 天且从未被任何检索命中——
但**不自动归档**，判断权留给周会。

## 关于 MCP

**agent 的主访问路径是 CLI，不是 MCP。** `dcs before-change <path>` 和 MCP 的
`before_change` 返回同样的内容，因为二者调用的是 `ledger.py` 里同一批函数——
MCP 层没有新增任何能力，却贡献了接入过程中最大的两处摩擦（Codex / Cursor 手写配置）
和一类进程模型 bug（server 的 cwd 决定它读哪个仓库的账本）。

`tools/mcp_server.py` 仍保留，但不进插件、不进 `dcs init` 默认路径。需要时：

```
dcs init --with-mcp
```

## 矛盾检测

多 agent 并发下，两条语义对立的约束落在同一路径上时 **git 不会冲突**（是两个不同的新文件），
会静默合并。检测分两层，并把「检测」和「裁决」分开 —— CI 闸门必须是确定性的，不能在里面跑 LLM：

| 层 | 依据 | 误报 | CI 行为 |
|---|---|---|---|
| tier 1 | `[[claim]]` 结构化断言：同 subject + 同 predicate + 反 polarity + anchor 相交 | 零 | **阻塞** |
| tier 2 | 词法启发式：共享 ≥3 个稀有词且语气极性相反 | 有 | 仅警告 |

`dcs check` 会校验每个 verdict 文件：文件名与 `a`/`b` 一致、指向的记录存在、`verdict` 取值合法、
消音类裁决必须有 `reason`、`decided` 是合法日期。当前检测不到对应冲突的裁决报 warning 而非 error
——对方可能已被归档或 superseded，那是正确的历史裁决，不该让 CI 变红。

裁决结果落在 `.decisions/verdicts/`。因为记录不可变，**裁决永久有效** —— 一次误报只需裁决一次，
不会变成反复出现的噪音。裁定为 `contradiction` 不消音（那是确认，不是解决），必须 supersede 其中一条。

冲突还会反向影响注入：命中路径上存在未裁决冲突时，hook 注入的文本会给双方打 ⚠ 并把它们排到最前
—— 给 agent 塞两条互相矛盾的法律而不告知，比不塞更糟。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

标准库 unittest，零依赖，已接进 CI。**只为真实发生过的缺陷写用例**——
`dcs new` 的写入安全边界、重复编辑区域的 fail open、嵌套符号查询、merge commit 的 trailer 校验、
按字节而非字符的注入预算。不追覆盖率。

## 硬性规则（`dcs check` 会强制）

1. `evidence` 不得为空 —— 无外部证据的 rationale 不予登记（反幻觉闸门）
2. 记录 append-only —— 演化用 `supersedes`，不原地改
3. 锚点必须解析得到真实文件 —— 匹配不到即报错（锚腐烂检测）
4. 不写数值化自评置信度 —— 不确定的写进 `uncertainty`
5. 记录 id 由系统生成（26 位 ULID），创建独占，**绝不覆盖已有记录**

## 怎么判断它活着

**唯一重要的指标是「人主动 `dcs why` 的次数」。** agent 命中是被动的（hook 强制注入，
命中不代表有用）；人主动查是真需求。这个数字上不去，说明系统没活。

`dcs stats` 里「从未被查询过」那批是周会淘汰的起点。命中计数存本地 `.hits.jsonl`（不入库）。

## 已知缺口

- 符号级锚点只支持 `.py`（标准库有 `ast`）；其他语言仍是文件级
- 新增函数时改动落在模块级，靠 fail open 兜住而非精确匹配
- tier 2 启发式对中文分词很粗（bigram），阈值调保守了，宁可漏报
- claim 的 subject / predicate 靠 `dcs vocab` 人工收敛，没有强制词表（词表文件会造成并发写冲突）
- Trace 层（session 全文归档）未实现
- 命中统计是本地的，没有团队维度数据

设计讨论见 [docs/discussion/2026-08-22-decision-infra.md](docs/discussion/2026-08-22-decision-infra.md)。

## 许可

Apache-2.0，见 [LICENSE](LICENSE)。
