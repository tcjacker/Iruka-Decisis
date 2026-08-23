#!/usr/bin/env python3
"""Claude Code PreToolUse hook —— 编辑前强制注入热区约束。

三个客户端里只有 Claude Code 支持这种「agent 没有选择权」的注入。
Codex / Cursor 靠 AGENTS.md / rules 提示，降级为自愿调用 MCP；
所有客户端共同的硬闸门在 commit-msg + CI。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    import ledger as L  # noqa: E402
except SystemExit as e:
    # 环境不满足时不阻断用户的编辑，但必须可见 —— 静默不注入是最坏的结果
    print(f"[decisis] hook 未生效：{e}", file=sys.stderr)
    raise SystemExit(0)

WATCHED = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        sys.exit(0)
    if payload.get("tool_name") not in WATCHED:
        sys.exit(0)

    ti = payload.get("tool_input") or {}
    fp = ti.get("file_path") or ""
    # 改动区域决定约束收窄到哪些符号；取不到唯一区域时 L.edit_region 返回 None，
    # injection_for 会退回文件级（fail open）。
    region = L.edit_region(ti)

    root = L.repo_root(str(Path(fp).parent) if fp else None) or L.repo_root()
    if not (root and fp):
        sys.exit(0)
    try:
        rel = str(Path(fp).resolve().relative_to(root))
    except ValueError:
        sys.exit(0)

    text, hits = L.injection_for(root, rel, region=region)  # 预算 + 冲突标记 + 符号收窄
    if not text:
        sys.exit(0)
    L.log_hits(root, rel, [h for h in hits if h[0].get("kind") in L.HOT], "claude:pretooluse")
    json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                      "additionalContext": text}},
              sys.stdout, ensure_ascii=False)
    sys.exit(0)


if __name__ == "__main__":
    main()
