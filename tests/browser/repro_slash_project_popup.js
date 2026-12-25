// 重现项目页斜杠候选空结果缓存问题。运行 node tests/browser/repro_slash_project_popup.js
// 需要 node >= 22 和本机 Chrome。只启动本地假 API，不连接真实项目或 tmux。
const fs = require("fs");
const http = require("http");
const net = require("net");
const path = require("path");
const os = require("os");
const {spawn} = require("child_process");

const HTML = require("./_test_env").panelHtml();
const {chromePath} = require("./_test_env");
const CHROME = chromePath();
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let slashCalls = 0;
let firstEmpty = true;
const slashProjects = new Set();
const agent = name => ({name, kind: "claude", provider: "claude", model: "测试", role: "",
  cwd: "/tmp", session: "1234abcd", st: "idle", status_label: "空闲", ask_text: "", boss: name === "c1",
  pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false,
  usage: {status: {}, balance: {available: false}}});
const projects = ["alpha", "beta"].map(name => ({name, title: name, workdir: "/tmp", pending: 0,
  statuses: ["idle"], agents: [agent("c1"), agent("a1")]}));
const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://127.0.0.1"), p = url.searchParams.get("project") || "hq";
  const send = value => { res.writeHead(200, {"Content-Type": "application/json", "Cache-Control": "no-store"}); res.end(JSON.stringify(value)); };
  if (url.pathname === "/") { res.writeHead(200, {"Content-Type": "text/html"}); return res.end(HTML); }
  if (url.pathname === "/api/projects") return send({multi: true, project: "hq", projects, config: {}, backup_ok: true});
  if (url.pathname === "/api/sidebar") return send({multi: true, project: p, deliverd: true,
    hq: {name: "boss", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: [agent("boss")]},
    projects, archived: []});
  if (url.pathname === "/api/state") return send({project: p, agents: [agent("c1"), agent("a1")], tasks: [], log: [],
    running: true, deliverd: true, multi: true, usage_thresholds: {ok: 60, warn: 20}, backup_ok: true,
    watchdog: {enabled: false, stopped: false, fails: 0}});
  if (url.pathname === "/api/screen") return send({text: "❯", suggest: ""});
  if (url.pathname === "/api/conversation") return send({available: false, messages: []});
  if (url.pathname === "/api/pending") return send({items: []});
  if (url.pathname === "/api/slash") {
    slashCalls++;
    slashProjects.add(url.searchParams.get("project") || "(missing)");
    if (firstEmpty) { firstEmpty = false; return send({items: []}); }
    return send({items: [{cmd: "/compact", desc: "压缩上下文"}, {cmd: "/model", desc: "切换模型"}]});
  }
  if (url.pathname === "/api/providers") return send([]);
  if (url.pathname === "/api/key-request") return send({});
  if (url.pathname === "/api/_calls") return send({slashCalls});
  res.writeHead(404); res.end();
});

function cdp(ws) {
  let id = 0;
  const pending = new Map();
  ws.onmessage = event => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
  };
  const call = (method, params = {}) => new Promise(resolve => {
    const next = ++id; pending.set(next, resolve); ws.send(JSON.stringify({id: next, method, params}));
  });
  const evaluate = async expression => {
    const result = await call("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
    return result.result?.result?.value;
  };
  return {call, evaluate};
}

async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;
  const portServer = net.createServer();
  await new Promise(resolve => portServer.listen(0, "127.0.0.1", resolve));
  const cdpPort = portServer.address().port;
  await new Promise(resolve => portServer.close(resolve));
  const profile = fs.mkdtempSync(path.join((process.env.TMPDIR || os.tmpdir()), "slash-popup-repro-"));
  const chrome = spawn(CHROME, ["--headless=new", "--no-sandbox", "--disable-gpu",
    "--use-mock-keychain", "--password-store=basic",  // 不碰用户钥匙串，避免弹系统框
    `--remote-debugging-port=${cdpPort}`, "--user-data-dir=" + profile,
    "about:blank"], {stdio: "ignore"});
  try {
    let target;
    for (let i = 0; i < 50 && !target; i++) {
      await delay(200);
      try {
        const list = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
        target = list.find(x => x.type === "page");
      } catch (_) {}
    }
    if (!target) throw new Error("Chrome CDP 未就绪，请将 CHROME_BIN 指向 Chrome 并使用 --remote-debugging-port=9222");
    const ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
    const {call, evaluate} = cdp(ws);
    await call("Page.enable"); await call("Runtime.enable");
    await call("Page.navigate", {url: `http://127.0.0.1:${port}/#token=fake`});
    await delay(1000);
    await evaluate("location.hash='#/p/alpha'"); await delay(500);
    await evaluate("pick('a1')");
    await evaluate("slashItems('a1')"); // 首个 API 空结果。修复前它会被缓存 30 秒。
    let shown = 0;
    for (let i = 0; i < 20; i++) {
      await evaluate("(()=>{pick('c1'); pick('a1'); const e=document.getElementById('input'); e.focus(); e.value=''; e.dispatchEvent(new Event('input')); e.value='/'; e.dispatchEvent(new Event('input'))})()");
      for (let j = 0; j < 30; j++) {
        await delay(50);
        if (await evaluate("getComputedStyle(document.getElementById('slashPop')).display !== 'none'")) break;
      }
      if (await evaluate("getComputedStyle(document.getElementById('slashPop')).display !== 'none'")) shown++;
    }
    console.log(JSON.stringify({shown, total: 20, slashCalls, slashProjects: [...slashProjects]}));
    if (shown !== 20 || !slashProjects.has("alpha") || slashProjects.has("(missing)")) process.exitCode = 1;
    ws.close();
  } finally {
    chrome.kill("SIGKILL"); server.close();
    try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 5, retryDelay: 200}); } catch (_) {}
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; server.close(); });
