"""1.4.0 中英双语（安装和文档）：安装脚本每句话两种语言都有；真跑一遍英文安装；两份 README 对得上。"""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import util

HAN = re.compile("[\u4e00-\u9fff]")
SCRIPTS = ("install.sh", "bootstrap.sh")
CLEAR = ("LC_ALL", "LC_MESSAGES", "LANG", "HUB_LANG", "TMUXHUB_ROOT", "AGENTHUB_ROOT", "HUB_HOME", "HUB_PROJECT", "HUB_AGENT")


def logical_lines(text):
    return text.replace("\\\n", " ").split("\n")


class Scripts(unittest.TestCase):
    def test_every_message_has_english(self):
        """say/warn/die/m 里的中文后面必须跟一份不含中文的英文。"""
        for f in SCRIPTS:
            text = (util.ROOT / f).read_text(encoding="utf-8")
            text = re.sub(r"cat <<'?(EOF|U)'?\n.*?\n\1\n", "\n", text, flags=re.S)  # 帮助另查
            n = 0
            for line in logical_lines(text):
                if line.lstrip().startswith("#"):
                    continue
                for k in re.finditer(r"\b(?:say|warn|die|m) (\"|')", line):
                    rest = line[k.start():]
                    parts = re.split(rf"(?<={k[1]})\s+(?={k[1]})", rest, maxsplit=1)
                    if HAN.search(parts[0]):
                        self.assertEqual(len(parts), 2, (f, line))
                        self.assertNotRegex(parts[1].split(" #")[0].replace("tmuxhub 标签页", ""), HAN, (f, line))
                        n += 1
                self.assertNotRegex(line.split(" #")[0] if re.match(r"\s*(echo|printf)\b", line) and "$(m " not in line else "", HAN, (f, line))
            self.assertGreater(n, 40, f)

    def test_same_variables_in_both(self):
        for f in SCRIPTS:
            for line in logical_lines((util.ROOT / f).read_text(encoding="utf-8")):
                k = re.search(r'\b(?:say|warn|die) "([^"]*[\u4e00-\u9fff][^"]*)"\s+"([^"]*)"', line)
                if k:
                    var = [sorted(re.findall(r"\$\{?(\w+)", x)) for x in k.groups()]
                    self.assertEqual(*var, (f, line))

    def test_help(self):
        for f in SCRIPTS:
            opts = {}
            for lang in ("zh", "en"):
                env = {k: v for k, v in os.environ.items() if k not in CLEAR}
                r = subprocess.run(["sh", str(util.ROOT / f), "--help"], env={**env, "HUB_LANG": lang}, capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)
                opts[lang] = re.findall(r"^  (?:-h, )?(--[a-z-]+)", r.stdout, re.M)
                (self.assertRegex if lang == "zh" else self.assertNotRegex)(r.stdout, HAN)
            self.assertEqual(opts["zh"], opts["en"])

    def test_unreadable_file_warning_is_caught_in_english_too(self):
        """安装脚本靠这两句判断要不要提醒用户检查文件。"""
        en = json.loads((util.ROOT / "lang" / "en.json").read_text(encoding="utf-8"))
        case = re.search(r"case \"\$init_out\" in\n(.*?)INIT_WARN=1", (util.ROOT / "install.sh").read_text(encoding="utf-8"), re.S)[1]
        marks = re.findall(r'"([^"]+)"', case)
        for zh in ("项目列表文件读不了", "设置文件读不了"):
            self.assertIn(zh, marks)
            out = next(v for k, v in en.items() if k.startswith(zh))
            self.assertTrue(any(out.startswith(x) for x in marks), out)


class Install(unittest.TestCase):
    """真跑 install.sh（只装代码，不注册服务），装到临时目录。"""

    def run_install(self, seed=None, **env):
        d = Path(tempfile.mkdtemp(prefix="lang-inst-", dir=os.environ.get("TMPDIR")))
        self.addCleanup(util.safe_rmtree, d)
        root, home = d / "root", d / "home"
        root.mkdir(); home.mkdir()
        for k, v in (seed or {}).items():
            (root / k).write_text(v)
        base = {k: v for k, v in os.environ.items() if k not in CLEAR}
        base.update(HOME=str(home), HUB_BACKUP_DIR=str(d / "bak"), HUB_TMP_DIR=str(d / "tmp"), HUB_NO_AUTOUP="1",
                    HUB_TMUX_SOCKET=f"lang-{os.getpid()}", HUB_NOTIFY="0", **env)
        r = subprocess.run(["sh", str(util.ROOT / "install.sh"), "--root", str(root), "--no-launchd"],
                           env=base, capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr, json.loads((root / "config.json").read_text())["lang"], root

    def test_new_install_english(self):
        out, lang, root = self.run_install(LANG="en_US.UTF-8")
        self.assertEqual(lang, "en")
        self.assertNotRegex(out, HAN)
        self.assertIn("Done. Next steps:", out)
        for f in ("HUB.en.md", "README.zh-CN.md", "lang/en.json"):
            self.assertTrue((root / f).exists(), f)

    def test_new_install_chinese(self):
        out, lang, _ = self.run_install(LANG="zh_CN.UTF-8")
        self.assertEqual(lang, "zh")
        self.assertIn("完成。下一步：", out)

    def test_upgrade_stays_chinese_on_an_english_system(self):
        out, lang, _ = self.run_install({"config.json": json.dumps({"watchdog": True}), "projects.json": '{"projects": {}}'}, LANG="en_US.UTF-8")
        self.assertEqual(lang, "zh")
        self.assertIn("完成。下一步：", out)

    def test_upgrade_keeps_english(self):
        out, lang, _ = self.run_install({"config.json": json.dumps({"lang": "en"}, indent=2), "projects.json": '{"projects": {}}'}, LANG="zh_CN.UTF-8")
        self.assertEqual(lang, "en")
        self.assertIn("Done. Next steps:", out)


class Docs(unittest.TestCase):
    def setUp(self):
        self.en = (util.ROOT / "README.md").read_text(encoding="utf-8")
        self.zh = (util.ROOT / "README.zh-CN.md").read_text(encoding="utf-8")

    def test_link_to_each_other(self):
        self.assertIn("(README.zh-CN.md)", self.en.split("\n")[0])
        self.assertIn("(README.md)", self.zh.split("\n")[0])
        self.assertNotRegex(self.en.replace("简体中文", ""), HAN)

    def test_same_structure_and_commands(self):
        def shape(s):
            return re.findall(r"^(#+) ", re.sub(r"```.*?```", "", s, flags=re.S), re.M)

        def commands(s):
            out = []
            for block in re.findall(r"```bash\n(.*?)```", s, re.S):
                for line in block.splitlines():
                    line = re.sub(r"\s+#.*", "", line).strip().replace("/你的/临时目录", "/your/temp/directory")
                    line = re.sub(r"<[^>]*>|\[[^\]]*\]|\"[^\"$]*\"", "X", line)
                    out.append(line)
            return out
        self.assertEqual(shape(self.en), shape(self.zh))
        self.assertEqual(commands(self.en), commands(self.zh))
        self.assertEqual(*[len(re.findall(r"^\d\. \*\*", s, re.M)) for s in (self.en, self.zh)])

    def test_buttons_named_as_in_the_panel(self):
        ui = json.loads((util.ROOT / "lang" / "en.json").read_text(encoding="utf-8"))
        for zh in ("去快速接入", "更多选项", "快速接入"):
            self.assertIn(ui[zh], self.en)
        self.assertIn(ui["＋ 新建项目"], self.en)

    def test_changelog_has_both_from_140(self):
        text = (util.ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        new = text[text.index("## 1.4.0"):text.index("## 1.3.1")]
        self.assertIn("**English**", new)
        en = new[new.index("**English**"):]
        self.assertNotRegex(en.replace("中文", ""), HAN)
        zh = new[:new.index("**English**")]
        self.assertEqual(len(re.findall(r"^- ", zh, re.M)), len(re.findall(r"^- ", en, re.M)))


if __name__ == "__main__":
    unittest.main()
