// 真实浏览器验收：切换会话/项目时不得残留上一个画面。
//
// 做法：Node 起一个只服务 ui.html 的本地假 API（故意让旧会话的 /api/screen
// 晚 1.4 秒返回），再用无头 Chrome + CDP 真实点击、真实导航。这样能稳定复现
// “旧请求晚到覆盖新画面”，不依赖 tmux/本机数据，也不会碰正在使用的面板。
//
// 运行：node tests/browser/accept_switch.js
// 需要：node >= 22（内置 WebSocket/fetch）、本机 Google Chrome。
const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
// 与 hub provider ls --json 一致——把真实 providers.json 的厂商条目原样透传（加 has_key）
const PROVIDERS = (() => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, "providers.json"), "utf8"));
  return Object.entries(cfg).filter(([, p]) => p && typeof p === "object" && p.kind)
    .map(([, p]) => Object.assign({}, p, {has_key: !p.needs_key}));
})();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-switch-"));
const CHROME = chromePath();

const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

// ---------- 假 API ----------
const LINES = n => Array.from({length: n}, (_, i) => `line ${i + 1} ........................................`).join("\n");
const agent = (name, model) => ({
  name, kind: "codex", model, role: "", cwd: "/tmp/" + name, session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", boss: false, pending: "",
  summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false,
  quota_recovering: false, provider: "codex", images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
});
const chatAgent = (name, model) => Object.assign(agent(name, model), {kind: "claude", provider: "claude"});
const STATES = {
  p1: {project: "p1", agents: [Object.assign(agent("worker", "p1-model"), {boss: true}), agent("other", "p1-model"),
                              chatAgent("chatty", "opus")],
       tasks: [{id: 7, title: "示例任务", owner: "worker", status: "进行中", by: "pm",
                created: "2026-12-20 00:00:00", notes: []}]},
  p2: {project: "p2", agents: [agent("worker", "p2-model"),
                              Object.assign(chatAgent("asker", "opus"), {st: "ask", ask_text: "Do you want to proceed?"})]},
  hq: {project: "hq", agents: [Object.assign(agent("boss", "hq-model"), {boss: true})]}
};
// 旧画面故意慢：晚到的响应如果没被丢弃，就会覆盖新会话画面
const SCREENS = {
  "p1:worker": {delay: 2600, text: LINES(80) + "\nP1-WORKER-OLD-MARKER"},
  "p1:other": {delay: 30, text: LINES(80) + "\nP1-OTHER-NEW-MARKER"},
  "p1:chatty": {delay: 30, text: LINES(80) + "\nP1-CHATTY-RAW-MARKER"},
  "p2:worker": {delay: 30, text: LINES(80) + "\nP2-WORKER-MARKER"},
  "p2:asker": {delay: 30, text: "Do you want to proceed?\n❯ 1. Yes\n  2. No\nEnter to confirm\nP2-ASKER-MARKER"},
  "hq:boss": {delay: 900, text: LINES(40) + "\nHQ-BOSS-MARKER"}
};
const convMessages = (project, name) => {
  const out = [];
  for (let i = 0; i < 60; i++) {
    out.push({kind: i % 2 ? "ai" : "me",
      text: `对话 ${i} ${project}/${name}\n` + "长文内容示例 ".repeat(30) +
        (i % 10 === 0 ? "\n```js\nconsole.log('code block');\n```" : "")});
  }
  out.push({kind: "ai", text: `CONV-MARKER-${project}-${name}`});
  return out;
};
const CONVS = {
  "p1:chatty": convMessages("p1", "chatty"),
  "hq:boss": convMessages("hq", "boss")
};
const PROJECTS = [
  {name: "p1", title: "项目一", status: "active", boss: "worker", agents: 3, online: 3,
   tasks: {"进行中": 0, "受阻": 0, "待验收": 0, "完成": 0}, quota: 0, last: ""},
  {name: "p2", title: "项目二", status: "active", boss: "worker", agents: 2, online: 2,
   tasks: {"进行中": 0, "受阻": 0, "待验收": 0, "完成": 0}, quota: 0, last: ""}
];
function stateFor(project) {
  const s = STATES[project] || STATES.hq;
  return Object.assign({}, s, {
    tasks: s.tasks || [], log: [], running: true, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20},
    backup_ok: true, reconcile: {}, watchdog: {enabled: true, stopped: false, fails: 0}
  });
}
const SIDEBAR_PROJECTS = [
  {name: "p1", title: "项目一", workdir: "/tmp/p1", pending: 1, statuses: ["busy"],
   agents: [Object.assign(agent("worker", "p1-model"), {st: "busy", boss: true}),
            Object.assign(agent("other", "p1-model"), {st: "idle"}),
            Object.assign(chatAgent("chatty", "opus"), {st: "idle"})]},
  {name: "p2", title: "项目二", workdir: "/tmp/p2", pending: 0, statuses: ["idle"],
   agents: [Object.assign(agent("worker", "p2-model"), {st: "idle", boss: true}),
            Object.assign(chatAgent("asker", "opus"), {st: "ask"})]}
];
const ACTS = [];
// 1.1.17 回归用的可调夹具开关
let STATE_DELAY = {};    // project -> ms（/api/state 延迟，测切项目后旧响应不覆盖）
let FORCE_STATUS = 0;    // 403/500：让 state/sidebar/pending/projects 返回该状态码
let QUICK_DELAY = 0;     // /api/quickconnect 延迟
let QUICK_ITEMS = [];    // /api/quickconnect 返回项
let TEAMS = [];          // /api/teams 返回项（向导）
const DIFF_DELAY = {};   // task id -> ms（/api/task_diff 延迟）
const UPLOADS = [];
let AGY_MODEL_CALLS = 0;
const AGY_MODEL_QUERIES = [];
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1");
  const q = u.searchParams;
  const send = (obj, delay = 0) => setTimeout(() => {
    res.writeHead(200, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  }, delay);
  const sendStatus = (code, obj) => {
    res.writeHead(code, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  };
  if (FORCE_STATUS && ["/api/state", "/api/sidebar", "/api/pending", "/api/projects"].includes(u.pathname)) {
    return sendStatus(FORCE_STATUS, {error: FORCE_STATUS === 403 ? "口令失效" : "服务器错误"});
  }
  if (u.pathname === "/api/task_diff") {
    const id = q.get("id") || "";
    return send({id, cwd: "/tmp/" + id, files: [{path: `diff-${id}.txt`, added: 1, deleted: 0}],
                 untracked: [], diff: `DIFF-MARKER-${id}\n+one line`}, DIFF_DELAY[id] || 0);
  }
  if (u.pathname === "/") {
    res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"});
    return res.end(HTML);
  }
  if (u.pathname === "/api/projects") {
    // backup_ok=false 模拟“面板进程写不了外接盘”；_saver 没写失败标记时不得提示
    return send({multi: true, project: "hq", projects: PROJECTS, backup_ok: false,
                 backup_dir: "", storage_warning: "", config: {}});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || "hq";
    return send(stateFor(pr), STATE_DELAY[pr] || 0);
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true,
                 hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: []},
                 projects: SIDEBAR_PROJECTS,
                 archived: [{name: "old", title: "归档项目", workdir: "", current: false}]});
  }
  if (u.pathname === "/api/screen") {
    const project = q.get("project") || "hq", name = q.get("name") || "";
    const sc = SCREENS[`${project}:${name}`] || {delay: 10, text: "UNKNOWN SCREEN"};
    return send({text: sc.text, suggest: ""}, sc.delay);
  }
  if (u.pathname === "/api/conversation") {
    const key = `${q.get("project") || "hq"}:${q.get("name") || ""}`;
    if (CONVS[key]) return send({available: true, messages: CONVS[key]});
    return send({available: false, reason: "测试无会话记录"});
  }
  if (u.pathname === "/api/pending") return send({items: [
    {project: "p1", name: "worker", ask_text: "测试确认", action: "ask_user", reason: "", risk: "medium"}]});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/agy-models") {
    AGY_MODEL_CALLS++;
    AGY_MODEL_QUERIES.push(u.search);
    return send({ok: true, cached: true, models: [
      {id: "gemini-pro-orchestrator", name: "Gemini Pro Orchestrator"},
      {id: "claude-opus-5-5-thinking", name: "Claude Opus 5.5 Thinking"}]});
  }
  if (u.pathname === "/api/_agy-model-calls") return send({calls: AGY_MODEL_CALLS});
  if (u.pathname === "/api/teams") return send(TEAMS);
  if (u.pathname === "/api/quickconnect") return send({items: QUICK_ITEMS, recommend: ""}, QUICK_DELAY);
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/config") return send({config: {tmp_dir: "/tmp/hub-tmp"}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/upload") {
    const chunks = [];
    req.on("data", d => chunks.push(d));
    req.on("end", () => {
      const body = Buffer.concat(chunks);
      if (body.includes(Buffer.from("FAIL"))) return send({ok: false, error: "模拟上传失败"});
      const slow = body.includes(Buffer.from("SLOW"));
      const n = UPLOADS.length + 1, p = `/tmp/attach-${n}.png`;
      if (!slow) UPLOADS.push({path: p, size: body.length});
      return send({ok: true, path: slow ? "/tmp/slow.png" : p, name: `attach-${n}.png`, size: body.length}, slow ? 700 : 0);
    });
    return;
  }
  if (u.pathname === "/api/_uploads") return send(UPLOADS);
  if (u.pathname === "/api/label") {
    let body = "";
    req.on("data", d => { body += d.toString(); });
    req.on("end", () => {
      let d = {}; try { d = JSON.parse(body); } catch (e) {}
      const proj = q.get("project") || "hq", st = STATES[proj] || STATES.hq;
      const a = (st.agents || []).find(x => x.name === d.name);
      const lab = String(d.label || "").trim();
      let warn = "";
      if (lab) for (const o of (st.agents || [])) {
        if (o === a) continue;
        if (lab === o.name || lab === (o.label || "")) { warn = `和 ${o.label || o.name} 重名`; break; }
      }
      if (a) { if (lab) a.label = lab; else delete a.label; }
      for (const p of SIDEBAR_PROJECTS) for (const sa of (p.agents || [])) {
        if (sa.name === d.name) { if (lab) sa.label = lab; else delete sa.label; }
      }
      send(Object.assign({ok: true, label: lab}, warn ? {warn} : {}));
    });
    return;
  }
  if (u.pathname === "/api/act") {
    let body = "";
    req.on("data", d => { body += d.toString(); });
    req.on("end", () => { try { ACTS.push(JSON.parse(body)); } catch (e) {} send({msg: ""}); });
    return;
  }
  if (u.pathname === "/api/_acts") return send(ACTS);
  res.writeHead(404); res.end("{}");
});

function chrome() {
  const userDir = fs.mkdtempSync(path.join(TMP, "chrome-"));
  const p = spawn(CHROME, [
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-background-networking",
    "--use-mock-keychain", "--password-store=basic",  // 不碰用户钥匙串，避免弹系统框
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
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (pending[m.id]) { const r = pending[m.id]; delete pending[m.id]; r(m); }
  };
  const cmd = (method, params = {}) => new Promise(resolve => {
    pending[++id] = resolve;
    ws.send(JSON.stringify({id, method, params}));
  });
  const evalJs = async expr => {
    const r = await cmd("Runtime.evaluate", {expression: expr, returnByValue: true, awaitPromise: true});
    if (r.error) throw new Error(r.error.message);
    if (r.result && r.result.exceptionDetails) {
      throw new Error(r.result.exceptionDetails.exception?.description || "JS 异常");
    }
    return r.result && r.result.result ? r.result.result.value : undefined;
  };
  return {ws, cmd, evalJs};
}

async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  const {ws, cmd, evalJs} = await cdp(ch.port);
  try {
    await cmd("Emulation.setDeviceMetricsOverride",
      {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url: url});

    const screenText = () => evalJs(`document.getElementById("screen").innerText`);
    const hqText = () => evalJs(`document.getElementById("hqScreen").innerText`);
    const waitJs = async (expr, desc, ms = 6000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        if (await evalJs(expr)) return true;
        await sleep(100);
      }
      throw new Error("等待超时：" + desc);
    };
    const waitText = (elId, marker, desc, ms = 6000) =>
      waitJs(`document.getElementById(${JSON.stringify(elId)}).innerText.includes(${JSON.stringify(marker)})`,
        desc, ms);
    const KEYCODES = {ArrowDown: 40, ArrowUp: 38, Enter: 13, Escape: 27};
    const pressKey = async key => {
      const p = {key, code: key, windowsVirtualKeyCode: KEYCODES[key], nativeVirtualKeyCode: KEYCODES[key]};
      await cmd("Input.dispatchKeyEvent", Object.assign({type: "rawKeyDown"}, p));
      await cmd("Input.dispatchKeyEvent", Object.assign({type: "keyUp"}, p));
      await sleep(120);
    };
    const getActs = async () => (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json());
    const attachFile = async (sel, name, kind, marker = "") => {
      const bytes = Array.from(Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
        Buffer.from(marker)]));
      return evalJs(`(() => { const f = new File([new Uint8Array(${JSON.stringify(bytes)})], ${JSON.stringify(name)},
        {type: "image/png"}); const dt = new DataTransfer(); dt.items.add(f);
        const el = document.querySelector(${JSON.stringify(sel)}); el.focus();
        const e = new Event(${JSON.stringify(kind)}, {bubbles: true, cancelable: true});
        Object.defineProperty(e, "dataTransfer", {value: dt});
        Object.defineProperty(e, "clipboardData", {value: dt});
        el.dispatchEvent(e); return true; })()`);
    };

    // 独立脚本启动：等首页侧栏就绪，再进 p1 让会话/画面/轮询跑起来
    await waitJs(`document.querySelectorAll("#sbProjects [data-project]").length === 2`, "首页侧栏项目");
    await sleep(2200);
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "会话列表渲染");
    await waitText("screen", "P1-WORKER-OLD-MARKER", "P1 首个会话画面");
    await sleep(200);

    // 11) 界面清爽度：项目筛选胶囊、紧凑项目行/圆标/关注色、待确认摘要
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll("#projectFilters .fpill").length === 4`, "项目筛选胶囊");
    const pfilters = await evalJs(`({pills: [...document.querySelectorAll("#projectFilters .fpill")].map(e => e.textContent),
      p1: document.querySelector('#sbProjects [data-project="p1"]').className,
      initial: document.querySelector('#sbProjects [data-project="p1"] .sbinitial').className,
      meta: document.querySelector('#sbProjects [data-project="p1"] .sbsub').textContent,
      menuTitle: document.querySelector('#sbProjects [data-project="p1"] .sbmenu').title})`);
    check(pfilters.pills.length === 4 && pfilters.pills.some(x => x.includes("等确认 1")) &&
      pfilters.p1.includes("tint-attn") && /pt\d/.test(pfilters.initial) &&
      pfilters.meta.includes("总管") && pfilters.meta.includes("在线") &&
      pfilters.menuTitle.includes("/tmp/p1"),
      "项目筛选胶囊与紧凑项目行", JSON.stringify(pfilters));
    await evalJs(`document.querySelector('#projectFilters .fpill[data-filter="waiting"]').click()`);
    await sleep(80);
    const filteredProjects = await evalJs(`[...document.querySelectorAll("#sbProjects [data-project]")].map(e => e.dataset.project)`);
    await evalJs(`document.querySelector('#projectFilters .fpill[data-filter="all"]').click()`);
    check(filteredProjects.length === 1 && filteredProjects[0] === "p1", "状态筛选胶囊可过滤并还原", JSON.stringify(filteredProjects));
    await evalJs(`location.hash = "#/"`);
    await waitJs(`!!document.querySelector("#pendingBox .pendcard")`, "首页待确认卡片");
    const pendDom = await evalJs(`({cls: document.querySelector("#pendingBox .pendcard").className,
      sum: (document.querySelector("#pendingBox .pendcard .psum") || {}).textContent || ""})`);
    check(pendDom.cls.includes("tint-attn") && pendDom.sum.length > 0, "需关注卡片淡琥珀底与一行摘要", JSON.stringify(pendDom));

    // 12) 对话视图：切换会话/项目/首页都滚到底部；上翻看历史时轮询不拉回并提示新内容
    const scrollInfo = id => evalJs(`(() => { const e = document.getElementById(${JSON.stringify(id)});
      return {display: getComputedStyle(e).display, top: e.scrollTop, h: e.clientHeight, sh: e.scrollHeight,
              msgs: e.querySelectorAll(".msg").length}; })()`);
    const atBottom = s => s.sh > s.h && s.top + s.h >= s.sh - 8;
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "对话测试回 p1");
    await evalJs(`document.querySelector('#sbProjects [data-agent="chatty"]').click()`);
    await waitText("screen", "CONV-MARKER-p1-chatty", "侧栏切到对话会话");
    await sleep(200);
    const conv1 = await scrollInfo("screen");
    check(conv1.msgs > 10 && atBottom(conv1), "切换会话后对话视图自动滚到底部", JSON.stringify(conv1));
    await evalJs(`document.querySelector('#sbProjects [data-agent="other"]').click()`);
    await waitText("screen", "P1-OTHER-NEW-MARKER", "项目内切到原始屏幕会话");
    await sleep(120);
    const rawOther = await scrollInfo("screen");
    check(atBottom(rawOther), "项目内切到另一会话仍在底部", JSON.stringify(rawOther));
    await evalJs(`document.querySelector('#sbProjects [data-agent="chatty"]').click()`);
    await waitText("screen", "CONV-MARKER-p1-chatty", "项目内切回对话会话");
    await sleep(200);
    const conv2 = await scrollInfo("screen");
    check(atBottom(conv2), "项目内切回对话会话自动滚到底部", JSON.stringify(conv2));
    await evalJs(`document.querySelector('#sbProjects [data-project="p2"]').click()`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 2`, "对话测试切到 p2");
    await sleep(80);
    await evalJs(`document.querySelector('#sbProjects [data-project="p1"]').click()`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "对话测试切回 p1");
    await evalJs(`document.querySelector('#sbProjects [data-agent="chatty"]').click()`);
    await waitText("screen", "CONV-MARKER-p1-chatty", "切项目后打开对话会话");
    await sleep(200);
    const conv3 = await scrollInfo("screen");
    check(atBottom(conv3), "切换项目后对话会话自动滚到底部", JSON.stringify(conv3));
    // 首页大总管切到 claude-shell，走 #hqConv 对话视图
    STATES.hq.agents[0].kind = "claude";
    STATES.hq.agents[0].provider = "claude";
    await evalJs(`location.hash = "#/"`);
    await waitJs(`document.getElementById("hqConv").style.display === "block" &&
      document.getElementById("hqConv").innerText.includes("CONV-MARKER-hq-boss")`, "首页大总管对话视图");
    await sleep(200);
    const hq1 = await scrollInfo("hqConv");
    check(hq1.display === "block" && hq1.msgs > 10 && atBottom(hq1),
      "进入首页大总管对话自动滚到底部", JSON.stringify(hq1));
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "从首页回项目");
    await evalJs(`document.querySelector('#sbProjects [data-agent="chatty"]').click()`);
    await waitText("screen", "CONV-MARKER-p1-chatty", "从首页回项目对话会话");
    await sleep(200);
    const conv4 = await scrollInfo("screen");
    check(atBottom(conv4), "从首页回项目对话自动滚到底部", JSON.stringify(conv4));
    await evalJs(`location.hash = "#/"`);
    await waitJs(`document.getElementById("hqConv").style.display === "block" &&
      document.getElementById("hqConv").innerText.includes("CONV-MARKER-hq-boss")`, "再次回到首页大总管对话");
    await sleep(200);
    const hq2 = await scrollInfo("hqConv");
    check(atBottom(hq2), "回到首页大总管对话自动滚到底部", JSON.stringify(hq2));
    // 用户上翻看历史：轮询不得拉回底部，有新内容时提示，点提示回到底部
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "上翻测试回项目");
    await evalJs(`document.querySelector('#sbProjects [data-agent="chatty"]').click()`);
    await waitText("screen", "CONV-MARKER-p1-chatty", "上翻测试对话会话");
    await sleep(200);
    await evalJs(`document.getElementById("screen").scrollTop = 0`);
    CONVS["p1:chatty"].push({kind: "ai", text: "CONV-NEW-AFTER-SCROLL\n" + "新内容 ".repeat(80)});
    await sleep(2300);
    const upState = await evalJs(`(() => { const e = document.getElementById("screen");
      return {top: e.scrollTop, hint: getComputedStyle(document.getElementById("newHint")).display}; })()`);
    check(upState.top === 0 && upState.hint !== "none",
      "上翻看历史时轮询不拉回底部并显示新内容提示", JSON.stringify(upState));
    await evalJs(`document.getElementById("newHint").click()`);
    await waitText("screen", "CONV-NEW-AFTER-SCROLL", "点新内容提示回到底部");
    await sleep(200);
    const conv5 = await scrollInfo("screen");
    check(atBottom(conv5) && (await evalJs(`getComputedStyle(document.getElementById("newHint")).display`)) === "none",
      "点新内容提示后滚到底部并隐藏提示", JSON.stringify(conv5));

    // 13) 等确认（ask）键盘转发：项目页/首页、输入框/页面其它位置/按钮焦点、输入法组合
    await evalJs(`location.hash = "#/p/p2"`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 2`, "确认框测试回 p2");
    await evalJs(`document.querySelector('#sbProjects [data-agent="asker"]').click()`);
    await waitText("screen", "P2-ASKER-MARKER", "选中等确认会话");
    await waitJs(`document.getElementById("banner").innerText.includes("卡在确认框")`, "项目页等确认横幅");
    await sleep(150);
    const hintProj = await evalJs(`document.getElementById("banner").innerText`);
    check(hintProj.includes("↑↓ 选择，回车确认"), "项目页确认框显示 ↑↓ 选择，回车确认 提示",
      JSON.stringify(hintProj.slice(0, 160)));
    let before = (await getActs()).length;
    for (const k of ["ArrowDown", "ArrowUp", "Enter", "Escape"]) await pressKey(k);
    let keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "asker");
    check(JSON.stringify(keyActs.map(a => a.key)) === JSON.stringify(["down", "up", "enter", "esc"]) &&
      keyActs.every(a => a.project === "p2"),
      "项目页等确认：输入框为空时四键转发", JSON.stringify(keyActs));
    await evalJs(`document.activeElement && document.activeElement.blur(); true`);
    before = (await getActs()).length;
    await pressKey("ArrowUp");
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "asker");
    check(keyActs.length === 1 && keyActs[0].key === "up",
      "项目页等确认：焦点在页面其它位置仍转发", JSON.stringify(keyActs));
    await evalJs(`setView("chat"); true`);
    await sleep(200);
    await waitText("screen", "P2-ASKER-MARKER", "对话视图下等确认原始屏幕");
    const focusBtn = await evalJs(`(() => { const b = [...document.querySelectorAll("#keys button")]
      .find(x => x.textContent === "对话"); if (b) b.focus();
      return document.activeElement === b ? b.textContent : ""; })()`);
    before = (await getActs()).length;
    await pressKey("ArrowDown");
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "asker");
    check(focusBtn === "对话" && keyActs.length === 1 && keyActs[0].key === "down",
      "项目页等确认：焦点在按钮/对话视图下仍转发", JSON.stringify({focusBtn, keyActs}));
    await evalJs(`(() => { const i = document.getElementById("input"); i.focus(); i.value = "草稿"; return true; })()`);
    before = (await getActs()).length;
    await pressKey("ArrowDown");
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "asker");
    check(keyActs.length === 0, "项目页等确认：输入框有字时不抢键", JSON.stringify(keyActs));
    await evalJs(`document.getElementById("input").value = ""; true`);
    before = (await getActs()).length;
    const ime = await evalJs(`(() => { const i = document.getElementById("input"); i.focus();
      const e = new KeyboardEvent("keydown", {key: "Enter", code: "Enter", bubbles: true,
        cancelable: true, isComposing: true});
      const notPrevented = i.dispatchEvent(e);
      return {notPrevented, composing: e.isComposing}; })()`);
    await sleep(120);
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "asker");
    check(ime.composing && ime.notPrevented && keyActs.length === 0,
      "项目页等确认：输入法组合期间不吞键不转发", JSON.stringify({ime, keyActs}));
    // 首页大总管等确认
    STATES.hq.agents[0].st = "ask";
    STATES.hq.agents[0].ask_text = "Do you want to proceed?";
    SCREENS["hq:boss"].text = "Do you want to proceed?\n❯ 1. Yes\n  2. No\nEnter to confirm\nHQ-ASK-MARKER";
    await evalJs(`location.hash = "#/"`);
    await waitJs(`document.getElementById("hqScreen").style.display === "block" &&
      document.getElementById("hqScreen").innerText.includes("HQ-ASK-MARKER")`, "首页大总管等确认画面");
    await waitJs(`document.getElementById("hqBanner").innerText.includes("卡在确认框")`, "首页等确认横幅");
    await sleep(150);
    const hintHome = await evalJs(`document.getElementById("hqBanner").innerText`);
    check(hintHome.includes("↑↓ 选择，回车确认"), "首页确认框显示 ↑↓ 选择，回车确认 提示",
      JSON.stringify(hintHome.slice(0, 160)));
    await evalJs(`document.getElementById("hqInput").focus(); true`);
    before = (await getActs()).length;
    for (const k of ["ArrowDown", "ArrowUp", "Enter", "Escape"]) await pressKey(k);
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "boss");
    check(JSON.stringify(keyActs.map(a => a.key)) === JSON.stringify(["down", "up", "enter", "esc"]) &&
      keyActs.every(a => a.project === "hq"),
      "首页等确认：输入框为空时四键转发", JSON.stringify(keyActs));
    await evalJs(`document.activeElement && document.activeElement.blur(); true`);
    before = (await getActs()).length;
    await pressKey("ArrowUp");
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "boss");
    check(keyActs.length === 1 && keyActs[0].key === "up",
      "首页等确认：焦点在页面其它位置仍转发", JSON.stringify(keyActs));
    const focusHomeBtn = await evalJs(`(() => { const b = document.querySelector("#hqBanner button");
      if (b) b.focus(); return b ? b.textContent : ""; })()`);
    before = (await getActs()).length;
    await pressKey("ArrowDown");
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "boss");
    check(!!focusHomeBtn && keyActs.length === 1 && keyActs[0].key === "down",
      "首页等确认：焦点在确认按钮上仍转发", JSON.stringify({focusHomeBtn, keyActs}));
    await evalJs(`(() => { const i = document.getElementById("hqInput"); i.focus(); i.value = "草稿"; return true; })()`);
    before = (await getActs()).length;
    await pressKey("ArrowDown");
    keyActs = (await getActs()).slice(before).filter(a => a.act === "key" && a.name === "boss");
    check(keyActs.length === 0, "首页等确认：输入框有字时不抢键", JSON.stringify(keyActs));
    await evalJs(`document.getElementById("hqInput").value = ""; true`);

    // 14) 1.1.17 修复：切项目旧响应不覆盖、切项目关抽屉清 curCard、r.ok（403/500）
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`S.project === "p1" && document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "P0-6 回 p1");
    await waitText("screen", "P1-WORKER-OLD-MARKER", "P0-6 p1 画面就绪");
    STATE_DELAY = {p1: 900};
    await evalJs(`(() => { refresh(); location.hash = "#/p/p2"; return true; })()`);
    await waitJs(`S.project === "p2" && document.querySelectorAll('#sbProjects [data-agent]').length === 2 &&
      (document.querySelector("#ahead .t") || {}).innerText === "worker"`, "P0-6 切到 p2");
    await sleep(1200);   // 等 p1 的慢响应回来
    const lateP1 = await evalJs(`({project: S.project, tabs: document.querySelectorAll("#tabs .tab").length,
      head: (document.querySelector("#ahead .t") || {}).innerText || "", agents: (S.agents || []).length})`);
    check(lateP1.project === "p2" && lateP1.agents === 2 && lateP1.tabs === 2,
      "P0-6 切项目后旧的 /api/state 慢响应不覆盖新项目", JSON.stringify(lateP1));
    STATE_DELAY = {};
    // refreshAgyUsage 同样有守卫
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length === 3`, "P0-6 回 p1 再测");
    STATE_DELAY = {p1: 900};
    const visAgy = await evalJs(`document.visibilityState`);
    await evalJs(`(() => { refreshAgyUsage(); location.hash = "#/p/p2"; return true; })()`);
    await waitJs(`S.project === "p2" && document.querySelectorAll("#tabs .tab").length === 2`, "P0-6b 切到 p2");
    await sleep(1200);
    const lateAgy = await evalJs(`({project: S.project, tabs: document.querySelectorAll("#tabs .tab").length})`);
    STATE_DELAY = {};
    check(visAgy === "visible" && lateAgy.project === "p2" && lateAgy.tabs === 2,
      "P0-6b refreshAgyUsage() 的旧响应也不覆盖新项目", JSON.stringify({visAgy, lateAgy}));

    // ：切项目/回首页关闭 #drawer、置空 curCard、清上个项目的临时 UI
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`S.project === "p1" && document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "P0-7 回 p1");
    await sleep(200);
    await evalJs(`document.querySelector("#board .card").click()`);
    await waitJs(`document.getElementById("drawer").classList.contains("open") && !!curCard`, "P0-7 打开任务抽屉");
    const drawerBefore = await evalJs(`({open: document.getElementById("drawer").classList.contains("open"), cur: curCard && curCard.id})`);
    await evalJs(`location.hash = "#/p/p2"`);
    await waitJs(`S.project === "p2"`, "P0-7 切到 p2");
    const drawerAfterSwitch = await evalJs(`({open: document.getElementById("drawer").classList.contains("open"), cur: curCard,
      ahead: document.getElementById("ahead").innerText.replace(/\\s+/g, " ").slice(0, 30), tabs: document.querySelectorAll("#tabs .tab").length})`);
    check(drawerBefore.open && drawerBefore.cur === 7 && drawerAfterSwitch.open === false && drawerAfterSwitch.cur === null &&
      !/示例任务/.test(drawerAfterSwitch.ahead),
      "P0-7 切项目时关闭任务抽屉并清空 curCard（避免跨项目误改同 ID 任务）", JSON.stringify({drawerBefore, drawerAfterSwitch}));
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`S.project === "p1"`, "P0-7 回 p1");
    await sleep(200);
    await evalJs(`document.querySelector("#board .card").click()`);
    await waitJs(`document.getElementById("drawer").classList.contains("open")`, "P0-7 再开抽屉");
    await evalJs(`location.hash = "#/"`);
    await waitJs(`HOME_VIEW === true`, "P0-7 回首页");
    const drawerHome = await evalJs(`({open: document.getElementById("drawer").classList.contains("open"), cur: curCard})`);
    check(drawerHome.open === false && drawerHome.cur === null, "P0-7 回首页也关闭任务抽屉并清 curCard", JSON.stringify(drawerHome));

    // ：403/500 检查 r.ok（refresh/loadSidebar/loadPending/refreshHome/boot）
    await evalJs(`location.hash = "#/p/p2"`);
    await waitJs(`S.project === "p2" && document.querySelectorAll('#sbProjects [data-agent]').length === 2`, "P0-8 回 p2");
    await sleep(200);
    const before403 = await evalJs(`({agents: (S.agents || []).length, side: (SIDEBAR.projects || []).length,
      pendItems: (window._pendingItems || []).length})`);
    FORCE_STATUS = 403;
    const errsBefore403 = await evalJs(`(window.__browserErrors || []).length`);
    await evalJs(`Promise.all([refresh(), loadSidebar(), loadPending()])`);
    await waitJs(`getComputedStyle(document.getElementById("authWarn")).display !== "none"`, "P0-8 403 口令失效横幅出现", 3000);
    // 期间其它接口（key_request/screen）仍返回 200：不能把口令失效横幅撤掉
    await evalJs(`pollKeyRequest()`);
    await sleep(120);
    const after403 = await evalJs(`({agents: (S.agents || []).length, project: S.project, side: (SIDEBAR.projects || []).length,
      pendItems: (window._pendingItems || []).length, warn: getComputedStyle(document.getElementById("authWarn")).display,
      warnText: document.getElementById("authWarn").textContent, toast: document.getElementById("toast").textContent,
      errs: (window.__browserErrors || []).length})`);
    check(after403.agents === before403.agents && after403.project === "p2" && after403.side === before403.side &&
      after403.pendItems === before403.pendItems && before403.pendItems > 0 &&
      after403.warn !== "none" && after403.warnText.includes("口令") && after403.toast.includes("口令") &&
      after403.errs === errsBefore403,
      "P0-8 403：保留旧数据不崩溃，并提示口令失效需从终端重新打开面板", JSON.stringify({before403, after403}));
    FORCE_STATUS = 500;
    await evalJs(`refresh()`);
    await sleep(150);
    const after500 = await evalJs(`({agents: (S.agents || []).length, project: S.project,
      toast: document.getElementById("toast").textContent, errs: (window.__browserErrors || []).length})`);
    check(after500.agents === before403.agents && after500.project === "p2" &&
      after500.toast.includes("服务器出错") && after500.errs === errsBefore403,
      "P0-8 500：保留上次数据并弱提示服务器出错", JSON.stringify(after500));
    FORCE_STATUS = 0;
    await evalJs(`refresh()`);
    await sleep(200);
    const recoveredHome = await evalJs(`({warn: getComputedStyle(document.getElementById("authWarn")).display})`);
    check(recoveredHome.warn === "none", "P0-8 恢复正常后口令失效提示消失", JSON.stringify(recoveredHome));
    const bootSrc = await evalJs(`String(boot)`);
    check(/fetchJSON\("\/api\/projects"\)/.test(bootSrc), "P0-8 boot 的项目列表请求也走带状态检查的 fetchJSON", bootSrc.slice(0, 100));

    // ：openQuick 先开弹窗显示“检测中…”，晚到的响应不抢别的弹窗焦点
    await evalJs(`location.hash = "#/"`);
    await waitJs(`HOME_VIEW === true`, "P1-5 回首页");
    QUICK_DELAY = 700; QUICK_ITEMS = [];
    await evalJs(`(() => { window.__modalLog = []; window.__origShowModal = HTMLDialogElement.prototype.showModal;
      HTMLDialogElement.prototype.showModal = function() { window.__modalLog.push(this.id); return window.__origShowModal.apply(this, arguments); };
      return true; })()`);
    await evalJs(`(() => { openQuick(); return true; })()`);
    await sleep(80);
    const quickOpen = await evalJs(`({open: document.getElementById("dQuick").open, loading: document.getElementById("qList").innerText})`);
    await evalJs(`openSettings()`);
    await sleep(1000);
    const quickStack = await evalJs(`({log: (window.__modalLog || []).slice(), quickOpen: document.getElementById("dQuick").open,
      setOpen: document.getElementById("dSettings").open})`);
    check(quickOpen.open === true && quickOpen.loading.includes("检测中"),
      "P1-5 点快速接入立即打开弹窗并显示“检测中…”占位", JSON.stringify(quickOpen));
    check(quickStack.log.join(",") === "dQuick,dSettings" && quickStack.quickOpen && quickStack.setOpen,
      "P1-5 快速接入的检测响应晚到时不抢走“设置”弹窗焦点（弹窗打开顺序 dQuick→dSettings）", JSON.stringify(quickStack));
    await evalJs(`dSettings.close(); dQuick.close(); HTMLDialogElement.prototype.showModal = window.__origShowModal; true`);
    QUICK_DELAY = 0;

    // ：loadDiff 序号 + curCard.id 校验
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#board .card").length >= 1`, "P1-6 回 p1");
    STATES.p1.tasks.push({id: 8, title: "第二任务", owner: "worker", status: "待办", by: "pm", created: "2026-12-20 00:00:01", notes: []});
    DIFF_DELAY[7] = 700; DIFF_DELAY[8] = 30;
    await evalJs(`refresh()`);
    await sleep(200);
    await evalJs(`openCard(8)`);
    await waitJs(`document.getElementById("diffBox").textContent.includes("DIFF-MARKER-8")`, "P1-6 任务 #8 diff");
    await evalJs(`openCard(7); openCard(8); true`);   // 先要慢的 #7，再要快的 #8
    await sleep(1000);
    const diffAfter = await evalJs(`({cur: curCard && curCard.id, txt: document.getElementById("diffBox").textContent.slice(0, 120)})`);
    check(diffAfter.cur === 8 && diffAfter.txt.includes("DIFF-MARKER-8") && !diffAfter.txt.includes("DIFF-MARKER-7"),
      "P1-6 快速切换任务卡时旧 diff 晚到不覆盖新任务", JSON.stringify(diffAfter));
    DIFF_DELAY[7] = 0; DIFF_DELAY[8] = 0;
    STATES.p1.tasks.pop();
    await evalJs(`closeDrawer(); refresh(); true`);

    // ：深色模式 #drawer 表单控件不再白底
    await sleep(200);
    await evalJs(`openCard(7)`);
    await sleep(150);
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await sleep(150);
    const darkCtl = await evalJs(`(() => { const g = id => { const c = getComputedStyle(document.getElementById(id));
      return {bg: c.backgroundColor, fg: c.color}; };
      return {cTo: g("cTo"), cText: g("cText"), cOut: g("cOut")}; })()`);
    const white = c => c === "rgb(255, 255, 255)";
    check(!white(darkCtl.cTo.bg) && !white(darkCtl.cText.bg) && !white(darkCtl.cOut.bg) &&
      darkCtl.cText.bg === darkCtl.cOut.bg && darkCtl.cTo.bg === darkCtl.cOut.bg,
      "P1-7 深色模式 #drawer 下拉/备注/产出目录控件跟随深色底", JSON.stringify(darkCtl));
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "light"}]});
    await sleep(100);

    // C 低危：Esc 关抽屉、菜单 Esc 与互斥、加载期不闪未验证提示、删死代码、renderQuick data-id、doLogin 轮询清理
    await pressKey("Escape");
    const escDrawer = await evalJs(`({open: document.getElementById("drawer").classList.contains("open"), cur: curCard})`);
    check(escDrawer.open === false && escDrawer.cur === null, "Esc 关闭任务详情抽屉", JSON.stringify(escDrawer));
    const menuSeq = await evalJs(`(() => {
      openProjectMenu(document.querySelector('#sbProjects [data-project="p1"] .sbmenu'), "p1");
      const sbOpen = getComputedStyle(document.getElementById("sbMenu")).display;
      openAgentMenu(120, 200, "worker");
      const mutex = {sb: getComputedStyle(document.getElementById("sbMenu")).display, ag: getComputedStyle(document.getElementById("agentMenu")).display};
      return {sbOpen, mutex}; })()`);
    await pressKey("Escape");
    const menuEsc = await evalJs(`({sb: getComputedStyle(document.getElementById("sbMenu")).display, ag: getComputedStyle(document.getElementById("agentMenu")).display})`);
    check(menuSeq.sbOpen !== "none" && menuSeq.mutex.sb === "none" && menuSeq.mutex.ag !== "none" &&
      menuEsc.sb === "none" && menuEsc.ag === "none",
      "项目菜单与会话菜单互斥，Esc 可关闭", JSON.stringify({menuSeq, menuEsc}));
    const flashHint = await evalJs(`(() => { const keepS = S, keepSel = sel; S = {agents: [], tasks: [], log: []}; sel = null;
      updateAttachHints(); const h = document.getElementById("inputImgHint").textContent;
      S = keepS; sel = keepSel; updateAttachHints(); return h; })()`);
    check(flashHint === "", "加载期（尚无会话数据）不闪“未验证”的图片提示", JSON.stringify(flashHint));
    const deadDraw = await evalJs(`typeof drawAgents`);
    check(deadDraw === "undefined", "死代码 drawAgents() 已删除", deadDraw);
    QUICK_ITEMS = [{id: "deepseek", name: "DeepSeek", kind: "apikey", has_key: false, available: false, note: "测试", signup_url: "javascript:alert(1)"},
                   {id: "kimi", name: "Kimi", kind: "apikey", has_key: false, available: false, note: "测试二", signup_url: "https://example.com/signup"},
                   {id: "claude", name: "Claude", kind: "account", installed: true, logged_in: false, available: false, note: "未登录"}];
    await evalJs(`openQuick()`);
    await sleep(200);
    const qHtml = await evalJs(`({html: document.getElementById("qList").innerHTML,
      btnIds: [...document.querySelectorAll("#qList button")].map(b => b.dataset.id),
      links: [...document.querySelectorAll("#qList a")].map(a => a.getAttribute("href"))})`);
    await evalJs(`dQuick.close(); true`);
    QUICK_ITEMS = [];
    check(!/onclick="(doLogin|useHelper|saveKeyInline)\('/.test(qHtml.html) && qHtml.btnIds.includes("deepseek") && qHtml.btnIds.includes("kimi") &&
      qHtml.btnIds.includes("claude") && qHtml.links.length === 1 && qHtml.links[0] === "https://example.com/signup",
      "renderQuick 改用 data-id 按钮，signup_url 只放行 http(s)", JSON.stringify(qHtml));
    const doLoginSrc = await evalJs(`String(doLogin)`);
    check(/clearInterval\(loginPoll\)[\s\S]*await act/.test(doLoginSrc), "doLogin 先清旧轮询再发请求", doLoginSrc.slice(0, 100));

    // 15) 用户反馈样式：侧栏只选中行着色、额度标签写会话+恢复时间、橙点、设置里附件目录提示
    await evalJs(`location.hash = "#/p/p2"`);
    await waitJs(`S.project === "p2" && document.querySelectorAll('#sbProjects [data-agent]').length === 2`, "样式测试回 p2");
    await waitJs(`!!document.querySelector('#sbProjects [data-agent="worker"].sel')`, "样式测试：侧栏选中行高亮", 5000);   // 侧栏 2.5s 轮询重绘后带上 .sel
    const tintInfo = await evalJs(`(() => { const bg = el => getComputedStyle(el).backgroundColor;
      const p1 = document.querySelector('#sbProjects [data-project="p1"]');
      const p2 = document.querySelector('#sbProjects [data-project="p2"]');
      const asker = document.querySelector('#sbProjects [data-agent="asker"]');
      const worker = document.querySelector('#sbProjects [data-agent="worker"]');
      return {selNow: sel, p1cls: p1.className, p1bg: bg(p1), p2bg: bg(p2), p2border: getComputedStyle(p2).borderTopColor,
              askerCls: asker.className, askerBg: bg(asker), workerSel: worker.classList.contains("sel"), workerBg: bg(worker)}; })()`);
    check(tintInfo.p1cls.includes("tint-attn") && tintInfo.p1bg === "rgba(0, 0, 0, 0)" &&
      tintInfo.p2bg !== "rgba(0, 0, 0, 0)" && tintInfo.askerCls.includes("tint-attn") && tintInfo.askerBg === "rgba(0, 0, 0, 0)" &&
      tintInfo.workerSel && tintInfo.workerBg !== "rgba(0, 0, 0, 0)",
      "侧栏只有选中的行才用底色+边框（未选中的额度用完/等你确认行不再整行着色）", JSON.stringify(tintInfo));
    const p2orig = JSON.parse(JSON.stringify(SIDEBAR_PROJECTS[1]));
    const nowSec = Math.floor(Date.now() / 1000);
    SIDEBAR_PROJECTS[1].quota = 1; SIDEBAR_PROJECTS[1].statuses = ["idle", "quota"];
    SIDEBAR_PROJECTS[1].quota_sessions = [{name: "reviewer", reset_at: nowSec + 3600}];
    await evalJs(`loadSidebar()`);
    await sleep(200);
    const tag1 = await evalJs(`(() => { const row = document.querySelector('#sbProjects [data-project="p2"]'); const t = row.querySelector(".sbtag");
      const dot = row.querySelector(".sbdot");
      return {tag: t && t.textContent, rowTitle: row.title, tagTitle: t && t.title,
              dotCls: dot.className, dotBg: getComputedStyle(dot).backgroundColor}; })()`);
    const dotCols = await evalJs(`(() => { const probe = cls => { const d = document.createElement("span"); d.className = "sbdot " + cls;
        d.style.display = "none"; document.body.appendChild(d); const c = getComputedStyle(d).backgroundColor; d.remove(); return c; };
      const askerDot = document.querySelector('#sbProjects [data-agent="asker"] .sbdot');
      return {red: probe("red"), warn: probe("warn"), askCls: askerDot.className, askBg: getComputedStyle(askerDot).backgroundColor}; })()`);
    check(/^reviewer 额度用完 · .+ 恢复$/.test(tag1.tag || "") && tag1.tagTitle === tag1.tag && /reviewer 额度用完 · .+ 恢复/.test(tag1.rowTitle) &&
      tag1.dotCls.includes("warn") && tag1.dotBg === dotCols.warn && tag1.dotBg !== dotCols.red &&
      dotCols.askCls.includes("red") && dotCols.askBg === dotCols.red,
      "侧栏额度标签写清会话与恢复时间，额度用完/等你确认圆点分别用橙/红", JSON.stringify({tag1, dotCols}));
    SIDEBAR_PROJECTS[1].quota = 2;
    SIDEBAR_PROJECTS[1].quota_sessions = [{name: "reviewer", reset_at: nowSec + 3600}, {name: "builder", label: "建造", reset_at: nowSec + 7200}];
    await evalJs(`loadSidebar()`);
    await sleep(200);
    const tag2 = await evalJs(`(() => { const row = document.querySelector('#sbProjects [data-project="p2"]'); const t = row.querySelector(".sbtag");
      return {tag: t && t.textContent, tagTitle: t && t.title, rowTitle: row.title}; })()`);
    check(tag2.tag === "2 个会话额度用完" && tag2.tagTitle.split("\n").length === 2 &&
      tag2.tagTitle.includes("reviewer") && tag2.tagTitle.includes("建造") && tag2.rowTitle.includes("建造 额度用完"),
      "多个会话时标签写“2 个会话额度用完”，悬停 title 显示各会话与恢复时间明细", JSON.stringify(tag2));
    Object.assign(SIDEBAR_PROJECTS[1], p2orig); delete SIDEBAR_PROJECTS[1].quota_sessions;
    await evalJs(`loadSidebar()`);
    await sleep(100);
    // 设置里提示图片附件目录
    await evalJs(`META.storage_warning = ""; true`);
    await evalJs(`openSettings()`);
    await sleep(200);
    const setHint1 = await evalJs(`({open: document.getElementById("dSettings").open, hint: document.getElementById("cfgAttachHint").textContent})`);
    await evalJs(`dSettings.close(); META.storage_warning = "从面板新开的会话临时文件放本机"; true`);
    await evalJs(`openSettings()`);
    await sleep(200);
    const setHint2 = await evalJs(`({hint: document.getElementById("cfgAttachHint").textContent})`);
    await evalJs(`dSettings.close(); META.storage_warning = ""; true`);
    check(setHint1.open && setHint1.hint.includes("/tmp/hub-tmp/attachments/") &&
      setHint2.hint === "图片附件存放在系统临时目录（面板没有写外接盘的权限）",
      "设置里提示图片附件目录（面板写不了外接盘时为系统临时目录）", JSON.stringify({setHint1, setHint2}));

    // 模型下拉：新建会话、切模型、团队向导三处都改成真 select
    const hasOpt = (list, id, label) => list.some(([v, t]) => v === id && t === label);
    const claudeOk = opts => hasOpt(opts, "claude-opus-5-6", "Opus 5.6") && hasOpt(opts, "claude-sonnet-5-6", "Sonnet 5.6") &&
      hasOpt(opts, "claude-opus-5-5", "Opus 5.5") && hasOpt(opts, "claude-sonnet-5-5", "Sonnet 5.5") &&
      hasOpt(opts, "claude-haiku-5-5", "Haiku 5.5") &&
      opts.some(([v, t]) => v === "opus" && t.includes("自动（跟随 Claude Code 默认）"));
    const firstDefault = o => o.first && o.first[0] === "" && o.first[1] === "默认（opus）";
    const lastManual = o => o.last && o.last[0] === "__manual__" && o.last[1] === "手动填写…";

    // 1) 回归：先打开切模型弹窗（已加载厂商），再开新建会话，厂商和模型都不为空；claude 是真下拉
    const reg = await evalJs(`(async () => {
      await openModel("worker");
      document.getElementById("dModel").close();
      await openAgent();
      const aProv = document.getElementById("aProvider");
      const provs = [...aProv.options].map(o => o.value);
      aProv.value = "claude"; aProv.dispatchEvent(new Event("change"));
      const s = document.getElementById("aModelSel"), inp = document.getElementById("aModel");
      const os = [...s.options];
      const out = {provs, selDisplay: s.style.display, inpDisplay: inp.style.display,
        mlist: !!document.getElementById("mlist"), opts: os.map(o => [o.value, o.textContent]),
        first: os[0] && [os[0].value, os[0].textContent], last: os.length ? [os[os.length - 1].value, os[os.length - 1].textContent] : null,
        value: s.value};
      document.getElementById("dAgent").close();
      return out;
    })()`);
    check(reg.provs.includes("claude") && reg.provs.includes("codex") && reg.selDisplay !== "none" && reg.inpDisplay === "none" &&
      !reg.mlist && firstDefault(reg) && lastManual(reg) && reg.value === "" && claudeOk(reg.opts),
      "模型下拉：先开切模型弹窗再开新建会话，厂商与模型都不为空；claude 为真下拉（默认首项/手动末项/5.6 友好名/别名“自动”）",
      JSON.stringify(reg));

    // 2) 新建会话：选“手动填写…”显示输入框，换厂商列表跟着变并清掉旧值，codex 列全，agy 分组且不强制刷新
    const newFlow = await evalJs(`(async () => {
      await openAgent();
      const aProv = document.getElementById("aProvider"), s = document.getElementById("aModelSel"), inp = document.getElementById("aModel");
      aProv.value = "claude"; aProv.dispatchEvent(new Event("change"));
      s.value = "__manual__"; s.dispatchEvent(new Event("change"));
      const manVis = inp.style.display;
      inp.value = "claude-custom-x";
      const manualVal = modelSelectValue("aModelSel", "aModel");
      aProv.value = "deepseek"; aProv.dispatchEvent(new Event("change"));
      const ds = {opts: [...s.options].map(o => [o.value, o.textContent]), value: s.value, inpVis: inp.style.display, inpVal: inp.value};
      aProv.value = "codex"; aProv.dispatchEvent(new Event("change"));
      const cx = {opts: [...s.options].map(o => o.value), groups: s.querySelectorAll("optgroup").length,
        display: s.style.display, inpVis: inp.style.display};
      aProv.value = "agy"; aProv.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 200));
      const agy = {opts: [...s.options].map(o => [o.value, o.textContent]),
        groups: [...s.querySelectorAll("optgroup")].map(g => [g.label, [...g.children].map(o => o.value)]),
        value: s.value, display: s.style.display, inpVis: inp.style.display};
      document.getElementById("dAgent").close();
      return {manVis, manualVal, ds, cx, agy};
    })()`);
    const codexIds = (PROVIDERS.find(p => p.id === "codex") || {}).models || [];
    const queriesAfterNew = AGY_MODEL_QUERIES.slice();
    check(newFlow.manVis !== "none" && newFlow.manualVal === "claude-custom-x" &&
      newFlow.ds.opts.some(([v]) => v === "deepseek-chat") && newFlow.ds.opts.some(([v]) => v === "deepseek-reasoner") &&
      !newFlow.ds.opts.some(([v]) => v === "claude-opus-5-6") && newFlow.ds.value === "" && newFlow.ds.inpVis === "none" && newFlow.ds.inpVal === "" &&
      newFlow.cx.groups === 0 && newFlow.cx.display !== "none" && newFlow.cx.inpVis === "none" &&
      codexIds.length >= 9 && codexIds.every(id => newFlow.cx.opts.includes(id)) &&
      newFlow.cx.opts[0] === "" && newFlow.cx.opts[newFlow.cx.opts.length - 1] === "__manual__" &&
      newFlow.agy.display !== "none" && newFlow.agy.inpVis === "none" && newFlow.agy.value === "" &&
      JSON.stringify(newFlow.agy.groups) === JSON.stringify([["gemini", ["gemini-pro-orchestrator"]], ["claude", ["claude-opus-5-5-thinking"]]]) &&
      !queriesAfterNew.some(q => q.includes("refresh=1")),
      "新建会话换厂商：列表跟着变并清掉旧值；手动填写显示输入框；codex 列全 9 个；agy 按家族分组且不强制刷新",
      JSON.stringify({newFlow, codexIds, queriesAfterNew}));

    // 3) 切模型：单一下拉（无 mCandidates），当前模型不在列表时保留显示；手动/默认提交值正确；换厂商 codex/agy 跟着变
    const sw = await evalJs(`(async () => {
      const a = S.agents.find(x => x.name === "worker");
      const orig = {provider: a.provider, kind: a.kind, model: a.model};
      a.provider = "claude"; a.kind = "claude"; a.model = "claude-opus-5-5-thinking";
      await openModel("worker");
      const s = document.getElementById("mModelSel"), inp = document.getElementById("mModel");
      const cur = {prov: document.getElementById("mProv").value, value: s.value, display: s.style.display, inpVis: inp.style.display,
        opts: [...s.options].map(o => [o.value, o.textContent]),
        cand: !!document.getElementById("mCandidates"), mlist: !!document.getElementById("mList")};
      s.value = "__manual__"; s.dispatchEvent(new Event("change"));
      const manVis = inp.style.display;
      inp.value = "  custom-switch-model  ";
      await applyModel();
      const actManual = (await (await fetch("/api/_acts")).json()).slice(-1)[0];
      await openModel("worker");
      document.getElementById("mModelSel").value = "";
      await applyModel();
      const actDefault = (await (await fetch("/api/_acts")).json()).slice(-1)[0];
      await openModel("worker");
      const mP = document.getElementById("mProv"), ms = document.getElementById("mModelSel");
      mP.value = "deepseek"; mP.dispatchEvent(new Event("change"));
      const ds = {opts: [...ms.options].map(o => o.value), value: ms.value};
      mP.value = "codex"; mP.dispatchEvent(new Event("change"));
      const cx = {opts: [...ms.options].map(o => o.value), groups: ms.querySelectorAll("optgroup").length, value: ms.value};
      mP.value = "agy"; mP.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 200));
      const agy = {groups: [...ms.querySelectorAll("optgroup")].map(g => [g.label, [...g.children].map(o => o.value)]),
        value: ms.value, display: ms.style.display, refreshVis: document.getElementById("mRefresh").style.display};
      document.getElementById("mRefresh").click();
      await new Promise(r => setTimeout(r, 200));
      document.getElementById("dModel").close();
      a.provider = orig.provider; a.kind = orig.kind; a.model = orig.model;
      return {cur, manVis, actManual, actDefault, ds, cx, agy};
    })()`);
    check(sw.cur.prov === "claude" && sw.cur.value === "claude-opus-5-5-thinking" && sw.cur.display !== "none" && sw.cur.inpVis === "none" &&
      sw.cur.opts.some(([v, t]) => v === "claude-opus-5-5-thinking" && t === "claude-opus-5-5-thinking（当前）") &&
      !sw.cur.cand && !sw.cur.mlist && sw.manVis !== "none" &&
      sw.actManual.act === "model_switch" && sw.actManual.name === "worker" && sw.actManual.provider === "claude" && sw.actManual.model === "custom-switch-model" &&
      sw.actDefault.act === "model_switch" && sw.actDefault.model === "" &&
      sw.ds.opts.includes("deepseek-chat") && !sw.ds.opts.includes("claude-opus-5-6") && sw.ds.value === "" &&
      sw.cx.groups === 0 && codexIds.length >= 9 && codexIds.every(id => sw.cx.opts.includes(id)) && sw.cx.value === "" &&
      sw.agy.display !== "none" && sw.agy.value === "" && sw.agy.refreshVis === "inline-block" &&
      JSON.stringify(sw.agy.groups) === JSON.stringify([["gemini", ["gemini-pro-orchestrator"]], ["claude", ["claude-opus-5-5-thinking"]]]) &&
      AGY_MODEL_QUERIES.some(q => q.includes("refresh=1")),
      "切模型弹窗：合并为单一下拉（无 mCandidates）；当前模型不在列表时保留显示；手动/默认提交值一致；换厂商 codex 列全、agy 分组，刷新按钮才强制刷新",
      JSON.stringify({sw, AGY_MODEL_QUERIES}));

    // 4) 首次向导：总管模型也是 select，手动填写、换厂商清旧值并变列表、codex 列全、agy 分组，提交给 project_new 的 boss_model 与手填一致
    QUICK_ITEMS = [
      {id: "claude", name: "Claude", kind: "account", installed: true, logged_in: true, available: true, has_key: false, note: "已登录，可直接用"},
      {id: "ollama", name: "Ollama", kind: "account", installed: true, logged_in: true, available: true, has_key: false, note: "本地服务可用"},
      {id: "agy", name: "agy", kind: "account", installed: true, logged_in: true, available: true, has_key: false, note: "已登录，可直接用"},
      {id: "codex", name: "Codex", kind: "account", installed: true, logged_in: true, available: true, has_key: false, note: "已登录，可直接用"},
    ];
    await evalJs(`(async () => { W.teams = null; P.find(x => x.id === "deepseek").has_key = true; await openWizard(); return true; })()`);
    const wiz = await evalJs(`(async () => {
      const prov = document.getElementById("wizProv");
      const s0 = document.getElementById("wizModelSel"), man = document.getElementById("wizModel"), wn = document.getElementById("wizName");
      const os = s => [...s.options];
      const o0 = os(s0);
      const before0 = {id: "wizModelSel", opts: o0.map(o => [o.value, o.textContent]), first: [o0[0].value, o0[0].textContent],
        last: [o0[o0.length - 1].value, o0[o0.length - 1].textContent], value: s0.value,
        display: s0.style.display, inpVis: man.style.display, provOpts: os(prov).map(o => o.value)};
      s0.value = "__manual__"; s0.dispatchEvent(new Event("change"));
      const manVis = man.style.display;
      man.value = "wiz-custom";
      const manualVal = modelSelectValue("wizModelSel", "wizModel");
      prov.value = "deepseek"; prov.dispatchEvent(new Event("change"));
      const ds = {opts: os(s0).map(o => o.value), value: s0.value, inpVis: man.style.display, inpVal: man.value};
      prov.value = "codex"; prov.dispatchEvent(new Event("change"));
      const cx = {opts: os(s0).map(o => o.value), groups: s0.querySelectorAll("optgroup").length, value: s0.value};
      prov.value = "agy"; prov.dispatchEvent(new Event("change"));
      for (let i = 0; i < 100 && !s0.querySelectorAll("optgroup").length; i++) await new Promise(r => setTimeout(r, 20));
      const agy = {groups: [...s0.querySelectorAll("optgroup")].map(g => [g.label, [...g.children].map(o => o.value)]),
        value: s0.value, display: s0.style.display};
      prov.value = "claude"; prov.dispatchEvent(new Event("change"));
      const back = {opts: os(s0).map(o => o.value), value: s0.value};
      s0.value = "__manual__"; s0.dispatchEvent(new Event("change"));
      man.value = "wiz-final";
      wn.value = "wizproj"; wn.dispatchEvent(new Event("input"));
      await startWizard();
      const act = (await (await fetch("/api/_acts")).json()).slice(-1)[0];
      if (document.getElementById("dWizard").open) document.getElementById("dWizard").close();
      return {before0, manVis, manualVal, ds, cx, agy, back, act};
    })()`);
    await evalJs(`P.find(x => x.id === "deepseek").has_key = false; true`);
    check(wiz.before0.id === "wizModelSel" && wiz.before0.display !== "none" && wiz.before0.inpVis === "none" &&
      wiz.before0.first[0] === "" && wiz.before0.first[1] === "默认（opus）" && wiz.before0.last[0] === "__manual__" && wiz.before0.last[1] === "手动填写…" &&
      wiz.before0.value === "" && claudeOk(wiz.before0.opts) &&
      wiz.before0.provOpts.includes("claude") && wiz.before0.provOpts.includes("deepseek") && wiz.before0.provOpts.includes("codex") &&
      wiz.manVis !== "none" && wiz.manualVal === "wiz-custom" &&
      wiz.ds.opts.includes("deepseek-chat") && !wiz.ds.opts.includes("claude-opus-5-6") && wiz.ds.value === "" && wiz.ds.inpVis === "none" && wiz.ds.inpVal === "" &&
      wiz.cx.groups === 0 && codexIds.length >= 9 && codexIds.every(id => wiz.cx.opts.includes(id)) && wiz.cx.value === "" &&
      wiz.agy.display !== "none" && wiz.agy.value === "" &&
      JSON.stringify(wiz.agy.groups) === JSON.stringify([["gemini", ["gemini-pro-orchestrator"]], ["claude", ["claude-opus-5-5-thinking"]]]) &&
      wiz.back.opts.includes("claude-opus-5-6") && wiz.back.value === "" &&
      wiz.act && wiz.act.act === "project_new" && wiz.act.boss_model === "wiz-final" && wiz.act.boss_provider === "claude" &&
      wiz.act.name === "wizproj" && wiz.act.workdir === "~/hub-projects/wizproj" && wiz.act.mkdir === true && !wiz.act.team,
      "首次向导：总管模型为下拉（wizModelSel）；手动填写、换厂商清旧值并变列表、codex 列全、agy 分组，提交 project_new 的 boss_model 与手动输入一致",
      JSON.stringify(wiz));
    TEAMS = []; QUICK_ITEMS = [];

    // 新任务弹窗：产出目录 / 建议模型改为下拉，默认折叠在“更多选项”
    const LONG_OUT = path.join(SAFE_BASE, "very/deep/path/for/output/artifacts/2026");
    const qBeforeTask = AGY_MODEL_QUERIES.length;
    const t1 = await evalJs(`(async () => {
      S.project = "p2";
      S.tasks = [
        {id: 11, title: "旧任务", status: "完成", output_dirs: ["/tmp/out-old", "/tmp/p1"],
         notes: ["2026-12-20 10:00:00 a: 登记产出目录 /tmp/out-old", "2026-12-20 10:00:01 a: 登记产出目录 /tmp/p1"]},
        {id: 12, title: "新任务", status: "进行中",
         output_dirs: ["/tmp/out-1", "/tmp/out-2", "/tmp/out-3", "/tmp/out-4", "/tmp/out-5", "/tmp/out-6", ${JSON.stringify(LONG_OUT)}],
         notes: ["2026-12-21 10:00:00 a: 登记产出目录 /tmp/out-1", "2026-12-21 10:00:01 a: 登记产出目录 /tmp/out-2",
                 "2026-12-21 10:00:02 a: 登记产出目录 /tmp/out-3", "2026-12-21 10:00:03 a: 登记产出目录 /tmp/out-4",
                 "2026-12-21 10:00:04 a: 登记产出目录 /tmp/out-5", "2026-12-21 10:00:05 a: 登记产出目录 /tmp/out-6",
                 "2026-12-22 10:00:00 a: 登记产出目录 " + ${JSON.stringify(LONG_OUT)}]},
      ];
      await openTask();
      const more = document.getElementById("tMore");
      const before = {open: document.getElementById("dTask").open, moreOpen: more.open,
        summary: more.querySelector("summary").textContent,
        outInMore: !!document.getElementById("tOutSel").closest("#tMore"),
        modelInMore: !!document.getElementById("tModelSel").closest("#tMore"),
        detailsClosed: !more.hasAttribute("open"),
        titleVisible: document.getElementById("tTitle").getClientRects().length > 0,
        toVisible: document.getElementById("tTo").getClientRects().length > 0};
      await addTask();
      const err = {open: document.getElementById("dTask").open, text: document.getElementById("tTitleErr").textContent,
        display: document.getElementById("tTitleErr").style.display};
      const ti = document.getElementById("tTitle"); ti.value = "T"; ti.dispatchEvent(new Event("input"));
      const errAfter = document.getElementById("tTitleErr").style.display;
      return {before, err, errAfter};
    })()`);
    check(t1.before.open && t1.before.moreOpen === false && t1.before.summary === "更多选项" &&
      t1.before.outInMore && t1.before.modelInMore && t1.before.detailsClosed &&
      t1.before.titleVisible && t1.before.toVisible &&
      t1.err.open && t1.err.display === "block" && t1.err.text.includes("请先填写任务内容") && t1.errAfter === "none",
      "新任务弹窗：默认折叠在“更多选项”（平时只显示任务内容和交给谁）；空内容点创建在输入框下红字提示", JSON.stringify(t1));

    const t2 = await evalJs(`(() => {
      document.getElementById("tMore").open = true;
      const s = document.getElementById("tOutSel"), os = [...s.options];
      const out = {opts: os.map(o => [o.value, o.textContent, o.title]), value: s.value};
      const longOpt = os.find(o => o.value === ${JSON.stringify(LONG_OUT)});
      s.value = "__other__"; s.dispatchEvent(new Event("change"));
      const inp = document.getElementById("tOut");
      const oth = {vis: inp.style.display, focused: document.activeElement === inp};
      inp.value = "/tmp/custom-out";
      s.value = "/tmp/p2"; s.dispatchEvent(new Event("change"));
      const after = {inpVis: inp.style.display, inpVal: inp.value, tip: document.getElementById("tOutTip").textContent, title: s.title};
      return {out, longOpt: longOpt && {label: longOpt.textContent, title: longOpt.title}, oth, after};
    })()`);
    const outVals = t2.out.opts.map(o => o[0]);
    check(JSON.stringify(outVals) === JSON.stringify(["", "/tmp/p2", "/tmp/worker", "/tmp/asker", LONG_OUT,
        "/tmp/out-6", "/tmp/out-5", "/tmp/out-4", "/tmp/out-3", "__other__"]) &&
      t2.out.opts[0][1] === "不登记" && t2.out.opts[t2.out.opts.length - 1][1] === "其他…" &&
      t2.longOpt.label.length <= 42 && t2.longOpt.label.includes("…") && t2.longOpt.title === LONG_OUT &&
      t2.oth.vis !== "none" && t2.oth.focused && t2.after.inpVis === "none" && t2.after.inpVal === "" &&
      t2.after.tip === "/tmp/p2" && t2.after.title === "/tmp/p2",
      "产出目录下拉：不登记→本项目工作目录→各会话工作目录→最近 5 个产出目录（去重排序），其他…才显示输入框，长路径省略显示且悬停看全称",
      JSON.stringify(t2));

    const t3 = await evalJs(`(() => {
      const s = document.getElementById("tModelSel"), os = [...s.options];
      const groups = [...s.querySelectorAll("optgroup")].map(g => [g.label, [...g.children].map(o => o.value)]);
      return {value: s.value, first: [os[0].value, os[0].textContent], last: [os[os.length - 1].value, os[os.length - 1].textContent],
        groups, claude56: os.some(o => o.value === "claude-opus-5-6" && o.textContent === "Opus 5.6"),
        claudeAuto: os.some(o => o.value === "opus" && o.textContent.includes("自动（跟随 Claude Code 默认）")),
        codexCount: ((groups.find(g => g[1].includes("gpt-6.3-astra")) || [[], []])[1]).length};
    })()`);
    const t3Groups = Object.fromEntries(t3.groups);
    const qAfterTask = AGY_MODEL_QUERIES.slice(qBeforeTask);
    check(t3.value === "" && t3.first[0] === "" && t3.first[1] === "不指定" &&
      t3.last[0] === "__manual__" && t3.last[1] === "手动填写…" &&
      t3.groups[0][0] === "Claude（官方登录）" && t3.claude56 && t3.claudeAuto &&
      codexIds.every(id => (t3Groups["OpenAI GPT（Codex 登录）"] || []).includes(id)) && t3.codexCount === 9 &&
      (t3Groups["DeepSeek（官方 Anthropic 端点）"] || []).includes("deepseek-chat") &&
      (t3Groups["Google Antigravity（agy / Gemini）"] || []).includes("gemini-pro-orchestrator") &&
      qAfterTask.length > 0 && !qAfterTask.some(q => q.includes("refresh=1")),
      "建议模型下拉：首项不指定，按厂商分组（claude 友好名、codex 9 个、agy 用缓存且不强制刷新），末项手动填写", JSON.stringify({t3, qAfterTask}));

    const t4 = await evalJs(`(() => {
      const to = document.getElementById("tTo"), ms = document.getElementById("tModelSel");
      const setTo = v => { to.value = v; to.dispatchEvent(new Event("change")); };
      const cur = () => ({value: ms.value, label: (ms.options[ms.selectedIndex] || {}).textContent});
      setTo("worker");
      const w = Object.assign(cur(), {hasCur: [...ms.options].some(o => o.value === "p2-model" && o.textContent === "p2-model（当前）")});
      setTo("asker");
      const c = cur();
      setTo("");
      const o = cur();
      ms.value = "claude-opus-5-6"; ms.dispatchEvent(new Event("change"));
      setTo("worker");
      const touched = cur();
      ms.value = "__manual__"; ms.dispatchEvent(new Event("change"));
      const man = {vis: document.getElementById("tModel").style.display, focused: document.activeElement === document.getElementById("tModel")};
      setTo("asker");
      const stillMan = {value: ms.value, vis: document.getElementById("tModel").style.display};
      return {w, c, o, touched, man, stillMan};
    })()`);
    check(t4.w.value === "p2-model" && t4.w.hasCur && t4.w.label === "p2-model（当前）" &&
      t4.c.value === "opus" && t4.c.label.includes("自动（跟随 Claude Code 默认）") &&
      t4.o.value === "" && t4.o.label === "不指定" &&
      t4.touched.value === "claude-opus-5-6" && t4.man.vis !== "none" && t4.man.focused &&
      t4.stillMan.value === "__manual__" && t4.stillMan.vis !== "none",
      "选“交给谁”后默认选中该会话当前模型（不在列表也显示为当前）；用户自己改过后再换人不覆盖；手动填写出现输入框", JSON.stringify(t4));

    const t5 = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      const origConfirm = window.confirm; const confirms = [];
      window.confirm = m => { confirms.push(String(m)); return false; };
      const d = document.getElementById("dTask");
      d.close(); await openTask();
      const to = document.getElementById("tTo"), ms = document.getElementById("tModelSel");
      const setTo = v => { to.value = v; to.dispatchEvent(new Event("change")); };
      document.getElementById("tTitle").value = "T1";
      setTo("worker");
      const autoShown = ms.value;
      const outS = document.getElementById("tOutSel"); outS.value = "/tmp/p2"; outS.dispatchEvent(new Event("change"));
      await addTask();
      const a1 = (await acts()).slice(-1)[0];
      const reset = {title: document.getElementById("tTitle").value, to: to.value, out: outS.value,
        model: ms.value, moreOpen: document.getElementById("tMore").open,
        outInpVis: document.getElementById("tOut").style.display, modelInpVis: document.getElementById("tModel").style.display};
      // 手动填写提交
      await openTask();
      document.getElementById("tTitle").value = "T2"; setTo("asker");
      ms.value = "__manual__"; ms.dispatchEvent(new Event("change"));
      document.getElementById("tModel").value = "  custom-task-model  ";
      outS.value = "__other__"; outS.dispatchEvent(new Event("change"));
      document.getElementById("tOut").value = "  /tmp/custom-out  ";
      await addTask();
      const a2 = (await acts()).slice(-1)[0];
      // 下拉选择提交
      await openTask();
      document.getElementById("tTitle").value = "T3"; setTo("asker");
      ms.value = "claude-opus-5-6"; ms.dispatchEvent(new Event("change"));
      await addTask();
      const a3 = (await acts()).slice(-1)[0];
      // 同意切换：必须先切模型，再把任务发出去
      const asked = confirms.length;
      window.confirm = () => true;
      await openTask();
      document.getElementById("tTitle").value = "T4"; setTo("asker");
      ms.value = "claude-opus-5-6"; ms.dispatchEvent(new Event("change"));
      await addTask();
      const order = (await acts()).slice(-2).map(x => x.act);
      window.confirm = origConfirm;
      return {autoShown, a1, reset, a2, a3, confirms, asked, order};
    })()`);
    check(t5.autoShown === "p2-model" && t5.a1.act === "task_add" && t5.a1.title === "T1" && t5.a1.to === "worker" &&
      t5.a1.output_dir === "/tmp/p2" && t5.a1.suggest_model === "" &&
      t5.reset.title === "" && t5.reset.to === "" && t5.reset.out === "" && t5.reset.model === "" && t5.reset.moreOpen === false &&
      t5.reset.outInpVis === "none" && t5.reset.modelInpVis === "none" &&
      t5.a2.act === "task_add" && t5.a2.suggest_model === "custom-task-model" && t5.a2.output_dir === "/tmp/custom-out" &&
      t5.a3.act === "task_add" && t5.a3.suggest_model === "claude-opus-5-6" && t5.a3.output_dir === "" &&
      t5.asked === 2 && t5.order.join(",") === "model_switch,task_add" && t5.confirms[0].includes("切换为任务建议的 custom-task-model") &&
      t5.confirms[1].includes("切换为任务建议的 claude-opus-5-6"),
      "新任务提交：没动过建议模型时 suggest_model 传空；手动/下拉选中才提交；直接选了交给谁时和任务卡指派一样询问切换；创建成功后清空并恢复默认",
      JSON.stringify(t5));

    const t5b = await evalJs(`(async () => {
      const title = document.getElementById("tTitle"), outS = document.getElementById("tOutSel");
      // 提交还没返回就打开弹窗写下一个：不能被清掉
      await openTask();
      title.value = "T4";
      const pending = addTask();
      const opening = openTask();
      title.value = "下一个任务";
      await pending; await opening;
      const kept = title.value;
      document.getElementById("dTask").close();
      // agy 清单很慢时：目录已经能选，选好后不被冲掉
      const orig = fetchAgyModelRows; let release;
      fetchAgyModelRows = () => new Promise(r => { release = () => r([]); });
      tAgyRows = null;
      const slow = openTask();
      await new Promise(r => setTimeout(r, 50));
      outS.value = "/tmp/p2"; outS.dispatchEvent(new Event("change"));
      const early = outS.value, models = document.getElementById("tModelSel").options.length;
      release(); await slow;
      fetchAgyModelRows = orig;
      const after = outS.value;
      document.getElementById("dTask").close();
      return {kept, early, models, after};
    })()`);
    check(t5b.kept === "下一个任务" && t5b.early === "/tmp/p2" && t5b.after === "/tmp/p2" && t5b.models > 2,
      "提交未返回时写下一个任务不被清空；agy 清单慢时目录和别家模型已可选，且已选目录不被冲掉", JSON.stringify(t5b));

    const t6 = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      const origConfirm = window.confirm; const confirms = [];
      window.confirm = m => { confirms.push(String(m)); return false; };
      const TASKS = [
        {id: 90, title: "跨厂商", status: "已分配", suggest_model: "claude-opus-5-6", notes: []},
        {id: 91, title: "同厂商", status: "已分配", suggest_model: "claude-opus-5-6", notes: []},
        {id: 92, title: "手填", status: "已分配", suggest_model: "my-custom-x", notes: []},
        {id: 93, title: "反向跨", status: "已分配", suggest_model: "gpt-6.3-astra", notes: []},
      ];
      const before = (await acts()).length;
      const toastEl = document.getElementById("toast");
      S.tasks = TASKS; await assignTo(90, "worker");
      const skipClaudeToCodex = {toast: toastEl.textContent, confirms: confirms.length};
      const afterSkip = (await acts()).slice(before);
      S.tasks = TASKS; await assignTo(93, "asker");
      const skipCodexToClaude = {toast: toastEl.textContent, confirms: confirms.length};
      const afterSkip2 = (await acts()).slice(before);
      S.tasks = TASKS; await assignTo(91, "asker");
      const same = {confirms: confirms.length, last: confirms[confirms.length - 1] || ""};
      const afterSame = (await acts()).slice(before);
      S.tasks = TASKS; await assignTo(92, "asker");
      const manual = {confirms: confirms.length, last: confirms[confirms.length - 1] || ""};
      const afterManual = (await acts()).slice(before);
      window.confirm = origConfirm;
      return {skipClaudeToCodex, afterSkip, skipCodexToClaude, afterSkip2, same, afterSame, manual, afterManual};
    })()`);
    const actsType = (list, id) => list.filter(a => String(a.id) === String(id)).map(a => a.act);
    check(t6.skipClaudeToCodex.toast === "建议模型属于 Claude（官方登录），这个会话用的是 OpenAI GPT（Codex 登录），按原模型指派" &&
      t6.skipClaudeToCodex.confirms === 0 && actsType(t6.afterSkip, 90).join(",") === "assign" &&
      t6.skipCodexToClaude.toast === "建议模型属于 OpenAI GPT（Codex 登录），这个会话用的是 Claude（官方登录），按原模型指派" &&
      t6.skipCodexToClaude.confirms === 0 && actsType(t6.afterSkip2, 93).join(",") === "assign" &&
      t6.same.confirms === 1 && t6.same.last.includes("切换为任务建议的 claude-opus-5-6") &&
      actsType(t6.afterSame, 91).join(",") === "assign" &&
      t6.manual.confirms === 2 && t6.manual.last.includes("切换为任务建议的 my-custom-x") &&
      actsType(t6.afterManual, 92).join(",") === "assign",
      "指派时跨厂商建议模型不切换，只提示“建议模型属于 xx，这个会话用的是 yy，按原模型指派”；同厂商或手动填写照旧弹确认",
      JSON.stringify(t6));

    // 7) 页面没有 JS 异常（boot/route/drawScreen 全程真实执行）
    const errors = await evalJs(`window.__browserErrors || []`);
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
    try { fs.rmSync(TMP, {recursive: true, force: true}); return; } catch (e) { /* Chrome 可能还在收尾 */ }
    const end = Date.now() + 100;
    while (Date.now() < end) {}  // 短暂同步等待，清完就退出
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
