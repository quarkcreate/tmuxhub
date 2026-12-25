// 会话记录“加载更早的消息”验收：真浏览器 + 本地假 API，会话页和大总管首页都验。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const TMP = fs.mkdtempSync(path.join(testBase(), "ui-conv-"));
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}
const agent = (name, boss) => ({name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/tmp/x", session: "1234abcd",
  st: "idle", status_label: "空闲", ask_text: "", ask_choice: "", ask_sig: "", boss, pending: "", queued: 0, stopped: false,
  running: true, started: true, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}});
let total = 200, failNext = false;
const row = name => ({name, title: name, workdir: "/tmp/x", status: "active", pending: 0, quota: 0, statuses: ["idle"], agents: [],
  boss: "boss", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"});
const chief = {paused: false, boss: "boss", running: true}, chief_hint = {show: false, dismissed: false};
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1"), q = u.searchParams;
  const send = (o, code = 200) => { res.writeHead(code, {"Content-Type": "application/json; charset=utf-8"}); res.end(JSON.stringify(o)); };
  switch (u.pathname) {
    case "/": res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"}); return res.end(HTML);
    case "/api/projects": return send({multi: true, project: "hq", projects: [row("p1")], backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief, chief_hint, user_unread: 0});
    case "/api/sidebar": return send({multi: true, project: q.get("project") || "hq", deliverd: true, hq: row("hq"),
      projects: [row("p1")], archived: [], chief, chief_hint, user_unread: 0});
    case "/api/state": return send({project: q.get("project"), agents: q.get("project") === "p1" ? [agent("a", true), agent("b", false)] : [agent("boss", true)],
      tasks: [], log: [], running: true, deliverd: true, multi: true, storage_warning: "", usage_thresholds: {ok: 60, warn: 20},
      backup_ok: true, reconcile: {}, watchdog: {enabled: true, stopped: false, fails: 0}});
    case "/api/screen": return send({text: "屏幕", suggest: ""});
    case "/api/conversation": {
      if (failNext) { failNext = false; return send({available: false, reason: "模拟失败", started: true}); }
      const n = Math.min(total, +(q.get("limit") || 40));
      return send({available: true, started: true, more: n < total,
        messages: Array.from({length: n}, (_, i) => ({kind: "ai", from: "", text: `第${total - n + i}条。`}))});
    }
    case "/api/pending": case "/api/queued": case "/api/user_inbox": return send({items: [], unread: 0, count: 0});
    case "/api/providers": case "/api/teams": return send([]);
    case "/api/quickconnect": return send({items: []});
    case "/api/config": return send({config: {}, backup_ok: true});
    default: return send({});
  }
});

function chrome() {
  const userDir = fs.mkdtempSync(path.join(TMP, "chrome-"));
  const p = spawn(CHROME, [
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-background-networking",
    "--use-mock-keychain", "--password-store=basic",
    "--remote-debugging-port=0", "--user-data-dir=" + userDir, "about:blank"
  ], {stdio: ["ignore", "ignore", "pipe"]});
  let err = "";
  p.stderr.on("data", d => { err += d.toString(); });
  const portFile = path.join(userDir, "DevToolsActivePort");
  return (async () => {
    for (let i = 0; i < 100; i++) {
      if (fs.existsSync(portFile)) {
        const port = fs.readFileSync(portFile, "utf8").split("\n")[0].trim();
        if (port) return {proc: p, port, userDir};
      }
      if (p.exitCode !== null) throw new Error("Chrome 退出：" + err.slice(-800));
      await sleep(100);
    }
    throw new Error("等不到 Chrome DevToolsActivePort：" + err.slice(-800));
  })();
}
async function cdp(port) {
  const t = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method: "PUT"})).json();
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let id = 0; const pending = {};
  ws.onmessage = e => { const m = JSON.parse(e.data); if (pending[m.id]) { const r = pending[m.id]; delete pending[m.id]; r(m); } };
  const cmd = (method, params = {}) => new Promise(resolve => {
    pending[++id] = resolve; ws.send(JSON.stringify({id, method, params}));
  });
  const evalJs = async expr => {
    const r = await cmd("Runtime.evaluate", {expression: expr, returnByValue: true, awaitPromise: true});
    if (r.error) throw new Error(r.error.message);
    if (r.result && r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || "JS 异常");
    return r.result && r.result.result ? r.result.result.value : undefined;
  };
  return {ws, cmd, evalJs};
}

async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const ch = await chrome();
  const {ws, cmd, evalJs} = await cdp(ch.port);
  const waitJs = async (expr, desc) => {
    for (let i = 0; i < 100; i++) { try { if (await evalJs(expr)) return; } catch (e) {} await sleep(100); }
    throw new Error("等待超时：" + desc + " " + JSON.stringify(await evalJs("window.__browserErrors")));
  };
  const st = id => evalJs(`(() => { const e = document.getElementById("${id}"), m = [...e.querySelectorAll(".msg")], t = e.getBoundingClientRect().top;
    const f = m.find(x => x.textContent.includes("第160条。"));
    return {n: m.length, btn: (e.querySelector(".convmore button") || {}).textContent || "", y: f ? Math.round(f.getBoundingClientRect().top - t) : null,
      bottom: e.scrollHeight - e.scrollTop - e.clientHeight, last: m.length ? m[m.length - 1].textContent : ""}; })()`);
  const flow = async (id, label, back) => {
    total = 200;
    await waitJs(`document.querySelectorAll("#${id} .msg").length === 40`, label + "首屏 40 条");
    await sleep(300);
    const s0 = await st(id);
    check(s0.btn === "加载更早的消息" && s0.bottom < 2, label + "：默认最近 40 条、停在底部、顶部有按钮", JSON.stringify(s0));
    await evalJs(`document.getElementById("${id}").scrollTop = 0; true`);
    const a = await st(id);
    failNext = true;
    await evalJs(`document.querySelector("#${id} .convmore button").click(); true`);
    await waitJs(`document.querySelector("#${id} .convmore button").textContent.includes("重试")`, label + "失败可重试");
    check((await st(id)).n === 40, label + "：加载失败保留内容并可重试");
    await evalJs(`document.querySelector("#${id} .convmore button").click(); true`);
    await waitJs(`document.querySelectorAll("#${id} .msg").length === 140`, label + "加载到 140 条");
    const b = await st(id);
    check(Math.abs(a.y - b.y) <= 2, label + "：加载后正在看的消息位置不动", JSON.stringify({a, b}));
    total = 203;
    await sleep(4500);
    const c = await st(id);
    check(c.n === 140 && Math.abs(c.y - b.y) <= 2, label + "：往上翻看时轮询不拉回、不截短", JSON.stringify({b, c}));
    const y1 = await evalJs(`(() => { const e = document.getElementById("${id}"); e.scrollTop = 0; return e.querySelector(".msg").getBoundingClientRect().top; })()`);
    const first = await evalJs(`document.querySelector("#${id} .msg").textContent`);
    await evalJs(`document.querySelector("#${id} .convmore button").click(); true`);
    await waitJs(`document.querySelectorAll("#${id} .msg").length === 203 && !document.querySelector("#${id} .convmore")`, label + "读到开头");
    const y2 = await evalJs(`[...document.querySelectorAll("#${id} .msg")].find(x => x.textContent === ${JSON.stringify(first)}).getBoundingClientRect().top`);
    check(Math.abs(y1 - y2) <= 2, label + "：来过新消息再加载更早，正在看的位置也不跳", JSON.stringify({y1, y2}));
    check(true, label + "：读到开头后按钮消失，全部 203 条");
    await evalJs(back + "; true");
    await waitJs(`document.querySelectorAll("#${id} .msg").length === 40`, label + "回到底部");
    await sleep(300);
    const d = await st(id);
    check(d.bottom < 2 && d.last.includes("第202条。"), label + "：回到底部后还原为最近 40 条并看到最新", JSON.stringify(d));
  };
  try {
    await cmd("Page.enable");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source: "window.__browserErrors=[];addEventListener('error',e=>window.__browserErrors.push(String(e.message)));addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url: `http://127.0.0.1:${server.address().port}/#token=testtoken`});
    await flow("hqConv", "大总管", "toBottomHq()");
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.querySelector("#tabs .tab")`, "进入项目");
    await evalJs(`pick("a"); true`);
    await flow("screen", "会话页", "toBottom()");
    await evalJs(`document.getElementById("screen").scrollTop = 0; document.querySelector("#screen .convmore button").click(); true`);
    await waitJs(`document.querySelectorAll("#screen .msg").length === 140`, "再次加载");
    await evalJs(`pick("b"); true`);
    await waitJs(`sel === "b" && document.querySelectorAll("#screen .msg").length === 40`, "切会话");
    await evalJs(`pick("a"); true`);
    await waitJs(`sel === "a" && document.querySelectorAll("#screen .msg").length === 40`, "切回还原 40 条");
    check(true, "切换会话后还原为最近 40 条");
    const errors = await evalJs(`window.__browserErrors`);
    check(!errors.length, "浏览器无脚本异常", JSON.stringify(errors));
  } finally {
    ws.close();
    ch.proc.kill("SIGKILL");
    await new Promise(resolve => {
      if (ch.proc.exitCode !== null) return resolve();
      const t = setTimeout(resolve, 3000);
      ch.proc.once("exit", () => { clearTimeout(t); resolve(); });
    });
    server.close();
  }
}

function cleanup() {
  for (let i = 0; i < 20; i++) {
    try { fs.rmSync(TMP, {recursive: true, force: true}); return; } catch (e) {}
    const end = Date.now() + 100;
    while (Date.now() < end) {}
  }
  console.error("注意：临时目录没清干净，仅位于 " + TMP);
}
main().then(() => {
  const bad = checks.filter(c => !c.ok).length;
  console.log(`\n${checks.length - bad}/${checks.length} 项通过`);
  cleanup();
  process.exit(process.exitCode || 0);
}).catch(e => {
  console.error("验收失败：", e && e.stack || e);
  cleanup();
  process.exit(1);
});
