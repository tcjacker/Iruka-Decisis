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

    ti = payload.get("tool_input") or {}
    fp = ti.get("file_path") or ""
    # Edit 的 old_string 就是被改动的区域，据此把约束收窄到具体符号。
    # Write（整文件替换）与解析失败一律退回文件级。
    region = ti.get("old_string")
    if ti.get("replace_all"):
        region = None            # 明确的多处替换，无单一改动区域 → fail open
    if not region and isinstance(ti.get("edits"), list):
        parts = [e.get("old_string", "") for e in ti["edits"] if isinstance(e, dict)]
        region = parts[0] if len(parts) == 1 else None   # 多段改动不做收窄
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
