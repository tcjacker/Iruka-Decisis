#!/usr/bin/env python3
"""Decisis 回归测试。标准库 unittest，零依赖。

每个用例都对应一个真实发生过的缺陷 —— 不写「覆盖率」用例，只钉已知会退化的行为。
运行：python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import ledger as L  # noqa: E402

DCS = [sys.executable, str(REPO / "tools" / "decisis.py")]


def record(**kw) -> str:
    d = {"id": L.ulid(), "kind": "invariant", "title": "t", "created": "2026-01-01",
         "status": "active", "evidence": ["E-1"], "uncertainty": [], "supersedes": [],
         "superseded_by": "", "intent": {"goal": "g", "invalidates_when": []},
         "decision": {"chose": "c", "rejected": []},
         "anchor": {"paths": ["sample.py"], "symbols": []}, "claim": []}
    d.update(kw)
    q = lambda v: '"' + str(v).replace('\\', '\\\\').replace('"', '\\"') + '"'  # noqa: E731
    arr = lambda vs: "[" + ", ".join(q(v) for v in vs) + "]"                    # noqa: E731
    out = [f'id = {q(d["id"])}', f'kind = {q(d["kind"])}', f'title = {q(d["title"])}',
           f'created = {q(d["created"])}', f'status = {q(d["status"])}',
           f'evidence = {arr(d["evidence"])}', f'uncertainty = {arr(d["uncertainty"])}',
           f'supersedes = {arr(d["supersedes"])}', f'superseded_by = {q(d["superseded_by"])}',
           "", "[intent]", f'goal = {q(d["intent"]["goal"])}',
           f'invalidates_when = {arr(d["intent"]["invalidates_when"])}',
           "", "[decision]", f'chose = {q(d["decision"]["chose"])}',
           f'rejected = {arr(d["decision"]["rejected"])}',
           "", "[anchor]", f'paths = {arr(d["anchor"]["paths"])}',
           f'symbols = {arr(d["anchor"]["symbols"])}']
    for c in d["claim"]:
        out += ["", "[[claim]]", f'subject = {q(c["subject"])}',
                f'predicate = {q(c["predicate"])}', f'polarity = {q(c["polarity"])}']
    return "\n".join(out) + "\n", d["id"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".decisions").mkdir()
        (self.root / "sample.py").write_text(
            "MODULE_CONST = 1\n\n\n"
            "def alpha():\n    value = compute()\n    return value\n\n\n"
            "def beta():\n    value = compute()\n    return value\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, **kw):
        text, rid = record(**kw)
        (self.root / ".decisions" / f"{rid}.toml").write_text(text, encoding="utf-8")
        return rid

    def dcs(self, *args, stdin=None):
        return subprocess.run(DCS + list(args), cwd=self.root, input=stdin,
                              capture_output=True, text=True)


class TestNewSafety(Base):
    """dcs new 是唯一的写入路径，也是 append-only 唯一可能被绕过的地方。"""

    PAYLOAD = {"kind": "decision", "title": "t", "created": "2026-01-01",
               "intent": {"goal": "g", "invalidates_when": []},
               "decision": {"chose": "c", "rejected": []},
               "evidence": ["E-1"], "anchor": {"paths": ["sample.py"]}}

    def _new(self, rid):
        return self.dcs("new", stdin=json.dumps({**self.PAYLOAD, "id": rid}))

    def test_rejects_non_ulid_id(self):
        r = self._new("TESTA")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ULID", r.stderr + r.stdout)

    def test_rejects_path_traversal(self):
        outside = self.root.parent / "ESCAPED.toml"
        if outside.exists():
            outside.unlink()
        r = self._new("../../ESCAPED")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(outside.exists(), "路径穿越：写到了 .decisions/ 之外")

    def test_never_overwrites_existing_record(self):
        rid = self.add(title="原始判例")
        before = (self.root / ".decisions" / f"{rid}.toml").read_text(encoding="utf-8")
        r = self._new(rid)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(before, (self.root / ".decisions" / f"{rid}.toml").read_text(encoding="utf-8"),
                         "已有判例被 dcs new 覆盖")

    def test_generated_id_is_ulid(self):
        r = self.dcs("new", stdin=json.dumps(self.PAYLOAD))
        self.assertEqual(r.returncode, 0, r.stderr)
        path_line, trailer_line = r.stdout.strip().splitlines()
        rid = Path(path_line).stem
        self.assertTrue(L.is_ulid(rid))
        # 输出可直接粘贴的 trailer —— 凭记忆抄 ULID 是稳定的出错来源
        self.assertEqual(trailer_line, f"Decision-ID: {rid}")


class TestSymbolAnchors(Base):
    """符号收窄的失败方向必须是「多显示」，绝不能是「静默漏掉」。"""

    def test_duplicate_region_fails_open(self):
        self.add(title="beta 约束", anchor={"paths": ["sample.py"], "symbols": ["beta"]},
                 claim=[{"subject": "s", "predicate": "p", "polarity": "must"}])
        dup = "    value = compute()"          # alpha / beta 里各出现一次
        self.assertIsNone(L.touched_symbols(self.root, "sample.py", dup))
        text, hits = L.injection_for(self.root, "sample.py", region=dup)
        self.assertTrue(text, "区域有歧义时约束被静默过滤，应 fail open")
        self.assertEqual(len(hits), 1)

    def test_unique_region_narrows(self):
        self.add(title="beta 约束", anchor={"paths": ["sample.py"], "symbols": ["beta"]},
                 claim=[{"subject": "s", "predicate": "p", "polarity": "must"}])
        self.assertEqual(L.touched_symbols(self.root, "sample.py", "def beta():"), {"beta"})
        text, _ = L.injection_for(self.root, "sample.py", region="def alpha():")
        self.assertFalse(text, "锚在 beta 的约束不该在改 alpha 时出现")

    def test_module_level_edit_fails_open(self):
        self.add(title="beta 约束", anchor={"paths": ["sample.py"], "symbols": ["beta"]},
                 claim=[{"subject": "s", "predicate": "p", "polarity": "must"}])
        # 模块级改动 → 交集为空集，必须 fail open（新增函数时最需要看到约束）
        self.assertEqual(L.touched_symbols(self.root, "sample.py", "MODULE_CONST = 1"), set())
        text, _ = L.injection_for(self.root, "sample.py", region="MODULE_CONST = 1")
        self.assertTrue(text, "模块级改动把约束全过滤掉了，是最危险的方向")

    def test_nested_symbol_query_matches_injection(self):
        (self.root / "nested.py").write_text(
            "def outer():\n    def inner():\n        return 1\n    return inner\n", encoding="utf-8")
        self.add(title="outer 约束", anchor={"paths": ["nested.py"], "symbols": ["outer"]},
                 claim=[{"subject": "s", "predicate": "p", "polarity": "must"}])
        touched = L.touched_symbols(self.root, "nested.py", "        return 1")
        self.assertEqual(touched, {"outer", "outer.inner"})
        # 按子符号查询必须与实际注入口径一致
        self.assertTrue(L.symbol_applies(
            {"anchor": {"symbols": ["outer"]}}, L.with_ancestors("outer.inner")))

    def test_overlapping_region_fails_open(self):
        """str.count 不计重叠匹配："aaaa" 里找 "aaa" 只算 1 次，会被误判为唯一。"""
        (self.root / "ov.py").write_text(
            'def alpha():\n    return "aaaa"\n\n\ndef beta():\n    return "z"\n', encoding="utf-8")
        self.assertIsNone(L.touched_symbols(self.root, "ov.py", "aaa"),
                          "重叠匹配未被识别为歧义")
        self.assertEqual(L.touched_symbols(self.root, "ov.py", "def alpha():"), {"alpha"})

    def test_unresolvable_file_fails_open(self):
        (self.root / "a.md").write_text("x", encoding="utf-8")
        self.assertIsNone(L.touched_symbols(self.root, "a.md", "x"))


class TestEditRegion(unittest.TestCase):
    """取不到「唯一改动区域」时必须返回 None —— 这是符号收窄的 fail open 入口。"""

    CASES = [
        ("普通 Edit", {"old_string": "X"}, "X"),
        ("顶层 replace_all", {"old_string": "X", "replace_all": True}, None),
        ("replace_all + 单条 edits",
         {"old_string": "X", "replace_all": True, "edits": [{"old_string": "X"}]}, None),
        ("MultiEdit 单条", {"edits": [{"old_string": "X"}]}, "X"),
        ("MultiEdit 单条带 replace_all",
         {"edits": [{"old_string": "X", "replace_all": True}]}, None),
        ("MultiEdit 多条", {"edits": [{"old_string": "X"}, {"old_string": "Y"}]}, None),
        ("Write 无 old_string", {"content": "..."}, None),
        ("edits 非法类型", {"edits": "nope"}, None),
        ("空入参", {}, None),
    ]

    def test_edit_region(self):
        for name, ti, expected in self.CASES:
            with self.subTest(name):
                self.assertEqual(L.edit_region(ti), expected)


class TestPythonVersionGuard(unittest.TestCase):
    """老 Python 上必须给出可操作的提示，而不是裸 ModuleNotFoundError。

    macOS 自带的 /usr/bin/python3 是 3.9，没有 tomllib —— 换台机器 clone 下来
    第一条命令就会炸。闸门必须排在 import tomllib 之前才有意义。
    """

    def test_guard_precedes_tomllib_import(self):
        src = (REPO / "tools" / "ledger.py").read_text(encoding="utf-8")
        guard = src.find("sys.version_info < (3, 11)")
        imp = src.find("import tomllib")
        self.assertNotEqual(guard, -1, "ledger.py 缺少 Python 版本闸门")
        self.assertNotEqual(imp, -1)
        self.assertLess(guard, imp, "版本闸门排在 import tomllib 之后，等于没有")

    def test_dcs_works_through_symlink(self):
        """install.sh 把 dcs 链进 PATH —— 通过符号链接调用时必须仍能定位 decisis.py。

        $0 是链接自身的路径，直接 dirname $0 会去链接所在目录找，找不到。
        这条路径是文档化的安装方式，却一直没被测过。
        """
        with tempfile.TemporaryDirectory() as d:
            link = Path(d) / "dcs"
            link.symlink_to(REPO / "tools" / "dcs")
            r = subprocess.run(["/bin/sh", str(link), "--help"],
                               capture_output=True, text=True, cwd=d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Decisis", r.stdout)
            # 链条式：链接指向链接
            chain = Path(d) / "dcs2"
            chain.symlink_to(link)
            r2 = subprocess.run(["/bin/sh", str(chain), "--help"],
                                capture_output=True, text=True, cwd=d)
            self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_dcs_reports_missing_interpreter(self):
        # 用绝对路径调 shell，PATH 清空只影响脚本内部的解释器查找
        r = subprocess.run(["/bin/sh", str(REPO / "tools" / "dcs"), "--help"],
                           env={"PATH": "/nonexistent", "HOME": "/tmp"},
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("3.11", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class TestInjectionBudget(Base):
    """预算按 UTF-8 字节，不是字符 —— 中文一字三字节，按字符算会超 3 倍。"""

    def test_budget_is_bytes_not_chars(self):
        for i in range(12):
            self.add(title=f"很长的中文标题用来撑满注入预算第{i}条记录哦哦哦哦哦",
                     decision={"chose": "同样很长的中文选择说明用来占据字节数" * 2, "rejected": []},
                     claim=[{"subject": f"s{i}", "predicate": "p", "polarity": "must"}])
        text, _ = L.injection_for(self.root, "sample.py")
        self.assertLessEqual(len(text.encode("utf-8")), L.INJECT_BUDGET)
        self.assertIn("未展示", text, "超预算的条目应被告知，不能静默丢弃")


class TestInit(unittest.TestCase):
    """dcs init 接入的多半是已有配置的仓库 —— 绝不能 clobber 人家的东西。"""

    def _git(self, *a):
        subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.email", "t@t"); self._git("config", "user.name", "t")
        (self.root / ".claude").mkdir()
        (self.root / ".claude" / "settings.json").write_text(json.dumps({
            "hooks": {"PreToolUse": [{"matcher": "Bash",
                                      "hooks": [{"type": "command", "command": "existing"}]}],
                      "Stop": [{"hooks": [{"type": "command", "command": "s"}]}]},
            "env": {"FOO": "bar"}}), encoding="utf-8")
        (self.root / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"other": {"command": "node"}}}), encoding="utf-8")
        (self.root / "AGENTS.md").write_text("# 项目\n\n原有说明。\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
        (self.root / ".git" / "hooks").mkdir(parents=True, exist_ok=True)
        (self.root / ".git" / "hooks" / "commit-msg").write_text(
            "#!/bin/sh\necho foreign\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _init(self):
        return subprocess.run(DCS + ["init"], cwd=self.root, capture_output=True, text=True)

    def test_mcp_not_installed_by_default(self):
        self._init()
        mcp = json.loads((self.root / ".mcp.json").read_text(encoding="utf-8"))
        self.assertNotIn("decisis", mcp["mcpServers"], "MCP 已非默认路径，不该被自动装上")
        self.assertIn("other", mcp["mcpServers"], "既有 MCP server 被动过")

    def test_mcp_opt_in(self):
        subprocess.run(DCS + ["init", "--with-mcp"], cwd=self.root, capture_output=True)
        mcp = json.loads((self.root / ".mcp.json").read_text(encoding="utf-8"))
        self.assertIn("decisis", mcp["mcpServers"])

    def test_preserves_existing_config(self):
        r = self._init()
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = json.loads((self.root / ".claude" / "settings.json").read_text(encoding="utf-8"))
        pre = cfg["hooks"]["PreToolUse"]
        self.assertEqual(len(pre), 2, "既有 PreToolUse 条目被覆盖")
        self.assertTrue(any(e.get("matcher") == "Bash" for e in pre))
        self.assertIn("Stop", cfg["hooks"])
        self.assertEqual(cfg["env"], {"FOO": "bar"})
        self.assertIn("原有说明", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("node_modules/", (self.root / ".gitignore").read_text(encoding="utf-8"))

    def test_never_clobbers_foreign_commit_hook(self):
        self._init()
        self.assertIn("foreign",
                      (self.root / ".git" / "hooks" / "commit-msg").read_text(encoding="utf-8"),
                      "别人的 commit-msg hook 被覆盖了")

    def test_idempotent(self):
        self._init()
        snap = {f: (self.root / f).read_text(encoding="utf-8")
                for f in (".claude/settings.json", ".mcp.json", "AGENTS.md", ".gitignore")}
        r = self._init()
        self.assertEqual(r.returncode, 0)
        for f, before in snap.items():
            self.assertEqual(before, (self.root / f).read_text(encoding="utf-8"),
                             f"{f} 在第二次 init 后被改动")

    def test_initialized_repo_is_usable(self):
        self._init()
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src" / "app.py").write_text("def handler():\n    pass\n", encoding="utf-8")
        r = subprocess.run([sys.executable, "tools/decisis/decisis.py", "check"],
                           cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_refuses_outside_git_repo(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(DCS + ["init"], cwd=d, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("git", r.stderr + r.stdout)


class TestPluginManifests(unittest.TestCase):
    """清单里的路径一旦对不上文件，插件会静默失效 —— 装上之前看不出来。"""

    def _load(self, rel):
        p = REPO / rel
        self.assertTrue(p.exists(), f"{rel} 不存在")
        return json.loads(p.read_text(encoding="utf-8"))

    def test_claude_plugin_paths_resolve(self):
        d = self._load(".claude-plugin/plugin.json")
        self.assertTrue((REPO / d["skills"].lstrip("./")).is_dir(), "skills 目录不存在")
        self.assertTrue((REPO / d["hooks"].lstrip("./")).is_file(), "hooks 文件不存在")

    def test_hook_command_target_exists(self):
        h = self._load("hooks/hooks.json")
        cmds = [x["command"] for e in h["hooks"]["PreToolUse"] for x in e["hooks"]]
        self.assertTrue(cmds)
        for c in cmds:
            self.assertIn("${CLAUDE_PLUGIN_ROOT}", c, "hook 未使用插件根变量，装到别处会失效")
            rel = c.split("${CLAUDE_PLUGIN_ROOT}/")[1].rstrip('"')
            self.assertTrue((REPO / rel).is_file(), f"hook 指向的 {rel} 不存在")

    def test_codex_plugin_skills_resolve(self):
        d = self._load(".codex-plugin/plugin.json")
        self.assertTrue((REPO / d["skills"].lstrip("./")).is_dir())

    def test_marketplace_points_at_self(self):
        d = self._load(".claude-plugin/marketplace.json")
        names = [p["name"] for p in d["plugins"]]
        self.assertIn("decisis", names)
        self.assertEqual(d["plugins"][0]["source"], "./")

    def test_skill_has_frontmatter(self):
        s = (REPO / "skills" / "decisis" / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(s.startswith("---\n"), "SKILL.md 缺 frontmatter")
        fm = s.split("---", 2)[1]
        self.assertIn("name:", fm)
        self.assertIn("description:", fm)

    def test_codex_marketplace_points_at_self(self):
        """Codex 的 marketplace 清单在 .agents/plugins/，与 .codex-plugin/plugin.json 是两份东西。"""
        d = self._load(".agents/plugins/marketplace.json")
        self.assertEqual(d["name"], "decisis")
        p = d["plugins"][0]
        self.assertEqual(p["source"], {"source": "local", "path": "./"})
        # 枚举值只用本机样本里实际出现过的，不发明
        self.assertIn(p["installation"], {"AVAILABLE"})
        self.assertIn(p["authentication"], {"ON_INSTALL", "ON_USE"})

    def test_versions_agree(self):
        vs = {
            self._load(".claude-plugin/plugin.json")["version"],
            self._load(".codex-plugin/plugin.json")["version"],
            self._load(".claude-plugin/marketplace.json")["plugins"][0]["version"],
            self._load(".agents/plugins/marketplace.json")["plugins"][0]["version"],
        }
        self.assertEqual(len(vs), 1, f"四份清单的 version 不一致: {vs}")


class TestCITrailers(unittest.TestCase):
    """merge commit 里的冲突解决改动不能绕过 Decision-ID 闸门。"""

    def _git(self, *a):
        subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.email", "t@t"); self._git("config", "user.name", "t")
        (self.root / "tools").mkdir()
        for f in ("decisis.py", "ledger.py", "ci_check_trailers.sh"):
            (self.root / "tools" / f).write_bytes((REPO / "tools" / f).read_bytes())
        (self.root / ".decisions").mkdir()
        self._git("add", "-A"); self._git("commit", "-q", "-m", "base\n\nDecision-ID: none")
        self.base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root,
                                   capture_output=True, text=True).stdout.strip()

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self):
        return subprocess.run(["sh", "tools/ci_check_trailers.sh", self.base],
                              cwd=self.root, capture_output=True, text=True)

    def test_merge_commit_without_trailer_is_caught(self):
        self._git("checkout", "-q", "-b", "side")
        (self.root / "f.txt").write_text("x"); self._git("add", "-A")
        self._git("commit", "-q", "-m", "side\n\nDecision-ID: none")
        self._git("checkout", "-q", "main")
        (self.root / "g.txt").write_text("y"); self._git("add", "-A")
        self._git("commit", "-q", "-m", "main\n\nDecision-ID: none")
        self._git("merge", "side", "--no-ff", "-m", "Merge branch side")
        r = self._run()
        self.assertNotEqual(r.returncode, 0, "merge commit 缺 trailer 却通过了闸门")
        self.assertIn("merge commit", r.stdout + r.stderr)

    def test_tip_argument_excludes_later_commits(self):
        """pull_request 事件必须能把 GitHub 合成的 merge commit 排除在检查范围外。"""
        (self.root / "f.txt").write_text("x"); self._git("add", "-A")
        self._git("commit", "-q", "-m", "good\n\nDecision-ID: none")
        good = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root,
                              capture_output=True, text=True).stdout.strip()
        (self.root / "g.txt").write_text("y"); self._git("add", "-A")
        self._git("commit", "-q", "-m", "无 trailer 的提交，应被 tip 排除在外")
        self.assertNotEqual(self._run().returncode, 0)          # 默认 tip=HEAD → 抓到
        r = subprocess.run(["sh", "tools/ci_check_trailers.sh", self.base, good],
                           cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, "显式 tip 未被尊重：" + r.stdout + r.stderr)

    def test_citing_commits_found(self):
        """反向可追溯：从一条记录查出引用了它的提交。"""
        rid = L.ulid()
        (self.root / "f.txt").write_text("x"); self._git("add", "-A")
        self._git("commit", "-q", "-m", f"work\n\nDecision-ID: {rid}")
        (self.root / "g.txt").write_text("y"); self._git("add", "-A")
        self._git("commit", "-q", "-m", "unrelated\n\nDecision-ID: none")
        rows = L.citing_commits(self.root, rid)
        self.assertEqual([s for _, s in rows], ["work"])
        self.assertEqual(L.citing_commits(self.root, L.ulid()), [])
        self.assertEqual(L.citing_commits(self.root, "../../etc"), [],
                         "非 ULID 不应被拼进 git grep")

    def test_plain_commit_with_trailer_passes(self):
        (self.root / "f.txt").write_text("x"); self._git("add", "-A")
        self._git("commit", "-q", "-m", "work\n\nDecision-ID: none")
        self.assertEqual(self._run().returncode, 0)


if __name__ == "__main__":
    unittest.main()
