// 1.1.18 候选版修复验收（真浏览器 + 后端真实返回格式）：
// 1 向导 setup 结构化结果/部分成功重试；2 侧栏项目名不被额度标签挤没；3 按键条按确认框记忆；
// 4 新建会话/向导保存 Key 失败停下；5 向导报错 Key 脱敏。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const PROVIDERS = (() => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, "providers.json"), "utf8"));
  return Object.entries(cfg).filter(([, p]) => p && typeof p === "object" && p.kind)
    .map(([, p]) => Object.assign({}, p, {has_key: p.id === "claude" ? true : !p.needs_key}));
})();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-185-"));
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

let ASK_TEXT = "Do you want to proceed?\n❯ 1. Yes\n  2. No";
const agent = (name, model) => ({
  name, kind: "codex", model, role: "", cwd: "/tmp/" + name, session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", boss: false, pending: "",
  summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false,
  quota_recovering: false, provider: "codex", images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
});
const chatAgent = (name, model) => Object.assign(agent(name, model), {kind: "claude", provider: "claude"});
const A_ASKER = Object.assign(chatAgent("asker", "opus"), {st: "ask", ask_text: ASK_TEXT});
const A_IDLE = Object.assign(chatAgent("idle1", "opus"), {st: "idle", cwd: "/tmp/idle1"});
const A_P2 = Object.assign(agent("w2", "gpt-6.3-astra"), {st: "idle"});
const A_HQ = Object.assign(chatAgent("boss", "opus"), {boss: true, st: "idle"});
const STATES = {
  p1: {project: "p1", agents: [A_ASKER, A_IDLE], tasks: []},
  p2: {project: "p2", agents: [A_P2], tasks: []},
  hq: {project: "hq", agents: [A_HQ], tasks: []}
};
const EXISTING = new Set(["q1"]);
const TEAM_CLAUDE = {id: "t1", name: "T1", desc: "", members: [
  {name: "q1", provider: "claude", model: "opus", role: "", boss: true},
  {name: "newone", provider: "claude", model: "opus", role: ""}
]};
const TEAM_DS = {id: "t2", name: "T2", desc: "", members: [
  {name: "ds1", provider: "deepseek", model: "deepseek-chat", role: "", boss: true}
]};
let TEAMS = [];
let ECHO_KEY = "";
let QUICK_KEYED = false, LAST_KEY = "";
const PROJ_COUNTS = {};
const ACTS = [];
function sidebarProject(name) {
  const resetAt = Math.floor(Date.now() / 1000) + 3600;
  if (name === "p1") return {name: "p1", title: "alpha", workdir: "/tmp/p1", pending: 0, quota: 1,
    quota_sessions: [{name: "q1", reset_at: resetAt}], statuses: ["ask", "idle"], agents: [A_ASKER, A_IDLE]};
  return {name: "p2", title: "很长很长的中文项目名称测试", workdir: "/tmp/p2", pending: 0, quota: 1,
    quota_sessions: [{name: "q2", reset_at: resetAt}], statuses: ["idle"], agents: [A_P2]};
}
function stateFor(pr) {
  // 向导会启动后核对新建项目的总管是否真在运行：给新建项目返回真实形状的 boss（运行中空闲）
  const s = STATES[pr] || (pr !== "p1" ? {project: pr, agents: [Object.assign(chatAgent("boss", "opus"), {boss: true, st: "idle", status_label: "空闲，等你派活"})]} : STATES.p1);
  return Object.assign({}, s, {tasks: [], log: [], running: true, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}});
}
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1");
  const q = u.searchParams;
  const send = (obj, code = 200) => {
    res.writeHead(code, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  };
  const body = () => new Promise(resolve => {
    const cs = []; req.on("data", d => cs.push(d));
    req.on("end", () => { try { resolve(JSON.parse(Buffer.concat(cs).toString())); } catch (e) { resolve({}); } });
  });
  if (u.pathname === "/") { res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"}); return res.end(HTML); }
  if (u.pathname === "/api/projects") {
    return send({multi: true, project: "p1", backup_ok: true, backup_dir: "", storage_warning: "", config: {},
      projects: [{name: "p1", title: "alpha", status: "active", workdir: "/tmp/p1", boss: "asker", quota: 1},
        {name: "p2", title: "很长很长的中文项目名称测试", status: "active", workdir: "/tmp/p2", boss: "w2", quota: 1}]});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "p1";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: []},
      projects: [sidebarProject("p1"), sidebarProject("p2")],
      archived: []});
  }
  if (u.pathname === "/api/state") return send(stateFor(q.get("project") || "p1"));
  if (u.pathname === "/api/screen") {
    const name = q.get("name") || "";
    const text = name === "asker" ? ASK_TEXT : `RAW-${name}`;
    return send({text, suggest: ""});
  }
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有会话记录"});
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/providers") return send(PROVIDERS.map(p => p.id === "deepseek" ? Object.assign({}, p, {has_key: QUICK_KEYED}) : p));
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/teams") return send(TEAMS);
  if (u.pathname === "/api/quickconnect") return send({items: [
    {id: "claude", name: "Claude", kind: "account", installed: true, logged_in: true, has_key: false, available: true, note: "已登录，可直接用"},
    {id: "deepseek", name: "DeepSeek", kind: "api", has_key: QUICK_KEYED, available: QUICK_KEYED, note: QUICK_KEYED ? "已配置 key" : "粘贴 API Key 接入"},
  ], recommend: "claude"});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/config") return send({config: {tmp_dir: "/tmp/hub-tmp", backup_dir: "/tmp/backup", backup_interval_min: 5,
    notify: true, notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: true, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/_acts") return send(ACTS);
  if (u.pathname === "/api/act") {
    body().then(d => {
      ACTS.push(d);
      if (d.act === "setkey") {
        const k = String(d.key || "");
        if (/bad-185/.test(k)) return send({ok: true, msg: "保存失败：模拟钥匙串不可用（" + k + "）"});  // HTTP 200 + ok:true + 失败文字
        if (/wiz-185/.test(k)) return send({ok: true, msg: "保存失败：钥匙串拒绝 " + k});
        LAST_KEY = k; if (!/ptestfail/.test(k)) QUICK_KEYED = true;
        return send({ok: true, msg: "已保存 " + d.id + " 的 key 到钥匙串"});
      }
      if (d.act === "ptest") return send({ok: true, msg: /ok-185/.test(LAST_KEY) ? "连接正常" : ("测试连接失败：密钥 " + LAST_KEY + " 鉴权失败（401）")});
      if (d.act === "project_new") {
        const nm = String(d.name || "");
        if (nm === "dupwiz") return send({ok: true, msg: "项目 dupwiz 已存在"});  // 真实后端：失败也是 HTTP 200 + ok:true + 文字
        if (nm === "partwiz") return send({ok: true, msg: "boss: 模拟：总管登记失败\n项目 partwiz 已创建：/mock/projects/partwiz（工作目录 " + d.workdir + "）"});
        PROJ_COUNTS[nm] = PROJ_COUNTS[nm] || {new: 0, up: 0};
        PROJ_COUNTS[nm].new++;
        return send({ok: true, msg: "已登记 boss（" + (d.boss_provider || "claude") + " / " + (d.boss_model || "默认") + "）。hub up boss 启动\n项目 " + nm + " 已创建：/mock/projects/" + nm + "（工作目录 " + d.workdir + "）"});
      }
      if (d.act === "up") {
        const nm = String(d.project || "");
        const c = PROJ_COUNTS[nm] = PROJ_COUNTS[nm] || {new: 0, up: 0};
        c.up++;
        if (nm === "boomproj" && c.up === 1) return send({ok: true, msg: "boss: 启动失败——找不到 claude 命令"});
        return send({ok: true, msg: "boss: 新建会话"});
      }
      if (d.act === "setup") {
        const created = [], failed = [], results = [];
        for (const m of (d.members || [])) {
          if (!m || m.skip) continue;
          const name = String(m.name || "").trim(), pid = String(m.provider || "");
          const fail = reason => { failed.push({name, reason}); results.push({name, ok: false, created: false, reason}); };
          if (!name || !pid) { fail("缺少名字或厂商"); continue; }
          if (ECHO_KEY) { fail("模拟失败：写入 " + ECHO_KEY + " 出错"); continue; }
          if (EXISTING.has(name)) { fail(name + " 已存在"); continue; }
          EXISTING.add(name); created.push(name);
          results.push({name, ok: true, created: true, reason: ""});
        }
        const not_started = created.filter(n => n.startsWith("boom")).map(name => ({name, reason: "找不到 claude 命令"}));
        const ok = failed.length === 0 && not_started.length === 0;
        return send({ok, msg: {ok, created, failed, results, not_started, started: created.length > 0 && !not_started.length}});
      }
      if (d.act === "add") return send({ok: true, msg: "已登记 " + d.name});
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
    await waitJs(`Array.isArray(P) && P.length > 0 && document.querySelectorAll("#sbProjects [data-project]").length === 2`, "首页侧栏");
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll("#sbProjects [data-agent]").length === 2 && document.querySelector("#tabs .tab")`, "p1 会话");
    await sleep(400);

    // 2) 侧栏项目名不被额度标签挤没（230px / 900px / 长中文名 / 深色）
    const lay1 = await evalJs(`(() => {
      const rowInfo = id => {
        const row = document.querySelector('#sbProjects [data-project="' + id + '"]');
        const nm = row.querySelector(".sbname"), tag = row.querySelector(".sbtag"), sh = tag && tag.querySelector(".st-short"), tm = tag && tag.querySelector(".st-time");
        const rr = row.getBoundingClientRect(), sr = document.getElementById("sidebar").getBoundingClientRect();
        const cs = tag ? getComputedStyle(tag) : null;
        return {name: nm.textContent, nameW: Math.round(nm.getBoundingClientRect().width),
          nameSW: nm.scrollWidth, nameCW: nm.clientWidth, nameRight: Math.round(nm.getBoundingClientRect().right),
          tagText: tag ? tag.textContent : "", tagTitle: tag ? tag.title : "", tagW: tag ? Math.round(tag.getBoundingClientRect().width) : 0,
          tagRight: tag ? Math.round(tag.getBoundingClientRect().right) : 0,
          shortW: sh ? Math.round(sh.getBoundingClientRect().width) : 0, timeW: tm ? Math.round(tm.getBoundingClientRect().width) : 0,
          timeSW: tm ? tm.scrollWidth : 0, timeCW: tm ? tm.clientWidth : 0,
          rowRight: Math.round(rr.right), sideRight: Math.round(sr.right), rowSW: row.scrollWidth, rowCW: row.clientWidth,
          tagColor: cs ? cs.color : "", tagBorder: cs ? cs.borderTopColor : ""};
      };
      return {win: innerWidth, p1: rowInfo("p1"), p2: rowInfo("p2")};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await sleep(250);
    const lay2 = await evalJs(`(() => {
      const rowInfo = id => {
        const row = document.querySelector('#sbProjects [data-project="' + id + '"]');
        const nm = row.querySelector(".sbname"), tag = row.querySelector(".sbtag"), tm = tag && tag.querySelector(".st-time");
        const rr = row.getBoundingClientRect(), sr = document.getElementById("sidebar").getBoundingClientRect();
        return {nameW: Math.round(nm.getBoundingClientRect().width), nameSW: nm.scrollWidth, nameCW: nm.clientWidth,
          tagW: tag ? Math.round(tag.getBoundingClientRect().width) : 0, tagRight: tag ? Math.round(tag.getBoundingClientRect().right) : 0,
          rowRight: Math.round(rr.right), sideRight: Math.round(sr.right), rowSW: row.scrollWidth, rowCW: row.clientWidth,
          timeW: tm ? Math.round(tm.getBoundingClientRect().width) : 0,
          timeSW: tm ? tm.scrollWidth : 0, timeCW: tm ? tm.clientWidth : 0};
      };
      return {win: innerWidth, p1: rowInfo("p1"), p2: rowInfo("p2")};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await sleep(200);
    const longParts = lay1.p2.tagText.includes("很长") || lay1.p2.tagText.includes("q2 额度用完");
    check(lay1.p1.name === "alpha" && lay1.p1.nameW >= 28 && lay1.p1.nameSW <= lay1.p1.nameCW + 1 &&
      lay1.p1.tagText.startsWith("q1 额度用完") && lay1.p1.tagText.includes("恢复") && lay1.p1.tagTitle === lay1.p1.tagText &&
      lay1.p1.tagRight <= lay1.p1.rowRight + 1 && lay1.p1.rowSW <= lay1.p1.rowCW + 1 &&
      lay1.p1.shortW > 0 && lay1.p1.timeCW < lay1.p1.timeSW &&
      lay1.p2.nameW >= 60 && lay1.p2.tagRight <= lay1.p2.rowRight + 1 && lay1.p2.rowSW <= lay1.p2.rowCW + 1 &&
      lay1.p2.nameW > lay1.p2.tagW &&
      lay2.p1.nameW >= 24 && lay2.p1.tagRight <= lay2.p1.rowRight + 1 && lay2.p1.rowSW <= lay2.p1.rowCW + 1 &&
      lay2.p2.nameW >= 50 && lay2.p2.tagRight <= lay2.p2.rowRight + 1 && lay2.p2.rowSW <= lay2.p2.rowCW + 1 &&
      longParts,
      "侧栏项目名不被额度标签挤没：230px/900px 下项目名始终可见，放不下先缩/隐藏恢复时间，标签 title 与行 title 保留完整内容；长中文名优先保项目名",
      JSON.stringify({lay1, lay2}));

    // 3) 按键条：按 项目|会话|这次确认框 记是否自动展开；切走切回同一确认框不再弹，新确认框才再展开
    const k1 = await evalJs(`(async () => {
      keysAskExpanded = {}; setKeysBar(false, false);
      pick("idle1"); await new Promise(r => setTimeout(r, 300));
      const btn = document.getElementById("keysBtn"), more = document.getElementById("keysMore");
      const idle0 = more.style.display;
      pick("asker"); await new Promise(r => setTimeout(r, 450));
      const firstAuto = more.style.display;
      btn.click();
      const closed = more.style.display;
      await new Promise(r => setTimeout(r, 2300));
      await drawScreen(); await new Promise(r => setTimeout(r, 120));
      const afterPoll = more.style.display;
      pick("idle1"); await new Promise(r => setTimeout(r, 300));
      pick("asker"); await new Promise(r => setTimeout(r, 450));
      const backSame = more.style.display;
      return {idle0, firstAuto, closed, afterPoll, backSame};
    })()`);
    // 同一个确认框，只是光标移到第 2 项、状态行变了 → 不再弹开
    ASK_TEXT = "Do you want to proceed?\n  1. Yes\n❯ 2. No\n  5h: 9% (resets 14:10)";
    A_ASKER.ask_text = ASK_TEXT;
    const kMove = await evalJs(`(async () => {
      await refresh(); await drawScreen(); await new Promise(r => setTimeout(r, 250));
      return document.getElementById("keysMore").style.display;
    })()`);
    check(kMove === "none", "按键条收起后，只移动确认框里的光标或状态行变化，不会再弹开", kMove);
    // 换成新的确认框（ask_text 变了）→ 再自动展开
    ASK_TEXT = "Allow running this command?\n❯ 1. Yes\n  2. No";
    A_ASKER.ask_text = ASK_TEXT;
    const k2 = await evalJs(`(async () => {
      await refresh(); await drawScreen(); await new Promise(r => setTimeout(r, 250));
      const more = document.getElementById("keysMore"), btn = document.getElementById("keysBtn");
      const newConf = more.style.display;
      btn.click();
      location.hash = "#/p/p2"; await new Promise(r => setTimeout(r, 500));
      location.hash = "#/p/p1"; await new Promise(r => setTimeout(r, 600));
      pick("asker"); await new Promise(r => setTimeout(r, 450));
      const backAfterProject = more.style.display;
      return {newConf, backAfterProject};
    })()`);
    check(k1.idle0 === "none" && k1.firstAuto === "inline-flex" && k1.closed === "none" &&
      k1.afterPoll === "none" && k1.backSame === "none" &&
      k2.newConf === "inline-flex" && k2.backAfterProject === "none",
      "按键条按 项目|会话|确认框 记忆：同一次确认手动收起/切走再切回/切项目再回来都不再弹开；换成新的确认框才再自动展开",
      JSON.stringify({k1, k2}));

    // 1) 向导（新流程：只建一个项目+总管，走 project_new）：重名、部分建成如实说，不关弹窗、不报成功
    //    重名 -> project_new 真实失败文字（HTTP 200 + ok:true）；部分建成 -> 真实输出带 "boss: <原因>" 行 + "项目 X 已创建"
    const w1 = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      const setWizName = v => { const el = document.getElementById("wizName"); el.value = v; el.dispatchEvent(new Event("input")); };
      await openWizard();  // 等厂商、快速接入检测都读完
      const toastEl = document.getElementById("toast"); toastEl.textContent = "";
      setWizName("dupwiz");
      const before = (await acts()).length;
      await startWizard();
      const a1 = (await acts()).slice(before);
      const dup = {open: document.getElementById("dWizard").open, err: document.getElementById("wizErr").textContent,
        toast: toastEl.textContent, up: a1.some(a => a.act === "up")};
      toastEl.textContent = "";
      setWizName("partwiz");
      const before2 = (await acts()).length;
      await startWizard();
      const a2 = (await acts()).slice(before2);
      const part = {open: document.getElementById("dWizard").open, err: document.getElementById("wizErr").textContent,
        toast: toastEl.textContent, up: a2.some(a => a.act === "up"), cmdHint: document.getElementById("dWizard").innerText.includes("hub attach")};
      document.getElementById("dWizard").close();
      return {dup, part};
    })()`);
    check(w1.dup.open && w1.dup.err.includes("dupwiz") && w1.dup.err.includes("已存在") && !w1.dup.up && !w1.dup.toast.includes("已建好") &&
      w1.part.open && w1.part.err.includes("partwiz") && w1.part.err.includes("已建好") && w1.part.err.includes("总管没建成") &&
      w1.part.err.includes("模拟：总管登记失败") && !w1.part.up && !w1.part.toast.includes("已建好") && !w1.part.cmdHint,
      "向导重名 / 部分建成如实说：项目已存在不清空不关弹窗、不启动总管；项目建好但总管没建成时写明已建好项目+失败原因，不报成功、不带命令行提示",
      JSON.stringify(w1));

    // 1b) 项目建好了但总管没启动起来：不能说“已建好”，弹窗不关；再点只重试启动，不重复建项目
    const w2 = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      await openWizard();
      const el = document.getElementById("wizName"); el.value = "boomproj"; el.dispatchEvent(new Event("input"));
      const toastEl = document.getElementById("toast"); toastEl.textContent = "";
      const before = (await acts()).length;
      await startWizard();
      const a1 = (await acts()).slice(before);
      const first = {open: document.getElementById("dWizard").open, err: document.getElementById("wizErr").textContent, toast: toastEl.textContent,
        newN: a1.filter(a => a.act === "project_new").length, upN: a1.filter(a => a.act === "up").length};
      toastEl.textContent = "";
      const before2 = (await acts()).length;
      await startWizard();
      const a2 = (await acts()).slice(before2);
      const second = {open: document.getElementById("dWizard").open, toast: toastEl.textContent,
        newN: a2.filter(a => a.act === "project_new").length, upN: a2.filter(a => a.act === "up").length};
      if (document.getElementById("dWizard").open) document.getElementById("dWizard").close();
      return {first, second};
    })()`);
    check(w2.first.open && w2.first.err.includes("boomproj") && w2.first.err.includes("已建好") &&
      w2.first.err.includes("没启动起来") && w2.first.err.includes("找不到 claude 命令") &&
      !w2.first.toast.includes("已建好") && !w2.first.toast.includes("已启动") && w2.first.newN === 1 && w2.first.upN === 1 &&
      !w2.second.open && w2.second.newN === 0 && w2.second.upN === 1 &&
      w2.second.toast.includes("已建好项目 boomproj") && w2.second.toast.includes("总管已启动"),
      "向导：项目建好但总管没启动起来时如实说、弹窗不关、不说已启动；再点只重试启动（不重复建项目）", JSON.stringify(w2));
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.querySelectorAll("#sbProjects [data-agent]").length === 2 && document.querySelector("#tabs .tab")`, "回 p1");

    // 4) 统一填 Key 入口：新建会话不再就地填 Key，保存 Key 只在快速接入。
    //    快速接入保存失败（后端 HTTP 200 + 失败文字，原因里带 Key）：停下不继续测试、原处写原因且用 redactKey 去掉 Key、输入框不清空
    const kk1 = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      await openQuick();
      const inp = document.querySelector('[data-keyid="deepseek"]');
      const qerr = document.querySelector('[data-qerr="deepseek"]');
      inp.value = "sk-bad-185";
      const before = (await acts()).length;
      await saveKeyInline("deepseek");
      const sent = (await acts()).slice(before);
      const curInp = document.querySelector('[data-keyid="deepseek"]');
      const out = {open: document.getElementById("dQuick").open, err: qerr ? qerr.textContent : "",
        acts: sent.map(a => a.act).join(","), val: curInp ? curInp.value : "GONE",
        raw: document.getElementById("dQuick").innerText.includes("sk-bad-185")};
      document.getElementById("dQuick").close();
      return out;
    })()`);
    check(kk1.open && kk1.err.includes("保存失败") && kk1.err.includes("***") && !kk1.err.includes("sk-bad-185") && !kk1.raw &&
      kk1.acts === "setkey" && kk1.val === "sk-bad-185",
      "快速接入保存 Key 失败（后端 200+失败文字）时停下：不继续测试、弹窗不关、原处显示原因且用 redactKey 去掉 Key、输入框不清空",
      JSON.stringify(kk1));

    // 4b) 快速接入“测试并保存”：连接测试失败也停下、原处写原因并脱敏、Key 不清空
    const kk2 = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      await openQuick();
      const inp = document.querySelector('[data-keyid="deepseek"]');
      const qerr = document.querySelector('[data-qerr="deepseek"]');
      inp.value = "sk-ptestfail-185";
      const before = (await acts()).length;
      await saveKeyInline("deepseek");
      const sent = (await acts()).slice(before);
      const curInp = document.querySelector('[data-keyid="deepseek"]');
      const out = {open: document.getElementById("dQuick").open, err: qerr ? qerr.textContent : "",
        acts: sent.map(a => a.act).join(","), val: curInp ? curInp.value : "GONE",
        raw: document.getElementById("dQuick").innerText.includes("sk-ptestfail-185")};
      document.getElementById("dQuick").close();
      return out;
    })()`);
    check(kk2.open && kk2.acts === "setkey,ptest" && kk2.err.includes("测试连接失败") && kk2.err.includes("***") &&
      !kk2.err.includes("sk-ptestfail-185") && !kk2.raw && kk2.val === "sk-ptestfail-185",
      "快速接入测试连接失败：原处显示原因并用 redactKey 去掉 Key、输入框不清空", JSON.stringify(kk2));

    // 4c) 快速接入保存成功：继续测试并刷新列表（该厂商变成可用）
    const kk3 = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      await openQuick();
      const inp = document.querySelector('[data-keyid="deepseek"]');
      inp.value = "sk-ok-185";
      const before = (await acts()).length;
      await saveKeyInline("deepseek");
      for (let i = 0; i < 150 && !document.getElementById("qList").innerText.includes("用它建配置助手"); i++) await new Promise(r => setTimeout(r, 30));
      const sent = (await acts()).slice(before);
      const out = {open: document.getElementById("dQuick").open, acts: sent.map(a => a.act).join(","),
        stillPaste: !!document.querySelector('[data-keyid="deepseek"]'),
        text: document.getElementById("qList").innerText};
      document.getElementById("dQuick").close();
      return out;
    })()`);
    check(kk3.open && kk3.acts === "setkey,ptest" && !kk3.stillPaste && kk3.text.includes("用它建配置助手"),
      "快速接入保存成功：setkey→ptest 后刷新列表，可用厂商变为“用它建配置助手”", JSON.stringify(kk3));

    // 5) C3：新建会话选到没配 Key 的厂商不再出现就地 Key 输入框，只给一行说明+“去快速接入”，点创建停下不发 add
    const kk4 = await evalJs(`(async () => {
      await openAgent();
      const ap = document.getElementById("aProvider");
      ap.value = "kimi"; ap.dispatchEvent(new Event("change"));
      const guide = {keyRow: getComputedStyle(document.getElementById("keyRow")).display,
        goBtn: !!document.getElementById("aGoQuickBtn"), hasKeyInput: !!document.getElementById("aKey"),
        text: document.getElementById("aKeyGo").textContent};
      document.getElementById("aName").value = "needkey";
      const before = (await (await fetch("/api/_acts")).json()).length;
      await addAgent();
      const sent = (await (await fetch("/api/_acts")).json()).slice(before);
      const out = {open: document.getElementById("dAgent").open, guide, err: document.getElementById("aKeyErr").textContent,
        addSent: sent.some(a => a.act === "add")};
      if (out.open) document.getElementById("dAgent").close();
      return out;
    })()`);
    check(kk4.open && kk4.guide.keyRow === "block" && kk4.guide.goBtn && !kk4.guide.hasKeyInput &&
      kk4.guide.text.includes("快速接入") && kk4.err.includes("API Key") && kk4.err.includes("快速接入") && !kk4.addSent,
      "C3：新建会话选到没配 Key 的厂商时只显示一行说明+“去快速接入”（没有就地 Key 输入），点创建停下不发 add",
      JSON.stringify(kk4));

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
