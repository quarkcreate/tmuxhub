// 测试环境来源：与 tests/util.py、run_tests.sh 保持一致。
// 测试临时根：HUB_TEST_BASE > /tmp/agenthub-tmp（Mac 上必须指定 HUB_TEST_BASE）。
const fs = require("fs");
const path = require("path");
const {execFileSync} = require("child_process");

function testBase() {
  // 和 util.py、run_tests.sh 用同一个文件决定，危险目录也由它拒绝
  const base = execFileSync("python3", [path.join(__dirname, "..", "tmpbase.py")], {encoding: "utf8"}).trim();
  fs.mkdirSync(base, {recursive: true});
  return base;
}

// Chrome：CHROME_BIN 优先，其次按系统找默认位置。
function chromePath() {
  const env = String(process.env.CHROME_BIN || "").trim();
  if (env) return env;
  const isMac = process.platform === "darwin";
  const candidates = isMac ? [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    path.join(process.env.HOME || "", "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
  ] : [
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
  ];
  const isFile = p => {
    try { return fs.statSync(p).isFile(); } catch (e) { return false; }
  };
  for (const c of candidates) if (isFile(c)) return c;
  const names = isMac ? ["google-chrome", "chromium"]
    : ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"];
  for (const dir of String(process.env.PATH || "").split(path.delimiter)) {
    if (!dir) continue;
    for (const n of names) {
      const p = path.join(dir, n);
      if (isFile(p)) return p;
    }
  }
  return candidates[0] || "google-chrome";
}

// 直接喂给浏览器的页面：断言写的是中文，固定中文，不跟着 Chrome 的语言变
function panelHtml() {
  const s = fs.readFileSync(path.join(__dirname, "..", "..", "ui.html"), "utf8");
  if (!s.includes('/*LANG*/""/*LANG*/')) throw new Error("页面里找不到语言位置");
  return s.replace('/*LANG*/""/*LANG*/', '"zh"');
}

module.exports = {testBase, chromePath, panelHtml};
