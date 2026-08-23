# 本仓库使用 Decisis（判例）

`.decisions/` 里记录了本项目所有已确立的**约束**、**已验证的死路**和**设计决策**。
它不是文档，是有强制力的东西。

## 你必须做的

1. **改任何文件之前**，调用 MCP 工具 `before_change(path)`。
   没有 MCP 时用命令行：`dcs why <path>`
   —— 忽略这一步的直接后果是重新走一遍已经被证伪的方案，浪费整个 context window。

2. **提交时必须带 `Decision-ID` trailer**，否则 commit-msg hook 会拒绝：
   ```
   Decision-ID: none          # 与任何已记录决策都无关：格式化 / rename / 依赖升级
   Decision-ID: 01M0N3ZE...   # 新建的决策，或【本次改动在执行的已有决策】
   ```
   **`none` 只用于和任何记录都无关的改动。** 修 bug、补校验、实现某条记录要求的行为时，
   引用那条记录的 id —— 哪怕你没有新建记录。写成 `none` 会切断反向链路：
   从 commit 能查到决策，但从决策查不到「它到底被哪些改动执行过」。
   用 `dcs history <id>` 可以看一条记录被哪些提交引用过。

3. **产生了新的设计决策时**，起草一条记录（人不写 TOML，你来写）：
   ```
   echo '{...}' | dcs new
   ```
   **不要自己指定 `id`** —— 省略该字段由 dcs 生成 ULID。指定非 ULID 或已存在的 id 会被拒绝。
   然后把它和代码放进**同一个 PR**，由人 review。

## 起草记录的硬性规则

- **`evidence` 不能为空。** 必须是可验证的外部产物：issue 链接、事故编号、benchmark 输出、
  被 revert 的 commit hash、讨论纪要的具体章节。**编不出证据就不要建记录** —— `dcs check` 会拒绝，
  而且没有证据的 rationale 比没有 rationale 更有害。
- **不要写数值化的自评置信度。** 不确定的东西写进 `uncertainty`，用自然语言说清楚「什么没验证」。
- **不要修改已有记录的正文。** 允许的修改只有状态迁移：
  - 旧决策**错了** → 新建一条填 `supersedes`，旧的置 `superseded` + `superseded_by`
  - 旧决策**没错、只是不再承重**（代码删了 / 长期无人查）→ `dcs archive <id> "理由"`
  - 归档记录不再注入、不参与冲突检测，但 `dcs why` 仍会返回。召回：`dcs unarchive <id> "理由"`
  - 归档是**事件**不是字段：`dcs archive` 会在 `.decisions/events/` 追加一条，历史不会被覆盖。
    **不要手写 `status = "archived"`**，`dcs check` 会拒绝。查完整迁移史用 `dcs history <id>`
  - 记录若是未裁决 tier-1 冲突的当事方，`dcs archive` 会拒绝 —— 先裁决，别用归档绕过
- **锚点腐烂时不要改记录，也不要写 `allow_unresolved`。** 它约束的代码删了，正确操作是归档。
- **`intent.invalidates_when` 要认真写。** 这是这条记录未来唯一的自动过期依据。
- **kind 选择**：`invariant`（必须遵守的约束）/ `refutation`（试过、不行、别再试）/
  `decision`（选了什么、否了什么）。
- **`invariant` 和 `refutation` 必须带 `[[claim]]`**，否则 `dcs check` 拒绝。这是机器能比对约束的唯一依据：
  ```toml
  [[claim]]
  subject   = "db-access"            # 受约束的主题
  predicate = "through-repository"   # 断言的性质
  polarity  = "must"                 # must | must_not
  ```
  **写之前先跑 `dcs vocab`**，复用已有的 subject / predicate。用同义词（`db-access` vs `database-access`）
  会让冲突检测漏判 —— 这比不写还危险，因为它给人一种已经检查过的错觉。
- **锚点尽量收窄到符号。** `anchor.symbols` 非空时只在改动落到这些符号上才生效：
  ```toml
  [anchor]
  paths   = ["tools/ledger.py"]
  symbols = ["render_injection", "injection_for"]   # 留空 = 整个文件
  ```
  写之前跑 `dcs symbols <file>` 看有哪些可锚定符号。只支持 `.py`；其他语言别写 symbols，
  `dcs check` 会拒绝（不可证伪的锚点）。**但别为了减噪硬收窄泛化约束**——
  只有确实是函数局部的才收窄，漏掉一条 invariant 比多显示几条噪音贵得多。
- **宁缺毋滥。** 默认不记录好过默认记录 —— 稀缺资源是后来者的注意力，不是磁盘。

## 遇到冲突时

`dcs check` 会报出「对立断言」：两条记录对同一 anchor 上的同一 (subject, predicate) 做了相反的断言。

```
dcs conflicts                                        # 看未裁决的
dcs adjudicate <A> <B> exception    "理由"           # B 是 A 的合法例外 → 消音
dcs adjudicate <A> <B> unrelated    "理由"           # 误报 → 消音
dcs adjudicate <A> <B> contradiction "理由"          # 确认是真冲突 → 不消音
```

**裁定为 `contradiction` 不会让 CI 变绿。** 那是确认冲突存在，不是解决它 —— 必须 supersede 其中一条。
裁决一旦写下不可覆盖：记录不可变，所以裁决永久有效，不会反复告警。

## 命令速查

> 下面的 `dcs` 需要先跑 `sh tools/install.sh` 链接进 PATH。未安装时用 `python3 tools/decisis.py <命令>` 等价替代。

```
dcs why <path>          这块为什么这么写
dcs constraints <path>  只出硬约束（带 1KB 上限）
dcs list                全部记录
dcs check               校验（CI 用）
dcs stats               命中排行 / 冷记录 / 已归档
dcs stale               归档候选（锚已腐烂 / 长期无人查询）
dcs archive <id> 理由    冷藏
dcs conflicts           未裁决的约束冲突
dcs history <id>        一条记录的完整生命周期
dcs symbols <file>      该文件里可作为锚点的符号
dcs why <path>:<symbol> 按符号查询
```
