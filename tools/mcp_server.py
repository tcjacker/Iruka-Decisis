#!/usr/bin/env python3
"""Decisis MCP server — stdio, stdlib only.

三端（Claude Code / Codex / Cursor）共用的检索层。
Claude Code 额外有 PreToolUse 强制注入；这里是所有客户端都能调的自愿查询入口。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger as L  # noqa: E402

# cwd 优先：MCP 客户端以项目目录为 cwd 启动 server。
# 自身位置只作兜底 —— 引擎一旦搬进插件目录，钉死自身位置会读到插件自己的 .decisions/。
ROOT = L.repo_root() or L.repo_root(str(Path(__file__).resolve().parent))

TOOLS = [
    {"name": "before_change",
     "description": "在编辑任何文件之前调用。返回该文件已记录的约束（invariant）、"
                    "已验证的死路（refutation）和相关决策。不调用就动手会重复踩已知的坑。",
     "inputSchema": {"type": "object", "required": ["path"],
                     "properties": {"path": {"type": "string", "description": "仓库相对路径"}}}},
    {"name": "why",
     "description": "回答「这块代码为什么这么写」。返回命中该路径的全部决策记录及其意图、"
                    "被否方案、证据。用于 onboarding、code review、改陌生模块之前。",
     "inputSchema": {"type": "object", "required": ["path"],
                     "properties": {"path": {"type": "string"}}}},
    {"name": "constraints",
     "description": "只返回该路径的硬约束与死路，带长度上限。适合塞进 context。",
     "inputSchema": {"type": "object", "required": ["path"],
                     "properties": {"path": {"type": "string"}}}},
    {"name": "search_decisions",
     "description": "按关键词全文搜索决策记录（标题/意图/选择/否决方案）。",
     "inputSchema": {"type": "object", "required": ["query"],
                     "properties": {"query": {"type": "string"}}}},
]


def _fmt(rec: dict, glob: str | None = None) -> str:
    i, d = rec.get("intent", {}), rec.get("decision", {})
    out = [L.one_line(rec) + (f"   (anchor: {glob})" if glob else "")]
    if i.get("goal"):
        out.append(f"  意图: {i['goal']}")
    if d.get("chose"):
        out.append(f"  选择: {d['chose']}")
    for x in d.get("rejected", []):
        out.append(f"  否决: {x}")
    for e in rec.get("evidence", []):
        out.append(f"  证据: {e}")
    for u in rec.get("uncertainty", []):
        out.append(f"  未验证: {u}")
    for w in i.get("invalidates_when", []):
        out.append(f"  失效于: {w}")
    return "\n".join(out)


def call(name: str, args: dict) -> str:
    if ROOT is None:
        return "Decisis 未初始化（找不到 .decisions/）。"
    recs = L.active(L.load_state(ROOT))
    if name == "search_decisions":
        q = (args.get("query") or "").lower()
        hit = [r for r in recs if q in json.dumps(r, ensure_ascii=False).lower()]
        return "\n\n".join(_fmt(r) for r in hit) or f"没有匹配 {q!r} 的记录。"

    path = args.get("path") or ""
    hits = L.match(recs, path)
    L.log_hits(ROOT, path, hits, f"mcp:{name}")
    if name == "constraints":
        text, _ = L.injection_for(ROOT, path)
        return text or f"{path}: 无硬约束记录。"
    if not hits:
        return f"{path}: 没有任何已记录的决策命中。可以按常规判断推进。"
    hot = [h for h in hits if h[0].get("kind") in L.HOT]
    if name == "before_change":
        head = (f"⚠️ {path} 受 {len(hot)} 条硬约束/已知死路约束，"
                f"另有 {len(hits) - len(hot)} 条相关决策。动手前先读完：\n\n")
        return head + "\n\n".join(_fmt(r, g) for r, g in hits)
    return f"{path} —— 命中 {len(hits)} 条\n\n" + "\n\n".join(_fmt(r, g) for r, g in hits)


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        m, rid = req.get("method"), req.get("id")
        if m == "initialize":
            res = {"protocolVersion": "2024-11-05",
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "decisis", "version": "0.1.0"}}
        elif m == "tools/list":
            res = {"tools": TOOLS}
        elif m == "tools/call":
            p = req.get("params", {})
            try:
                text = call(p.get("name", ""), p.get("arguments", {}) or {})
            except Exception as e:  # noqa: BLE001
                text = f"error: {e}"
            res = {"content": [{"type": "text", "text": text}]}
        elif rid is None:
            continue                      # notification
        else:
            res = None
        if rid is None:
            continue
        out = {"jsonrpc": "2.0", "id": rid}
        if res is None:
            out["error"] = {"code": -32601, "message": f"unknown method {m}"}
        else:
            out["result"] = res
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
