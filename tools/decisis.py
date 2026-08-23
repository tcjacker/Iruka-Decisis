#!/usr/bin/env python3
"""decisis — Decisis 判例库 CLI.  用法: dcs <command> [args]

  dcs before-change <p>   编辑前必调：这个文件受什么约束（agent 用）\n  dcs why <path>          这个文件受哪些决策约束 / 为什么这么写（人用）
  dcs constraints <path>  只出热区（invariant + refutation），带 1KB 上限（机器用）
  dcs new                 从 stdin 读 JSON 起草一条记录（agent 用，人不写 TOML）
  dcs check [--strict]    校验整个 ledger —— CI 闸门
  dcs stats               命中排行 + 冷记录（周会 review 用）
  dcs list                列出全部
  dcs commit-msg <file>   commit-msg hook 用：要求 Decision-ID trailer
  dcs doctor [path]       模拟一次注入，看 agent 实际会收到什么\n  dcs conflicts           列出未裁决的约束冲突\n  dcs adjudicate A B V 理由   裁决一对冲突（contradiction|exception|unrelated）\n  dcs vocab               在用的 claim subject / predicate（写新 claim 前先看）\n  dcs stale [--days=N]    归档候选：锚已腐烂 / 长期无人查询\n  dcs archive <id> 理由    冷藏（不再注入，dcs why 仍可查，可召回）\n  dcs unarchive <id> 理由  召回\n  dcs history <id>        完整生命周期：状态迁移事件 + 参与过的裁决\n  dcs symbols <file>     该文件里可作为锚点的符号\n  dcs init [--link] [--with-mcp]  把 Decisis 接进当前 git 仓库（合并配置，不覆盖）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger as L  # noqa: E402


# ---------- TOML 序列化（只覆盖本 schema，避免引入依赖） ----------
def _s(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _arr(vs) -> str:
    return "[" + ", ".join(_s(str(v)) for v in vs) + "]"


def to_toml(r: dict) -> str:
    out = [
        f'id = {_s(r["id"])}',
        f'kind = {_s(r["kind"])}',
        f'title = {_s(r["title"])}',
        f'created = {_s(r["created"])}',
        f'status = {_s(r.get("status", "active"))}',
        f'evidence = {_arr(r.get("evidence", []))}',
        f'uncertainty = {_arr(r.get("uncertainty", []))}',
        f'supersedes = {_arr(r.get("supersedes", []))}',
        f'superseded_by = {_s(r.get("superseded_by", ""))}',
        "",
        "[intent]",
        f'goal = {_s(r.get("intent", {}).get("goal", ""))}',
        f'invalidates_when = {_arr(r.get("intent", {}).get("invalidates_when", []))}',
        "",
        "[decision]",
        f'chose = {_s(r.get("decision", {}).get("chose", ""))}',
        f'rejected = {_arr(r.get("decision", {}).get("rejected", []))}',
        "",
        "[anchor]",
        f'paths = {_arr(r.get("anchor", {}).get("paths", []))}',
        f'symbols = {_arr(r.get("anchor", {}).get("symbols", []))}',
    ]
    if r.get("anchor", {}).get("allow_unresolved"):
        out.append("allow_unresolved = true")
    for c in (r.get("claim") or []):
        out += ["", "[[claim]]",
                f'subject = {_s(c.get("subject", ""))}',
                f'predicate = {_s(c.get("predicate", ""))}',
                f'polarity = {_s(c.get("polarity", "must"))}']
    return "\n".join(out) + "\n"


# ---------- commands ----------
def _print_record(rec: dict, g: str | None = None) -> None:
    i, d = rec.get("intent", {}), rec.get("decision", {})
    print(f"  {L.one_line(rec)}" + (f"   (anchor: {g})" if g else ""))
    if i.get("goal"):
        print(f"     意图    {i['goal']}")
    if d.get("chose"):
        print(f"     选择    {d['chose']}")
    for x in d.get("rejected", []):
        print(f"     否决    {x}")
    for e in rec.get("evidence", []):
        print(f"     证据    {e}")
    for u in rec.get("uncertainty", []):
        print(f"     未验证  {u}")
    for w in i.get("invalidates_when", []):
        print(f"     失效于  {w}")
    if rec.get("supersedes"):
        print(f"     取代    {', '.join(rec['supersedes'])}")
    print()


def cmd_before_change(args):
    """编辑前调用。措辞面向 agent：先说清有几条硬约束，再列全文。

    与 why 的区别 —— why 是给人看的回顾；before-change 是动手前的警示，
    且在存在未裁决冲突时明确要求先裁决，不要在互相矛盾的约束下动手。
    """
    if not args:
        raise SystemExit("用法: dcs before-change <path>")
    root = L.require_root()
    rel = _rel(root, args[0])
    recs = L.active(L.load_state(root))
    hits = L.match(recs, rel)
    L.log_hits(root, rel, hits, "cli:before-change")
    if not hits:
        print(f"{rel}: 没有任何已记录的决策命中。可以按常规判断推进。")
        return 0
    hot = [h for h in hits if h[0].get("kind") in L.HOT]
    cids = L.conflicting_ids(
        L.open_conflicts(recs, L.all_files(root), L.load_verdicts(root)))
    clash = [r for r, _ in hits if r["id"] in cids]
    print(f"⚠ {rel} 受 {len(hot)} 条硬约束/已知死路约束，"
          f"另有 {len(hits) - len(hot)} 条相关决策。动手前先读完：\n")
    if clash:
        print(f"⚠ 其中 {len(clash)} 条彼此存在未裁决冲突 —— 先跑 dcs conflicts 裁决，"
              f"不要在互相矛盾的约束下动手。\n")
    for rec, g in hits:
        _print_record(rec, g)
    return 0


def cmd_why(args):
    if not args:
        raise SystemExit("用法: dcs why <path>")
    root = L.require_root()
    target, _, sym = args[0].partition(":")
    rel = _rel(root, target)
    allrecs = L.load_state(root)
    hits = L.match(L.active(allrecs), rel)
    if sym:
        idx = L.symbol_index(root, rel) or {}
        if sym not in idx:
            raise SystemExit(f"{rel} 里没有符号 {sym!r}（用 dcs symbols {rel} 查看）")
        hits = [(r, g) for r, g in hits if L.symbol_applies(r, L.with_ancestors(sym))]
    arch = L.match(L.archived(allrecs), rel)
    L.log_hits(root, rel, hits, "cli")
    if not hits and not arch:
        print(f"{rel}: 没有任何已记录的决策命中。")
        return 0
    if hits:
        print(f"{rel} —— 命中 {len(hits)} 条\n")
    for rec, g in hits:
        _print_record(rec, g)
    if arch:
        print(f"  ── 另有 {len(arch)} 条已归档（不再注入给 agent，但历史仍可查）──")
        for rec, _g in arch:
            print(f"     {L.one_line(rec)}")
            print(f"        归档于 {rec.get('archived_on','?')}：{rec.get('archive_reason','')}")
            print(f"        完整迁移历史: dcs history {rec.get('id')}")
        print()
    return 0


def cmd_constraints(args):
    if not args:
        raise SystemExit("用法: dcs constraints <path>")
    root = L.require_root()
    rel = _rel(root, args[0])
    text, hits = L.injection_for(root, rel)
    if text:
        L.log_hits(root, rel, [h for h in hits if h[0].get("kind") in L.HOT], "constraints")
        print(text)
    return 0


def cmd_new(_args):
    """stdin: JSON。人永远不写 TOML —— agent 起草，人在 PR 里 review。"""
    root = L.require_root()
    try:
        data = json.loads(sys.stdin.read())
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"stdin 不是合法 JSON: {e}")
    import datetime
    data.setdefault("id", L.ulid())
    data.setdefault("created", datetime.date.today().isoformat())
    data.setdefault("status", "active")
    for f in ("kind", "title"):
        if not data.get(f):
            raise SystemExit(f"缺少必填字段: {f}")
    if data["kind"] not in L.KINDS:
        raise SystemExit(f"kind 必须是 {L.KINDS} 之一")
    if not L.is_ulid(data["id"]):
        raise SystemExit(f"id 必须是 26 位 ULID，实际 {data['id']!r}。"
                         f"不要自己指定 id —— 省略该字段由 dcs 生成")
    d = (root / ".decisions").resolve()
    p = (d / f"{data['id']}.toml").resolve()
    if p.parent != d:                      # ULID 字符集已排除穿越，这里是双保险
        raise SystemExit("id 解析后落在 .decisions/ 之外，拒绝写入")
    try:
        with p.open("x", encoding="utf-8") as fh:   # 独占创建：绝不覆盖已有判例
            fh.write(to_toml(data))
    except FileExistsError:
        raise SystemExit(f"{p.relative_to(root)} 已存在。记录不可覆盖 —— "
                         f"要修正内容请新建一条并填 supersedes")
    print(p.relative_to(root))
    # 直接给出可粘贴的 trailer：凭记忆抄 26 位 ULID 是稳定的出错来源
    print(f"Decision-ID: {data['id']}")
    return 0


def cmd_check(args):
    strict = "--strict" in args
    root = L.require_root()
    recs = L.load_all(root)
    events = L.load_events(root)
    L.apply_events(recs, events)          # status 变有效状态，_file_status 保留原值
    files = L.all_files(root)
    errors, warns, ids = [], [], {}

    for r in recs:
        f = r["_file"]
        if "_parse_error" in r:
            errors.append(f"{f}: TOML 解析失败 — {r['_parse_error']}")
            continue
        if r["id"] in ids:
            errors.append(f"{f}: id 与 {ids[r['id']]} 重复")
        ids[r["id"]] = f
        if r.get("kind") not in L.KINDS:
            errors.append(f"{f}: kind 必须是 {L.KINDS} 之一，实际 {r.get('kind')!r}")
        if not r.get("title"):
            errors.append(f"{f}: 缺 title")
        # 反幻觉闸门：没有可验证证据的记录不算数
        if not r.get("evidence"):
            errors.append(f"{f}: evidence 为空 —— 无外部证据的 rationale 不予登记")
        st = r.get("_file_status", "active")
        if st == "superseded" and not r.get("superseded_by"):
            errors.append(f"{f}: status=superseded 但没写 superseded_by")
        if st not in ("active", "superseded"):
            errors.append(f"{f}: 记录文件里的 status 只能是 active / superseded。"
                          f"归档是事件派生状态，用 dcs archive，不要写进记录")
        # 锚点可证伪性检查。归档记录豁免：它就是因为代码没了才归档的
        a = r.get("anchor", {}) or {}
        paths = a.get("paths", [])
        if not paths and not a.get("allow_unresolved"):
            errors.append(f"{f}: anchor.paths 为空（确实与路径无关请显式写 allow_unresolved = true）")
        if r.get("status") == "active":
            # 符号锚点必须可证伪：只能声明在能确定性解析符号的文件上
            if L.symbols_are_inert(r, files):
                errors.append(f"{f}: 声明了 symbols 但没有任何可解析的锚定文件"
                              f"（只支持 {'/'.join(L.RESOLVABLE_SUFFIXES)}）—— 这些 symbols "
                              f"永远不会生效，等于不可证伪的锚点。删掉 symbols 或补一个代码文件锚点")
            for sym in L.unresolved_symbols(root, r, files):
                errors.append(f"{f}: 符号 {sym!r} 在任何锚定文件里都找不到 —— 锚已腐烂。"
                              f"若它约束的代码已删除，用 dcs archive {r['id']} 归档；"
                              f"若只是重命名，同步更新 anchor.symbols")
            for g in paths:
                if not L.glob_resolves(root, g, files):
                    msg = (f"{f}: anchor '{g}' 匹配不到任何文件 —— 锚已腐烂。"
                           f"若它约束的代码已删除，用 dcs archive {r['id']} 归档，不要改记录")
                    (errors if not a.get("allow_unresolved") else warns).append(msg)

    # 硬断言校验：invariant / refutation 必须可被机器比对，否则冲突检测形同虚设
    subjects: dict[str, list[str]] = {}
    for r in recs:
        if "_parse_error" in r:
            continue
        cs = L.claims(r)
        if r.get("kind") in L.HOT and not cs:
            errors.append(f"{r['_file']}: kind={r.get('kind')} 必须至少有一个 [[claim]]"
                          f"（先跑 dcs vocab 复用已有 subject）")
        for c in cs:
            if c.get("polarity") not in L.POLARITY:
                errors.append(f"{r['_file']}: claim.polarity 只能是 {L.POLARITY}")
            for k in ("subject", "predicate"):
                if not c.get(k):
                    errors.append(f"{r['_file']}: claim 缺 {k}")
            if c.get("subject"):
                subjects.setdefault(c["subject"], []).append(r["id"])
    ks = sorted(subjects)
    for i, a in enumerate(ks):
        for b in ks[i + 1:]:
            if a in b or b in a or _lev(a, b) <= 2:
                warns.append(f"subject {a!r} 与 {b!r} 过于接近，很可能是同一概念的两种写法 —— "
                             f"不统一会让冲突检测漏判")

    by_id = {r["id"]: r for r in recs if "_parse_error" not in r}
    for r in recs:
        if "_parse_error" in r:
            continue
        for sid in r.get("supersedes", []):
            t = by_id.get(sid)
            if t is None:
                errors.append(f"{r['_file']}: supersedes 指向不存在的 id {sid}")
                continue
            if t.get("_file_status") != "superseded":
                errors.append(f"{r['_file']}: 取代了 {sid}，但 {sid} 的 status 是 "
                              f"{t.get('_file_status')} —— 应为 superseded")
            if t.get("superseded_by") != r["id"]:
                errors.append(f"{r['_file']}: 取代了 {sid}，但 {sid}.superseded_by = "
                              f"{t.get('superseded_by')!r} —— 应为 {r['id']}，取代链断裂")
        sb = r.get("superseded_by", "")
        if sb:
            t = by_id.get(sb)
            if t is None:
                errors.append(f"{r['_file']}: superseded_by 指向不存在的 id {sb}")
            elif r["id"] not in t.get("supersedes", []):
                errors.append(f"{r['_file']}: 声称被 {sb} 取代，但 {sb}.supersedes 里没有 "
                              f"{r['id']} —— 取代链断裂")

    # 事件流校验
    for e in events:
        ef = e.get("_file", "?")
        if "_parse_error" in e:
            errors.append(f"{ef}: TOML 解析失败 — {e['_parse_error']}")
            continue
        if e.get("type") not in L.EVENT_TYPES:
            errors.append(f"{ef}: type 只能是 {' / '.join(L.EVENT_TYPES)}")
        tgt = e.get("target", "")
        if tgt not in by_id:
            errors.append(f"{ef}: target {tgt!r} 指向不存在的记录")
        elif by_id[tgt].get("_file_status") != "active":
            errors.append(f"{ef}: target {tgt} 的文件状态是 "
                          f"{by_id[tgt].get('_file_status')}，不能对它做归档事件")
        if not str(e.get("reason", "")).strip():
            errors.append(f"{ef}: 缺 reason —— 归档/召回都要留下依据")
        if not _isdate(e.get("at", "")):
            errors.append(f"{ef}: at 不是合法日期（YYYY-MM-DD）")

    # ③ verdict 校验 —— 此前一行 verdict = "exception" 就能静默屏蔽 tier1 冲突
    verdicts = L.load_verdicts(root)
    for key, v in verdicts.items():
        vf = v.get("_file", key)
        a, b = v.get("a", ""), v.get("b", "")
        if not a or not b:
            errors.append(f"{vf}: 缺 a / b —— 无法确认这条裁决对应哪一对记录")
        else:
            if L.pair_key(a, b) != key:
                errors.append(f"{vf}: 文件名与 a/b 不一致，应为 {L.pair_key(a, b)}.toml")
            for x in (a, b):
                if x not in by_id:
                    errors.append(f"{vf}: 指向不存在的记录 {x}")
        if v.get("verdict") not in L.VERDICTS:
            errors.append(f"{vf}: verdict 只能是 {' / '.join(L.VERDICTS)}")
        if v.get("verdict") in L.SILENCING and not str(v.get("reason", "")).strip():
            errors.append(f"{vf}: 裁决为 {v.get('verdict')} 却没有 reason —— "
                          f"消音一个冲突必须留下依据")
        if not _isdate(v.get("decided", "")):
            errors.append(f"{vf}: decided 不是合法日期（YYYY-MM-DD）")

    eff = L.active(recs)
    conflicts = L.open_conflicts(eff, files, verdicts)
    detected = {L.pair_key(c["a"]["id"], c["b"]["id"])
                for c in L.find_conflicts(eff, files)}
    for key in verdicts:
        if key not in detected:
            # 孤儿裁决只是 warning：对方可能已被归档或 superseded，那是正确的历史裁决
            warns.append(f"{verdicts[key].get('_file', key)}: 这对记录当前检测不到冲突 —— "
                         f"可能已解决，也可能是伪造的消音")
    for c in conflicts:
        line = _conflict_line(c)
        if c["tier"] == 1 and c["kind"] == "contradiction":
            errors.append(line)
        else:
            warns.append(line)

    for w in warns:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    stale = L.stale_candidates(root, recs, files)
    n_arch = len(L.archived(recs))
    print(f"\n{len(recs)} 条记录（{n_arch} 条已归档） / {len(errors)} error / "
          f"{len(warns)} warning / {len(conflicts)} 个未裁决冲突")
    if stale:
        print(f"{len(stale)} 条归档候选，跑 dcs stale 查看")
    return 1 if errors or (strict and warns) else 0


def _isdate(v) -> bool:
    import datetime
    try:
        datetime.date.fromisoformat(str(v))
        return True
    except ValueError:
        return False


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


_LABEL = {"contradiction": "对立断言", "redundancy": "重复断言", "suspect": "疑似冲突"}


def _conflict_line(c: dict) -> str:
    sp = f" [{c['subject']} · {c['predicate']}]" if c["subject"] else ""
    seen = "  已裁定为真冲突，需 supersede 其中一条" if c.get("verdict") == "contradiction" else ""
    return (f"{_LABEL[c['kind']]}{sp} tier{c['tier']}{seen}\n"
            f"        A {c['a']['id']}  {c['a'].get('title','')}\n"
            f"        B {c['b']['id']}  {c['b'].get('title','')}\n"
            f"        共同作用于 {', '.join(c['files'])}\n"
            f"        {c['detail']}\n"
            f"        裁决: dcs adjudicate {c['a']['id']} {c['b']['id']} "
            f"<contradiction|exception|unrelated> 理由")


def cmd_stats(_args):
    root = L.require_root()
    allr = L.load_state(root)
    recs = L.active(allr)
    counts = L.read_hits(root)
    rows = sorted(recs, key=lambda r: -counts.get(r["id"], 0))
    print("命中  类型         标题")
    for r in rows:
        n = counts.get(r["id"], 0)
        flag = "  ← 从未被查询过" if n == 0 else ""
        print(f"{n:>4}  {r.get('kind',''):<11}  {r.get('title','')}{flag}")
    arch = L.archived(allr)
    if arch:
        print(f"\n已归档 {len(arch)} 条（不注入，dcs why 仍可查）：")
        for r in arch:
            print(f"      {r.get('kind',''):<11}  {r.get('title','')}  ← {r.get('archive_reason','')}")
    cold = [r for r in rows if counts.get(r["id"], 0) == 0]
    print(f"\n活跃 {len(rows)} 条，其中 {len(cold)} 条从未命中 —— 跑 dcs stale 看哪些够归档条件。")
    print("(命中数是本地统计，.hits.jsonl 不入库)")
    return 0


def cmd_list(_args):
    root = L.require_root()
    for r in L.load_state(root):
        st = r.get("status", "active")
        mark = ("" if st == "active"
                else f"  [archived: {r.get('archive_reason','')[:30]}]" if st == "archived"
                else f"  [{st}→{r.get('superseded_by','?')}]")
        print(f"{L.one_line(r)}{mark}")
    return 0


def cmd_commit_msg(args):
    if not args:
        raise SystemExit("用法: dcs commit-msg <file>")
    msg = Path(args[0]).read_text(encoding="utf-8")
    body = [ln for ln in msg.splitlines() if not ln.lstrip().startswith("#")]
    trailer = next((ln for ln in body if ln.lower().startswith("decision-id:")), None)
    if not trailer:
        print("commit 被拒绝：缺少 Decision-ID trailer。\n", file=sys.stderr)
        print("  纯机械改动（格式化 / rename / 依赖升级）写：", file=sys.stderr)
        print("      Decision-ID: none\n", file=sys.stderr)
        print("  有设计决策的写记录 id（dcs list 可查 / dcs new 可建）：", file=sys.stderr)
        print("      Decision-ID: 01M0N3...", file=sys.stderr)
        return 1
    val = trailer.split(":", 1)[1].strip()
    if val == "none":
        return 0
    root = L.repo_root()
    if root:
        known = {r["id"] for r in L.load_all(root)}
        for one in [v.strip() for v in val.split(",") if v.strip()]:
            if one not in known:
                print(f"commit 被拒绝：Decision-ID {one} 在 .decisions/ 里不存在。", file=sys.stderr)
                return 1
    return 0


def cmd_doctor(args):
    root = L.require_root()
    rel = _rel(root, args[0]) if args else "tools/ledger.py"
    text, _ = L.injection_for(root, rel)
    print(f"--- 若 agent 现在编辑 {rel}，它会收到 ({len(text.encode())} / {L.INJECT_BUDGET} bytes) ---")
    print(text or "(空 —— 无热区记录命中)")
    return 0


def _rel(root: Path, p: str) -> str:
    q = Path(p)
    q = q if q.is_absolute() else Path.cwd() / q
    try:
        return str(q.resolve().relative_to(root))
    except ValueError:
        return p


def cmd_conflicts(_args):
    root = L.require_root()
    recs = L.active(L.load_state(root))
    cs = L.open_conflicts(recs, L.all_files(root), L.load_verdicts(root))
    if not cs:
        print("没有未裁决的冲突。")
        return 0
    hard = [c for c in cs if c["tier"] == 1 and c["kind"] == "contradiction"]
    print(f"{len(cs)} 个未裁决冲突（其中 {len(hard)} 个是确定性对立断言，会让 CI 变红）\n")
    for c in cs:
        print(_conflict_line(c) + "\n")
    return 0


def cmd_adjudicate(args):
    """裁决一对冲突。裁决为 contradiction 不消音 —— 那是确认冲突存在，仍需 supersede。"""
    if len(args) < 3:
        raise SystemExit("用法: dcs adjudicate <idA> <idB> <contradiction|exception|unrelated> [理由]")
    import datetime
    a, b, verdict = args[0], args[1], args[2]
    reason = " ".join(args[3:]).strip()
    if verdict not in L.VERDICTS:
        raise SystemExit(f"verdict 只能是 {L.VERDICTS} 之一")
    if verdict in L.SILENCING and not reason:
        raise SystemExit(f"裁决为 {verdict} 必须写理由 —— 消音一个告警需要留下依据")
    root = L.require_root()
    known = {r["id"] for r in L.load_all(root)}
    for x in (a, b):
        if x not in known:
            raise SystemExit(f"记录 {x} 不存在")
    d = root / ".decisions" / "verdicts"
    d.mkdir(exist_ok=True)
    key = L.pair_key(a, b)
    f = d / f"{key}.toml"
    if f.exists():
        raise SystemExit(f"{f.relative_to(root)} 已存在。裁决不可覆盖 —— 记录不可变，裁决也不可变。")
    f.write_text("\n".join([
        f'pair = {_s(key)}', f'a = {_s(a)}', f'b = {_s(b)}',
        f'verdict = {_s(verdict)}', f'reason = {_s(reason)}',
        f'decided = {_s(datetime.date.today().isoformat())}',
    ]) + "\n", encoding="utf-8")
    print(f.relative_to(root))
    if verdict == "contradiction":
        print("注意：裁定为真冲突不会消音。必须 supersede 其中一条，CI 才会变绿。")
    return 0


def cmd_vocab(_args):
    """列出在用的 subject / predicate。新建 claim 前先看这里，避免同义词导致漏判。"""
    root = L.require_root()
    idx: dict[str, dict[str, list[str]]] = {}
    for r in L.load_state(root):
        for c in L.claims(r):
            sub, pred = c.get("subject", ""), c.get("predicate", "")
            idx.setdefault(sub, {}).setdefault(pred, []).append(
                f"{c.get('polarity','')}:{r.get('title','')[:28]}")
    if not idx:
        print("还没有任何 claim。")
        return 0
    for sub in sorted(idx):
        print(f"{sub}")
        for pred in sorted(idx[sub]):
            print(f"    {pred}")
            for u in idx[sub][pred]:
                print(f"        {u}")
    return 0


def _find(root, rid):
    f = root / ".decisions" / f"{rid}.toml"
    if not f.exists():
        raise SystemExit(f"记录 {rid} 不存在")
    return f


def _emit_event(root, etype: str, target: str, reason: str) -> str:
    """一事件一文件，ULID 命名 —— 并发下不产生 merge conflict，历史不被覆盖。"""
    import datetime
    d = root / ".decisions" / "events"
    d.mkdir(exist_ok=True)
    eid = L.ulid()
    f = d / f"{eid}.toml"
    f.write_text("\n".join([
        f'id = {_s(eid)}', f'type = {_s(etype)}', f'target = {_s(target)}',
        f'reason = {_s(reason)}', f'at = {_s(datetime.date.today().isoformat())}',
    ]) + "\n", encoding="utf-8")
    return str(f.relative_to(root))


def _blocking_conflict(root, rid: str):
    """⑥ 归档不能成为矛盾检测的后门。"""
    recs = L.active(L.load_state(root))
    for c in L.open_conflicts(recs, L.all_files(root), L.load_verdicts(root)):
        if c["tier"] == 1 and c["kind"] == "contradiction" and rid in (c["a"]["id"], c["b"]["id"]):
            return c
    return None


def cmd_archive(args):
    """冷藏：不再注入、不参与冲突检测，但 dcs why 仍可查。追加事件，不改记录。"""
    if len(args) < 2:
        raise SystemExit('用法: dcs archive <id> "理由"')
    root = L.require_root()
    rid, reason = args[0], " ".join(args[1:]).strip()
    if not reason:
        raise SystemExit("必须写理由 —— 冷藏也要留下依据")
    _find(root, rid)
    cur = next((r for r in L.load_state(root) if r["id"] == rid), None)
    if cur is None or cur.get("status") != "active":
        raise SystemExit(f"只能归档 active 记录，当前 status={cur and cur.get('status')}")
    c = _blocking_conflict(root, rid)
    if c:
        other = c["b"]["id"] if c["a"]["id"] == rid else c["a"]["id"]
        raise SystemExit(
            f"拒绝归档：{rid} 是一对未裁决的对立断言的当事方（对方 {other}）。\n"
            f"归档会让冲突静默消失。请先裁决：\n"
            f"  dcs adjudicate {c['a']['id']} {c['b']['id']} <contradiction|exception|unrelated> 理由")
    print(_emit_event(root, "archive", rid, reason), "→ archived")
    return 0


def cmd_unarchive(args):
    if len(args) < 2:
        raise SystemExit('用法: dcs unarchive <id> "理由"')
    root = L.require_root()
    rid, reason = args[0], " ".join(args[1:]).strip()
    if not reason:
        raise SystemExit("必须写理由 —— 召回也要留下依据")
    cur = next((r for r in L.load_state(root) if r["id"] == rid), None)
    if cur is None or cur.get("status") != "archived":
        raise SystemExit(f"记录未处于归档态（status={cur and cur.get('status')}）")
    print(_emit_event(root, "reactivate", rid, reason), "→ active")
    return 0


def cmd_stale(args):
    """列出归档候选。只给客观信号，不自动归档 —— 判断权留给周会。"""
    days = L.STALE_DAYS
    for a in args:
        if a.startswith("--days="):
            days = int(a.split("=", 1)[1])
    root = L.require_root()
    cand = L.stale_candidates(root, L.load_state(root), L.all_files(root), days)
    if not cand:
        print(f"没有归档候选（阈值 {days} 天）。")
        return 0
    print(f"{len(cand)} 条归档候选：\n")
    for r, why in cand:
        print(f"  {L.one_line(r)}")
        print(f"     {why}")
        print(f"     dcs archive {r['id']} \"...\"\n")
    print("(命中数据来自本地 .hits.jsonl，不含其他人的查询)")
    return 0


def cmd_history(args):
    """一条记录的完整生命周期：状态迁移事件 + 它参与过的裁决。"""
    if not args:
        raise SystemExit("用法: dcs history <id>")
    root = L.require_root()
    rid = args[0]
    rec = next((r for r in L.load_state(root) if r["id"] == rid), None)
    if rec is None:
        raise SystemExit(f"记录 {rid} 不存在")
    print(L.one_line(rec))
    print(f"  建于 {rec.get('created','?')}   当前状态 {rec.get('status','active')}")
    if rec.get("supersedes"):
        print(f"  取代了 {', '.join(rec['supersedes'])}")
    if rec.get("superseded_by"):
        print(f"  被 {rec['superseded_by']} 取代")
    evs = [e for e in L.load_events(root) if e.get("target") == rid]
    print(f"\n  状态迁移事件（{len(evs)} 条，append-only，不会被覆盖）")
    if not evs:
        print("    （无）")
    for e in evs:
        label = "归档" if e.get("type") == "archive" else "召回"
        print(f"    {e.get('at','?')}  {label}  {e.get('reason','')}")
        print(f"              {e.get('_file','')}")
    cs = L.citing_commits(root, rid)
    print(f"\n  引用了这条记录的提交（{len(cs)} 条）")
    if not cs:
        print("    （无）—— 若某次改动是在执行这条决策，commit 应引用它的 id 而非写 none")
    for h, subj in cs:
        print(f"    {h}  {subj}")
    vs = [v for v in L.load_verdicts(root).values() if rid in (v.get("a"), v.get("b"))]
    print(f"\n  参与过的冲突裁决（{len(vs)} 条）")
    if not vs:
        print("    （无）")
    for v in vs:
        other = v.get("b") if v.get("a") == rid else v.get("a")
        print(f"    {v.get('decided','?')}  vs {other}  → {v.get('verdict')}")
        print(f"              {v.get('reason','')}")
    return 0


def cmd_symbols(args):
    """列出某个文件里可作为锚点的符号 —— 写 anchor.symbols 前先看这里。"""
    if not args:
        raise SystemExit("用法: dcs symbols <file>")
    root = L.require_root()
    rel = _rel(root, args[0])
    idx = L.symbol_index(root, rel)
    if idx is None:
        print(f"{rel}: 无法确定性解析符号（只支持 {'/'.join(L.RESOLVABLE_SUFFIXES)}）。")
        print("这类文件只能用 path 级锚点 —— 声明 symbols 会被 dcs check 拒绝。")
        return 0
    print(f"{rel} —— {len(idx)} 个可锚定符号\n")
    for q, (a, b) in sorted(idx.items(), key=lambda kv: kv[1][0]):
        print(f"  {a:>5}-{b:<5}  {q}")
    return 0


# ── dcs init：把 Decisis 接进另一个仓库 ─────────────────────────────
# 铁律：绝不覆盖目标仓库已有的配置。目标仓库大概率已经有 .claude/settings.json、
# AGENTS.md、commit-msg hook —— 只做合并或跳过，永远不 clobber。

AGENTS_SECTION = """
## Decisis 判例库

`.decisions/` 记录本项目已确立的约束、已验证的死路和设计决策，有强制力。

1. **改任何文件之前**调用 MCP 工具 `before_change(path)`，或跑 `{dcs} why <path>`
2. **提交必须带 `Decision-ID` trailer**，无设计决策写 `Decision-ID: none`
3. 产生新决策时用 `{dcs} new` 起草（读 JSON），和代码放进同一个 PR
4. `evidence` 不得为空；不写数值化置信度；已有记录只能 supersede/archive，不能改正文

完整规则：`{dcs} --help`
"""

CURSOR_RULE = """---
description: 本仓库的决策约束库 —— 改代码前必须查
alwaysApply: true
---

改任何文件之前，先调用 MCP 工具 `before_change(path)`（server: decisis），
或运行 `{dcs} why <path>`。提交必须带 `Decision-ID:` trailer。
新决策用 `{dcs} new` 起草，evidence 不得为空，已有记录不可改正文。
"""

VENDOR_FILES = ["ledger.py", "decisis.py", "dcs", "ci_check_trailers.sh",
                "hooks/claude_pretooluse.py", "hooks/commit-msg"]


def _merge_json(path: Path, mutate) -> str:
    """读-改-写，保留原有内容；文件不存在则新建。返回 created / updated / unchanged。"""
    orig = {}
    if path.exists():
        try:
            orig = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raise SystemExit(f"{path} 不是合法 JSON，拒绝改写 —— 请先修复或手动配置")
    before = json.dumps(orig, sort_keys=True)
    data = mutate(orig)
    if json.dumps(data, sort_keys=True) == before:
        return "unchanged"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return "created" if not before or before == "{}" else "updated"


def cmd_init(args):
    """在当前 git 仓库里接入 Decisis。可重复执行，不会重复写入。"""
    import shutil
    import subprocess
    link = "--link" in args
    with_mcp = "--with-mcp" in args      # MCP 已非默认路径：CLI + hook 就够了
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("不在 git 仓库里 —— Decisis 的记录必须随代码进版本控制")
    root = Path(top).resolve()
    here = Path(__file__).resolve().parent          # 当前引擎所在目录
    log = []

    # 1. 数据目录
    d = root / ".decisions"
    log.append(("创建" if not d.exists() else "已存在", ".decisions/"))
    d.mkdir(exist_ok=True)

    # 2. 引擎：vendor（团队可用）或 link（本机试用）
    if link:
        engine = here
        log.append(("链接", f"引擎 → {engine}（仅本机有效，队友 clone 后路径不存在）"))
    else:
        engine = root / "tools" / "decisis"
        engine.mkdir(parents=True, exist_ok=True)
        (engine / "hooks").mkdir(exist_ok=True)
        n = 0
        for rel in VENDOR_FILES:
            src, dst = here / rel, engine / rel
            if not src.exists():
                continue
            if not dst.exists() or dst.read_bytes() != src.read_bytes():
                shutil.copy2(src, dst)
                n += 1
        for x in ("dcs", "ci_check_trailers.sh", "hooks/commit-msg"):
            f = engine / x
            if f.exists():
                f.chmod(0o755)
        log.append((f"复制 {n} 个文件" if n else "已是最新", f"引擎 → {engine.relative_to(root)}/"))

    dcs_cmd = (f"python3 {engine.relative_to(root)}/decisis.py" if not link
               else f"python3 {engine}/decisis.py")
    hook_py = (f"$CLAUDE_PROJECT_DIR/{(engine.relative_to(root))}/hooks/claude_pretooluse.py"
               if not link else f"{engine}/hooks/claude_pretooluse.py")
    mcp_py = (str(engine.relative_to(root) / "mcp_server.py") if not link
              else str(engine / "mcp_server.py"))
    if not link and with_mcp:
        src = here / "mcp_server.py"
        if src.exists():
            shutil.copy2(src, engine / "mcp_server.py")

    # 3. Claude Code hook —— 合并进已有 settings.json
    def add_hook(cfg):
        hooks = cfg.setdefault("hooks", {})
        pre = hooks.setdefault("PreToolUse", [])
        if any("decisis" in json.dumps(e) or "claude_pretooluse" in json.dumps(e) for e in pre):
            return cfg
        pre.append({"matcher": "Edit|Write|MultiEdit|NotebookEdit",
                    "hooks": [{"type": "command", "command": f'python3 "{hook_py}"'}]})
        return cfg
    log.append((_merge_json(root / ".claude" / "settings.json", add_hook), ".claude/settings.json"))

    # 4. MCP —— 可选。默认不装：agent 直接跑 dcs before-change 即可，
    #    省掉 Codex/Cursor 手写配置这两步最大的接入摩擦。
    if with_mcp:
        def add_mcp(cfg):
            srv = cfg.setdefault("mcpServers", {})
            srv.setdefault("decisis", {"command": "python3", "args": [mcp_py]})
            return cfg
        log.append((_merge_json(root / ".mcp.json", add_mcp), ".mcp.json"))
    else:
        log.append(("跳过", ".mcp.json（如需 MCP 加 --with-mcp）"))

    # 5. AGENTS.md —— 追加而非覆盖
    a = root / "AGENTS.md"
    body = a.read_text(encoding="utf-8") if a.exists() else ""
    if "Decisis 判例库" in body:
        log.append(("已存在", "AGENTS.md"))
    else:
        a.write_text(body.rstrip("\n") + "\n" + AGENTS_SECTION.format(dcs=dcs_cmd)
                     if body else AGENTS_SECTION.format(dcs=dcs_cmd).lstrip("\n"),
                     encoding="utf-8")
        log.append(("追加" if body else "创建", "AGENTS.md"))

    # 6. Cursor rules
    cr = root / ".cursor" / "rules" / "decisis.mdc"
    if cr.exists():
        log.append(("已存在", ".cursor/rules/decisis.mdc"))
    else:
        cr.parent.mkdir(parents=True, exist_ok=True)
        cr.write_text(CURSOR_RULE.format(dcs=dcs_cmd), encoding="utf-8")
        log.append(("创建", ".cursor/rules/decisis.mdc"))

    # 7. .gitignore
    gi = root / ".gitignore"
    cur = gi.read_text(encoding="utf-8") if gi.exists() else ""
    if ".decisions/.hits.jsonl" in cur:
        log.append(("已存在", ".gitignore"))
    else:
        gi.write_text(cur.rstrip("\n") + "\n.decisions/.hits.jsonl\n" if cur
                      else ".decisions/.hits.jsonl\n", encoding="utf-8")
        log.append(("追加", ".gitignore"))

    # 8. commit-msg hook —— 已有则绝不覆盖
    gh = root / ".git" / "hooks" / "commit-msg"
    if gh.exists() and "decisis" not in gh.read_text(encoding="utf-8", errors="ignore"):
        log.append(("跳过", f"{gh.relative_to(root)} 已存在且非 Decisis —— "
                            f"请手动把 `{dcs_cmd} commit-msg \"$1\"` 加进去"))
    else:
        gh.parent.mkdir(parents=True, exist_ok=True)
        gh.write_text(f'#!/bin/sh\nexec {dcs_cmd} commit-msg "$1"\n', encoding="utf-8")
        gh.chmod(0o755)
        log.append(("安装", ".git/hooks/commit-msg"))

    w = max(len(a) for a, _ in log)
    for act, what in log:
        print(f"  {act:<{w}}  {what}")
    if with_mcp:
        print(f"\nCodex MCP：把下面几行加进 ~/.codex/config.toml")
        print(f'  [mcp_servers.decisis]\n  command = "python3"\n  args = ["{root / mcp_py}"]')
    print(f"\n下一步：{dcs_cmd} check     然后用 {dcs_cmd} new 记第一条决策")
    return 0


CMDS = {"why": cmd_why, "constraints": cmd_constraints, "new": cmd_new, "check": cmd_check,
        "stats": cmd_stats, "list": cmd_list, "commit-msg": cmd_commit_msg, "doctor": cmd_doctor,
        "conflicts": cmd_conflicts, "adjudicate": cmd_adjudicate, "vocab": cmd_vocab,
        "archive": cmd_archive, "unarchive": cmd_unarchive, "stale": cmd_stale,
        "history": cmd_history, "symbols": cmd_symbols, "init": cmd_init,
        "before-change": cmd_before_change}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        raise SystemExit(0)
    fn = CMDS.get(sys.argv[1])
    if not fn:
        print(__doc__)
        raise SystemExit(f"未知命令: {sys.argv[1]}")
    raise SystemExit(fn(sys.argv[2:]))
