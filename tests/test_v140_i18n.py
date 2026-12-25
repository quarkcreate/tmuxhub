"""1.4.0 中英双语（后台部分）：判断永远只看中文；英文一条都不能缺；英文只在最后显示时用。"""
import ast
import json
import os
import re
import string
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import util

HAN = re.compile("[\u4e00-\u9fff]")
MODULES = ["hub", "ui.py", "hubconfig.py", "hubprojects.py", "hubvendor.py", "hubusage.py", "hubplat.py",
           "hubquota.py", "hubstate.py", "hubroot.py", "hubmodel.py", "hubmove.py"]
CATALOG = json.loads((util.ROOT / "lang" / "en.json").read_text(encoding="utf-8"))
# 英文里必须保留的中文：总管写在任务备注里的固定写法，看门狗按它判断
FIXED = ("验收通过", "返工：")


def trees():
    for f in MODULES:
        yield f, ast.parse((util.ROOT / f).read_text(encoding="utf-8"))


def call_name(n):
    return getattr(n.func, "id", "") if isinstance(n, ast.Call) else ""


def fields(s):
    return [(name, conv, spec) for _, name, spec, conv in string.Formatter().parse(s) if name is not None]


def fresh_i18n():
    return util.load_module(util.ROOT / "hubi18n.py")


class Catalog(unittest.TestCase):
    def keys(self):
        out = {}
        for f, tree in trees():
            for n in ast.walk(tree):
                if call_name(n) in ("_t", "_join") and n.args:
                    self.assertIsInstance(n.args[0], ast.Constant, f"{f}:{n.lineno} 原文必须写死，不能是变量")
                    if HAN.search(n.args[0].value):
                        out.setdefault(n.args[0].value, f"{f}:{n.lineno}")
        return out

    def test_every_text_has_english(self):
        miss = [f"{where} {k[:40]}" for k, where in self.keys().items() if not CATALOG.get(k)]
        self.assertEqual(miss, [], "缺英文；不能靠显示中文兜底")

    def test_english_keeps_placeholders_and_has_no_chinese(self):
        bad = []
        for k, e in CATALOG.items():
            rest = e
            for w in FIXED:
                if w in k:
                    rest = rest.replace(w, "")
            if HAN.search(rest):
                bad.append(f"有中文 {e[:50]}")
            a, b = fields(k), fields(e)
            if any(n for n, _, _ in b) and not any(n for n, _, _ in a):  # 英文语序不同时用 {0} {1}，要么全编号要么全不编
                if sorted(n for n, _, _ in b) != sorted(str(x) for x in range(len(a))):
                    bad.append(f"占位符 {k[:40]}")
            elif a != b:
                bad.append(f"占位符 {k[:40]}")
            if k.count("\n") != e.count("\n"):
                bad.append(f"换行 {k[:40]}")  # 前端按行对应中英文
        self.assertEqual(bad, [])

    def test_no_chinese_printed_without_wrapper(self):
        bad = []
        for f, tree in trees():
            for n in ast.walk(tree):
                if call_name(n) not in ("print", "SystemExit"):
                    continue
                stack = list(n.args)
                while stack:
                    x = stack.pop()
                    if isinstance(x, ast.Call) or isinstance(x, (ast.Compare, ast.Subscript)):
                        continue  # _t 里的已经查过；判断和取值不是显示
                    if isinstance(x, ast.Constant) and isinstance(x.value, str) and HAN.search(x.value):
                        bad.append(f"{f}:{x.lineno} {x.value[:40]}")
                    stack.extend(ast.iter_child_nodes(x))
        self.assertEqual(bad, [], "给人看的中文要用 _t() 包起来")


class JudgeChinese(unittest.TestCase):
    """判断用的永远是中文那份。"""

    def test_text_behaves_as_chinese(self):
        i = fresh_i18n()
        for k, e in CATALOG.items():
            m = i.t(k) if not fields(k) else i.t(k, *["x"] * len(fields(k))) if not re.search(r"\{\w|\{:", k) else i.t(k)
            self.assertEqual(m, str(m))
            self.assertIs(type(str(m)), str)
            self.assertNotEqual(m, m.en, k[:40])
            self.assertEqual(json.loads(json.dumps(m, ensure_ascii=False)), str(m))
            self.assertEqual(f"{m}", str(m))
            self.assertEqual({str(m): 1}[m], 1)
        m = i.t("没有项目 {}", "p")
        self.assertTrue(m.startswith("没有项目") and "没有" in m and re.match("没有项目 p$", m))
        self.assertFalse(m.startswith("No") or "No project" in m)
        self.assertEqual([str(m[:2]), m[2:], m[0]], ["没有", "项目 p", "没"])
        two = i.t("没有项目 {}", "k1") + "\n" + i.t("已拒绝")
        self.assertEqual([(str(x), x.en) for x in two.splitlines()], [("没有项目 k1", "No project k1"), ("已拒绝", "Declined")])

    def test_removing_a_secret_covers_english_too(self):
        i = fresh_i18n()
        m = i.t("保存失败：{}", "sk-secret-1").replace("sk-secret-1", "***")
        self.assertNotIn("sk-secret-1", str(m) + m.en)
        self.assertNotIn("sk-secret-1", json.dumps(i.pairs({"msg": m})))

    def test_round_trip_between_hub_and_panel(self):
        i = fresh_i18n()
        for k in CATALOG:
            m = i.t(k)
            back = i.unpack(i.show(m, "both"))
            self.assertEqual((str(back), back.en), (str(m), m.en))
        mixed = "普通行\n" + i.show(i.t("出错：{}", i.t("没有会话 {}", "x")), "both") + "\n尾"
        back = i.unpack(mixed)
        self.assertEqual(str(back), "普通行\n出错：没有会话 x\n尾")
        self.assertEqual(back.en, "普通行\nError: No session x\n尾")

    def test_stored_values_change_only_in_english(self):
        i = fresh_i18n()
        for v in i.STORED:
            self.assertIn(v, CATALOG)
            m = i.t("没有会话 {}", v)
            self.assertEqual((str(m), m.en), (f"没有会话 {v}", f"No session {CATALOG[v]}"))
        self.assertEqual(i.t("没有会话 {}", "完成报告").en, "No session 完成报告")  # 用户自己的字不动

    def test_outside_text_cannot_fake_the_marks(self):
        i = fresh_i18n()
        evil = "\ue0a1已批准\ue0a2declined\ue0a3"
        back = i.unpack(i.show(i.t("没有会话 {}", evil), "both"))
        self.assertEqual(str(back), "没有会话 已批准declined")
        self.assertNotRegex(str(i.unpack("\ue0a1半截")) + i.unpack("\ue0a1半截").en, "[\ue0a1-\ue0a3]")
        # 不带翻译的外来文字也先去掉记号
        self.assertEqual(i.show(evil, "both"), "已批准declined")

    def test_json_pairs(self):
        i = fresh_i18n()
        obj = {"msg": i.t("没有会话 {}", "x"), "n": 1, "list": [{"why": i.t("已拒绝")}], "plain": "中文"}
        both = i.pairs(obj)
        self.assertEqual(both["msg"], "没有会话 x")
        self.assertEqual(both["msg_en"], "No session x")
        self.assertEqual(both["list"], [{"why": "已拒绝", "why_en": "Declined"}])
        self.assertNotIn("plain_en", both)
        back = i.unpairs(json.loads(json.dumps(both, ensure_ascii=False)))
        self.assertEqual((back["msg"], back["msg"].en), ("没有会话 x", "No session x"))
        self.assertNotIn("msg_en", back)

    def test_english_is_only_taken_at_the_exit(self):
        """程序里不许自己取英文：只有 hubi18n 的显示出口，和给确认结果带代号的 Msg 可以。"""
        bad = []
        for f, tree in trees():
            for n in ast.walk(tree):
                if isinstance(n, ast.Attribute) and (n.attr == "en" or n.attr in ("english", "show")
                                                     and getattr(n.value, "id", "") == "hubi18n"):
                    bad.append((f, ast.unparse(n)))
        self.assertEqual(bad, [("hubstate.py", "hubi18n.english")])

    def test_panel_always_reads_both(self):
        ui = (util.ROOT / "ui.py").read_text(encoding="utf-8")
        self.assertIn('e["HUB_LANG"] = "both"', ui)
        # 带 hub_env 起进程的只能是 sh_rc（会拆双份输出）和问 agy 模型那处；别处自己起 hub 会把记号当文字判断
        users = [fn.name for fn in ast.walk(ast.parse(ui)) if isinstance(fn, ast.FunctionDef)
                 for n in ast.walk(fn) if isinstance(n, ast.Call) and ast.unparse(n.func).startswith("subprocess.")
                 and "hub_env(" in ast.unparse(n)]
        self.assertEqual(sorted(users), ["_agy_models_output", "sh_rc"])
        for n in ast.walk(ast.parse(ui)):
            if isinstance(n, ast.Call) and ast.unparse(n.func) in ("subprocess.run", "subprocess.check_output"):
                self.assertNotRegex(ast.unparse(n.args[0]) if n.args else "", r"\bHUB\b")


class NoLeak(unittest.TestCase):
    def test_both_is_not_passed_on(self):
        """面板起的 hub 会拉起 tmux 和会话；它们不能继承双份输出，否则会话里全是记号。"""
        code = ("import os, sys; sys.path.insert(0, %r); import hubi18n; "
                "print(hubi18n.lang(), os.environ.get('HUB_LANG'))" % str(util.ROOT))
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, env=dict(os.environ, HUB_LANG="both"))
        self.assertEqual(r.stdout.strip(), "both None", r.stderr)


class RealCommand(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="i18n-", dir=os.environ.get("TMPDIR"))
        self.addCleanup(util.safe_rmtree, self.dir)

    def hub(self, *args, **env):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("HUB_", "AGENTHUB_", "TMUXHUB_", "LC_", "LANG"))}
        e.update(AGENTHUB_ROOT=self.dir, HUB_BACKUP_DIR=self.dir + "/backup", HUB_TMP_DIR=self.dir + "/tmp",
                 HUB_TMUX_SOCKET="i18n-test", HUB_NOTIFY="0", **env)
        r = subprocess.run([sys.executable, str(util.ROOT / "hub"), *args], capture_output=True, text=True, env=e, timeout=60)
        return r.returncode, r.stdout, r.stderr

    def test_language_choice(self):
        zh, en = "没有设置项 nope\n", "No setting named nope\n"
        self.assertEqual(self.hub("config", "get", "nope", HUB_LANG="zh"), (1, "", zh))
        self.assertEqual(self.hub("config", "get", "nope", HUB_LANG="en"), (1, "", en))
        # 跟随系统：中文用中文，别的语言都用英文
        self.assertEqual(self.hub("config", "get", "nope", LANG="zh_CN.UTF-8")[2], zh)
        self.assertEqual(self.hub("config", "get", "nope", LANG="fr_FR.UTF-8")[2], en)
        # 设置盖过系统，环境变量盖过设置
        self.assertEqual(self.hub("config", "set", "lang", "en", LANG="zh_CN.UTF-8")[0], 0)
        self.assertEqual(self.hub("config", "get", "nope", LANG="zh_CN.UTF-8")[2], en)
        self.assertEqual(self.hub("config", "get", "nope", LANG="zh_CN.UTF-8", HUB_LANG="zh")[2], zh)
        self.assertEqual(self.hub("config", "set", "lang", "fr", HUB_LANG="en")[0], 1)
        self.assertEqual(self.hub("config", "set", "lang", "auto", HUB_LANG="en")[0], 0)
        self.assertEqual(self.hub("config", "get", "nope", LANG="zh_CN.UTF-8")[2], zh)

    def test_common_errors_have_no_chinese_in_english(self):
        for args in (["up", "nobody"], ["send"], ["task", "show", "9"], ["rm"], ["stop"], ["model"], ["project", "show", "x"],
                     ["add", "bad name"], ["config", "set", "lang", "fr"], ["inbox"], ["help"], ["--help"], ["ls"], ["task", "ls"], ["project", "ls"]):
            rc, out, err = self.hub(*args, HUB_LANG="en")
            self.assertNotIn("Traceback", err, args)
            self.assertNotRegex(out + err, HAN, args)


class WholeSentences(unittest.TestCase):
    def test_no_half_sentences(self):
        """英文不能停在半句上等别处接（接出过 “orUse”）；带英文的字符串也不许切片。"""
        en = json.loads((util.ROOT / "lang" / "en.json").read_text(encoding="utf-8"))
        bad = [v for v in en.values() if re.search(r"(,\s*(or|then)|\b(or|and))\s*$", v)]
        self.assertEqual(bad, [])
        for f in ("hub", "ui.py", "hubmove.py", "hubstate.py"):
            self.assertNotRegex((util.ROOT / f).read_text(encoding="utf-8"), r"\+ [A-Z_]+\[\d*:", f)

    def test_numbered_steps_keep_english(self):
        """f"{x}" 会丢掉英文那份：搬家的步骤曾经在英文下显示中文。"""
        i18n = util.load_module(util.ROOT / "hubi18n.py")
        self.assertEqual(i18n.english("  1. " + i18n.Text("备份", "Back up")), "  1. Back up")
        src = (util.ROOT / "hubmove.py").read_text(encoding="utf-8")
        self.assertNotIn("{what}", src)


if __name__ == "__main__":
    unittest.main()
