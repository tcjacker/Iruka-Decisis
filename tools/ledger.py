#!/usr/bin/env python3
"""Decisis — 判例库核心，被 CLI / MCP / hook 共用。仅依赖标准库。"""
from __future__ import annotations

import sys

if sys.version_info < (3, 11):                       # tomllib 是 3.11 才进标准库
    raise SystemExit(
        f"Decisis 需要 Python 3.11 或更高版本，当前是 "
        f"{sys.version_info.major}.{sys.version_info.minor}。\n"
        f"  macOS 自带的 /usr/bin/python3 是 3.9，不带标准库 tomllib。\n"
        f"  解决：用 tools/dcs（会自动挑选合适的解释器），"
        f"或安装新版 Python（brew install python@3.12 / apt install python3.12）。")

import fnmatch
import json
import os
import random
import re
import time
import tomllib
from pathlib import Path

KINDS = ("invariant", "refutation", "decision")
HOT = ("invariant", "refutation")          # 强制注入的两类
KIND_RANK = {"invariant": 0, "refutation": 1, "decision": 2}
INJECT_BUDGET = 1024                        # 硬上限，字节。见 ADR: injection-budget

_C32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid() -> str:
    t = int(time.time() * 1000)
    ts = ""
    for _ in range(10):
        ts = _C32[t % 32] + ts
        t //= 32
    return ts + "".join(random.choice(_C32) for _ in range(16))


ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def is_ulid(v: str) -> bool:
    """记录 id 必须是 ULID —— 这是 invariant 01M0N3ZE9MA9HM8EAYZ4ZW19MM 的要求，
    也顺带堵死了路径穿越（ULID 字符集里没有 / 和 .）。"""
    return bool(ULID_RE.match(str(v)))


def repo_root(start: str | None = None) -> Path | None:
    p = Path(start or os.getcwd()).resolve()
    for c in [p, *p.parents]:
        if (c / ".decisions").is_dir():
            return c
    return None


def require_root(start: str | None = None) -> Path:
    r = repo_root(start)
    if r is None:
        raise SystemExit("error: 找不到 .decisions/ 目录（不在 ledger 仓库内）")
    return r


def load_all(root: Path) -> list[dict]:
    out = []
    for f in sorted((root / ".decisions").glob("*.toml")):
        try:
            rec = tomllib.loads(f.read_text(encoding="utf-8"))
        except Exception as e:                # noqa: BLE001
            rec = {"_parse_error": str(e)}
        rec["_file"] = str(f.relative_to(root))
        rec.setdefault("id", f.stem)
        out.append(rec)
    return out


def active(recs: list[dict]) -> list[dict]:
    return [r for r in recs if r.get("status", "active") == "active"]


def _specificity(glob: str) -> tuple[int, int]:
    """越具体排越前：通配符越少、字面量越长。"""
    return (-glob.count("*"), len(glob))


def anchor_hit(rec: dict, relpath: str) -> str | None:
    for g in rec.get("anchor", {}).get("paths", []):
        if fnmatch.fnmatch(relpath, g) or fnmatch.fnmatch(relpath, g.rstrip("/*") + "/*"):
            return g
    return None


def match(recs: list[dict], relpath: str) -> list[tuple[dict, str]]:
    """返回 (record, 命中的 glob)，按 kind 优先级 + anchor 具体度排序。"""
    hits = [(r, g) for r in recs if (g := anchor_hit(r, relpath))]
    hits.sort(key=lambda rg: (KIND_RANK.get(rg[0].get("kind", "decision"), 9),
                              tuple(-x for x in _specificity(rg[1]))))
    return hits


def one_line(rec: dict) -> str:
    kind = rec.get("kind", "?").upper()
    return f"[{kind}] {rec.get('title', '(no title)')}  <{rec.get('id')}>"


def render_injection(hits: list[tuple[dict, str]], budget: int = INJECT_BUDGET,
                     conflict_ids: set[str] | frozenset = frozenset()) -> str:
    """硬上限渲染。宁可截断也不超预算 —— 这是本系统的第一性原理。"""
    if not hits:
        return ""
    flagged = [r for r, _ in hits if r.get("id") in conflict_ids and r.get("kind") in HOT]
    head = "本文件受以下已记录决策约束：\n"
    if flagged:
        head = ("⚠ 本文件上存在未裁决的约束冲突，下面标 ⚠ 的条目彼此矛盾，"
                "动手前先跑 `dcs conflicts` 并裁决。\n" + head)
    tail_fmt = "\n（另有 {n} 条未展示，用 `dcs why <path>` 查看全部）"
    # 预算按 UTF-8 字节算，不是字符 —— 中文一字三字节，按字符算会超 3 倍。
    reserve = len(tail_fmt.format(n=99).encode("utf-8"))
    used = len(head.encode("utf-8"))
    # 冲突双方必须一起出现 —— 只显示一半的 ⚠ 比不显示更糟，读者看不到它跟谁矛盾
    ordered = sorted(hits, key=lambda rg: rg[0].get("id") not in conflict_ids)
    lines, dropped = [], 0
    for rec, _g in ordered:
        if rec.get("kind") not in HOT:
            dropped += 1
            continue
        body = f"- {'⚠ ' if rec.get('id') in conflict_ids else ''}{one_line(rec)}"
        why = (rec.get("decision", {}) or {}).get("chose") or ""
        if why:
            body += f"\n    → {why}"
        cost = len(body.encode("utf-8")) + 1
        if used + cost + reserve > budget:
            dropped += 1
            continue
        lines.append(body)
        used += cost
    if not lines:
        return ""
    return head + "\n".join(lines) + (tail_fmt.format(n=dropped) if dropped else "")


def log_hits(root: Path, relpath: str, hits: list[tuple[dict, str]], source: str) -> None:
    """命中计数 —— 只作为周会 review 的排序依据，不做自动降级。本地文件，不入库。"""
    if not hits:
        return
    line = json.dumps({"t": int(time.time()), "path": relpath, "src": source,
                       "ids": [r.get("id") for r, _ in hits]}, ensure_ascii=False)
    try:
        with (root / ".decisions" / ".hits.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def read_hits(root: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    f = root / ".decisions" / ".hits.jsonl"
    if not f.exists():
        return counts
    for ln in f.read_text(encoding="utf-8").splitlines():
        try:
            for i in json.loads(ln).get("ids", []):
                counts[i] = counts.get(i, 0) + 1
        except Exception:                     # noqa: BLE001
            continue
    return counts


SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache"}


def all_files(root: Path) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel = Path(dirpath).relative_to(root)
        for fn in filenames:
            out.append(str(rel / fn) if str(rel) != "." else fn)
    return out


def glob_resolves(root: Path, g: str, files: list[str] | None = None) -> bool:
    """锚点是否还指向真实存在的文件。语义与 anchor_hit 一致（fnmatch，* 跨 /）。"""
    for f in files if files is not None else all_files(root):
        if fnmatch.fnmatch(f, g) or fnmatch.fnmatch(f, g.rstrip("/*") + "/*"):
            return True
    return False


# ══════════════════════════════════════════════════════════════════
# 矛盾检测
#
# 两层：
#   Tier 1  [[claim]] 结构化断言 —— 确定性，零误报，CI 阻塞
#   Tier 2  词法启发式          —— 有误报，只 WARN，用于没写 claim 的记录
# 裁决结果落在 .decisions/verdicts/，因为记录不可变，裁决永久有效。
# ══════════════════════════════════════════════════════════════════
POLARITY = ("must", "must_not")
VERDICTS = ("contradiction", "exception", "unrelated")
SILENCING = ("exception", "unrelated")     # 只有这两种能让告警消音

_NEG = ("不要", "不得", "禁止", "严禁", "永不", "避免", "不能", "不应", "不该", "不再", "别用")
_POS = ("必须", "一律", "应当", "务必", "只能", "强制", "总是")


def claims(rec: dict) -> list[dict]:
    c = rec.get("claim")
    return c if isinstance(c, list) else ([c] if isinstance(c, dict) else [])


def anchor_files(rec: dict, files: list[str]) -> set[str]:
    out = set()
    for g in rec.get("anchor", {}).get("paths", []):
        for f in files:
            if fnmatch.fnmatch(f, g) or fnmatch.fnmatch(f, g.rstrip("/*") + "/*"):
                out.add(f)
    return out


def pair_key(a: str, b: str) -> str:
    return "__".join(sorted([a, b]))


def load_verdicts(root: Path) -> dict[str, dict]:
    out = {}
    d = root / ".decisions" / "verdicts"
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.toml")):
        try:
            v = tomllib.loads(f.read_text(encoding="utf-8"))
            v["_file"] = str(f.relative_to(root))
            out[f.stem] = v
        except Exception:                     # noqa: BLE001
            continue
    return out


def _terms(text: str) -> set[str]:
    out = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_\-]{2,}", text)}
    for run in re.findall(r"[一-鿿]{2,}", text):
        out |= {run[i:i + 2] for i in range(len(run) - 1)}
    return out


def _text_of(rec: dict) -> str:
    d = rec.get("decision", {}) or {}
    return " ".join([rec.get("title", ""), d.get("chose", "")] + list(d.get("rejected", [])))


def _polarity_marks(text: str) -> tuple[bool, bool]:
    return (any(m in text for m in _NEG), any(m in text for m in _POS))


def find_conflicts(recs: list[dict], files: list[str]) -> list[dict]:
    """返回候选冲突对。tier=1 为确定性结构冲突，tier=2 为词法可疑，kind=redundancy 为重复。"""
    hot = [r for r in recs if r.get("kind") in HOT]
    afiles = {r["id"]: anchor_files(r, files) for r in hot}
    texts = {r["id"]: _text_of(r) for r in hot}

    # 稀有词：出现在 ≤3 条记录里才算有区分度
    freq: dict[str, int] = {}
    tset = {r["id"]: _terms(texts[r["id"]]) for r in hot}
    for ts in tset.values():
        for t in ts:
            freq[t] = freq.get(t, 0) + 1

    out = []
    for i, a in enumerate(hot):
        for b in hot[i + 1:]:
            shared_files = afiles[a["id"]] & afiles[b["id"]]
            if not shared_files:
                continue                       # anchor 不相交 = 作用域不同，不是冲突

            # Tier 1：结构化断言
            structural = False
            for ca in claims(a):
                for cb in claims(b):
                    if (ca.get("subject"), ca.get("predicate")) != \
                       (cb.get("subject"), cb.get("predicate")):
                        continue
                    if ca.get("polarity") != cb.get("polarity"):
                        out.append({"tier": 1, "kind": "contradiction", "a": a, "b": b,
                                    "subject": ca.get("subject"), "predicate": ca.get("predicate"),
                                    "detail": f"{a['id']} 声明 {ca.get('polarity')}，"
                                              f"{b['id']} 声明 {cb.get('polarity')}",
                                    "files": sorted(shared_files)[:3]})
                        structural = True
                    else:
                        out.append({"tier": 1, "kind": "redundancy", "a": a, "b": b,
                                    "subject": ca.get("subject"), "predicate": ca.get("predicate"),
                                    "detail": "同一断言被记录了两次，考虑合并或 supersede",
                                    "files": sorted(shared_files)[:3]})
                        structural = True
            if structural:
                continue

            # Tier 2：词法启发式（只对没写 claim 的对生效）
            # 阈值刻意保守：tier2 只是提示，宁可漏报也不要淹没 tier1 的确定性结论
            rare = {t for t in tset[a["id"]] & tset[b["id"]] if freq.get(t, 0) <= 2}
            if len(rare) < 3:
                continue
            if _polarity_marks(texts[a["id"]]) == _polarity_marks(texts[b["id"]]):
                continue
            out.append({"tier": 2, "kind": "suspect", "a": a, "b": b,
                        "subject": None, "predicate": None,
                        "detail": "共享关键词 " + "/".join(sorted(rare)[:4]) + " 且语气极性相反",
                        "files": sorted(shared_files)[:3]})
    return out


def open_conflicts(recs: list[dict], files: list[str], verdicts: dict[str, dict]) -> list[dict]:
    """过滤掉已裁决为 exception / unrelated 的对。裁决为 contradiction 的仍然保留 —— 那是确认，不是消音。"""
    out = []
    for c in find_conflicts(recs, files):
        v = verdicts.get(pair_key(c["a"]["id"], c["b"]["id"]))
        if v and v.get("verdict") in SILENCING:
            continue
        c["verdict"] = v.get("verdict") if v else None
        out.append(c)
    return out


def conflicting_ids(conflicts: list[dict]) -> set[str]:
    ids = set()
    for c in conflicts:
        if c["kind"] in ("contradiction", "suspect"):
            ids |= {c["a"]["id"], c["b"]["id"]}
    return ids


# ══════════════════════════════════════════════════════════════════
# 归档：active / superseded 之外的第三态
#
#   superseded  内容被取代（它错了或过时了），有 superseded_by
#   archived    内容没错，只是不再承重 —— 长期无人查询，或锚指向的代码已删除
#
# 归档记录不参与注入、不参与冲突检测，但 dcs why 仍会返回（人问「为什么」时
# 历史仍有价值）。可召回。归档也是「锚点腐烂」的正当出口 —— 代码删了，
# 记录不该让 CI 一直红，也不该被删掉。
# ══════════════════════════════════════════════════════════════════
STATUSES = ("active", "superseded", "archived")
STALE_DAYS = 60


def archived(recs: list[dict]) -> list[dict]:
    return [r for r in recs if r.get("status") == "archived"]


def _age_days(rec: dict) -> int | None:
    import datetime
    try:
        d = datetime.date.fromisoformat(str(rec.get("created", "")))
    except ValueError:
        return None
    return (datetime.date.today() - d).days


def stale_candidates(root: Path, recs: list[dict], files: list[str],
                     days: int = STALE_DAYS) -> list[tuple[dict, str]]:
    """客观的归档候选信号。不自动归档 —— 判断权留给周会。"""
    hits = read_hits(root)
    out = []
    for r in active(recs):
        paths = (r.get("anchor", {}) or {}).get("paths", [])
        if paths and not any(glob_resolves(root, g, files) for g in paths):
            out.append((r, "锚点全部腐烂 —— 它约束的代码已经不在了"))
            continue
        age = _age_days(r)
        if hits.get(r["id"], 0) == 0 and age is not None and age >= days:
            out.append((r, f"创建 {age} 天，从未被任何一次检索命中"))
    return out


# ══════════════════════════════════════════════════════════════════
# 归档事件流（append-only）
#
# archived 不再是记录文件里的可变字段 —— 它是「可重复的状态循环」，
# 用字段表示必然覆盖上一次的归档原因与日期。改为一事件一文件（ULID 命名，
# 并发下不冲突），有效状态由读取时计算。
#
# superseded 保持字段：它是终态、一次性、幂等，字段表示无损。
# ══════════════════════════════════════════════════════════════════
EVENT_TYPES = ("archive", "reactivate")


def load_events(root: Path) -> list[dict]:
    out = []
    d = root / ".decisions" / "events"
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.toml")):
        try:
            e = tomllib.loads(f.read_text(encoding="utf-8"))
        except Exception as ex:                # noqa: BLE001
            e = {"_parse_error": str(ex)}
        e["_file"] = str(f.relative_to(root))
        e.setdefault("id", f.stem)
        out.append(e)
    return sorted(out, key=lambda e: str(e.get("id", "")))   # ULID 时间有序


def apply_events(recs: list[dict], events: list[dict]) -> list[dict]:
    """把事件流折叠成有效状态。只作用于文件状态为 active 的记录。"""
    latest: dict[str, dict] = {}
    for e in events:
        if e.get("type") in EVENT_TYPES and e.get("target"):
            latest[e["target"]] = e            # 已按 id 排序，后者胜出
    for r in recs:
        r["_file_status"] = r.get("status", "active")
        e = latest.get(r.get("id"))
        if not e or r["_file_status"] != "active":
            continue
        if e["type"] == "archive":
            r["status"] = "archived"
            r["archived_on"] = e.get("at", "")
            r["archive_reason"] = e.get("reason", "")
        else:
            r["status"] = "active"
            r["_reactivated_on"] = e.get("at", "")
    return recs


def load_state(root: Path) -> list[dict]:
    """读取记录并折叠事件 —— 所有需要「当前状态」的调用方都应该用这个。"""
    return apply_events(load_all(root), load_events(root))


# ══════════════════════════════════════════════════════════════════
# 唯一的注入入口
#
# 之前 hook 和 MCP 各自调 render_injection 并忘记传 conflict_ids，
# README 承诺的 ⚠ 标记在唯一有强制力的路径上根本没发生。
# 收成一个函数，让调用方没有机会漏掉任何一步。
# ══════════════════════════════════════════════════════════════════
def injection_for(root: Path, relpath: str, budget: int = INJECT_BUDGET,
                  region: str | None = None) -> tuple[str, list[tuple[dict, str]]]:
    """region 为本次改动的原文片段（Edit 的 old_string）。给了就按符号收窄，
    给不了或解析不出就退回文件级 —— fail open。"""
    recs = active(load_state(root))
    touched = touched_symbols(root, relpath, region)
    hits = [(r, g) for r, g in match(recs, relpath) if symbol_applies(r, touched)]
    cids = conflicting_ids(open_conflicts(recs, all_files(root), load_verdicts(root)))
    return render_injection(hits, budget, conflict_ids=cids), hits


# ══════════════════════════════════════════════════════════════════
# 符号级锚点
#
# 文件级 path glob 的代价实测过：改一行 docstring 也会收到该文件的全部约束，
# 而本系统的第一性原理恰恰是省注意力预算。symbols 让约束能收窄到函数/类。
#
# 两条铁律：
#   1. fail open —— 符号无法确定性解析时退回文件级、显示全部。
#      漏掉一条约束远比多显示几条噪音危险。
#   2. 只允许在能确定性解析的文件上声明 symbols。否则锚点不可证伪，
#      正是 refutation 01M0N3ZED36X5JH2YWBPBGFG41 所禁止的。
# ══════════════════════════════════════════════════════════════════
import ast  # noqa: E402

RESOLVABLE_SUFFIXES = (".py",)      # 有标准库解析器的语言


def resolvable(relpath: str) -> bool:
    return relpath.endswith(RESOLVABLE_SUFFIXES)


def symbol_index(root: Path, relpath: str) -> dict[str, tuple[int, int]] | None:
    """{qualname: (起始行, 结束行)}。无法确定性解析时返回 None。"""
    if not resolvable(relpath):
        return None
    p = root / relpath
    try:
        src = p.read_text(encoding="utf-8")
        tree = ast.parse(src)
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None
    out: dict[str, tuple[int, int]] = {}

    def walk(node, prefix=""):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = prefix + ch.name
                out[q] = (ch.lineno, getattr(ch, "end_lineno", None) or ch.lineno)
                walk(ch, q + ".")
    walk(tree)
    return out


def touched_symbols(root: Path, relpath: str, region: str | None) -> set[str] | None:
    """本次改动落在哪些符号上。返回 None 表示无法判定 —— 调用方必须按 fail open 处理。"""
    idx = symbol_index(root, relpath)
    if idx is None or not region:
        return None                       # 不可解析 / 整文件写入
    try:
        src = (root / relpath).read_text(encoding="utf-8")
    except OSError:
        return None
    # 匹配必须恰好一处。多处时无法确定改的是哪一处，取首次出现会把约束错误地
    # 过滤掉 —— 那是静默漏注入，比噪音危险得多。
    # 不能用 str.count：它不计重叠匹配（"aaaa" 里找 "aaa" 只算 1 次）。
    pos = src.find(region)
    if pos < 0 or src.find(region, pos + 1) >= 0:
        return None
    start = src.count("\n", 0, pos) + 1
    end = start + region.count("\n")
    return {q for q, (a, b) in idx.items() if not (b < start or a > end)}


def with_ancestors(sym: str) -> set[str]:
    """a.b.c → {a, a.b, a.b.c}。编辑嵌套符号时，外层符号的行范围同样覆盖该改动，
    所以按符号查询必须和实际注入口径一致。"""
    parts = sym.split(".")
    return {".".join(parts[:i + 1]) for i in range(len(parts))}


def edit_region(tool_input: dict) -> str | None:
    """从工具入参里取出「本次改动的唯一区域」。取不到唯一区域一律返回 None（fail open）。

    replace_all 无论出现在顶层还是单条 edit 上，都意味着多处替换 —— 没有唯一区域。
    """
    if not isinstance(tool_input, dict):
        return None
    if tool_input.get("replace_all"):
        return None
    if tool_input.get("old_string"):
        return tool_input["old_string"]
    edits = tool_input.get("edits")
    if not isinstance(edits, list) or len(edits) != 1:
        return None                        # 无 edits 或多段改动
    one = edits[0]
    if not isinstance(one, dict) or one.get("replace_all"):
        return None
    return one.get("old_string") or None


def symbol_applies(rec: dict, touched: set[str] | None) -> bool:
    """记录是否适用于本次改动。symbols 为空 = 整文件级，永远适用。"""
    syms = (rec.get("anchor", {}) or {}).get("symbols") or []
    if not syms or not touched:
        # touched 为 None（无法解析）或空集合（改动落在模块级，通常是新增代码）
        # 都必须 fail open。新增函数时把约束全部过滤掉，是最危险的方向。
        return True
    return any(s in touched for s in syms)


def unresolved_symbols(root: Path, rec: dict, files: list[str]) -> list[str]:
    """声明了但在任何锚定文件里都找不到的符号 —— 锚已腐烂。"""
    syms = (rec.get("anchor", {}) or {}).get("symbols") or []
    if not syms:
        return []
    seen: set[str] = set()
    for g in (rec.get("anchor", {}) or {}).get("paths", []):
        for f in files:
            if fnmatch.fnmatch(f, g) or fnmatch.fnmatch(f, g.rstrip("/*") + "/*"):
                idx = symbol_index(root, f)
                if idx:
                    seen |= set(idx)
    return [s for s in syms if s not in seen]


def symbols_are_inert(rec: dict, files: list[str]) -> bool:
    """声明了 symbols，却没有任何一个可解析的锚定文件 —— 这些 symbols 永远起不了作用。

    注意不是「凡锚到不可解析文件就报错」：一条记录同时锚 .decisions/*.toml（数据）和
    tools/x.py（代码）是完全正常的，symbols 只在可解析的那部分收窄，其余 fail open。
    """
    if not ((rec.get("anchor", {}) or {}).get("symbols") or []):
        return False
    for g in (rec.get("anchor", {}) or {}).get("paths", []):
        for f in files:
            if (fnmatch.fnmatch(f, g) or fnmatch.fnmatch(f, g.rstrip("/*") + "/*")) \
               and resolvable(f):
                return False
    return True


def citing_commits(root: Path, rid: str, limit: int = 40) -> list[tuple[str, str]]:
    """哪些提交在 Decision-ID trailer 里引用了这条记录。

    反向可追溯性：从 commit 查决策一直可行，但如果实现都写 Decision-ID: none，
    就无法从一条决策反查它究竟被哪些改动执行过 —— 对一个专做决策溯源的系统，那是个洞。
    """
    import subprocess
    if not is_ulid(rid):
        return []
    try:
        out = subprocess.run(
            ["git", "log", f"-{limit}", "--format=%h\x1f%s", f"--grep=Decision-ID:.*{rid}"],
            cwd=root, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    rows = []
    for ln in out.stdout.splitlines():
        if "\x1f" in ln:
            h, _, subj = ln.partition("\x1f")
            rows.append((h, subj))
    return rows
