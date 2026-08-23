# 符号级锚点减噪实测（2026-08-23）

## 起因

Claude Code PreToolUse 实机验证时观察到：改 `tools/ledger.py` 一行 docstring，
注入了该文件的全部 5 条约束，其中没有一条与该改动相关。锚点是文件级 path glob，
而本系统的第一性原理是省注意力预算 —— 每次注入都掺噪音直接违背它。

## 机制

`anchor.symbols` 为空 = 文件级（原行为）。非空 = 只在改动落在这些符号上时生效。

改动区域从 Edit 工具的 `old_string` 得到，用标准库 `ast` 解析出符号的行范围后取交集。

**两条铁律：**

1. **fail open。** 以下情况一律退回文件级、显示全部：
   - 文件不是可解析类型（目前只有 `.py`）
   - 文件语法错误、读不出
   - `old_string` 在文件里定位不到
   - Write / MultiEdit 多段改动（无单一区域）
   - **改动落在模块级，交集为空集**（通常是新增函数）—— 这条最关键，
     新增代码时把约束全过滤掉是最危险的方向
2. **symbols 必须可证伪。** `dcs check` 校验每个声明的符号仍能解析到；
   声明了 symbols 却没有任何可解析锚定文件的记录直接报错（这些 symbols 永远不生效）。

## 收窄原则

只有 hot 层（invariant / refutation）会被注入，所以减噪必须收窄它们 ——
而那恰恰是漏掉代价最大的一类。因此：

- **只在约束确实是函数局部时收窄。** 例如「append-only」收窄到写入面
  （`to_toml` / `cmd_new` / `_emit_event` / `cmd_archive` / `cmd_unarchive` / `cmd_adjudicate`），
  只读命令不需要它
- 泛化的原则性约束保持文件级
- `decision` 层可放心收窄（不进注入，只影响 `dcs why` 的精度）

## 实测

| 改动位置 | 注入字节 | 命中 | touched |
|---|---|---|---|
| 整文件写入（Write） | 517 | 5 | fail open |
| `ledger.render_injection` | **0** | 1 | `{render_injection}` |
| `ledger.ulid` | 232 | 1 | `{ulid}` |
| `ledger.anchor_hit` | 327 | 2 | `{anchor_hit}` |
| `decisis.cmd_history`（只读命令） | **0**（原 1018） | 3 | `{cmd_history}` |
| `decisis.cmd_new`（写入面） | 962 | 7 | `{cmd_new}` |
| `decisis.cmd_check` | 764 | 6 | `{cmd_check}` |
| 模块级新增代码 | 1018 | 9 | ∅ → fail open |

只读命令从 1018 字节降到 0；写入面仍拿到全部相关约束；新增代码保持全量。

## 负向测试

- 重命名被锚定的符号 `anchor_hit` → `anchor_match`：两条记录同时报锚腐烂 ✓
- symbols 声明在只锚 `.md` 的记录上：报「永远不会生效」+ 符号找不到 ✓
- 非 py / 语法错误 / region 定位不到：均返回 None，退回文件级 ✓

## 顺带抓到的真错误

启用符号校验后，`01M0P7MA3D62CS77VRKY37T6XR` 引用的 `_set_fields` 报锚腐烂 ——
该函数在「归档改为事件流」那轮被删除，记录里的引用没跟着清。
不是构造的测试，是真实数据自己撞出来的。

## 已知局限

新增一个函数时，改动通常落在模块级或相邻符号上，
新函数不在任何记录的 symbols 里 —— 靠空集合 fail open 兜住，但不是精确匹配。
