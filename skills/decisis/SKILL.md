---
name: decisis
description: Use when working in a repository that contains a .decisions/ directory - before editing any file, and when asked why code is written a certain way. Provides the recorded constraints, verified dead ends, and design decisions that bind this codebase, plus the rules for recording new ones.
---

# Decisis 判例库

仓库根目录有 `.decisions/` 就说明本项目在用 Decisis。里面记录着**已确立的约束**、
**已验证的死路**和**设计决策**。它不是文档，是有强制力的东西。

## 怎么调用

优先 `dcs`；不在 PATH 上时用仓库内 vendor 的引擎：

```bash
dcs before-change src/foo.py          # 首选
python3 tools/decisis/decisis.py before-change src/foo.py   # vendor 回退
```

不确定用哪个就先 `command -v dcs`。两者功能完全一致。

## 你必须做的

**1. 改任何文件之前，先跑 `before-change`**

```bash
dcs before-change <path>
```

它会列出该文件受哪些硬约束、哪些方案已被验证行不通。**跳过这一步的直接后果是
重新走一遍已经被证伪的方案**——浪费的是整个 context window，不是几秒钟。

在 Claude Code 上有 hook 会自动注入热区约束，但那有 1KB 硬上限且只含
invariant / refutation。要看完整的决策背景（含 `decision` 冷区）仍需主动调用。

**2. 提交必须带 `Decision-ID` trailer**

```
Decision-ID: none          # 与任何已记录决策都无关：格式化 / rename / 依赖升级
Decision-ID: 01M0N3ZE...   # 新建的决策，或本次改动在执行的已有决策
```

`none` 只用于和任何记录都无关的改动。**修 bug、补校验、实现某条记录要求的行为时，
引用那条记录的 id**——哪怕你没有新建记录。写成 `none` 会切断反向链路。

**3. 产生新决策时起草一条记录**

```bash
echo '{...}' | dcs new      # 输出里直接给出可粘贴的 Decision-ID
```

把它和代码放进**同一个 PR**，由人 review。

## 起草记录的硬性规则

- **`evidence` 不能为空。** 必须是可验证的外部产物：issue 链接、事故编号、benchmark 输出、
  被 revert 的 commit hash、讨论纪要的具体章节。**编不出证据就不要建记录**——
  `dcs check` 会拒绝，而且没有证据的 rationale 比没有 rationale 更有害。
- **不要写数值化的自评置信度。** 一个未校准的数字会让编造的 rationale 看起来更可信。
  不确定的东西写进 `uncertainty`，用自然语言说清「什么没验证」。
- **不要修改已有记录的正文。** 允许的只有状态迁移：
  - 旧决策**错了** → 新建一条填 `supersedes`，旧的置 `superseded`
  - 旧决策**没错、只是不再承重** → `dcs archive <id> "理由"`
  - **不要自己指定 `id`**，省略该字段由 dcs 生成 ULID
- **锚点尽量收窄到符号。** 写之前跑 `dcs symbols <file>` 看有哪些可锚定符号。
  只支持 `.py`；但别为减噪硬收窄泛化约束——漏掉一条 invariant 比多显示几条噪音贵得多。
- **`intent.invalidates_when` 要认真写。** 这是这条记录未来唯一的自动过期依据。
- **宁缺毋滥。** 默认不记录好过默认记录——稀缺资源是后来者的注意力，不是磁盘。

## kind 怎么选

| kind | 含义 | 是否强制注入 |
|---|---|---|
| `invariant` | 必须遵守的约束 | 是（热区） |
| `refutation` | 已验证的死路：试过、不行、别再试 | 是（热区） |
| `decision` | 选了什么 / 否了什么 / 证据 | 否（冷区，按需查） |

`invariant` 和 `refutation` 必须带 `[[claim]]`，否则 `dcs check` 拒绝——那是机器能比对
约束的唯一依据。写之前跑 `dcs vocab` 复用已有的 subject / predicate，用同义词会让冲突检测漏判。

## 遇到冲突

`dcs check` 报「对立断言」时，说明两条记录对同一 anchor 上的同一 (subject, predicate)
做了相反断言：

```bash
dcs conflicts
dcs adjudicate <A> <B> exception|unrelated|contradiction "理由"
```

**裁定为 `contradiction` 不会让 CI 变绿**——那是确认冲突存在，必须 supersede 其中一条。
裁决一旦写下不可覆盖：记录不可变，所以裁决永久有效。

## 常用命令

```
dcs before-change <path>   编辑前必调
dcs why <path>             这块为什么这么写（也支持 path.py:symbol）
dcs new                    从 stdin 读 JSON 起草记录
dcs check                  校验整个账本（CI 闸门）
dcs history <id>           一条记录的完整生命周期
dcs conflicts              未裁决的约束冲突
dcs symbols <file>         可作为锚点的符号
dcs stale                  归档候选
```
