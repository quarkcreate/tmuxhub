// 排队消息看得见、能取消（真浏览器 + 后端真实返回格式）。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const PROVIDERS = (() => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, "providers.json"), "utf8"));
  return Object.entries(cfg).filter(([, p]) => p && typeof p === "object" && p.kind)
    .map(([, p]) => Object.assign({}, p, {has_key: !p.needs_key}));
})();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-queued-"));
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

// ---------- 假 API（字段/文案与 ui.py 的 /api/queued、act=inbox_cancel 一致） ----------
let CHIEF = {project: "hq", boss: "boss", label: "", paused: false, running: true, default_paused: false, manual_paused: false};
const agent = (name, model, extra = {}) => Object.assign({
  name, kind: "codex", model, role: "", cwd: "/tmp/" + name, session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", boss: false, pending: "",
  summary_resumed: false, helper: false, model_error: "", queued: 0, switch_unconfirmed: false,
  switch_suspect: "", stopped: false, quota_recovering: false, provider: "codex", images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const A_W1 = agent("w1", "gpt-6.3-astra", {boss: true});
const A_W2 = agent("w2", "gpt-6.3-astra", {st: "busy", status_label: "正在干活"});
const A_WOFF = agent("w_off", "gpt-6.3-astra", {st: "off", status_label: "已退出"});
const A_P2 = agent("w3", "gpt-6.3-astra", {provider: "codex"});
const A_BOSS = Object.assign(agent("boss", "opus", {kind: "claude", provider: "claude", boss: true}));
const STATES = {
  p1: {project: "p1", agents: [A_W1, A_W2, A_WOFF], tasks: []},
  p2: {project: "p2", agents: [A_P2], tasks: []},
  hq: {project: "hq", agents: [A_BOSS], tasks: []}
};
const QUEUES = {
  "p1|w1": [
    {id: "q1abcdef1234", no: 1, from: "p2/w3", ts: "2026-12-23 10:00:00",
     text: "<b>第一行</b>\n第二行不该直接显示", status: "queued", status_label: "排队中",
     reason: "输入框里有你没发完的字，暂时没有自动发送"},
    {id: "q2send", no: 2, from: "p2/w3", ts: "2026-12-23 10:01:00",
     text: "这条稍后开始发送", status: "queued", status_label: "排队中", reason: ""}
  ],
  "p1|w2": [{id: "qw2", no: 1, from: "p2/w3", ts: "2026-12-23 10:02:00", text: "W2迟到消息", status: "queued", status_label: "排队中", reason: ""}],
  "p2|w3": [{id: "q3p2", no: 1, from: "p1/w1", ts: "2026-12-23 10:03:00", text: "项目二排队消息\n第二行", status: "queued", status_label: "排队中", reason: "出现确认框，等确认后再送"}],
  "hq|boss": [{id: "qh1", no: 1, from: "p2/w3", ts: "2026-12-23 10:04:00", text: "给大总管排队的第一条\n第二行", status: "queued", status_label: "排队中", reason: "出现确认框，等确认后再送"}]
};
const QREQS = [];
const QDELAY = {};
let CANCEL_DELAY = 0;
const CANCEL_LOG = [];
const ACTS = [];
function projectRow(name) {
  if (name === "p1") return {name: "p1", title: "alpha", workdir: "/tmp/p1", pending: 0, quota: 0, statuses: ["idle", "busy", "off"],
    boss: "w1", boss_label: "甲总管", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲", agents: []};
  return {name: "p2", title: "beta", workdir: "/tmp/p2", pending: 0, quota: 0, statuses: ["idle"],
    boss: "w3", boss_label: "乙总管", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲", agents: []};
}
function hqState() {
  const a = Object.assign({}, A_BOSS, {st: CHIEF.paused ? "off" : "idle", running: !CHIEF.paused, stopped: CHIEF.paused});
  return {project: "hq", agents: [a], tasks: [], log: [], running: true, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {}, chief: CHIEF,
    chief_hint: {show: false, dismissed: false}, user_unread: 0, watchdog: {enabled: true, stopped: false, fails: 0}};
}
function stateFor(pr) {
  if (pr === "hq") return hqState();
  const s = STATES[pr] || STATES.p1;
  return Object.assign({}, s, {tasks: [], log: [], running: true, deliverd: true, multi: true, storage_warning: "",
    usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {}, chief: CHIEF,
    chief_hint: {show: false, dismissed: false}, user_unread: 0, watchdog: {enabled: true, stopped: false, fails: 0}});
}
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1");
  const q = u.searchParams;
  const send = (obj, delay = 0) => setTimeout(() => {
    res.writeHead(200, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  }, delay);
  const body = () => new Promise(resolve => {
    const cs = []; req.on("data", d => cs.push(d));
    req.on("end", () => { try { resolve(JSON.parse(Buffer.concat(cs).toString())); } catch (e) { resolve({}); } });
  });
  if (u.pathname === "/") { res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"}); return res.end(HTML); }
  if (u.pathname === "/api/queued") {
    const project = q.get("project") || "hq", name = q.get("name") || "";
    QREQS.push({project, name});
    const key = `${project}|${name}`;
    const items = QUEUES[key] || [];
    const copy = items.map(x => Object.assign({}, x));
    return send({project, name, count: copy.length, items: copy}, QDELAY[key] || 0);
  }
  if (u.pathname === "/api/_qreqs") return send(QREQS);
  if (u.pathname === "/api/_qlog") return send(CANCEL_LOG);
  if (u.pathname === "/api/projects") {
    return send({multi: true, project: "hq", backup_ok: true, backup_dir: "", storage_warning: "", config: {},
      projects: [projectRow("p1"), projectRow("p2")], chief: CHIEF, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    return send({multi: true, project: q.get("project") || "hq", deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: [CHIEF.paused ? "off" : "idle"], agents: [],
        boss: "boss", boss_label: "", boss_stopped: CHIEF.paused, boss_running: !CHIEF.paused,
        boss_status: CHIEF.paused ? "off" : "idle", boss_status_label: CHIEF.paused ? "已退出" : "空闲"},
      projects: [projectRow("p1"), projectRow("p2")], archived: [], chief: CHIEF,
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") return send(stateFor(q.get("project") || "p1"));
  if (u.pathname === "/api/screen") return send({text: "RAW-" + (q.get("name") || ""), suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有会话记录"});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({items: [], recommend: ""});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/task_diff") return send({id: "", files: [], untracked: [], diff: ""});
  if (u.pathname === "/api/config") return send({config: {tmp_dir: "/tmp/hub-tmp", backup_dir: "/tmp/backup", backup_interval_min: 5,
    notify: true, notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: true, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/_acts") return send(ACTS);
  if (u.pathname === "/api/act") {
    body().then(async d => {
      ACTS.push(d);
      if (d.act === "inbox_cancel") {
        if (CANCEL_DELAY) await sleep(CANCEL_DELAY);
        const key = `${d.project || ""}|${d.name || ""}`;
        const list = QUEUES[key] || [];
        const it = list.find(x => String(x.id) === String(d.id));
        CANCEL_LOG.push({project: d.project, name: d.name, id: d.id});
        if (!it) return send({ok: false, msg: "出错：没有这条排队消息"});
        if (it.status === "sending") return send({ok: false, msg: "出错：消息正在发送，取消不了"});
        if (it.status === "sent_pending" || it.sent_ts) return send({ok: false, msg: "出错：消息已经发出、正在等对方确认，取消不了"});
        if (it.status !== "queued") return send({ok: false, msg: "出错：这条消息不在排队里，取消不了"});
        QUEUES[key] = list.filter(x => x !== it);
        return send({ok: true, msg: "已取消这条排队消息"});
      }
      if (d.act === "send") {
        const name = String(d.name || "");
        if (/FAILSEND/.test(String(d.text || ""))) return send({ok: true, msg: `没有会话 ${name}`});  // 后端真实行为：失败也是 ok:true
        if (name === "w2" && /^你好/.test(String(d.text || "")))  // 忙碌：发完仍在排队，/api/queued 里查得到
          (QUEUES["p1|w2"] = QUEUES["p1|w2"] || []).push({id: "25c4f510b2cb", no: 9, from: "p1/我", ts: "", text: d.text, status: "queued", status_label: "排队中", reason: ""});
        if (name === "w_off") return send({ok: true, msg: `${name}: 对方还没启动，消息已排队；在面板点[启动]或 hub -p p1 up ${name}。`});
        return send({ok: true, msg: `${name}: 已排队（25c4f510b2cb），对方空闲时送达`});
      }
      if (d.act === "chief_pause") {
        CHIEF = Object.assign({}, CHIEF, {paused: true, running: false, manual_paused: true});
        return send({ok: true, msg: "大总管已暂停（boss）"});
      }
      if (d.act === "chief_resume") {
        CHIEF = Object.assign({}, CHIEF, {paused: false, running: true});
        return send({ok: true, msg: "大总管已开启（boss）"});
      }
      send({ok: true, msg: ""});
    });
    return;
  }
  res.writeHead(404, {"Content-Type": "application/json"});
  res.end(JSON.stringify({error: "not found"}));
});

function chrome() {
  const userDir = fs.mkdtempSync(path.join(TMP, "chrome-"));
  const p = spawn(CHROME, [
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-background-networking", "--use-mock-keychain", "--password-store=basic",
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
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  const {ws, cmd, evalJs} = await cdp(ch.port);
  try {
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url});
    const waitJs = async (expr, desc, ms = 8000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(100);
      }
      throw new Error("等待超时：" + desc);
    };
    const qreqs = async () => (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_qreqs`)).json());
    const acts = async () => (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json());
    await waitJs(`Array.isArray(P) && P.length > 0 && document.querySelectorAll("#sbProjects [data-project]").length === 2`, "首页侧栏");
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll("#tabs .tab").length === 3 && document.querySelector("#tabs .tab.sel")`, "p1 会话");
    await sleep(300);
    await evalJs(`pick("w1")`);
    await waitJs(`document.querySelectorAll("#queuedBox .qitem").length === 2 && document.getElementById("queuedBox").style.display !== "none"`, "排队消息渲染");
    await sleep(200);

    // 1) 会话页：输入框上方排队列表（第一行、悬停全文、纯文本、无内部编号、原因）
    const c1 = await evalJs(`(() => {
      const box = document.getElementById("queuedBox"), inp = document.getElementById("inputrow"), items = [...box.querySelectorAll(".qitem")];
      const br = box.getBoundingClientRect(), ir = inp.getBoundingClientRect();
      const first = items[0], qt = first.querySelector(".qtext");
      const text = box.innerText;
      return {vis: getComputedStyle(box).display !== "none", above: br.bottom <= ir.top + 1, n: items.length,
        state: first.querySelector(".qstate").textContent, line: qt.textContent,
        title: qt.title, rawHasB: box.innerHTML.includes("<b>第一行"), reason: first.querySelector(".qreason").textContent,
        btn: first.querySelector(".qcancel").textContent, hasIdText: text.includes("q1abcdef1234") || text.includes("q2send"),
        hasNo: /^\\s*[12]\\b/.test(text.trim())};
    })()`);
    check(c1.vis && c1.above && c1.n === 2 && c1.state === "排队中" &&
      c1.line === "<b>第一行</b>" && !c1.line.includes("第二行") &&
      c1.title.includes("<b>第一行</b>") && c1.title.includes("第二行不该直接显示") &&
      !c1.rawHasB && c1.reason === "输入框里有你没发完的字，暂时没有自动发送" &&
      c1.btn === "取消" && !c1.hasIdText,
      "会话页输入框上方列出排队消息：只显示第一行、悬停 title 看全文、纯文本不解析 HTML、不显示内部编号、写明没送出去的原因、每条带“取消”",
      JSON.stringify(c1));

    // 2) 点取消时刚好开始发送/已发出待确认：如实说取消不了，在原处显示原因，不移除
    QUEUES["p1|w1"][1].status = "sending"; QUEUES["p1|w1"][1].status_label = "正在发送";
    await evalJs(`loadQueued(); true`); await sleep(250);
    const c2a = await evalJs(`(async () => {
      const box = document.getElementById("queuedBox");
      const item = [...box.querySelectorAll(".qitem")].find(x => x.dataset.id === "q2send");
      const before = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "inbox_cancel").length;
      item.querySelector(".qcancel").click();
      await new Promise(r => setTimeout(r, 250));
      const after = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "inbox_cancel").length;
      const now = [...box.querySelectorAll(".qitem")].find(x => x.dataset.id === "q2send");
      return {delta: after - before, still: !!now, err: now && now.querySelector(".qerr") ? now.querySelector(".qerr").textContent : "",
        btnDisabled: now && now.querySelector(".qcancel").disabled, btnText: now && now.querySelector(".qcancel").textContent};
    })()`);
    QUEUES["p1|w1"][1].status = "sent_pending"; QUEUES["p1|w1"][1].status_label = "已发出，等待送达";
    await evalJs(`loadQueued(); true`); await sleep(250);
    const c2b = await evalJs(`(async () => {
      const box = document.getElementById("queuedBox");
      const item = [...box.querySelectorAll(".qitem")].find(x => x.dataset.id === "q2send");
      item.querySelector(".qcancel").click();
      await new Promise(r => setTimeout(r, 250));
      const now = [...box.querySelectorAll(".qitem")].find(x => x.dataset.id === "q2send");
      return {still: !!now, err: now && now.querySelector(".qerr") ? now.querySelector(".qerr").textContent : "",
        state: now && now.querySelector(".qstate").textContent};
    })()`);
    QUEUES["p1|w1"][1].status = "queued"; QUEUES["p1|w1"][1].status_label = "排队中";
    await evalJs(`loadQueued(); true`); await sleep(250);
    check(c2a.delta === 1 && c2a.still && c2a.err === "消息正在发送，取消不了" && !c2a.btnDisabled && c2a.btnText === "取消" &&
      c2b.still && c2b.err.includes("已经发出") && c2b.err.includes("取消不了") && c2b.state === "已发出，等待送达",
      "点取消时刚好在发送/已发出等待送达：如实显示“消息正在发送，取消不了”/“已经发出…取消不了”，不移除、按钮恢复可点",
      JSON.stringify({c2a, c2b}));

    // 3) 取消成功（按钮先变灰防连点、成功后从列表消失）
    CANCEL_DELAY = 450;
    const c3 = await evalJs(`(async () => {
      const box = document.getElementById("queuedBox");
      const item = box.querySelector('.qitem[data-id="q1abcdef1234"]'), btn = item.querySelector(".qcancel");
      const acts = async () => (await (await fetch("/api/_acts")).json()).filter(a => a.act === "inbox_cancel");
      const before = (await acts()).length;
      btn.click();
      await new Promise(r => setTimeout(r, 60));
      const cur = box.querySelector('.qitem[data-id="q1abcdef1234"] .qcancel');
      const during = {disabled: cur.disabled, text: cur.textContent, opacity: getComputedStyle(cur).opacity,
        reqs: (await acts()).length - before};
      cur.click();   // 连点（按钮已禁用）不应再发
      // 回复要 450 毫秒；电脑忙时会更晚，等到这条消失为止（最多 5 秒）
      for (let i = 0; i < 100 && box.querySelector('.qitem[data-id="q1abcdef1234"]'); i++) await new Promise(r => setTimeout(r, 50));
      await new Promise(r => setTimeout(r, 100));
      const after = {
        ids: [...box.querySelectorAll(".qitem")].map(x => x.dataset.id),
        reqs: (await acts()).length - before,
        last: (await acts()).slice(-1)[0] || {}
      };
      return {during, after};
    })()`);
    CANCEL_DELAY = 0;
    check(c3.during.disabled && c3.during.text === "取消中…" && parseFloat(c3.during.opacity) < 1 && c3.during.reqs === 1 &&
      !c3.after.ids.includes("q1abcdef1234") && c3.after.ids.includes("q2send") && c3.after.reqs === 1 &&
      c3.after.last.act === "inbox_cancel" && c3.after.last.project === "p1" && c3.after.last.name === "w1" &&
      c3.after.last.id === "q1abcdef1234",
      "点取消后按钮先变灰“取消中…”防连点；成功后该条立即从列表消失，取消请求带正确的项目/会话/编号",
      JSON.stringify(c3));

    // 4) 换会话晚到的旧结果丢掉；后台不查；轮询不闪动、不碰输入与选区
    QDELAY["p1|w2"] = 450;
    const beforeSwitch = (await qreqs()).length;
    await evalJs(`pick("w2")`);
    await sleep(60);
    await evalJs(`pick("w1")`);
    await sleep(650);
    const c4a = await evalJs(`({text: document.getElementById("queuedBox").innerText,
      ids: [...document.querySelectorAll("#queuedBox .qitem")].map(x => x.dataset.id),
      input: document.getElementById("input").value})`);
    const reqsSwitch = (await qreqs()).slice(beforeSwitch);
    const hiddenReq = await evalJs(`(async () => {
      const inp = document.getElementById("input");
      inp.value = "打字中别动"; inp.focus(); inp.setSelectionRange(1, 3);
      window.__qnode = document.querySelector("#queuedBox .qitem");
      const desc = Object.getOwnPropertyDescriptor(Document.prototype, "visibilityState");
      Object.defineProperty(document, "visibilityState", {configurable: true, get: () => "hidden"});
      await new Promise(r => setTimeout(r, 400));  // 切到后台前已经发出的定时刷新先走完，再开始计数
      const before = (await (await fetch("/api/_qreqs")).json()).length;
      await refresh(); await loadQueued(); await new Promise(r => setTimeout(r, 150));
      delete document.visibilityState;
      const after = (await (await fetch("/api/_qreqs")).json()).length;
      await refresh(); await loadQueued(); await new Promise(r => setTimeout(r, 150));
      return {hiddenBefore: before, hiddenAfter: after,
        sameNode: document.querySelector("#queuedBox .qitem") === window.__qnode,
        input: inp.value, selStart: inp.selectionStart, selEnd: inp.selectionEnd,
        boxVis: getComputedStyle(document.getElementById("queuedBox")).display !== "none"};
    })()`);
    check(!c4a.text.includes("W2迟到消息") && c4a.ids.includes("q2send") &&
      reqsSwitch.some(r => r.name === "w2") && reqsSwitch.some(r => r.name === "w1") &&
      hiddenReq.hiddenAfter === hiddenReq.hiddenBefore &&
      hiddenReq.sameNode && hiddenReq.input === "打字中别动" && hiddenReq.selStart === 1 && hiddenReq.selEnd === 3 && hiddenReq.boxVis,
      "换会话时晚到的旧结果丢掉（只显示当前会话）；页面在后台不查 /api/queued；轮询内容没变不重画（节点不变）、不影响正在打的字和选区",
      JSON.stringify({c4a, reqsSwitch, hiddenReq}));

    // 5) 首页：发给大总管 / 暂停后发给选中的项目总管都有排队列表；换收件人晚到旧结果丢掉
    await evalJs(`location.hash = "#/"`);
    await waitJs(`document.querySelectorAll("#hqQueuedBox .qitem").length === 1 && document.getElementById("hqQueuedBox").style.display !== "none"`, "首页大总管排队列表");
    await sleep(150);
    const c5a = await evalJs(`(() => {
      const box = document.getElementById("hqQueuedBox"), row = document.getElementById("hqRow");
      const qt = box.querySelector(".qtext");
      return {vis: getComputedStyle(box).display !== "none", projectBoxHidden: getComputedStyle(document.getElementById("queuedBox")).display === "none",
        above: box.getBoundingClientRect().bottom <= row.getBoundingClientRect().top + 1,
        line: qt.textContent, title: qt.title, reason: box.querySelector(".qreason").textContent,
        ids: [...box.querySelectorAll(".qitem")].map(x => x.dataset.id)};
    })()`);
    const reqHq = (await qreqs()).some(r => r.project === "hq" && r.name === "boss");
    // 发给大总管（空闲）：底部提示是大白话“已发送”
    QUEUES["hq|boss"] = [{id: "qh2", no: 1, from: "p1/w1", ts: "2026-12-23 10:05:00", text: "再排一条", status: "queued", status_label: "排队中", reason: ""}];
    const hqToast = await evalJs(`(async () => {
      document.getElementById("hqInput").value = "给大总管";
      await hqSend(); await new Promise(r => setTimeout(r, 100));
      return {toast: document.getElementById("toast").textContent, input: document.getElementById("hqInput").value};
    })()`);
    // 暂停 → 默认发给 p1 总管；换到 p2 再快速换回 p1，p2 晚到结果不能覆盖
    await evalJs(`document.getElementById("chiefPauseBtn").click()`);
    await waitJs(`getComputedStyle(document.getElementById("chiefPausedBar")).display !== "none" && document.querySelectorAll("#hqQueuedBox .qitem").length === 1`, "暂停后显示项目总管排队列表");
    await waitJs(`[...document.querySelectorAll("#hqQueuedBox .qitem")].some(x => x.dataset.id === "q2send")`, "暂停后列表换成 p1 总管的");
    const c5b = await evalJs(`({sel: document.getElementById("chiefTo").value,
      ids: [...document.querySelectorAll("#hqQueuedBox .qitem")].map(x => x.dataset.id)})`);
    QDELAY["p2|w3"] = 450;
    // 等到列表变成要的样子再读（机器忙时固定等几百毫秒不够）；等不到就照实读，由下面的检查报错
    const c5c = await evalJs(`(async () => {
      const sel = document.getElementById("chiefTo");
      const has = async id => { for (let i = 0; i < 160; i++) {
        if ([...document.querySelectorAll("#hqQueuedBox .qitem")].some(x => x.dataset.id === id)) return;
        await new Promise(r => setTimeout(r, 50)); } };
      sel.value = "p2"; sel.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 60));
      sel.value = "p1"; sel.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 650));   // p2 的旧结果 450 毫秒后才到：先等它到，再看有没有盖掉 p1
      await has("q2send");
      const a = {ids: [...document.querySelectorAll("#hqQueuedBox .qitem")].map(x => x.dataset.id),
        text: document.getElementById("hqQueuedBox").innerText};
      sel.value = "p2"; sel.dispatchEvent(new Event("change"));
      await has("q3p2");
      const b = {ids: [...document.querySelectorAll("#hqQueuedBox .qitem")].map(x => x.dataset.id),
        text: document.getElementById("hqQueuedBox").innerText};
      sel.value = "p1"; sel.dispatchEvent(new Event("change"));
      await has("q2send");
      return {a, b};
    })()`);
    QDELAY["p2|w3"] = 0;
    const allReqs = await qreqs();
    check(c5a.vis && c5a.projectBoxHidden && c5a.above && c5a.line === "给大总管排队的第一条" &&
      c5a.title.includes("第二行") && c5a.reason.includes("出现确认框") && c5a.ids.join(",") === "qh1" &&
      reqHq && hqToast.toast === "已送达" && !hqToast.toast.includes("排队") && hqToast.input === "" &&
      c5b.sel === "p1" && c5b.ids.includes("q2send") &&
      !c5c.a.ids.includes("q3p2") && !c5c.a.text.includes("项目二排队消息") && c5c.a.ids.includes("q2send") &&
      c5c.b.ids.join(",") === "q3p2" && c5c.b.text.includes("项目二排队消息") &&
      allReqs.some(r => r.project === "p1" && r.name === "w1") && allReqs.some(r => r.project === "p2" && r.name === "w3"),
      "首页排队列表：未暂停按大总管、暂停后按选中项目总管（只查当前收件人），换收件人晚到的旧结果丢掉；发给大总管成功提示“已送达”",
      JSON.stringify({c5a, hqToast, c5b, c5c}));

    // 6) 排队很多 @900px：列表限高自己滚动，输入框始终可见（首页 + 会话页）
    const many = Array.from({length: 24}, (_, i) => ({id: "qm" + i, no: i + 1, from: "p2/w3", ts: "2026-12-23 10:10:00",
      text: "第 " + (i + 1) + " 条排队消息", status: "queued", status_label: "排队中", reason: i === 0 ? "出现确认框，等确认后再送" : ""}));
    QUEUES["p1|w1"] = many;
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 760, deviceScaleFactor: 1, mobile: false});
    await sleep(200);
    await evalJs(`loadQueued(); true`); await sleep(250);
    const c6a = await evalJs(`(() => {
      const box = document.getElementById("hqQueuedBox"), inp = document.getElementById("hqInput"), btn = document.getElementById("hqSendBtn");
      const ir = inp.getBoundingClientRect(), br = btn.getBoundingClientRect();
      return {n: box.querySelectorAll(".qitem").length, maxH: parseFloat(getComputedStyle(box).maxHeight),
        clientH: box.clientHeight, scrollH: box.scrollHeight,
        inVis: ir.top >= 0 && ir.bottom <= innerHeight && ir.height > 0,
        btnVis: br.top >= 0 && br.bottom <= innerHeight && br.width > 0};
    })()`);
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll("#queuedBox .qitem").length === 24`, "项目页 24 条排队");
    await sleep(200);
    await evalJs(`pick("w1")`);
    await waitJs(`document.querySelectorAll("#queuedBox .qitem").length === 24 && document.querySelector("#input").getBoundingClientRect().height > 0`, "项目页排队");
    const c6b = await evalJs(`(() => {
      const box = document.getElementById("queuedBox"), inp = document.getElementById("input"), btn = document.getElementById("inputSendBtn");
      const ir = inp.getBoundingClientRect(), br = btn.getBoundingClientRect();
      return {n: box.querySelectorAll(".qitem").length, maxH: parseFloat(getComputedStyle(box).maxHeight),
        clientH: box.clientHeight, scrollH: box.scrollHeight,
        inVis: ir.top >= 0 && ir.bottom <= innerHeight && ir.height > 0,
        btnVis: br.top >= 0 && br.bottom <= innerHeight && br.width > 0};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await sleep(150);
    check(c6a.n === 24 && c6a.maxH <= 120 && c6a.clientH <= 120 && c6a.scrollH > c6a.clientH && c6a.inVis && c6a.btnVis &&
      c6b.n === 24 && c6b.maxH <= 120 && c6b.clientH <= 120 && c6b.scrollH > c6b.clientH && c6b.inVis && c6b.btnVis,
      "排队很多（24 条）@900px：首页和会话页列表限高 120px 自己滚动，输入框与发送按钮始终看得见",
      JSON.stringify({c6a, c6b}));

    // 7) 发送后底部提示大白话：空闲不说排队、不带内部编号；忙时/没启动说清楚
    const c7 = await evalJs(`(async () => {
      const toastEl = document.getElementById("toast");
      const sendTo = async name => {
        pick(name); await new Promise(r => setTimeout(r, 250));
        document.getElementById("input").value = "你好 " + name;
        await send(); await new Promise(r => setTimeout(r, 120));
        return toastEl.textContent;
      };
      const idle = await sendTo("w1");
      const busy = await sendTo("w2");
      const off = await sendTo("w_off");
      return {idle, busy, off};
    })()`);
    check(c7.idle === "已送达" &&
      c7.busy.includes("排队") && !c7.busy.includes("25c4f510") && !c7.busy.includes("w2:") &&
      c7.off === "对方还没启动，消息已排队，启动后会送达" &&
      !c7.off.includes("hub") && !c7.off.includes("25c4f510"),
      "发送后底部提示：空闲会话只说“已送达”不说排队；忙碌说排队但无内部编号；没启动说清楚且无命令提示",
      JSON.stringify(c7));

    // 8) 发送失败（200 + ok:true + 失败文字）：不说已发送，原文放回输入框
    const c8 = await evalJs(`(async () => {
      pick("w1"); await new Promise(r => setTimeout(r, 250));
      const inp = document.getElementById("input");
      inp.value = "FAILSEND 重要内容";
      await send();
      const out = {toast: document.getElementById("toast").textContent, val: inp.value};
      inp.value = "";
      return out;
    })()`);
    check(c8.val === "FAILSEND 重要内容" && c8.toast.includes("失败") && c8.toast.includes("没有会话") && !c8.toast.includes("已发送"),
      "发送失败时不说“已发送”，写明原因，原文放回输入框", JSON.stringify(c8));

    // 10) 首页大总管停在确认框、横幅占满高度时，排队框仍看得见、点得到，并写明原因
    const c10 = await evalJs(`(async () => {
      const keep = {HOME_VIEW, st: HQ_STATE, items: QUEUED.items}, realRefresh = refreshHome, realLoad = loadQueued;
      location.hash = "#/"; for (let i = 0; i < 60 && !HOME_VIEW; i++) await new Promise(r => setTimeout(r, 50));
      refreshHome = async () => {}; loadQueued = async () => {};
      await new Promise(r => setTimeout(r, 400));
      const ban = document.getElementById("hqBanner"), pad = document.createElement("div");
      pad.style.cssText = "height:900px;flex:none"; ban.style.display = "block"; ban.after(pad);
      const boss = ((HQ_STATE && HQ_STATE.agents) || []).find(x => x.boss); const oldSt = boss && boss.st; if (boss) boss.st = "ask";
      queuedTargetChanged(); QUEUED.html = ""; QUEUED.items = [{id: "k1", text: "等确认", status: "queued", status_label: "排队中"}, {id: "k2", text: "第二条", status: "queued", status_label: "排队中"}];
      const paused = chiefPaused(); renderQueued();
      const box = document.getElementById("hqQueuedBox"), btn = box.querySelector(".qcancel"); btn.scrollIntoView({block: "center"});
      const r = btn.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      const out = {h: box.getBoundingClientRect().height, hit: hit === btn, text: box.textContent, paused, boss: !!boss};
      pad.remove(); if (boss) boss.st = oldSt; refreshHome = realRefresh; loadQueued = realLoad; QUEUED.items = []; renderQueued();
      return out;
    })()`);
    check(c10.h > 40 && c10.hit && (c10.paused || c10.text.includes("确认框")), "首页内容很高时排队框不被压没、取消点得到，并写明在等确认框", JSON.stringify(c10));

    // 9) 同一个会话在会话页和首页之间直接切换：两边都要显示排队列表
    const c9 = await evalJs(`(async () => {
      const keep = {HOME_VIEW, CUR_PROJECT, sel, q: QUEUED};
      const t = homeQueuedTarget();
      const vis = id => document.getElementById(id).style.display !== "none" && document.getElementById(id).children.length;
      const item = [{id: "same1", text: "同一条", status: "queued", status_label: "排队中"}];
      HOME_VIEW = false; CUR_PROJECT = t.project; sel = t.name;
      queuedTargetChanged(); QUEUED.items = item; renderQueued();
      const inProject = vis("queuedBox");
      HOME_VIEW = true;
      queuedTargetChanged(); QUEUED.items = item; renderQueued();
      const out = {inProject, inHome: vis("hqQueuedBox"), old: vis("queuedBox")};
      HOME_VIEW = keep.HOME_VIEW; CUR_PROJECT = keep.CUR_PROJECT; sel = keep.sel;
      queuedTargetChanged();
      return out;
    })()`);
    check(c9.inProject === 1 && c9.inHome === 1 && !c9.old, "同一会话在会话页和首页间切换，排队列表两边都显示", JSON.stringify(c9));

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
