// 首页布局：大总管开着时，首页有确认框/原始屏幕，发送框始终在屏幕内；待确认区限高自己滚。
// 假 API，不启动真 codex/agy；截图 900x640 项目弹框、1400x900 大总管弹框与原始屏幕打开。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const CODEX = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_codex.txt"), "utf8").trimEnd();
const TRUST = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_trust.txt"), "utf8").trimEnd();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-241-"));
const SHOTS = path.join(SAFE_BASE, "ui-241", "out", "shots");
fs.mkdirSync(SHOTS, {recursive: true});
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}
const PROVIDERS = (() => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, "providers.json"), "utf8"));
  return Object.entries(cfg).filter(([, p]) => p && typeof p === "object" && p.kind)
    .map(([, p]) => Object.assign({}, p, {has_key: p.id === "claude" ? true : !p.needs_key}));
})();
const baseAgent = (name, extra = {}) => Object.assign({
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/tmp/p1", session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", ask_raw_sig: "",
  boss: false, pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false, running: true,
  started: true, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const MOCK = {hqAsk: false, p1Asks: true, acts: [], raw: {}};
const RAW_TEXT = "HOME RAW <b>escaped</b>\n" + Array.from({length: 70}, (_, i) => `raw line ${i}`).join("\n") + "\n" + TRUST;
function agentsFor(pr) {
  if (pr === "hq") {
    return [baseAgent("boss", {boss: true, cwd: "/tmp/hq", kind: "codex",
      st: MOCK.hqAsk ? "ask" : "idle", status_label: MOCK.hqAsk ? "等你确认" : "空闲，等你派活",
      ask_text: MOCK.hqAsk ? CODEX : "", ask_choice: MOCK.hqAsk ? "unknown_top" : "",
      ask_sig: MOCK.hqAsk ? "hq-sig" : "", ask_raw_sig: MOCK.hqAsk ? "hq-raw" : ""})];
  }
  if (pr === "p1") {
    if (!MOCK.p1Asks) return [baseAgent("idle1", {kind: "claude"})];
    return [
      baseAgent("cx", {kind: "codex", st: "ask", status_label: "等你确认", ask_text: CODEX, ask_choice: "unknown_top", ask_sig: "cx-sig", ask_raw_sig: "cx-raw"}),
      baseAgent("ag", {kind: "agy", st: "ask", status_label: "等你确认", ask_text: TRUST, ask_choice: "unknown_top", ask_sig: "ag-sig", ask_raw_sig: "ag-raw"}),
      baseAgent("cl", {kind: "claude", st: "ask", status_label: "等你确认", ask_text: "unknown title", ask_choice: "unknown_top", ask_sig: "cl-sig"}),
      baseAgent("ol", {kind: "ollama", st: "ask", status_label: "等你确认", ask_text: "unknown title", ask_choice: "unknown_top", ask_sig: "ol-sig"}),
    ];
  }
  return [];
}
function projectRows() {
  return [{name: "p1", title: "项目一", status: "active", boss: "", workdir: "/tmp/p1", quota: 0},
    {name: "p2", title: "项目二", status: "active", boss: "", workdir: "/tmp/p2", quota: 0}];
}
function stateFor(pr) {
  return {project: pr, agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    version: "1.1.21", iterm_hint: {available: true, session: true, attached: true, show: false},
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "boss", running: false}};
}
function sidebarRow(p, cur) {
  const ags = p.name === cur ? agentsFor(p.name) : [];
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0,
    statuses: ags.map(a => a.st), agents: ags, boss: p.boss || "", boss_label: "", boss_stopped: false,
    boss_running: true, boss_status: "idle", boss_status_label: "空闲"};
}
function pendingItems() {
  const out = [];
  for (const pr of ["p1"]) for (const a of agentsFor(pr)) {  // 大总管有待确认卡片时横幅会收起，这里单独验大总管横幅
    if (a.st !== "ask") continue;
    out.push({project: pr, name: a.name, kind: a.kind, label: "", ask_text: a.ask_text,
      ask_choice: a.ask_choice, ask_sig: a.ask_sig, ask_raw_sig: a.ask_raw_sig || "",
      action: "ask_user", reason: "没认出确认框的标题", risk: "medium"});
  }
  return out;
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
    return send({multi: true, project: "hq", projects: projectRows(), version: "1.1.21", backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: {paused: false, boss: "boss", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: agentsFor("hq"),
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"},
      projects: projectRows().map(p => sidebarRow(p, cur)), archived: [],
      chief: {paused: false, boss: "boss", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || (q.get("name") === "boss" ? "hq" : "p1");
    return send(stateFor(pr));
  }
  if (u.pathname === "/api/screen") return send({text: "", suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有找到该会话的 transcript", started: false});
  if (u.pathname === "/api/pending") return send({items: pendingItems()});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({recommend: "claude", items: []});
  if (u.pathname === "/api/config") return send({config: {
    tmp_dir: "/tmp/hub-tmp", backup_dir: "/tmp/backup", backup_interval_min: 7, notify: true,
    notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: false, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, version: "1.1.21", backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/raw_ask") {
    const pr = q.get("project") || "hq", nm = q.get("name") || "";
    const sig = (agentsFor(pr).find(a => a.name === nm) || {}).ask_raw_sig || "raw";
    return send({ok: true, text: RAW_TEXT, lines: RAW_TEXT.split("\n").length, earlier_missing: false, sig, can_allow: true, reason: ""});
  }
  if (u.pathname === "/api/act") {
    body().then(d => { MOCK.acts.push(d); return send({ok: true, msg: ""}); });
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
  const shot = async (name) => {
    const r = await cmd("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(SHOTS, name), Buffer.from(r.result.data, "base64"));
  };
  return {ws, cmd, evalJs, shot};
}
async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  const {ws, cmd, evalJs, shot} = await cdp(ch.port);
  try {
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 640, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url});
    const waitJs = async (expr, desc, ms = 10000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(80);
      }
      let dbg = null;
      try { dbg = await evalJs(`({hash: location.hash, errs: window.__browserErrors || [], body: document.body ? document.body.innerText.slice(0, 300) : ""})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " [" + JSON.stringify(dbg) + "]");
    };
    await waitJs(`HOME_VIEW === true && document.querySelectorAll("#pendingBox .pendcard").length >= 4 && !!document.getElementById("hqRow")`, "首页待确认就绪");
    const measure = async () => evalJs(`(() => {
      const rr = el => { if (!el) return null; const b = el.getBoundingClientRect(); return {t: b.top, b: b.bottom, l: b.left, r: b.right, w: b.width, h: b.height}; };
      const row = document.getElementById("hqRow"), inp = document.getElementById("hqInput"), btn = document.getElementById("hqSendBtn");
      const pend = document.getElementById("pendingBox"), ban = document.getElementById("hqBanner"), sc = document.getElementById("homeScroll");
      const rowR = rr(row), inpR = rr(inp), btnR = rr(btn), pR = rr(pend), bR = rr(ban);
      const mid = btn ? document.elementFromPoint(btnR.l + btnR.w / 2, btnR.t + btnR.h / 2) : null;
      const cs = e => e ? getComputedStyle(e) : {};
      return {win: innerWidth, h: innerHeight, row: rowR, input: inpR, btn: btnR,
        inputVisible: !!(inpR && inpR.t >= 0 && inpR.b <= innerHeight + 1),
        btnVisible: !!(btnR && btnR.t >= 0 && btnR.b <= innerHeight + 1 && mid && (mid === btn || btn.contains(mid))),
        rowVisible: !!(rowR && rowR.t >= 0 && rowR.b <= innerHeight + 1),
        actions: (() => { const c = document.querySelector("#hqBanner button") && !document.querySelector("#pendingBox .pendcard") ? document.getElementById("hqBanner") : document.querySelector("#pendingBox .pendcard");
          const row = document.getElementById("hqRow").getBoundingClientRect();
          return c ? [...c.querySelectorAll("button")].map(b => { const r = b.getBoundingClientRect(), m = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
            return {t: b.textContent.trim(), seen: r.top >= 0 && r.bottom <= row.top + 1 && (m === b || b.contains(m))}; }) : []; })(),
        tagHit: (() => { const t = document.getElementById("hqRawTag"), b = document.getElementById("chiefPauseBtn"); if (!t || !b || t.style.display === "none") return false;
          const x = t.getBoundingClientRect(), y = b.getBoundingClientRect(); return y.width > 0 && x.top < y.bottom && x.bottom > y.top && x.left < y.right && x.right > y.left; })(),
        pending: pR, pendingOverflow: cs(pend).overflowY, pendingMax: cs(pend).maxHeight,
        pendingScrollable: !!pend && pend.scrollHeight > pend.clientHeight + 1,
        pendingTop: pend ? pend.scrollTop : 0,
        banner: bR, bannerOverflow: cs(ban).overflowY, bannerMax: cs(ban).maxHeight,
        bannerScrollable: !!ban && ban.scrollHeight > ban.clientHeight + 1,
        scrollOverflow: cs(sc).overflowY, scrollH: sc ? sc.clientHeight : 0};
    })()`);

    // 1) 900x640：大总管开着，任一项目有确认框（待确认区多张卡片，自己滚动），发送框始终在屏幕内
    await waitJs(`document.body.classList.contains("sidebar-collapsed") === false || true`, "布局");
    await sleep(200);
    const m1 = await measure();
    await shot("home-900x640-project-ask.png");
    check(m1.win === 900 && m1.h === 640 && m1.inputVisible && m1.btnVisible && m1.rowVisible &&
      m1.scrollOverflow === "auto" && m1.actions.length >= 2 && m1.actions.every(a => a.seen) && !m1.tagHit,
      "900x640 大总管开着、项目弹框：发送框和这张卡片的按钮都直接看得见", JSON.stringify(m1));

    // 2) 900x640 原始屏幕打开（待确认卡片里的原始屏幕）：发送框仍在屏幕内，待确认区自己滚
    await evalJs(`document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawbtn').click(); true`);
    await waitJs(`!!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawscreen')`, "待确认卡片原始屏幕打开");
    await sleep(160);
    const m2 = await measure();
    await shot("home-900x640-pending-raw.png");
    check(m2.inputVisible && m2.btnVisible && m2.rowVisible && m2.actions.some(a => a.t === "我看过了，允许") &&
      m2.actions.every(a => a.seen) && !m2.tagHit,
      "900x640 原始屏幕打开时：发送框、我看过了允许、拒绝都直接看得见", JSON.stringify(m2));

    // 3) 1400x900：大总管自己弹框，横幅限高自己滚，发送框在屏幕内
    MOCK.hqAsk = true; MOCK.p1Asks = false;
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1400`, "1400 宽");
    await evalJs(`(async () => { await refreshHome(); return true; })()`);
    await waitJs(`!!document.querySelector("#hqBanner .askrawbtn")`, "大总管弹框横幅");
    await sleep(200);
    const m3 = await measure();
    await shot("home-1400x900-hq-ask.png");
    check(m3.win === 1400 && m3.h === 900 && m3.inputVisible && m3.btnVisible && m3.rowVisible &&
      m3.actions.every(a => a.seen) && !m3.tagHit,
      "1400x900 大总管自己弹框：发送框和按钮都看得见，小标签不盖住暂停按钮", JSON.stringify(m3));

    // 4) 1400x900 大总管原始屏幕打开：发送框仍在屏幕内
    await evalJs(`document.querySelector("#hqBanner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#hqBanner .askrawscreen") && !!document.querySelector("#hqBanner .askrawallow")`, "大总管原始屏幕打开");
    await sleep(180);
    const m4 = await measure();
    await shot("home-1400x900-hq-raw.png");
    check(m4.inputVisible && m4.btnVisible && m4.rowVisible && m4.actions.some(a => a.t === "我看过了，允许") &&
      m4.actions.every(a => a.seen) && !m4.tagHit,
      "1400x900 大总管原始屏幕打开：发送框、我看过了允许、拒绝都看得见", JSON.stringify(m4));

    const errors = await evalJs(`window.__browserErrors || []`);
    check(!errors.length, "浏览器无脚本异常", JSON.stringify(errors));
    check(fs.existsSync(path.join(SHOTS, "home-900x640-project-ask.png")) &&
      fs.existsSync(path.join(SHOTS, "home-900x640-pending-raw.png")) &&
      fs.existsSync(path.join(SHOTS, "home-1400x900-hq-ask.png")) &&
      fs.existsSync(path.join(SHOTS, "home-1400x900-hq-raw.png")), "四张截图已保存", SHOTS);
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
