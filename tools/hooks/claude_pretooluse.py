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
import ledger as L  # noqa: E402

WATCHED = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        sys.exit(0)
    if payload.get("tool_name") not in WATCHED:
        sys.exit(0)

    fp = (payload.get("tool_input") or {}).get("file_path") or ""
    root = L.repo_root(str(Path(fp).parent) if fp else None) or L.repo_root()
    if not (root and fp):
        sys.exit(0)
    try:
        rel = str(Path(fp).resolve().relative_to(root))
    except ValueError:
        sys.exit(0)

    text, hits = L.injection_for(root, rel)   # 硬上限 + 冲突标记都在这里
    if not text:
        sys.exit(0)
    L.log_hits(root, rel, [h for h in hits if h[0].get("kind") in L.HOT], "claude:pretooluse")
    json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                      "additionalContext": text}},
              sys.stdout, ensure_ascii=False)
    sys.exit(0)


if __name__ == "__main__":
    main()
