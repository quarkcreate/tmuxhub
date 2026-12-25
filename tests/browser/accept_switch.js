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
  if (u.pathname === "/api/path_info") {
    res.writeHead(200, {"Content-Type": "application/json"});
    return res.end(JSON.stringify({ok: true, error: "", exists: true, path: u.searchParams.get("path"), can_reveal: true, can_open: false}));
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
    req.on("end", () => {
      let d = {}; try { d = JSON.parse(body); ACTS.push(d); } catch (e) {}
      // 发送成功时后端一定回这句（hub send 的真实格式）
      send({ok: true, msg: d.act === "send" ? `${d.name}: 已排队（25c4f510b2cb），对方空闲时送达` : ""});
    });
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

    // 0) 带 token 打开后先落在首页；再进入 p1
    await waitJs(`document.querySelectorAll("#sbProjects [data-project]").length === 2`, "首页侧栏项目");
    await sleep(2200); // 覆盖首页初始化和后台轮询周期
    const modelsBeforeOpen = await (await fetch(`${url.split("/").slice(0, 3).join("/")}/api/_agy-model-calls`)).json();
    check(modelsBeforeOpen.calls === 0,
      "未打开切换模型弹层时，首页加载与轮询不调用 agy models", JSON.stringify(modelsBeforeOpen));
    const bw = await evalJs(`(() => { const e = document.getElementById("backupWarn");
      return {display: getComputedStyle(e).display, text: e.textContent}; })()`);
    check(bw.display === "none" && !bw.text.includes("未连接"),
      "没有备份失败标记时不提示面板写盘失败", JSON.stringify(bw));
    await evalJs(`location.hash = "#/p/p1"`);
    await sleep(80);

    // 1) 初始进入 p1：worker 屏幕慢 1.4s，期间必须是“加载中”，不能是旧会话内容或空白残留
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "会话列表渲染");
    const initial = await screenText();
    check(initial.includes("加载中"), "进入项目后先显示加载中", JSON.stringify(initial.slice(0, 80)));
    check(!initial.includes("MARKER"), "加载中不显示任何会话画面", JSON.stringify(initial.slice(0, 80)));
    await waitText("screen", "P1-WORKER-OLD-MARKER", "P1 首个会话画面");

    // 2) 侧栏数据：★ 大总管、项目、当前项目会话、待确认数字、归档
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 3`, "侧栏当前离线会话");
    const sb = await evalJs(`(() => ({
      hq: document.getElementById("sbHq").innerText,
      pending: document.querySelector('#sbProjects .sbcount') && document.querySelector('#sbProjects .sbcount').textContent,
      arch: document.querySelector('#sbArchived .sbarch') && document.querySelector('#sbArchived .sbarch').textContent
    }))()`);
    check(sb.hq.includes("大总管"), "侧栏 ★ 大总管置顶", JSON.stringify(sb));
    check(sb.pending === "1", "侧栏待确认数字", JSON.stringify(sb));
    check((sb.arch || "").includes("已归档 (1)"), "侧栏归档折叠行", JSON.stringify(sb));
    const removed = await evalJs(`({agents: !!document.getElementById("agents"), homeRight: !!document.getElementById("homeRight")})`);
    check(!removed.agents && !removed.homeRight, "项目会话列与首页右栏已移除", JSON.stringify(removed));
    const menuNarrow = await evalJs(`(() => { const b = document.body;
      const had = b.classList.contains("sidebar-collapsed");
      b.classList.add("sidebar-collapsed");
      const d = getComputedStyle(document.querySelector("#sbProjects .sbmenu")).display;
      if (!had) b.classList.remove("sidebar-collapsed");
      return d; })()`);
    check(menuNarrow === "none", "窄屏图标条不显示项目⋯", menuNarrow);
    const menu = await evalJs(`(() => {
      document.querySelector('#sbProjects [data-project="p1"] .sbmenu').click();
      const m = document.getElementById("sbMenu");
      const out = {display: getComputedStyle(m).display, path: document.getElementById("sbMenuPath").textContent,
                   text: m.innerText};
      closeProjectMenu();
      return out; })()`);
    check(menu.display !== "none" && menu.path.includes("/tmp/p1") &&
      menu.text.includes("Finder") && menu.text.includes("复制工作目录"),
      "项目⋯菜单含 Finder/复制工作目录", JSON.stringify(menu));
    // 拖任务卡到左栏当前会话 = 指派
    await evalJs(`(() => {
      const dt = new DataTransfer(); dt.setData("text", "7");
      const el = document.querySelector('#sbProjects [data-agent="worker"]');
      el.dispatchEvent(new DragEvent("dragover", {bubbles: true, cancelable: true, dataTransfer: dt}));
      el.dispatchEvent(new DragEvent("drop", {bubbles: true, cancelable: true, dataTransfer: dt}));
    })()`);
    await sleep(250);
    const acts = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    check(acts.some(a => a.act === "assign" && a.to === "worker"), "拖任务卡到侧栏会话触发指派", JSON.stringify(acts));
    // 2) 同一项目里切到 another：慢请求还在路上，画面必须先清空；晚到后不得覆盖
    // 点击的同一瞬间就读：隔一次通信再读，电脑忙时新会话的内容可能已经到了，看不到“加载中”
    const afterPick = await evalJs(`(() => { document.querySelector('#sbProjects [data-agent="other"]').click();
      return document.getElementById("screen").innerText; })()`);
    check(afterPick.includes("加载中"), "切换会话立即清空旧画面", JSON.stringify(afterPick.slice(0, 80)));
    check(!afterPick.includes("P1-WORKER"), "切换瞬间不残留上一个会话", JSON.stringify(afterPick.slice(0, 80)));
    await waitText("screen", "P1-OTHER-NEW-MARKER", "切换到 other 后新画面");
    await sleep(1700);  // worker 的旧响应此时才回来
    const afterLate = await screenText();
    check(afterLate.includes("P1-OTHER-NEW-MARKER") && !afterLate.includes("P1-WORKER"),
      "旧请求晚到不覆盖当前会话", JSON.stringify(afterLate.slice(-120)));

    // 3) 切回慢会话后立刻跳到另一个项目：旧项目同名会话的响应必须丢弃
    const again = await evalJs(`(() => { document.querySelector('#sbProjects [data-agent="worker"]').click();
      return document.getElementById("screen").innerText; })()`);
    check(again.includes("加载中"), "再次切换会话仍先清空");
    await sleep(150);
    const t0 = await evalJs(`window.__switchT0 = performance.now();
      document.querySelector('#sbProjects [data-project="p2"]').click(); window.__switchT0`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 2`, "侧栏切到 p2");
    const switchMs = await evalJs(`performance.now() - window.__switchT0`);
    // 夹具：2 个项目、p1 2 个会话、p2 1 个会话；本机无头 Chrome，API 无网络
    check(switchMs < 500, "侧栏切换项目 <500ms（夹具规模）", `${switchMs.toFixed(0)}ms`);
    await sleep(80);
    const cross = await screenText();
    check(!cross.includes("P1-"), "跨项目切换不残留旧项目画面",
      JSON.stringify(cross.slice(0, 80)));
    await waitText("screen", "P2-WORKER-MARKER", "P2 会话画面");
    await sleep(1800);
    const crossLate = await screenText();
    check(crossLate.includes("P2-WORKER-MARKER") && !crossLate.includes("P1-WORKER"),
      "旧项目的同名会话响应不覆盖新项目", JSON.stringify(crossLate.slice(-120)));

    // 4) 切换后滚动位置必须回到底部（旧会话滚到顶也不影响新会话）
    await evalJs(`document.getElementById("screen").scrollTop = 0`);
    await evalJs(`location.hash = "#/p/p1"`);
    await waitText("screen", "P1-WORKER-OLD-MARKER", "回到 P1 画面");
    const scrolled = await evalJs(`(() => { const e = document.getElementById("screen");
      return {top: e.scrollTop, h: e.clientHeight, sh: e.scrollHeight}; })()`);
    check(scrolled.sh > scrolled.h && scrolled.top + scrolled.h >= scrolled.sh - 8,
      "切换会话后自动滚到底部", JSON.stringify(scrolled));

    // 5) 首页大总管画面：进入首页立即清空；离开首页返回项目也不能残留
    await evalJs(`document.getElementById('sbHq').click()`);
    await sleep(80);
    const homeNow = await hqText();
    check(homeNow.includes("加载中"), "进入首页先显示加载中", JSON.stringify(homeNow.slice(0, 60)));
    const fill = await evalJs(`(() => { const h = document.getElementById("home"), l = document.getElementById("homeLeft");
      return {left: l.getBoundingClientRect().width, whole: h.getBoundingClientRect().width}; })()`);
    check(fill.left >= fill.whole * 0.9, "首页对话区占满宽度", JSON.stringify(fill));
    await waitText("hqScreen", "HQ-BOSS-MARKER", "首页大总管画面");
    await sleep(1200);
    check((await hqText()).includes("HQ-BOSS-MARKER") && !(await hqText()).includes("P1-"),
      "首页晚到响应不串项目画面");
    await evalJs(`location.hash = "#/p/p2"`);
    await sleep(80);
    check(!(await screenText()).includes("HQ-"), "首页切回项目不残留大总管画面");
    await waitText("screen", "P2-WORKER-MARKER", "首页切回项目后画面");

    // 6) 选区保护：项目页选区不被轮询冲掉；清掉后补画；内容没变不重绘
    const picked = await evalJs(`(() => {
      const el = document.getElementById("screen");
      window.__selNode = el.firstChild;
      const r = document.createRange(); r.selectNodeContents(el);
      const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      return s.toString().length;
    })()`);
    SCREENS["p2:worker"].text += "\nP2-SELECTION-AFTER";
    await sleep(2200);
    const held = await evalJs(`(() => {
      const el = document.getElementById("screen"), s = getSelection();
      return {sel: s.toString().length, same: el.firstChild === window.__selNode,
              hint: getComputedStyle(document.getElementById("newHint")).display};
    })()`);
    check(picked > 0 && held.sel > 0 && held.same && held.hint !== "none",
      "项目页选区不被轮询冲掉", JSON.stringify(held));
    await evalJs(`getSelection().removeAllRanges()`);
    await sleep(700);
    check((await screenText()).includes("P2-SELECTION-AFTER"), "清掉选区后补画新内容");
    const stable = await evalJs(`(() => { window.__node2 = document.getElementById("screen").firstChild; return true; })()`);
    await evalJs(`drawScreen()`);
    check(await evalJs(`document.getElementById("screen").firstChild === window.__node2`),
      "内容没变时不重绘节点");

    // 7) 首页选区同样保护
    await evalJs(`document.getElementById("sbHq").click()`);
    await waitText("hqScreen", "HQ-BOSS-MARKER", "首页大总管画面（选区测试）");
    const hqPicked = await evalJs(`(() => {
      const el = document.getElementById("hqScreen");
      window.__hqNode = el.firstChild;
      const r = document.createRange(); r.selectNodeContents(el);
      const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      return s.toString().length;
    })()`);
    SCREENS["hq:boss"].text += "\nHQ-SELECTION-AFTER";
    await sleep(2200);
    const hqHeld = await evalJs(`(() => {
      const el = document.getElementById("hqScreen"), s = getSelection();
      return {sel: s.toString().length, same: el.firstChild === window.__hqNode,
              hint: getComputedStyle(document.getElementById("hqNewHint")).display};
    })()`);
    check(hqPicked > 0 && hqHeld.sel > 0 && hqHeld.same && hqHeld.hint !== "none",
      "首页选区不被轮询冲掉", JSON.stringify(hqHeld));
    await evalJs(`getSelection().removeAllRanges()`);
    await sleep(700);
    await waitText("hqScreen", "HQ-SELECTION-AFTER", "首页清掉选区后补画");
    await evalJs(`window.__hqStable = document.getElementById("hqScreen").firstChild`);
    await evalJs(`drawHqScreen()`);
    check(await evalJs(`document.getElementById("hqScreen").firstChild === window.__hqStable`),
      "首页内容没变时不重绘节点");

    // 6) 路径链接：出现 → 点击只弹菜单 → 选“显示”才发 reveal_path；有选区时点击不弹
    await evalJs(`location.hash = "#/p/p2"`);
    await waitText("screen", "P2-WORKER-MARKER", "路径测试回到 p2");
    SCREENS["p2:worker"].text += "\nfile /Users/q/demo.py";
    await sleep(2300);
    const hasLink = await evalJs(`!!document.querySelector("#screen .plink[data-p='/Users/q/demo.py']")`);
    check(hasLink, "原始屏幕出现路径链接");
    const beforeActs = (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json()).length;
    await evalJs(`document.querySelector("#screen .plink").click()`);
    await sleep(250);
    const onlyMenu = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    check(await evalJs(`document.getElementById("pathMenu").style.display === "block"`)
      && !onlyMenu.slice(beforeActs).some(a => a.act === "reveal_path"), "点击路径弹菜单，还不动作");
    await evalJs(`document.getElementById("pathMenuReveal").click()`);
    await sleep(250);
    const afterClick = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    check(afterClick.slice(beforeActs).some(a => a.act === "reveal_path" && a.path === "/Users/q/demo.py"),
      "菜单里选显示才发 reveal_path", JSON.stringify(afterClick.slice(beforeActs)));
    await evalJs(`(() => { const el = document.getElementById("screen");
      const r = document.createRange(); r.selectNodeContents(el);
      const s = getSelection(); s.removeAllRanges(); s.addRange(r); })()`);
    const beforeDrag = (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json()).length;
    await evalJs(`document.querySelector("#screen .plink").click()`);
    await sleep(250);
    const afterDrag = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    check(afterDrag.length === beforeDrag && await evalJs(`document.getElementById("pathMenu").style.display === "none"`),
      "有选区时点击路径不弹菜单", JSON.stringify(afterDrag.slice(beforeDrag)));
    await evalJs(`getSelection().removeAllRanges()`);

    // 7) 侧栏为空时：收起隐藏“还没有项目”竖排文字，展开才显示
    const empty = await evalJs(`(() => {
      const box = document.getElementById("sbProjects");
      box.innerHTML = '<div class="hint sbempty" style="padding:8px 12px">还没有项目</div>';
      document.body.classList.add("sidebar-collapsed");
      const hidden = getComputedStyle(box.querySelector(".sbempty")).display;
      document.body.classList.remove("sidebar-collapsed");
      const shown = getComputedStyle(box.querySelector(".sbempty")).display;
      return {hidden, shown};
    })()`);
    check(empty.hidden === "none" && empty.shown !== "none",
      "侧栏收起时隐藏空项目提示", JSON.stringify(empty));

    // 8) 图片附件：两个输入框粘贴/拖入、缩略图与×、上传中禁用发送、纯图片发送、失败提示
    await evalJs(`renderSidebar(); location.hash = "#/"`);
    await waitText("hqScreen", "HQ-BOSS-MARKER", "图片测试回首页");
    await evalJs(`document.getElementById("hqInput").value = ""; updateAttachHints();`);
    await attachFile("#hqInput", "pic.png", "paste");
    await waitJs(`document.querySelectorAll("#hqAttach .attachitem").length === 1 &&
      !document.getElementById("hqSendBtn").disabled`, "首页粘贴图片上传完成");
    const thumb = await evalJs(`(() => { const im = document.querySelector("#hqAttach img");
      return {src: im && im.getAttribute("src"), hasX: !!document.querySelector("#hqAttach .ax")}; })()`);
    check(thumb.src && thumb.src.startsWith("blob:") && !thumb.src.includes("token") && thumb.hasX,
      "粘贴图片显示本地 blob 缩略图与×", JSON.stringify(thumb));
    await evalJs(`document.querySelector("#hqAttach .ax").click()`);
    check(await evalJs(`document.querySelectorAll("#hqAttach .attachitem").length === 0 &&
      !document.getElementById("hqAttach").classList.contains("on")`), "点×从待发列表移除图片");
    await attachFile("#hqInput", "slow.png", "drop", "SLOW");
    const busy = await evalJs(`document.getElementById("hqSendBtn").disabled`);
    check(busy === true, "上传中禁用发送按钮", String(busy));
    await waitJs(`!document.getElementById("hqSendBtn").disabled`, "慢上传完成");
    await evalJs(`clearAttachments("hqInput")`);
    await attachFile("#hqInput", "bad.png", "paste", "FAIL");
    await waitJs(`document.getElementById("toast").textContent.includes("上传失败")`, "上传失败提示");
    const failed = await evalJs(`({items: document.querySelectorAll("#hqAttach .attachitem").length,
      toast: document.getElementById("toast").textContent})`);
    check(failed.items === 0 && failed.toast.includes("上传失败"), "上传失败提示且不留在待发列表", JSON.stringify(failed));
    await attachFile("#hqInput", "ok.png", "drop");
    await waitJs(`document.querySelectorAll("#hqAttach .attachitem").length === 1 &&
      !document.getElementById("hqSendBtn").disabled`, "拖入图片上传完成");
    await evalJs(`document.getElementById("hqInput").value = "看图"; true`);
    await evalJs(`hqSend()`);
    await sleep(300);
    const acts1 = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    const last1 = acts1[acts1.length - 1] || {};
    check(last1.act === "send" && /^看图\n\[图片\] \/tmp\/attach-\d+\.png$/.test(last1.text || ""),
      "首页文字+图片发送追加 [图片] 路径", JSON.stringify(last1));
    await attachFile("#hqInput", "only.png", "paste");
    await waitJs(`document.querySelectorAll("#hqAttach .attachitem").length === 1 &&
      !document.getElementById("hqSendBtn").disabled`, "纯图片上传完成");
    await evalJs(`hqSend()`);
    await sleep(300);
    const acts2 = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    const last2 = acts2[acts2.length - 1] || {};
    check(last2.act === "send" && /^\[图片\] \/tmp\/attach-\d+\.png$/.test(last2.text || ""),
      "纯图片无文字也允许发送", JSON.stringify(last2));
    await evalJs(`location.hash = "#/p/p1"`);
    await waitText("screen", "P1-WORKER-OLD-MARKER", "图片测试回项目页");
    await evalJs(`document.querySelector('#sbProjects [data-agent="worker"]').click()`);
    await sleep(300);
    await evalJs(`document.getElementById("input").value = "项目图"; true`);
    await attachFile("#input", "proj.png", "drop");
    await waitJs(`document.querySelectorAll("#inputAttach .attachitem").length === 1 &&
      !document.getElementById("inputSendBtn").disabled`, "项目页拖入图片上传完成");
    await evalJs(`send()`);
    await sleep(300);
    const acts3 = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    const last3 = acts3[acts3.length - 1] || {};
    check(last3.act === "send" && last3.name === "worker" &&
      /^项目图\n\[图片\] \/tmp\/attach-\d+\.png$/.test(last3.text || ""),
      "项目页拖入图片发送追加 [图片] 路径", JSON.stringify(last3));
    // images=false 要改在夹具状态上（只改页面里的 S 会被 2 秒轮询刷回 true）
    STATES.p1.agents[0].images = false; SIDEBAR_PROJECTS[0].agents[0].images = false;
    await evalJs(`refresh()`);
    const hintBefore = await evalJs(`(() => { updateAttachHints();
      return document.getElementById("inputImgHint").textContent; })()`);
    const beforeNo = (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_uploads`)).json()).length;
    await attachFile("#input", "no.png", "paste");
    await sleep(200);
    const afterNo = (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_uploads`)).json()).length;
    const noInfo = await evalJs(`({hint: document.getElementById("inputImgHint").textContent,
      toast: document.getElementById("toast").textContent,
      items: document.querySelectorAll("#inputAttach .attachitem").length})`);
    if (!noInfo.hint) noInfo.hint = hintBefore;
    check(noInfo.hint.includes("不支持图片") && noInfo.toast.includes("不支持图片") &&
      noInfo.items === 0 && afterNo === beforeNo,
      "不支持图片的会话显示提示且不上传", JSON.stringify(noInfo));
    // 9) 会话切换：待发附件归原会话，切换时清空并回收 blob，不串发给新会话
    STATES.p1.agents[0].images = true; SIDEBAR_PROJECTS[0].agents[0].images = true;
    await evalJs(`refresh()`);
    await evalJs(`(() => { updateAttachHints();
      window.__rev = 0; const _rv = URL.revokeObjectURL;
      URL.revokeObjectURL = function(u) { window.__rev++; return _rv.call(URL, u); }; })()`);
    await attachFile("#input", "switch.png", "drop");
    await waitJs(`document.querySelectorAll("#inputAttach .attachitem").length === 1 &&
      !document.getElementById("inputSendBtn").disabled`, "切换前图片上传完成");
    await evalJs(`document.querySelector('#sbProjects [data-agent="other"]').click()`);
    await waitText("screen", "P1-OTHER-NEW-MARKER", "切换会话到 other");
    const afterSwitch = await evalJs(`({n: document.querySelectorAll("#inputAttach .attachitem").length,
      items: ATTACH.input.items.length, rev: window.__rev})`);
    check(afterSwitch.n === 0 && afterSwitch.items === 0 && afterSwitch.rev === 0,
      "切换会话不把待发附件带到新会话（原会话的附件先留着，切回来还在）", JSON.stringify(afterSwitch));
    await evalJs(`pick("worker"); true`);
    await sleep(120);
    const backAtt = await evalJs(`({n: document.querySelectorAll("#inputAttach .attachitem").length,
      items: ATTACH.input.items.length})`);
    check(backAtt.n === 1 && backAtt.items === 1,
      "切回原会话，待发附件还在", JSON.stringify(backAtt));
    await evalJs(`pick("other"); document.getElementById("input").value = "hello"; true`);
    await evalJs(`send()`);
    await sleep(300);
    const actsSwitch = await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json();
    const lastSwitch = actsSwitch[actsSwitch.length - 1] || {};
    check(lastSwitch.act === "send" && lastSwitch.name === "other" && lastSwitch.text === "hello",
      "切换会话后发送不携带上一个会话附件", JSON.stringify(lastSwitch));
    // 切换项目同样清空附件
    await attachFile("#input", "route.png", "paste");
    await waitJs(`document.querySelectorAll("#inputAttach .attachitem").length === 1`, "切项目前上传完成");
    await evalJs(`location.hash = "#/p/p2"`);
    await waitText("screen", "P2-WORKER-MARKER", "切到项目 p2");
    const afterRoute = await evalJs(`({items: ATTACH.input.items.length,
      n: document.querySelectorAll("#inputAttach .attachitem").length})`);
    check(afterRoute.items === 0 && afterRoute.n === 0,
      "切换项目不把上一个项目的附件带到当前会话", JSON.stringify(afterRoute));
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 3`, "附件检查切回 p1");
    await evalJs(`pick("other"); true`);
    await waitText("screen", "P1-OTHER-NEW-MARKER", "附件检查切到 other");
    await sleep(120);
    const routeBack = await evalJs(`document.querySelectorAll("#inputAttach .attachitem").length`);
    check(routeBack === 1, "切回原项目原会话，待发附件还在", String(routeBack));
    await evalJs(`clearAttachments("input"); true`);
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`S.project === "p2"`, "附件检查回 p2");

    // 10) 会话标签条 + 显示名（label）：渲染/点击/右键改名/校验/同步/横滚
    SCREENS["p1:worker"].delay = 30;
    await evalJs(`location.hash = "#/p/p1"`);
    await waitText("screen", "P1-WORKER-OLD-MARKER", "标签条测试切回 p1");
    await evalJs(`document.querySelector('#sbProjects [data-agent="worker"]').click()`);
    await waitText("screen", "P1-WORKER-OLD-MARKER", "标签条测试选中 worker");
    let tabs0 = await evalJs(`(() => { const t = document.getElementById("tabs");
      return {n: document.querySelectorAll("#tabs .tab").length,
        sel: (document.querySelector("#tabs .tab.sel") || {}).dataset?.name || "",
        star: !!document.querySelector('#tabs .tab[data-name="worker"] .star'),
        dot: !!document.querySelector('#tabs .tab[data-name="worker"] .sbdot'),
        ox: getComputedStyle(t).overflowX, ws: getComputedStyle(t).whiteSpace,
        vis: getComputedStyle(t).display !== "none",
        aheadTitle: (document.querySelector("#ahead .t") || {}).title || ""}; })()`);
    check(tabs0.n === 3 && tabs0.sel === "worker" && tabs0.star && tabs0.dot && tabs0.vis &&
      tabs0.ox === "auto" && tabs0.ws === "nowrap" && tabs0.aheadTitle.includes("worker"),
      "标签条渲染（★/圆点/高亮/横滚）与 #ahead 标题", JSON.stringify(tabs0));
    await evalJs(`document.querySelector('#tabs .tab[data-name="other"]').click()`);
    await waitText("screen", "P1-OTHER-NEW-MARKER", "点击标签切到 other");
    check(await evalJs(`document.querySelector('#tabs .tab.sel').dataset.name === "other"`), "点击标签切换当前会话");
    await evalJs(`document.querySelector('#tabs .tab[data-name="worker"]').click()`);
    await waitText("screen", "P1-WORKER-OLD-MARKER", "点击标签切回 worker");
    await evalJs(`(() => { const el = document.querySelector('#tabs .tab[data-name="worker"]');
      el.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 160, clientY: 120})); })()`);
    const agentMenuInfo = await evalJs(`({vis: getComputedStyle(document.getElementById("agentMenu")).display,
      text: document.getElementById("agentMenu").innerText})`);
    check(agentMenuInfo.vis === "block" && agentMenuInfo.text.includes("改名"), "右键标签出现唯一“改名”菜单", JSON.stringify(agentMenuInfo));
    await evalJs(`document.querySelector("#agentMenu button").click()`);
    await sleep(100);
    const dia = await evalJs(`({open: document.getElementById("dLabel").open,
      val: document.getElementById("labelInput").value})`);
    check(dia.open && dia.val === "worker", "改名输入框预填当前显示名", JSON.stringify(dia));
    await evalJs(`document.getElementById("labelInput").dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}))`);
    await sleep(100);
    check(!(await evalJs(`document.getElementById("dLabel").open`)), "Esc 取消改名");
    // 从左侧会话行右键改名（共用菜单），回车保存
    await evalJs(`(() => { const el = document.querySelector('#sbProjects [data-agent="worker"]');
      el.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 80, clientY: 200})); })()`);
    await evalJs(`document.querySelector("#agentMenu button").click()`);
    await evalJs(`(() => { const e = document.getElementById("labelInput"); e.value = "甲方造价";
      e.dispatchEvent(new Event("input", {bubbles: true}));
      e.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true})); })()`);
    await waitJs(`!document.getElementById("dLabel").open`, "显示名保存关闭");
    await sleep(250);
    const renamed = await evalJs(`({tab: document.querySelector('#tabs .tab[data-name="worker"] .tabname').textContent,
      side: document.querySelector('#sbProjects [data-agent="worker"] .sbname').textContent,
      card: (document.querySelector("#board .card .o") || {}).textContent || "",
      title: document.querySelector("#ahead .t").textContent,
      aheadTitle: document.querySelector("#ahead .t").title})`);
    check(renamed.tab === "甲方造价" && renamed.side.includes("甲方造价") && renamed.card === "甲方造价" &&
      renamed.title === "甲方造价" && renamed.aheadTitle.includes("worker"),
      "改名立即同步标签/左栏/任务板/标题", JSON.stringify(renamed));
    // 重名提示但可保存；清空恢复底层名
    await evalJs(`(() => { const el = document.querySelector('#tabs .tab[data-name="worker"]');
      el.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 120, clientY: 100})); })()`);
    await evalJs(`document.querySelector("#agentMenu button").click()`);
    await evalJs(`(() => { const e = document.getElementById("labelInput"); e.value = "other";
      e.dispatchEvent(new Event("input", {bubbles: true})); })()`);
    const warnTxt = await evalJs(`document.getElementById("labelMsg").textContent`);
    check(warnTxt.includes("重名"), "重名就地提示", warnTxt);
    await evalJs(`document.getElementById("labelInput").dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}))`);
    await waitJs(`!document.getElementById("dLabel").open`, "重名仍保存");
    await sleep(250);
    check((await evalJs(`document.querySelector('#tabs .tab[data-name="worker"] .tabname').textContent`)) === "other",
      "重名返回 warn 但保存成功");
    await evalJs(`(() => { const el = document.querySelector('#tabs .tab[data-name="worker"]');
      el.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 120, clientY: 100})); })()`);
    await evalJs(`document.querySelector("#agentMenu button").click()`);
    await evalJs(`(() => { const e = document.getElementById("labelInput"); e.value = "";
      e.dispatchEvent(new Event("input", {bubbles: true}));
      e.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true})); })()`);
    await waitJs(`!document.getElementById("dLabel").open`, "清空恢复底层名");
    await sleep(250);
    check((await evalJs(`document.querySelector('#tabs .tab[data-name="worker"] .tabname').textContent`)) === "worker",
      "清空显示名恢复底层名");
    // 20 个中文字 + 窄屏横向滚动；不撑破布局
    await evalJs(`(() => { const el = document.querySelector('#tabs .tab[data-name="worker"]');
      el.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 120, clientY: 100})); })()`);
    await evalJs(`document.querySelector("#agentMenu button").click()`);
    await evalJs(`(() => { const e = document.getElementById("labelInput"); e.value = "一二三四五六七八九十一二三四五六七八九十";
      e.dispatchEvent(new Event("input", {bubbles: true}));
      e.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true})); })()`);
    await waitJs(`!document.getElementById("dLabel").open`, "20 字中文显示名保存");
    await sleep(250);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 520, height: 800, deviceScaleFactor: 1, mobile: false});
    await sleep(150);
    const narrow = await evalJs(`(() => { const t = document.getElementById("tabs");
      return {sw: t.scrollWidth, cw: t.clientWidth, body: document.body.scrollWidth,
        win: innerWidth, name: document.querySelector('#tabs .tab[data-name="worker"] .tabname').textContent,
        ell: getComputedStyle(document.querySelector('#tabs .tab[data-name="worker"] .tabname')).textOverflow}; })()`);
    check(narrow.name.length === 20 && narrow.sw > narrow.cw && narrow.body <= narrow.win + 2 && narrow.ell === "ellipsis",
      "长中文名窄屏横向滚动且不撑破布局", JSON.stringify(narrow));
    // XSS 注入向量：标签名按纯文本渲染，不能生成 img 或属性逃逸
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await sleep(100);
    const setWorkerLabel = async val => {
      await evalJs(`(() => { const el = document.querySelector('#tabs .tab[data-name="worker"]');
        el.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 120, clientY: 100})); })()`);
      await evalJs(`document.querySelector("#agentMenu button").click()`);
      await evalJs(`(() => { const e = document.getElementById("labelInput");
        e.value = ${JSON.stringify(val)}; e.dispatchEvent(new Event("input", {bubbles: true}));
        e.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true})); })()`);
      await waitJs(`!document.getElementById("dLabel").open`, "XSS 显示名保存关闭");
      await sleep(200);
    };
    await setWorkerLabel("<img src=x onerror>");
    const xssImg = await evalJs(`({imgs: document.querySelectorAll("#tabs img, #sbProjects img, #ahead img, #board img").length,
      tab: document.querySelector('#tabs .tab[data-name="worker"] .tabname').textContent,
      side: document.querySelector('#sbProjects [data-agent="worker"] .sbname').textContent,
      ahead: document.querySelector("#ahead .t").textContent,
      card: (document.querySelector("#board .card .o") || {}).textContent || ""})`);
    check(xssImg.imgs === 0 && xssImg.tab.includes("<img") && xssImg.side.includes("<img") &&
      xssImg.ahead.includes("<img") && xssImg.card.includes("<img"),
      "XSS img 向量按文本转义", JSON.stringify(xssImg));
    await setWorkerLabel('x"onmouseover=x');
    const xssAttr = await evalJs(`({tab: document.querySelector('#tabs .tab[data-name="worker"]').getAttribute("onmouseover"),
      side: document.querySelector('#sbProjects [data-agent="worker"]').getAttribute("onmouseover"),
      ahead: document.querySelector("#ahead .t").getAttribute("onmouseover"),
      card: document.querySelector("#board .card").getAttribute("onmouseover"),
      tabText: document.querySelector('#tabs .tab[data-name="worker"] .tabname').textContent})`);
    check(xssAttr.tab === null && xssAttr.side === null && xssAttr.ahead === null && xssAttr.card === null &&
      xssAttr.tabText.includes("onmouseover"), "XSS 属性逃逸向量被转义", JSON.stringify(xssAttr));

    // 10) 厂商额度集中栏：图标颜色、浮层内容、窄屏收起、空厂商隐藏
    await evalJs(`S.vendors = {
      claude: {state:"ok", tone:"ok", name:"Claude", windows:[
        {name:"5 小时", used_pct:30, resets_at:1000}, {name:"7 天", used_pct:50, resets_at:2000}],
        as_of: Math.floor(Date.now()/1000) - 180, source:"状态条", sessions:["worker"]},
      codex: {state:"warn", tone:"warn", name:"Codex / GPT", windows:[
        {name:"5h", used_pct:94, resets_at:"10:30 PM"}], as_of: Math.floor(Date.now()/1000), source:"底栏", sessions:["other"]},
      agy: {state:"unknown", tone:"unknown", name:"agy / Gemini", windows:[], reason:"查不到", as_of:null, source:"命令输出", sessions:["other"]},
      ollama: {state:"quota", tone:"danger", name:"Ollama", windows:[], balance:{available:true, remaining:0, currency:"USD"}, as_of:null, source:"余额接口", sessions:["worker"]}
    }; window.__vendors = S.vendors; renderVendorBar(S.vendors); true`);
    const vb = await evalJs(`(() => { S.vendors = window.__vendors; renderVendorBar(S.vendors); return {n: document.querySelectorAll("#vendorBar .vicon").length,
      ok: !!document.querySelector("#vendorBar .vt.ok"), warn: !!document.querySelector("#vendorBar .vt.warn"),
      danger: !!document.querySelector("#vendorBar .vt.danger"), unknown: !!document.querySelector("#vendorBar .vt.unknown"),
      more: getComputedStyle(document.querySelector("#vendorBar .vmore")).display}; })()`);
    check(vb.n === 4 && vb.ok && vb.warn && vb.danger && vb.unknown && vb.more === "none",
      "厂商栏显示在用厂商与颜色状态", JSON.stringify(vb));
    // 定时刷新会用假后端的空数据盖掉上面放的额度：每次检查都在同一步里先放回去再读
    const putVendors = `S.vendors = window.__vendors; renderVendorBar(S.vendors);`;
    const vpop = await evalJs(`(() => { ${putVendors} openVendorPop("claude"); return {text: document.getElementById("vendorPop").innerText,
      open: getComputedStyle(document.getElementById("vendorPop")).display !== "none"}; })()`);
    check(vpop.open && vpop.text.includes("Claude") && vpop.text.includes("剩余 70%") &&
      vpop.text.includes("状态条") && vpop.text.includes("分钟前") && vpop.text.includes("查不到"),
      "厂商额度浮层显示剩余/时间/来源", JSON.stringify(vpop));
    const vbarDom = await evalJs(`(() => { ${putVendors} openVendorPop("claude"); const fills = [...document.querySelectorAll("#vendorPop .vfill")].map(e => ({w: e.style.width, c: e.className}));
      return {fills, text: document.getElementById("vendorPop").textContent}; })()`);
    check(vbarDom.fills.some(x => x.w === "70%" && x.c.includes("ok")) &&
      vbarDom.fills.some(x => x.w === "50%" && x.c.includes("warn")) &&
      vbarDom.fills.some(x => x.w === "6%" && x.c.includes("danger")) &&
      vbarDom.text.includes("5 小时") && !vbarDom.text.includes("5h"),
      "额度条长度=剩余百分比并按剩余分色、5h 中文化", JSON.stringify(vbarDom));
    await cmd("Emulation.setDeviceMetricsOverride", {width: 800, height: 800, deviceScaleFactor: 1, mobile: false});
    await sleep(120);
    const vnarrow = await evalJs(`(() => { ${putVendors} return {icon: getComputedStyle(document.querySelector("#vendorBar .vicon")).display,
      more: getComputedStyle(document.querySelector("#vendorBar .vmore")).display,
      ws: getComputedStyle(document.querySelector("#vendorBar .vmore")).whiteSpace,
      flex: getComputedStyle(document.querySelector("#vendorBar .vmore")).flexGrow}; })()`);
    const vempty = await evalJs(`(() => { closeVendorPop(); S.vendors = {}; renderVendorBar(S.vendors);
      return getComputedStyle(document.getElementById("vendorBar")).display; })()`);
    check(vnarrow.icon === "none" && vnarrow.more !== "none" && vnarrow.ws === "nowrap" &&
      vnarrow.flex === "0" && vempty === "none",
      "窄屏收成额度按钮且空厂商隐藏", JSON.stringify({vnarrow, vempty}));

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
