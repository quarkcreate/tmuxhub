// 1.1.18 界面验收（独立脚本，不加重 accept_switch.js）：
// 第一批：顶栏/更多菜单/警告横条/圆点/900px 不折行/token；
// 第二批：新建会话与设置折叠、按键条与提示、状态条缺项不显示+友好模型名+~、原始屏幕小字、圆点/筛选/会话行修正。
//
// 运行：node tests/browser/accept_ui1118.js
// 需要：node >= 22（内置 WebSocket/fetch）、本机 Google Chrome。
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
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-1118-"));
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

// ---------- 假 API ----------
const agent = (name, model) => ({
  name, kind: "codex", model, role: "", cwd: "/tmp/" + name, session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", boss: false, pending: "",
  summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false,
  quota_recovering: false, provider: "codex", images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
});
const chatAgent = (name, model) => Object.assign(agent(name, model), {kind: "claude", provider: "claude"});
const A_WORKER = Object.assign(agent("worker", "gpt-6.3-astra"), {boss: true, st: "busy", cwd: "/tmp/worker"});
const A_IDLE = Object.assign(chatAgent("idle1", "opus"), {
  label: "空闲一", st: "idle", cwd: "/Users/alice/demo-app",
  usage: {status: {available: true, model: "claude-opus-5-6", context_used: 40,
    five_hour: {used: 25, resets_at: null}, seven_day: {used: null}}, balance: {available: false}}
});
const A_CHATTY = Object.assign(chatAgent("chatty", "claude-opus-5-6"), {st: "idle", cwd: "/tmp/chatty"});
const A_ASKER = Object.assign(chatAgent("asker", "claude-opus-5-6"), {st: "ask", ask_text: "Do you want to proceed?", cwd: "/tmp/asker"});
const A_PLAIN = Object.assign(chatAgent("plain", "opus"), {
  st: "idle", cwd: "/Users/alice/demo-app/plain",
  usage: {status: {available: false, reason: "没有找到该会话的 transcript 文件"}, balance: {available: false}}
});
const A_W2 = Object.assign(agent("w2", "gpt-6.3-astra"), {st: "busy", cwd: "/tmp/w2"});
const A_BOSS = Object.assign(chatAgent("boss", "opus"), {boss: true, st: "idle", cwd: "/Users/alice/demo-app"});
const STATES = {
  p1: {project: "p1", agents: [A_WORKER, A_IDLE, A_CHATTY, A_ASKER, A_PLAIN],
       tasks: [{id: 55, title: "测试任务", owner: "worker", status: "进行中", by: "pm",
                created: "2026-12-20 00:00:00", output_dirs: [], notes: []}]},
  p2: {project: "p2", agents: [A_W2], tasks: []},
  hq: {project: "hq", agents: [A_BOSS], tasks: []}
};
let AGY_DELAY = 0;
let QUICK_ITEMS = [];
let TEAMS = [];
const SCREENS = {
  "p1:worker": "P1-WORKER-RAW-MARKER",
  "p1:idle1": "P1-IDLE-RAW-MARKER",
  "p1:chatty": "P1-CHATTY-RAW-MARKER",
  "p1:asker": "Do you want to proceed?\n❯ 1. Yes\n  2. No\nP1-ASKER-RAW-MARKER",
  "p1:plain": "P1-PLAIN-RAW-MARKER",
  "p2:w2": "P2-W2-RAW-MARKER",
  "hq:boss": "HQ-BOSS-RAW-MARKER"
};
const CONVS = {
  "p1:chatty": [{kind: "ai", text: "CONV-MARKER-p1-chatty"}],
  "hq:boss": [{kind: "ai", text: "CONV-MARKER-hq-boss"}]
};
function stateFor(project) {
  const s = STATES[project] || STATES.p1;
  return Object.assign({}, s, {
    tasks: s.tasks || [], log: [], running: true, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20},
    backup_ok: true, reconcile: {}, watchdog: {enabled: true, stopped: false, fails: 0}
  });
}
const SIDEBAR_PROJECTS = [
  {name: "p1", title: "项目一", workdir: "/Users/alice/demo-app/p1", pending: 1, quota: 1, statuses: ["busy", "ask"],
   agents: [A_WORKER, A_IDLE, A_CHATTY, A_ASKER, A_PLAIN]},
  {name: "p2", title: "项目二", workdir: "/tmp/p2", pending: 0, quota: 0, statuses: ["busy"], agents: [A_W2]}
];
const PROJECTS = [
  {name: "p1", title: "项目一", status: "active", boss: "worker", agents: 5, online: 5, workdir: "/Users/alice/demo-app/p1",
   tasks: {"进行中": 0, "受阻": 0, "待验收": 0, "完成": 0}, quota: 1, last: ""},
  {name: "p2", title: "项目二", status: "active", boss: "w2", agents: 1, online: 1, workdir: "/tmp/p2",
   tasks: {"进行中": 0, "受阻": 0, "待验收": 0, "完成": 0}, quota: 0, last: ""}
];
const ACTS = [];
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1");
  const q = u.searchParams;
  const send = (obj, delay = 0) => setTimeout(() => {
    res.writeHead(200, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  }, delay);
  if (u.pathname === "/") {
    res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"});
    return res.end(HTML);
  }
  if (u.pathname === "/api/projects") {
    return send({multi: true, project: "hq", projects: PROJECTS, backup_ok: true, backup_dir: "", storage_warning: "", config: {}});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || "p1";
    return send(stateFor(pr));
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "p1";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "/Users/alice/demo-app", pending: 0, statuses: ["idle"], agents: []},
      projects: SIDEBAR_PROJECTS, archived: []});
  }
  if (u.pathname === "/api/screen") {
    const project = q.get("project") || "p1", name = q.get("name") || "";
    return send({text: SCREENS[`${project}:${name}`] || "UNKNOWN SCREEN", suggest: ""});
  }
  if (u.pathname === "/api/conversation") {
    const key = `${q.get("project") || "p1"}:${q.get("name") || ""}`;
    if (CONVS[key]) return send({available: true, messages: CONVS[key]});
    return send({available: false, reason: "没有找到该会话的 transcript 文件"});
  }
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: [{id: "gemini-pro-orchestrator", name: "Gemini Pro Orchestrator"},
    {id: "claude-opus-5-5-thinking", name: "Claude Opus 5.5 Thinking"}]}, AGY_DELAY);
  if (u.pathname === "/api/teams") return send(TEAMS);
  if (u.pathname === "/api/quickconnect") return send({items: QUICK_ITEMS, recommend: ""});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/task_diff") return send({id: q.get("id") || "", files: [], untracked: [], diff: ""});
  if (u.pathname === "/api/config") return send({config: {
    tmp_dir: "/tmp/hub-tmp", backup_dir: "/tmp/backup", backup_interval_min: 5,
    notify: true, notify_muted_projects: [], quota_auto_resume: true,
    watchdog: true, watchdog_interval_min: 10, watchdog_task_stale_min: 30, report_silence_min: 60,
    watchdog_recover_boss: true, approve_on_behalf: true, auto_approve_low_risk: false,
    auto_accept_workdir: true, approve_rules: {allow_prefixes: []}}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/_acts") return send(ACTS);
  if (u.pathname === "/api/act") {
    const chunks = [];
    req.on("data", d => chunks.push(d));
    req.on("end", () => {
      let d = {};
      try { d = JSON.parse(Buffer.concat(chunks).toString()); } catch (e) {}
      if (d.act === "add" && /bad-dir/.test(String(d.cwd || ""))) {
        return send({ok: false, msg: "出错：工作目录不存在：" + d.cwd});
      }
      if (d.act === "add" && d.name === "failtest") {
        ACTS.push(d);
        return send({ok: true, msg: "已登记 failtest（claude）。\n会话已创建，但没启动起来：需要登录：请运行 claude login\n" +
          "hub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）"});
      }
      if (d.act === "setkey" && d.key === "badkey") return send({ok: false, msg: "保存失败：这个 key 不能用（badkey）"});
      if (d.act === "key_submit" && d.key === "badkey") return send({ok: true, msg: "保存失败：badkey 无效"});  // 真实后端：失败也是 ok:true + 文字
      if (d.act === "project_new" && d.name === "badproj") return send({ok: false, msg: "出错：工作目录不能是家目录根，请另选一个文件夹"});
      if (d.act === "task_output") {
        for (const pr of Object.values(STATES)) {
          for (const t of (pr.tasks || [])) {
            if (String(t.id) !== String(d.id)) continue;
            t.output_dirs = t.output_dirs || [];
            if (!t.output_dirs.includes(d.dir)) t.output_dirs.push(d.dir);
          }
        }
      }
      ACTS.push(d);
      if (d.act === "config_set") return send({ok: true, msg: `${d.key} = ${d.value}`.trim()});  // 和真后台一样
      if (d.act === "task_add") return send({ok: true, msg: "任务 #77 已建"});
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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url: url});
    const waitJs = async (expr, desc, ms = 8000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) { /* 页面脚本还没执行完 */ }
        await sleep(100);
      }
      throw new Error("等待超时：" + desc);
    };
    await waitJs(`Array.isArray(P) && P.length > 0 && document.querySelectorAll("#sbProjects [data-project]").length === 2`, "首屏与侧栏");
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll("#sbProjects [data-agent]").length === 5 && document.querySelector("#tabs .tab")`, "p1 会话");
    await sleep(500);
    const codexIds = (PROVIDERS.find(p => p.id === "codex") || {}).models || [];

    // ===== 第一批（从 accept_switch.js 挪来）=====
    const hdr = await evalJs(`(async () => {
      const h = document.querySelector("header"), more = document.getElementById("moreMenu"), mb = document.getElementById("moreBtn");
      const topBtns = [...h.querySelectorAll("button")].filter(b => !b.closest("#moreMenu") && getComputedStyle(b).display !== "none");
      const btns = topBtns.map(b => ({id: b.id, text: b.textContent.trim(), primary: b.classList.contains("primary")}));
      const init = {btns, headerText: h.innerText, moreDisplay: more.style.display, aria: mb.getAttribute("aria-expanded"),
        recoverDisplay: getComputedStyle(document.getElementById("recoverAllBtn")).display,
        deliverdStateDisplay: getComputedStyle(document.getElementById("deliverdState")).display,
        quickInHeader: !!h.querySelector("button[onclick*='openQuick']"), settingsInHeader: topBtns.some(b => b.textContent.trim() === "设置")};
      mb.click();
      const open = {display: more.style.display, aria: mb.getAttribute("aria-expanded"),
        items: [...more.querySelectorAll("button")].map(b => b.textContent.trim()),
        focused: document.activeElement === more.querySelector("button")};
      document.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowDown", bubbles: true}));
      const arrow = document.activeElement ? document.activeElement.textContent.trim() : "";
      document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", keyCode: 27, bubbles: true}));
      const esc = {display: more.style.display, aria: mb.getAttribute("aria-expanded"), focusBtn: document.activeElement === mb};
      mb.click(); document.body.click();
      const outside = {display: more.style.display};
      mb.click(); more.querySelectorAll("button")[0].click();
      await new Promise(r => setTimeout(r, 150));
      const quick = {menu: more.style.display, dlg: document.getElementById("dQuick").open};
      document.getElementById("dQuick").close();
      mb.click(); more.querySelectorAll("button")[1].click();
      await new Promise(r => setTimeout(r, 150));
      const settings = {menu: more.style.display, dlg: document.getElementById("dSettings").open};
      document.getElementById("dSettings").close();
      return {init, open, arrow, esc, outside, quick, settings};
    })()`);
    const hdrTexts = hdr.init.btns.map(b => b.text);
    check(hdrTexts.includes("＋ 新任务") && hdr.init.btns.find(b => b.text === "＋ 新任务").primary &&
      hdrTexts.includes("＋ 新会话") && hdrTexts.includes("在 iTerm 打开") && hdrTexts.includes("更多 ▾") &&
      !hdr.init.quickInHeader && !hdr.init.settingsInHeader && !hdrTexts.includes("设置") && !hdrTexts.includes("快速接入") &&
      !hdr.init.headerText.includes("投递器") && hdr.init.moreDisplay === "none" && hdr.init.aria === "false" &&
      hdr.init.recoverDisplay === "none" && hdr.init.deliverdStateDisplay === "none" &&
      hdr.open.display === "block" && hdr.open.aria === "true" && hdr.open.focused &&
      hdr.open.items.join(",") === "快速接入,设置" && hdr.arrow === "设置" &&
      hdr.esc.display === "none" && hdr.esc.aria === "false" && hdr.esc.focusBtn &&
      hdr.outside.display === "none" && hdr.quick.menu === "none" && hdr.quick.dlg &&
      hdr.settings.menu === "none" && hdr.settings.dlg,
      "顶栏第一批：只留新任务主按钮 + 次按钮（新会话/iTerm/更多），快速接入与设置收进“更多”菜单；键盘与点外部可关；正常时不显示投递器",
      JSON.stringify(hdr));

    const bar = await evalJs(`(() => {
      const b = document.getElementById("deliverdBar"), btn = document.getElementById("deliverdBtn"), h = document.querySelector("header");
      setDeliverd(true);
      const on = {bar: getComputedStyle(b).display, state: getComputedStyle(document.getElementById("deliverdState")).display};
      setDeliverd(false);
      const br = b.getBoundingClientRect(), hr = h.getBoundingClientRect();
      const off = {bar: getComputedStyle(b).display, text: btn.textContent, btnVisible: btn.getBoundingClientRect().height > 0,
        below: br.top >= hr.bottom - 1 && br.width >= window.innerWidth - 2, headerText: h.innerText,
        state: getComputedStyle(document.getElementById("deliverdState")).display, bg: getComputedStyle(b).backgroundColor};
      setDeliverd(true);
      return {on, off, back: getComputedStyle(b).display};
    })()`);
    check(bar.on.bar === "none" && bar.on.state === "none" && bar.off.bar !== "none" && bar.off.btnVisible &&
      bar.off.text === "消息送不出去，点这里恢复" && bar.off.below && !bar.off.headerText.includes("投递器") &&
      !bar.off.headerText.includes("消息送不出去") && bar.off.state === "none" &&
      bar.off.bg !== "rgba(0, 0, 0, 0)" && bar.back === "none",
      "投递器异常改成顶栏下方的警告色横条“消息送不出去，点这里恢复”（不混在按钮里）；正常时完全隐藏", JSON.stringify(bar));

    const dots1 = await evalJs(`(() => {
      const btn = document.getElementById("recoverAllBtn");
      updateRecoverAll([{st:"busy"}, {st:"off", stopped:true}]);
      const stoppedOnly = getComputedStyle(btn).display;
      updateRecoverAll([{st:"busy"}, {st:"off", stopped:false}]);
      const accidental = getComputedStyle(btn).display;
      updateRecoverAll([]);
      const none = getComputedStyle(btn).display;
      const errDot = agentDot({st:"idle", model_error:"模型不可用"});
      const keepDeliverd = SIDEBAR.deliverd, keepFilter = projectFilter;
      const p2 = SIDEBAR.projects.find(p => p.name === "p2"), p2orig = {statuses: p2.statuses, pending: p2.pending};
      p2.statuses = ["busy"]; p2.pending = 0;
      projectFilter = "all"; SIDEBAR.deliverd = false; renderSidebar();
      const p2dot = (document.querySelector('#sbProjects [data-project="p2"] .sbdot') || {}).className || "";
      p2.statuses = p2orig.statuses; p2.pending = p2orig.pending;
      SIDEBAR.deliverd = keepDeliverd; projectFilter = keepFilter; renderSidebar();
      return {stoppedOnly, accidental, none, errDot, p2dot};
    })()`);
    check(dots1.stoppedOnly === "none" && dots1.accidental !== "none" && dots1.none === "none" &&
      dots1.errDot === "warn" && dots1.p2dot.includes("green") && !dots1.p2dot.includes("red"),
      "“全部恢复”只在有会话意外退出（未停用）时露出；模型不可用改橙点；投递器停掉不再把项目圆点全变红",
      JSON.stringify(dots1));

    const css = await evalJs(`(() => {
      const root = getComputedStyle(document.documentElement);
      const cs = sel => { const el = document.querySelector(sel); return el ? getComputedStyle(el) : null; };
      const probe = cls => { const d = document.createElement("div"); d.className = cls; document.body.appendChild(d);
        const v = getComputedStyle(d); const out = {nums: v.fontVariantNumeric}; d.remove(); return out; };
      const tab = document.querySelector("#tabs .tab");
      return {idle: root.getPropertyValue("--idle").trim(), shadow: root.getPropertyValue("--shadow").trim(),
        hover: root.getPropertyValue("--surface-hover").trim(),
        dialogRadius: cs("#dModel").borderRadius, dialogShadow: cs("#dModel").boxShadow,
        btnRadius: cs("header button").borderRadius, sbitemRadius: cs(".sbitem").borderRadius, sbagentRadius: cs(".sbagent") ? cs(".sbagent").borderRadius : "6px",
        statusNums: cs("#statusbar").fontVariantNumeric, cardNums: probe("card").nums, vwinNums: probe("vwinrow").nums,
        statusBorder: cs("#statusbar").borderTopStyle,
        tabBorder: tab ? getComputedStyle(tab).borderTopColor : "none",
        sbScroll: cs("#sbScroll").scrollbarWidth, screenScroll: cs("#screen").scrollbarWidth};
    })()`);
    check(css.idle === "#2e9d5b" && css.shadow && css.hover && css.dialogRadius === "12px" && css.dialogShadow !== "none" &&
      css.btnRadius === "6px" && css.sbitemRadius === "8px" && css.sbagentRadius === "6px" &&
      css.statusNums.includes("tabular-nums") && css.cardNums.includes("tabular-nums") && css.vwinNums.includes("tabular-nums") &&
      css.statusBorder === "solid" && css.tabBorder === "rgba(0, 0, 0, 0)" &&
      css.sbScroll === "thin" && css.screenScroll === "thin",
      "B2：语义色/阴影 token、三档圆角（弹窗12/卡片8/按钮6）、数字等宽、虚线只留拖放、未选中标签扁平、6px 细滚动条",
      JSON.stringify(css));

    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await sleep(200);
    const n900 = await evalJs(`(() => {
      const h = document.querySelector("header"), hr = h.getBoundingClientRect(), h1 = h.querySelector("h1");
      const btns = [...h.querySelectorAll("button")].filter(b => getComputedStyle(b).display !== "none");
      const filters = document.getElementById("projectFilters");
      const pills = [...filters.querySelectorAll(".fpill")];
      const sub = document.querySelector(".sbagent .sbsub");
      return {win: innerWidth, h1h: Math.round(h1.getBoundingClientRect().height), h1w: Math.round(h1.getBoundingClientRect().width),
        btnHeights: btns.map(b => Math.round(b.getBoundingClientRect().height)), headerOverflow: h.scrollWidth - h.clientWidth,
        btnMaxRight: Math.max(...btns.map(b => Math.round(b.getBoundingClientRect().right))), headerRight: Math.round(hr.right),
        filterWrap: getComputedStyle(filters).flexWrap, filterOverflowX: getComputedStyle(filters).overflowX,
        pillTops: pills.map(p => Math.round(p.getBoundingClientRect().top)), pillHeights: pills.map(p => Math.round(p.getBoundingClientRect().height)),
        pillCount: pills.length, subWhiteSpace: sub ? getComputedStyle(sub).whiteSpace : ""};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await sleep(150);
    check(n900.win === 900 && n900.h1h < 32 && n900.btnHeights.every(h => h < 36) && n900.headerOverflow <= 0 &&
      n900.btnMaxRight <= n900.win && n900.filterWrap === "nowrap" && n900.filterOverflowX === "auto" &&
      n900.pillCount === 4 && new Set(n900.pillTops).size === 1 && n900.pillHeights.every(h => h < 22) &&
      n900.subWhiteSpace === "nowrap",
      "B1 900px 窄屏：顶栏标题/按钮不折行不被遮；侧栏筛选胶囊不折成两行；会话行副标题单行省略",
      JSON.stringify(n900));

    // ===== 第二批 =====
    // 1) 圆点统一 / 筛选胶囊短文案与 230px 完整露出 / 会话行名字靠左状态靠右同一行
    const u1 = await evalJs(`(async () => {
      const headIs = async n => { for (let i = 0; i < 100 && document.querySelector("#ahead .t").textContent.trim() !== disp(S.agents.find(a => a.name === n)); i++) await new Promise(r => setTimeout(r, 50)); };
      pick("worker"); await new Promise(r => setTimeout(r, 250)); await headIs("worker");
      const busy = {head: document.querySelector("#ahead .sbdot").className, tab: document.querySelector('#tabs .tab[data-name="worker"] .sbdot').className,
        side: document.querySelector('#sbProjects [data-agent="worker"] .sbdot').className, exp: agentDot(S.agents.find(a => a.name === "worker"))};
      pick("idle1"); await new Promise(r => setTimeout(r, 250)); await headIs("idle1");
      const idle = {head: document.querySelector("#ahead .sbdot").className, tab: document.querySelector('#tabs .tab[data-name="idle1"] .sbdot').className,
        side: document.querySelector('#sbProjects [data-agent="idle1"] .sbdot').className, exp: agentDot(S.agents.find(a => a.name === "idle1")),
        headBg: getComputedStyle(document.querySelector("#ahead .sbdot")).backgroundColor};
      const probe = cls => { const d = document.createElement("span"); d.className = "sbdot " + cls; document.body.appendChild(d);
        const c = getComputedStyle(d).backgroundColor; d.remove(); return c; };
      const filters = document.getElementById("projectFilters");
      const pills = [...filters.querySelectorAll(".fpill")];
      const sb = document.getElementById("sidebar").getBoundingClientRect();
      const pillInfo = {texts: pills.map(p => p.textContent.trim()), rects: pills.map(p => ({l: Math.round(p.getBoundingClientRect().left), r: Math.round(p.getBoundingClientRect().right)})),
        sbRight: Math.round(sb.right), overflow: filters.scrollWidth - filters.clientWidth};
      const row = document.querySelector('#sbProjects [data-agent="idle1"]');
      const nm = row.querySelector(".sbname"), st = row.querySelector(".sbsub");
      const nr = nm.getBoundingClientRect(), sr = st.getBoundingClientRect();
      const rowInfo = {name: nm.textContent, status: st.textContent, sameLine: Math.abs((nr.top + nr.bottom) / 2 - (sr.top + sr.bottom) / 2) < 4,
        nameLeft: nr.left < sr.left, statusRight: sr.right <= row.getBoundingClientRect().right,
        nameEllipsis: getComputedStyle(nm).textOverflow, nameNowrap: getComputedStyle(nm).whiteSpace,
        statusEllipsis: getComputedStyle(st).textOverflow, statusWhiteSpace: getComputedStyle(st).whiteSpace};
      return {busy, idle, probeGreen: probe("green"), probeGray: probe("gray"), pillInfo, rowInfo};
    })()`);
    check(u1.busy.head === "sbdot green" && u1.busy.tab === u1.busy.side && u1.busy.side === u1.busy.head &&
      u1.idle.head === "sbdot gray" && u1.idle.tab === u1.idle.side && u1.idle.side === u1.idle.head &&
      u1.idle.headBg === u1.probeGray && u1.idle.headBg !== u1.probeGreen &&
      u1.pillInfo.texts.join("|") === "全部 2|等确认 1|额度 1|运行 2" &&
      u1.pillInfo.rects.every(x => x.r <= u1.pillInfo.sbRight) && u1.pillInfo.overflow <= 0 &&
      u1.rowInfo.sameLine && u1.rowInfo.nameLeft && u1.rowInfo.statusRight &&
      u1.rowInfo.nameEllipsis === "ellipsis" && u1.rowInfo.nameNowrap === "nowrap" &&
      u1.rowInfo.statusEllipsis === "clip" && u1.rowInfo.statusWhiteSpace === "nowrap",
      "圆点统一（标题旁与侧栏/标签同用 agentDot：忙绿、闲灰）；筛选胶囊“全部 1/等确认/额度/运行”230px 全露出；会话行名字靠左省略、状态靠右不省略同一行",
      JSON.stringify(u1));

    // 2) C6 新建会话：默认只留名字/厂商/模型，其余收进“更多选项”；红字在原处；工作目录错自动展开
    const c6 = await evalJs(`(async () => {
      await openAgent();
      const more = document.getElementById("aMore");
      const vis = {moreExists: !!more, open: more ? more.open : null, summary: more ? more.querySelector("summary").textContent : "",
        roleIn: !!document.getElementById("aRole").closest("#aMore"), cwdIn: !!document.getElementById("aCwd").closest("#aMore"),
        bossIn: !!document.getElementById("aBoss").closest("#aMore"), nameIn: !!document.getElementById("aName").closest("#aMore"),
        provIn: !!document.getElementById("aProvider").closest("#aMore"), modelIn: !!document.getElementById("aModelSel").closest("#aMore"),
        errOutside: !document.getElementById("aNameErr").closest("#aMore") && !document.getElementById("aProviderErr").closest("#aMore")};
      await addAgent();
      const empty = {err: document.getElementById("aNameErr").textContent, moreOpen: more.open};
      document.getElementById("aName").value = "c6test";
      document.getElementById("aCwd").value = "/tmp/bad-dir";
      await addAgent();
      const bad = {open: document.getElementById("dTask") ? document.getElementById("dAgent").open : false, moreOpen: more.open,
        cwdErr: document.getElementById("aCwdErr").textContent, nameErr: document.getElementById("aNameErr").textContent,
        cwdInvalid: document.getElementById("aCwd").classList.contains("invalid")};
      document.getElementById("aCwd").value = "/tmp/ok-cwd";
      document.getElementById("aCwd").dispatchEvent(new Event("input"));
      document.getElementById("aRole").value = "写代码";
      document.getElementById("aBoss").checked = true;
      await addAgent();
      const acts = await (await fetch("/api/_acts")).json();
      const added = acts.filter(a => a.act === "add").slice(-1)[0];
      const closed = !document.getElementById("dAgent").open;
      await openAgent();
      const reopen = {open: document.getElementById("aMore").open};
      document.getElementById("dAgent").close();
      pick("worker"); await new Promise(r => setTimeout(r, 200));
      return {vis, empty, bad, added, closed, reopen};
    })()`);
    check(c6.vis.moreExists && c6.vis.open === false && c6.vis.summary === "更多选项" &&
      c6.vis.roleIn && c6.vis.cwdIn && c6.vis.bossIn && !c6.vis.nameIn && !c6.vis.provIn && !c6.vis.modelIn && c6.vis.errOutside &&
      c6.empty.err === "请填会话名字" && c6.empty.moreOpen === false &&
      c6.bad.open && c6.bad.moreOpen && c6.bad.cwdErr === "工作目录不存在：/tmp/bad-dir" && c6.bad.nameErr === "" && c6.bad.cwdInvalid &&
      c6.added && c6.added.name === "c6test" && c6.added.provider === "claude" && c6.added.role === "写代码" &&
      c6.added.cwd === "/tmp/ok-cwd" && c6.added.boss === true && c6.added.model === "" && c6.closed &&
      c6.reopen.open === false,
      "C6 新建会话：默认只显示名字/厂商/模型，角色/工作目录/总调度收进“更多选项”；空名红字在名字旁；工作目录错自动展开并在目录旁标红；创建取值不变；每次打开折叠",
      JSON.stringify(c6));

    // 3) C8 + C9 设置：首屏留端口/备份/通知/额度自动恢复；高级默认折叠；主按钮“保存设置”；向导改链接；去掉语言
    const c8 = await evalJs(`(async () => {
      await openSettings(); await new Promise(r => setTimeout(r, 120));
      const adv = document.getElementById("setAdv");
      const firstIds = ["setPort","cfgBackup","cfgInterval","cfgNotify","cfgMuteProjects","cfgQuotaResume"];
      const firstOut = firstIds.every(id => !document.getElementById(id).closest("#setAdv"));
      const advIds = ["cfgTmp","cfgWatchdog","cfgWdInterval","cfgStale","cfgSilence","cfgRecover","cfgApprove","cfgAutoLow","cfgAutoAccept","cfgRules"];
      const advIn = advIds.every(id => document.getElementById(id).closest("#setAdv"));
      const prim = [...document.querySelectorAll("#dSettings button.primary")].map(b => b.textContent.trim());
      const link = document.querySelector("#dSettings a.link");
      const txt = document.getElementById("dSettings").innerText;
      const info = {open: adv.open, summary: adv.querySelector("summary").textContent, firstOut, advIn, prim, linkText: link ? link.textContent.trim() : "",
        linkIsAnchor: !!link, hasLang: Array.from(document.getElementById("cfgLang").options).map(o => o.value).join(",") === ",zh,en"};
      document.getElementById("cfgTmp").value = "/tmp/hub-tmp";
      document.getElementById("cfgRules").value = '{"allow_prefixes":["ls"]}';
      await saveConfig();
      const acts = await (await fetch("/api/_acts")).json();
      const cfg = acts.filter(a => a.act === "config_set").slice(-20);
      const saved = Object.fromEntries(cfg.map(a => [a.key, a.value]));
      document.getElementById("dSettings").close();
      await openSettings(); await new Promise(r => setTimeout(r, 80));
      const reopen = document.getElementById("setAdv").open;
      document.getElementById("dSettings").close();
      return {info, saved, reopen};
    })()`);
    check(c8.info.open === false && c8.info.summary.includes("临时目录") && c8.info.summary.includes("自动提醒") &&
      c8.info.summary.includes("安全相关") && c8.info.firstOut && c8.info.advIn &&
      c8.info.prim.join(",") === "保存设置" && c8.info.linkText === "重新打开首次向导" && c8.info.linkIsAnchor && c8.info.hasLang &&
      c8.saved.tmp_dir === "/tmp/hub-tmp" && c8.saved.approve_rules === '{"allow_prefixes":["ls"]}' &&
      c8.saved.watchdog === "true" && c8.saved.quota_auto_resume === "true" && c8.reopen === false,
      "C8+C9 设置：首屏留端口/备份/通知/额度自动恢复，临时目录/自动提醒/代为确认/自动放行收进“高级设置”默认折叠；唯一主按钮“保存设置”；向导改链接；语言可选自动/中文/英文；折叠内值照常保存",
      JSON.stringify(c8));

    // 4) C4 + C5 + 定稿 c：按键条默认折叠可点开、等确认自动展开；静态键盘提示删除、只在确认框里出现
    const c4 = await evalJs(`(async () => {
      pick("idle1"); await new Promise(r => setTimeout(r, 250));
      const keys = document.getElementById("keys");
      const btn = document.getElementById("keysBtn"), more = document.getElementById("keysMore");
      const idle = {btn: btn.textContent.trim(), more: more.style.display, aria: btn.getAttribute("aria-expanded"),
        texts: [...keys.querySelectorAll("button")].map(b => b.textContent.trim()),
        staticHint: keys.innerText.includes("等确认时"), homeStatic: document.body.innerText.includes("大总管等确认时")};
      btn.click();
      const opened = {more: more.style.display, aria: btn.getAttribute("aria-expanded"),
        texts: [...keys.querySelectorAll("button")].map(b => b.textContent.trim())};
      btn.click();
      const closed = {more: more.style.display, aria: btn.getAttribute("aria-expanded")};
      pick("idle1"); await new Promise(r => setTimeout(r, 150));
      pick("asker"); await new Promise(r => setTimeout(r, 350));
      const ask = {more: more.style.display, aria: btn.getAttribute("aria-expanded"),
        banner: document.getElementById("banner").innerText,
        hasKeys: ["↑","↓","回车","Esc","切换模式","中断","对话","原始屏幕"].every(t => [...keys.querySelectorAll("button")].some(b => b.textContent.trim() === t)),
        staticHint: keys.innerText.includes("等确认时")};
      pick("idle1"); await new Promise(r => setTimeout(r, 300));
      const after = {more: more.style.display, aria: btn.getAttribute("aria-expanded")};
      // 首页确认框提示：只在 hq 等确认时出现
      const keep = HQ_STATE;
      HQ_STATE = {agents: [{name: "boss", boss: true, st: "idle"}]}; renderHqBanner();
      const hqIdle = document.getElementById("hqBanner").innerText;
      HQ_STATE = {agents: [{name: "boss", boss: true, st: "ask", ask_text: "Proceed?"}]}; renderHqBanner();
      const hqAsk = document.getElementById("hqBanner").innerText;
      HQ_STATE = keep; renderHqBanner();
      return {idle, opened, closed, ask, after, hqIdle, hqAsk};
    })()`);
    check(c4.idle.btn === "⌨ 按键" && c4.idle.more === "none" && c4.idle.aria === "false" && !c4.idle.staticHint && !c4.idle.homeStatic &&
      c4.idle.texts.includes("中断") && c4.idle.texts.includes("对话") && c4.idle.texts.includes("原始屏幕") &&
      c4.opened.more === "inline-flex" && c4.opened.aria === "true" &&
      ["↑","↓","回车","Esc","切换模式"].every(t => c4.opened.texts.includes(t)) && c4.closed.more === "none" &&
      c4.ask.more === "inline-flex" && c4.ask.aria === "true" && c4.ask.banner.includes("↑↓ 选择，回车确认") &&
      c4.ask.banner.includes("输入框为空时也可用键盘") && c4.ask.hasKeys && !c4.ask.staticHint &&
      c4.after.more === "none" && c4.after.aria === "false" &&
      c4.hqIdle === "" && c4.hqAsk.includes("↑↓ 选择，回车确认") && c4.hqAsk.includes("输入框为空时也可用键盘"),
      "C4+C5+c：按键条平时只留“⌨ 按键”+中断+视图，点开才出 ↑↓/回车/Esc/切换模式，等确认自动展开；静态键盘提示删除，只在项目/首页确认框出现",
      JSON.stringify(c4));

    // 5) 定稿 a：状态条友好模型名、目录 ~ 缩写、拿不到的项不显示
    const a1 = await evalJs(`(async () => {
      pick("idle1"); await new Promise(r => setTimeout(r, 300));
      const good = document.getElementById("statusbar").innerText;
      pick("plain"); await new Promise(r => setTimeout(r, 300));
      const bad = document.getElementById("statusbar").innerText;
      return {good, bad};
    })()`);
    check(a1.good.includes("模型 Opus 5.6") && a1.good.includes("目录 ~/demo-app") &&
      a1.good.includes("上下文 40% 已用") && a1.good.includes("5 小时 剩余 75%") &&
      !a1.good.includes("查不到") && !a1.good.includes("7 天") && !a1.good.includes("statusLine") &&
      a1.bad.includes("模型 opus") && a1.bad.includes("目录 ~/demo-app/plain") &&
      !a1.bad.includes("查不到") && !a1.bad.includes("transcript") && !a1.bad.includes("statusLine") &&
      !a1.bad.includes("上下文") && !a1.bad.includes("5 小时") && !a1.bad.includes("7 天"),
      "定稿 a：状态条模型显示友好名（Opus 5.6 / 别名带自动）、目录用 ~ 缩写、拿不到数据的项直接不显示（无“查不到”/技术词）",
      JSON.stringify(a1));

    // 6) 定稿 b：没有对话视图不解释，直接显示屏幕，右上角小字“原始屏幕”；有对话视图时不显示；首页原始屏幕也有
    const b1 = await evalJs(`(async () => {
      pick("plain"); await new Promise(r => setTimeout(r, 350));
      const scr = document.getElementById("screen"), tag = document.getElementById("rawTag");
      const cr = document.getElementById("center").getBoundingClientRect(), tr = tag.getBoundingClientRect();
      const raw = {text: scr.innerText, tag: tag.style.display, tagText: tag.textContent,
        rightOk: tr.right <= cr.right && tr.right > cr.right - 120, topOk: tr.top >= cr.top && tr.top < cr.bottom,
        explains: /对话视图不可用|下面是原始屏幕|transcript/.test(scr.innerText)};
      pick("chatty"); await new Promise(r => setTimeout(r, 350));
      const conv = {text: scr.innerText, tag: tag.style.display, hasConv: scr.innerText.includes("CONV-MARKER-p1-chatty")};
      const tech = ["statusLine", "transcript", "投递器"].filter(w => document.body.innerText.includes(w));
      return {raw, conv, tech};
    })()`);
    check(b1.raw.tag === "block" && b1.raw.tagText === "原始屏幕" && b1.raw.rightOk && b1.raw.topOk &&
      b1.raw.text.includes("P1-PLAIN-RAW-MARKER") && !b1.raw.explains &&
      b1.conv.tag === "none" && b1.conv.hasConv && b1.tech.length === 0,
      "定稿 b：没有对话视图时不解释、直接显示原始屏幕并在右上角小字“原始屏幕”；有对话视图时隐藏；界面不出现 statusLine/transcript/投递器",
      JSON.stringify(b1));

    // 7) 首页原始屏幕标签 + 首页静态提示已删
    const h1 = await evalJs(`(async () => {
      location.hash = "#/"; await new Promise(r => setTimeout(r, 800));
      const convTag = document.getElementById("hqRawTag").style.display;
      setHqView("raw"); await new Promise(r => setTimeout(r, 500));
      const rawEl = document.getElementById("hqScreen"), tag = document.getElementById("hqRawTag");
      const raw = {tag: tag.style.display, tagText: tag.textContent, text: rawEl.innerText};
      setHqView("chat"); await new Promise(r => setTimeout(r, 500));
      const back = document.getElementById("hqRawTag").style.display;
      const staticHint = document.body.innerText.includes("大总管等确认时");
      return {convTag, raw, back, staticHint};
    })()`);
    check(h1.convTag === "none" && h1.raw.tag === "block" && h1.raw.tagText === "原始屏幕" &&
      h1.raw.text.includes("HQ-BOSS-RAW-MARKER") && h1.back === "none" && !h1.staticHint,
      "首页：原始屏幕视图/无对话视图时右上角小字“原始屏幕”，对话视图隐藏；首页静态键盘提示已删除",
      JSON.stringify(h1));

    // ===== 第三批 + 第二批四处修补 =====
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll("#sbProjects [data-agent]").length === 5 && document.querySelector("#tabs .tab")`, "回 p1");
    await sleep(500);

    // 修补 1：loadProviders 失败保持 null，下次重读；openAgent 合并到 loadProviders
    const fix1 = await evalJs(`(async () => {
      const origP = P, origFetch = fetchJSON;
      let fail = true;
      fetchJSON = async (u, o) => (u === "/api/providers" && fail) ? {ok: false, status: 500, data: null} : origFetch(u, o);
      P = null;
      await loadProviders();
      const afterFail = P === null;
      fail = false;
      await loadProviders();
      const afterOk = Array.isArray(P) && P.length > 0;
      P = null; fail = true;
      await openAgent();
      const firstOpts = [...document.getElementById("aProvider").options].map(o => o.value);
      document.getElementById("dAgent").close();
      fail = false;
      await openAgent();
      const secondOpts = [...document.getElementById("aProvider").options].map(o => o.value);
      document.getElementById("dAgent").close();
      fetchJSON = origFetch; P = origP;
      return {afterFail, afterOk, firstOpts, secondOpts};
    })()`);
    check(fix1.afterFail && fix1.afterOk && fix1.firstOpts.join(",") === "" &&
      fix1.secondOpts.includes("claude") && fix1.secondOpts.includes("codex"),
      "厂商清单读取失败时 P 保持 null、下次再读；新建会话合并到 loadProviders：第一次失败、第二次成功后有厂商",
      JSON.stringify(fix1));

    // 修补 2：同一次等确认只自动展开一次，用户收起后刷新不再弹；下一次新确认再展开
    const fix2 = await evalJs(`(async () => {
      keysAskExpanded = {}; setKeysBar(false, false);
      pick("idle1"); await new Promise(r => setTimeout(r, 200));
      pick("asker"); await new Promise(r => setTimeout(r, 450));
      const btn = document.getElementById("keysBtn"), more = document.getElementById("keysMore");
      const auto1 = more.style.display;
      btn.click(); const closedByUser = more.style.display;
      await new Promise(r => setTimeout(r, 2300));
      await drawScreen(); await new Promise(r => setTimeout(r, 100));
      const stillClosed = more.style.display;
      pick("idle1"); await new Promise(r => setTimeout(r, 300));
      pick("asker"); await new Promise(r => setTimeout(r, 450));
      const backSame = more.style.display;
      // 换成新的确认框（ask_text 变了）才再自动展开
      // 先停住 2 秒一次的刷新、等在途的回来，免得把下面改的数据盖掉
      const realRefresh = refresh; refresh = async () => {};
      await new Promise(r => setTimeout(r, 400));
      S.agents.find(x => x.name === "asker").ask_text = "一个全新的确认框？";
      await drawScreen(); await new Promise(r => setTimeout(r, 120));
      const auto2 = more.style.display;
      refresh = realRefresh;
      btn.click(); pick("worker"); await new Promise(r => setTimeout(r, 300));
      return {auto1, closedByUser, stillClosed, backSame, auto2};
    })()`);
    check(fix2.auto1 === "inline-flex" && fix2.closedByUser === "none" && fix2.stillClosed === "none" &&
      fix2.backSame === "none" && fix2.auto2 === "inline-flex",
      "按键条：同一个确认框只自动展开一次（用户收起/切走再切回都不再弹），换成新的确认框才再展开",
      JSON.stringify(fix2));

    // 修补 3：窄屏“原始屏幕”小字给正文留位置不挡字
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await sleep(200);
    const fix3 = await evalJs(`(async () => {
      pick("plain"); await new Promise(r => setTimeout(r, 500));
      const scr = document.getElementById("screen"), tag = document.getElementById("rawTag");
      const sr = scr.getBoundingClientRect(), tr = tag.getBoundingClientRect();
      const padTop = parseFloat(getComputedStyle(scr).paddingTop);
      return {tag: tag.style.display, padTop, gapOk: tr.bottom <= sr.top + padTop + 1, noOverlap: tr.bottom <= sr.top + padTop + 1,
        rawOn: document.getElementById("center").classList.contains("raw-on")};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await sleep(200);
    check(fix3.tag === "block" && fix3.rawOn && fix3.padTop >= 28 && fix3.gapOk && fix3.noOverlap,
      "窄屏“原始屏幕”小字占自己的位置（正文上内边距≥28px），不盖住第一行文字", JSON.stringify(fix3));

    // 修补 4：设置里“重新打开首次向导”在最左，与右侧两个按钮分开
    const fix4 = await evalJs(`(async () => {
      await openSettings(); await new Promise(r => setTimeout(r, 100));
      const dlg = document.getElementById("dSettings");
      const link = dlg.querySelector("a.link").getBoundingClientRect();
      const btns = [...dlg.querySelectorAll("button")];
      const closeB = btns.find(b => b.textContent.trim() === "关闭").getBoundingClientRect();
      const saveB = btns.find(b => b.textContent.trim() === "保存设置").getBoundingClientRect();
      const dr = dlg.getBoundingClientRect();
      dlg.close();
      return {linkRight: Math.round(link.right), closeLeft: Math.round(closeB.left), saveLeft: Math.round(saveB.left),
        linkLeft: Math.round(link.left), dlgLeft: Math.round(dr.left)};
    })()`);
    check(fix4.linkLeft <= fix4.dlgLeft + 60 && fix4.linkRight < fix4.closeLeft - 30 && fix4.closeLeft < fix4.saveLeft,
      "设置底部：“重新打开首次向导”靠最左，与右侧“关闭/保存设置”明显分开", JSON.stringify(fix4));

    // 小毛病 A：新建任务直接选“交给谁”时，建议模型同样判断（跨厂商只提示、同厂商询问切换）
    const bugA = await evalJs(`(async () => {
      const acts = async () => (await (await fetch("/api/_acts")).json());
      const origConfirm = window.confirm; const confirms = [];
      window.confirm = m => { confirms.push(String(m)); return true; };
      pick("worker"); await new Promise(r => setTimeout(r, 250));
      await openTask();
      const to = document.getElementById("tTo"), ms = document.getElementById("tModelSel");
      document.getElementById("tTitle").value = "跨厂商新任务";
      to.value = "worker"; to.dispatchEvent(new Event("change"));
      ms.value = "claude-opus-5-6"; ms.dispatchEvent(new Event("change"));
      const beforeSkip = (await acts()).length;
      await addTask();
      const skipActs = (await acts()).slice(beforeSkip).map(a => a.act);
      const skipToast = document.getElementById("toast").textContent;
      const skipConfirms = confirms.length;
      await openTask();
      document.getElementById("tTitle").value = "同厂商新任务";
      to.value = "idle1"; to.dispatchEvent(new Event("change"));
      ms.value = "claude-opus-5-6"; ms.dispatchEvent(new Event("change"));
      const beforeSame = (await acts()).length;
      await addTask();
      const sameActs = (await acts()).slice(beforeSame).map(a => a.act + (a.model ? ":" + a.model : ""));
      const sameConfirms = confirms.slice(skipConfirms);
      window.confirm = origConfirm;
      pick("worker"); await new Promise(r => setTimeout(r, 250));
      return {skipActs, skipToast, skipConfirms, sameActs, sameConfirms};
    })()`);
    check(bugA.skipActs.join(",") === "task_add" && bugA.skipConfirms === 0 &&
      /^任务 #\d+ 已建\n/.test(bugA.skipToast) &&
      bugA.skipToast.endsWith("\n建议模型属于 Claude（官方登录），这个会话用的是 OpenAI GPT（Codex 登录），按原模型指派") &&
      bugA.sameActs.join(",") === "model_switch:claude-opus-5-6,task_add" &&  // 先切模型再派活
      bugA.sameConfirms.length === 1 && bugA.sameConfirms[0].includes("切换为任务建议的 claude-opus-5-6"),
      "新建任务直接选“交给谁”：提示/切换判断与任务卡指派一致（跨厂商不切换只提示；同厂商询问后切换）",
      JSON.stringify(bugA));

    // 小毛病 B：agy 模型清单慢时，手填框已填的字不被清掉
    AGY_DELAY = 600;
    const bugB = await evalJs(`(async () => {
      // 等清单回来（选择框切到“手动填写”），机器忙时也不误报；5 秒不到就按失败算
      const listDone = async id => {
        for (let i = 0; i < 100 && document.getElementById(id).value !== "__manual__"; i++) await new Promise(r => setTimeout(r, 50));
        await new Promise(r => setTimeout(r, 100));
      };
      await openAgent();
      const ap = document.getElementById("aProvider");
      ap.value = "agy"; ap.dispatchEvent(new Event("change"));
      const am = document.getElementById("aModel");
      am.value = "my-agy-text";
      await new Promise(r => setTimeout(r, 800)); await listDone("aModelSel");
      const agent = {vis: am.style.display, val: am.value, selVal: document.getElementById("aModelSel").value};
      document.getElementById("dAgent").close();
      await openModel("idle1"); await new Promise(r => setTimeout(r, 100));
      const mp = document.getElementById("mProv");
      mp.value = "agy"; mp.dispatchEvent(new Event("change"));
      const mm = document.getElementById("mModel");
      mm.value = "my-switch-text";
      await new Promise(r => setTimeout(r, 800)); await listDone("mModelSel");
      const sw = {vis: mm.style.display, val: mm.value, selVal: document.getElementById("mModelSel").value};
      document.getElementById("dModel").close();
      return {agent, sw};
    })()`);
    AGY_DELAY = 0;
    check(bugB.agent.vis !== "none" && bugB.agent.val === "my-agy-text" && bugB.agent.selVal === "__manual__" &&
      bugB.sw.vis !== "none" && bugB.sw.val === "my-switch-text" && bugB.sw.selVal === "__manual__",
      "agy 清单加载完之前手填的字不被清掉（新建会话与切模型都保留手填内容）", JSON.stringify(bugB));

    // 小毛病 C：启动失败红字只保留原因，去掉 hub attach 提示行
    const bugC = await evalJs(`(async () => {
      await openAgent();
      document.getElementById("aName").value = "failtest";
      await addAgent();
      const le = document.getElementById("aLaunchErr");
      const out = {open: document.getElementById("dAgent").open, text: le.textContent,
        hasAttach: le.textContent.includes("hub attach"), hasReason: le.textContent.includes("需要登录")};
      document.getElementById("dAgent").close();
      pick("worker"); await new Promise(r => setTimeout(r, 200));
      return out;
    })()`);
    check(bugC.open && bugC.hasReason && !bugC.hasAttach,
      "启动失败红字只保留原因，不再附带 hub attach --tabs 提示行", JSON.stringify(bugC));

    // 小毛病 D：刚登记的产出目录立刻出现在新任务下拉（不等 2 秒轮询）
    const bugD = await evalJs(`(async () => {
      openCard(55);
      document.getElementById("cOut").value = "/tmp/just-registered-out";
      await cardOut();
      closeDrawer();
      await openTask();
      const opts = [...document.getElementById("tOutSel").options].map(o => o.value);
      document.getElementById("dTask").close();
      return {opts};
    })()`);
    check(bugD.opts.includes("/tmp/just-registered-out"),
      "刚登记的产出目录马上出现在新任务下拉里，不用等轮询", JSON.stringify(bugD));

    // 新建项目 / 向导 / 填 Key 失败显示在原处，弹窗不关；Key 不回显（向导改走 project_new，不再有团队模板就地填 Key）
    QUICK_ITEMS = [{id: "claude", name: "Claude", kind: "account", installed: true, logged_in: true, available: true, note: "已登录"},
      {id: "deepseek", name: "DeepSeek", kind: "api", has_key: false, available: false, note: "未配置"}];
    TEAMS = [];
    const b5a = await evalJs(`(async () => {
      await openProject();
      await createProject();
      const p1 = {open: document.getElementById("dProject").open, err: document.getElementById("pErr").textContent};
      document.getElementById("pName").value = "badproj";
      document.getElementById("pName").dispatchEvent(new Event("input"));
      document.getElementById("pWorkdir").value = "/tmp/foo";
      await createProject();
      const p2 = {open: document.getElementById("dProject").open, err: document.getElementById("pErr").textContent};
      document.getElementById("dProject").close();
      await openWizard();
      await startWizard();
      const w1 = {open: document.getElementById("dWizard").open, err: document.getElementById("wizNameErr").textContent,
        wizErr: document.getElementById("wizErr").textContent};
      document.getElementById("dWizard").close();
      keyNonce = "n1";
      const ke = document.getElementById("keyErr"); ke.textContent = "";
      document.getElementById("keyVal").value = "badkey";
      document.getElementById("dKey").showModal();
      await submitKey();
      await pollKeyRequest();  // 失败后请求已作废，轮询查不到请求也不能把报错的弹窗关掉
      const k1 = {open: document.getElementById("dKey").open, err: ke.textContent};
      document.getElementById("dKey").close(); keyNonce = null;
      return {p1, p2, w1, k1};
    })()`);
    const b5b = await evalJs(`(async () => {
      await openWizard();
      const wn = document.getElementById("wizName"); wn.value = "badproj"; wn.dispatchEvent(new Event("input"));
      await startWizard();
      const w2 = {open: document.getElementById("dWizard").open, err: document.getElementById("wizErr").textContent};
      document.getElementById("dWizard").close();
      await openQuick();
      const qin = document.querySelector('[data-keyid="deepseek"]'), qerr = document.querySelector('[data-qerr="deepseek"]');
      qin.value = "badkey";
      await saveKeyInline("deepseek");
      const q1 = {open: document.getElementById("dQuick").open, err: qerr ? qerr.textContent : ""};
      qin.value = ""; await saveKeyInline("deepseek");
      const q2 = {open: document.getElementById("dQuick").open, err: qerr ? qerr.textContent : ""};
      document.getElementById("dQuick").close();
      return {w2, q1, q2};
    })()`);
    QUICK_ITEMS = [];
    const b5 = Object.assign({}, b5a, b5b);
    check(b5.p1.open && b5.p1.err.includes("项目名只能") &&
      b5.p2.open && b5.p2.err === "工作目录不能是家目录根，请另选一个文件夹" &&
      b5.w1.open && b5.w1.err === "请填项目名" && b5.w1.wizErr === "" &&
      b5.w2.open && b5.w2.err === "工作目录不能是家目录根，请另选一个文件夹" &&
      b5.q1.open && b5.q1.err.includes("保存失败") && b5.q1.err.includes("***") && !b5.q1.err.includes("badkey") &&
      b5.q2.open && b5.q2.err === "先粘贴 API Key" &&
      b5.k1.open && b5.k1.err.includes("保存失败") && b5.k1.err.includes("重新请求") && !b5.k1.err.includes("badkey"),
      "B5：新建项目/向导（项目名、project_new 失败）/快速接入 Key/安全输入 Key 的失败都显示在原处红字、弹窗不关；报错不回显 key",
      JSON.stringify(b5));

    // B4：空状态引导（没选会话 / 空项目 / 侧栏没有项目）
    const b4 = await evalJs(`(async () => {
      const keepSide = SIDEBAR.projects;
      SIDEBAR.projects = []; renderSidebar();
      const emptySide = document.getElementById("sbProjects").innerText;
      SIDEBAR.projects = keepSide; renderSidebar();
      const keepAgents = S.agents, keepSel = sel;
      sel = null; S.agents = [{name: "x", st: "idle"}]; lastScreen = ""; await drawScreen();
      const noSel = {text: document.getElementById("screen").innerText, hasBtn: !!document.querySelector("#screen .empty button")};
      S.agents = []; lastScreen = ""; await drawScreen();
      const emptyProj = {text: document.getElementById("screen").innerText};
      const btn = document.querySelector("#screen .empty button");
      if (btn) btn.click();
      const opened = document.getElementById("dAgent").open;
      if (opened) document.getElementById("dAgent").close();
      S.agents = keepAgents; sel = keepSel;
      await refresh(); await drawScreen(); pick("worker"); await new Promise(r => setTimeout(r, 250));
      return {emptySide, noSel, emptyProj, opened};
    })()`);
    check(b4.emptySide.includes("还没有项目") && b4.emptySide.includes("＋ 新建项目") &&
      b4.noSel.hasBtn && b4.noSel.text.includes("＋ 新会话") && b4.noSel.text.includes("左边选一个会话") &&
      b4.emptyProj.text.includes("这个项目还没有会话") && b4.emptyProj.text.includes("＋ 新会话") && b4.opened,
      "B4 空状态：首页没有项目有说明+新建项目按钮；没选会话/空项目页有说明+“＋ 新会话”，点按钮能打开新建会话",
      JSON.stringify(b4));

    // C10 + C11：切换模型文案统一；界面用词（看门狗→自动提醒，boss/总调度→总管，不出现投递器）
    const c10 = await evalJs(`(async () => {
      await openModel("idle1"); await new Promise(r => setTimeout(r, 100));
      const h1 = document.getElementById("modelSwitchHint").textContent;
      const mp = document.getElementById("mProv"); mp.value = "codex"; mp.dispatchEvent(new Event("change"));
      const h2 = document.getElementById("modelSwitchHint").textContent;
      document.getElementById("dModel").close();
      await openSettings(); await new Promise(r => setTimeout(r, 80));
      const setText = document.getElementById("dSettings").innerText + document.getElementById("setAdv").textContent;
      document.getElementById("dSettings").close();
      await openAgent(); await new Promise(r => setTimeout(r, 80));
      document.getElementById("aMore").open = true;
      const agText = document.getElementById("dAgent").innerText;
      document.getElementById("dAgent").close();
      await openTask(); await new Promise(r => setTimeout(r, 80));
      const toFirst = (document.getElementById("tTo").options[0] || {}).textContent || "";
      document.getElementById("dTask").close();
      return {h1, h2, setText, agText, toFirst, wd: document.getElementById("wdWarn").textContent,
        body: document.body.innerText};
    })()`);
    check(c10.h1 === "切换模型可能会短暂重启，对话会保留。" && c10.h2 === c10.h1 &&
      !c10.setText.includes("看门狗") && !c10.setText.includes("boss") && !c10.setText.includes("总调度") &&
      c10.setText.includes("自动提醒") &&
      c10.agText.includes("设为总管") && !c10.agText.includes("总调度") &&
      c10.toFirst === "交给总管去分配" && c10.wd === "自动提醒已停止" &&
      !c10.body.includes("投递器") && !c10.body.includes("看门狗") && !c10.body.includes("总调度"),
      "C10 切换模型提示统一为“可能会短暂重启，对话会保留”；C11 用词：自动提醒/总管，不出现投递器/看门狗/总调度",
      JSON.stringify(c10));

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
