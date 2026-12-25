// 1.1.20 界面修复验收（真浏览器 + 后端真实返回格式）：
// 1 确认框看不到开头 → “点一下看全”用滚动历史显示完整命令，只有看过完整内容才给允许，allow 带完整 seen
// 2 长确认框自己限高内部滚动，实时屏幕保留能看的高度
// 3 “回到底部”按钮挪到输入区上方流程内，宽屏/窄屏都不盖发送按钮
// 4 认不出选项的确认框进首页待确认列表，点了进会话，不给允许按钮
// 5 向导启动后总管马上退出时如实说没启动起来和原因（不再说已启动）
// 6 停用且没聊过的会话对话页写明已停用并给启动按钮
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const CUT = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_cut.txt"), "utf8").trimEnd();
const LONG = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_long.txt"), "utf8").trimEnd();
const UNREAD = "Pick one\n  ◆ Approve it\n  ◇ Reject it\n\n  Press enter to confirm or esc to cancel";
const FULL_CUT = [
  "─".repeat(80),
  " Bash command",
  " Create out directory and 15 empty step files",
  "",
  "╌".repeat(80),
  " │ mkdir -p out && \\",
  ...Array.from({length: 8}, (_, i) => ` │ touch out/step-${i + 1}.txt && \\`),
  CUT,
].join("\n");
const FULL_CUT_SHOW = FULL_CUT.split("\n").filter(l => l.trim() && !/^─{20,}/.test(l) &&
  !/more lines/.test(l) && !/^\s*tab to amend/.test(l)).join("\n");
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-1120-"));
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
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/tmp/" + name, session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", boss: false,
  pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0, switch_unconfirmed: false,
  switch_suspect: "", stopped: false, quota_recovering: false, running: true, started: true, images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);

const MOCK = {
  acts: [],
  rawText: "第一版原始屏幕\n" + Array.from({length: 70}, (_, i) => `RAW-OLD-${i + 1} ${"内容".repeat(20)}`).join("\n"),
  hqText: "大总管原始屏幕\n" + Array.from({length: 70}, (_, i) => `HQ-OLD-${i + 1} ${"内容".repeat(20)}`).join("\n"),
  upFailStopped: true,
  noPending: false,
  stoppedRunning: false,
  wizRunning: {},
  wizUpFail: true,
  projects: null,
  agents: null,
};
const P1_ASKCUT = baseAgent("askcut", {st: "ask", status_label: "等你确认", ask_choice: "partial",
  ask_text: CUT, ask_sig: "sig-cut"});
const P1_ASKNO = baseAgent("askno", {st: "ask", status_label: "等你确认", ask_choice: "partial",
  ask_text: CUT, ask_sig: "sig-no"});
const P1_ASKLONG = baseAgent("asklong", {st: "ask", status_label: "等你确认", ask_choice: "ok",
  ask_text: LONG, ask_sig: "sig-long"});
const P1_UNREAD = baseAgent("unread", {st: "ask", status_label: "等你确认", ask_choice: "unreadable",
  ask_text: UNREAD, ask_sig: "sig-unread"});
const P1_STOPPED = baseAgent("stoppednew", {st: "off", status_label: "已退出", running: false, started: false,
  stopped: true, ask_text: "", ask_choice: "", ask_sig: ""});
const P1_RAW = baseAgent("rawscroll", {st: "idle", status_label: "空闲，等你派活", running: true, started: true});
const P2_OTHER = baseAgent("other", {st: "idle", status_label: "空闲，等你派活"});
const HQ_BOSS = baseAgent("boss", {boss: true, st: "idle", status_label: "空闲，等你派活"});

function agentsFor(pr) {
  if (pr === "hq") return [HQ_BOSS];
  if (pr === "p2") return [P2_OTHER];
  if (pr === "wizfail") return [baseAgent("boss", {boss: true, st: MOCK.wizRunning.wizfail ? "idle" : "off",
    status_label: MOCK.wizRunning.wizfail ? "空闲，等你派活" : "已退出", running: !!MOCK.wizRunning.wizfail, started: false})];
  return [P1_ASKHOST(), P1_ASKCUT, P1_ASKNO, P1_ASKLONG, P1_UNREAD, P1_STOPPED, P1_RAW];
}
function P1_ASKHOST() { return baseAgent("worker", {boss: true, st: "idle", status_label: "空闲，等你派活"}); }

function projectRows() {
  const rows = [{name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/tmp/p1", quota: 0},
    {name: "p2", title: "项目二", status: "active", boss: "other", workdir: "/tmp/p2", quota: 0}];
  if (MOCK.wizProjects) for (const nm of MOCK.wizProjects) rows.push({name: nm, title: nm, status: "active", boss: "boss", workdir: "/tmp/" + nm, quota: 0});
  return rows;
}
function sidebarRow(p) {
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0, statuses: ["idle"], agents: [], boss: p.boss || "",
    boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"};
}
function stateFor(pr) {
  return {project: pr, agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}};
}
function screenFor(pr, name) {
  if (name === "asklong") return LONG;
  if (name === "askcut" || name === "askno") return CUT;
  if (name === "unread") return UNREAD;
  if (name === "rawscroll") return MOCK.rawText;
  if (name === "stoppednew") return "";
  if (pr === "hq" && name === "boss") return MOCK.hqText;
  if (pr === "wizfail") return MOCK.wizRunning.wizfail ? "" :
    "[hub] 启动标记 boss\n模拟启动错误：缺少运行环境\n[hub] boss 已退出，hub up boss 可重开\nuser@host dir %";
  return "";
}
function askFullFor(pr, name) {
  if (name === "askcut" || (pr === "hq" && name === "boss" && HQ_BOSS.ask_choice === "partial"))
    return {ok: true, text: FULL_CUT_SHOW, choice: "ok", sig: name === "askcut" ? P1_ASKCUT.ask_sig : HQ_BOSS.ask_sig};
  if (name === "askno") return {ok: false, text: "", choice: "partial", sig: P1_ASKNO.ask_sig,
    reason: "滚动历史里拿不到确认框的开头，看不了全（可能历史已超过上限）"};
  if (name === "asklong") return {ok: true, text: LONG, choice: "ok", sig: P1_ASKLONG.ask_sig};
  return {ok: false, text: "", choice: "", sig: "", reason: "屏幕上没有可看全的确认框"};
}
function pendingItems() {
  return [
    {project: "p1", name: "unread", ask_text: UNREAD, ask_choice: "unreadable", ask_sig: P1_UNREAD.ask_sig,
      action: "ask_user", reason: "屏幕上有确认框，但面板认不出它的选项", risk: "high"},
    {project: "p1", name: "askcut", ask_text: CUT, ask_choice: "partial", ask_sig: "sig-pend-cut",
      action: "ask_user", reason: "命令太长，屏幕上看不到开头，请人工确认", risk: "medium"},
  ];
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
    return send({multi: true, project: "hq", projects: projectRows(), backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: {paused: false, boss: "boss", running: true}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "p1";
    const rows = projectRows().filter(p => p.name !== "hq");
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: [],
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"},
      projects: rows.map(sidebarRow), archived: [], chief: {paused: false, boss: "boss", running: true},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || "p1";
    if (pr === "wizfail") return send(stateFor("wizfail"));
    return send(stateFor(pr));
  }
  if (u.pathname === "/api/screen") {
    const pr = q.get("project") || (q.get("name") === "boss" ? "hq" : "p1");
    return send({text: screenFor(pr, q.get("name") || ""), suggest: ""});
  }
  if (u.pathname === "/api/ask_full") {
    const nm = q.get("name") || "";
    const pr = q.get("project") || "p1";
    const out = askFullFor(pr, nm);
    return send(Object.assign({name: nm}, out));
  }
  if (u.pathname === "/api/conversation") {
    const nm = q.get("name") || "";
    if (nm === "stoppednew") return send({available: false, reason: "没有找到该会话的 transcript（尚未产生记录）", started: false});
    if (nm === "rawscroll" || pr0(nm)) return send({available: false, reason: "没有找到该会话的 transcript（尚未产生记录）", started: true});
    return send({available: true, messages: [{kind: "ai", text: "已有对话", from: ""}], started: true});
  }
  if (u.pathname === "/api/pending") return send({items: MOCK.noPending ? [] : pendingItems()});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({recommend: "claude", items: [
    {id: "claude", name: "Claude", kind: "account", installed: true, logged_in: true, available: true, has_key: false, note: "已登录，可直接用"}]});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/config") return send({config: {tmp_dir: "/tmp/hub-tmp"}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "approve") return send({ok: true, msg: "已代为确认 " + d.name});
      if (d.act === "deny") return send({ok: true, msg: "已拒绝"});
      if (d.act === "add") return send({ok: true, msg: "已登记 " + d.name + "。"});
      if (d.act === "up" && (d.project === "wizfail" || d.name === "stoppednew")) {
        if (d.name === "stoppednew" && MOCK.upFailStopped) return send({ok: true, msg: "boss: 启动失败——模拟：缺少 claude 配置"});
        return send({ok: true, msg: "boss: 新建会话"});
      }
      if (d.act === "project_new" && d.name === "wizfail") {
        MOCK.wizProjects = ["wizfail"];
        return send({ok: true, msg: "已登记 boss（claude / 默认）。hub up boss 启动\n项目 wizfail 已创建：/mock/projects/wizfail（工作目录 " + d.workdir + "）"});
      }
      if (d.act === "send") return send({ok: true, msg: (d.name || "boss") + ": 已排队（abc12345），对方空闲时送达"});
      send({ok: true, msg: ""});
    });
    return;
  }
  res.writeHead(404, {"Content-Type": "application/json"});
  res.end(JSON.stringify({error: "not found"}));
});
function pr0(nm) { return ["asklong", "askcut", "askno", "unread", "rawscroll", "boss", "other"].includes(nm); }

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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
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
      let dbg = null;
      try { dbg = await evalJs(`({hash: location.hash, sel: typeof sel !== "undefined" ? sel : null, errs: window.__browserErrors || [],
        banner: (document.getElementById("banner") || {}).innerText || "",
        home: typeof HOME_VIEW !== "undefined" ? HOME_VIEW : null, paused: typeof chiefPaused === "function" ? chiefPaused() : null,
        hqBanner: (document.getElementById("hqBanner") || {}).innerText || "",
        hqAsk: (typeof hqAskState === "function" && hqAskState()) ? hqAskState().ask_choice || "" : ""})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " [" + JSON.stringify(dbg) + "]");
    };
    await waitJs(`document.querySelectorAll("#sbProjects [data-project]").length === 2`, "首页侧栏");
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.getElementById("projectView").style.display === "grid" && !!document.querySelector("#tabs .tab")`, "进入 p1");

    // ===== 2) 长确认框：自己限高内部滚动，实时屏幕保留能看的高度 =====
    await evalJs(`pick("asklong"); true`);
    await waitJs(`document.querySelector("#banner .askbox") && document.getElementById("banner").textContent.includes("Do you want to proceed")`, "长确认框画面");
    const lay = async () => evalJs(`(() => {
      const r = id => { const e = document.getElementById(id); const b = e.getBoundingClientRect(); return {top: Math.round(b.top), bottom: Math.round(b.bottom), h: Math.round(b.height)}; };
      const ab = document.querySelector("#banner .askbox"), pin = document.getElementById("pinned"), sc = document.getElementById("screen");
      const btn = document.querySelector("#banner button[data-act=approve]");
      const ip = document.getElementById("inputrow");
      return {win: innerWidth, vh: innerHeight, screen: {...r("screen"), client: sc.clientHeight},
        ask: {client: ab.clientHeight, scroll: ab.scrollHeight, overflow: getComputedStyle(ab).overflowY},
        pinned: {client: pin.clientHeight, scroll: pin.scrollHeight, overflow: getComputedStyle(pin).overflowY},
        allow: btn ? r("banner") && (() => { const b = btn.getBoundingClientRect(); return {top: Math.round(b.top), bottom: Math.round(b.bottom), h: Math.round(b.height)}; })() : null,
        input: r("inputrow"), centerScroll: document.getElementById("center").scrollHeight > document.getElementById("center").clientHeight,
        parts: (() => { const hd = document.querySelector("header").getBoundingClientRect(); return {header: Math.round(hd.height), ahead: r("ahead"), banner: r("banner"), tabs: r("tabs"), keys: r("keys"), status: r("statusbar"), center: r("center")}; })(),
        docScroll: document.documentElement.scrollHeight > innerHeight};
    })()`);
    const layWide = await lay();
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900`, "切到 900x900");
    await sleep(200);
    const layNarrow = await lay();
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1400`, "回 1400x900");
    const goodLay = L => L.ask.overflow === "auto" && L.pinned.client === 0 &&
      L.ask.client >= 180 && L.ask.client <= Math.min(300, Math.ceil(L.vh * 0.25) + 1) && L.ask.scroll > L.ask.client &&
      L.screen.client >= 100 && L.allow && L.allow.bottom <= L.vh && L.input.bottom <= L.vh;
    check(goodLay(layWide) && goodLay(layNarrow),
      "长确认框自己限高、里面滚动（≤25vh/300px，至少能看 10 行；底部不再重复显示同一个框）；实时屏幕保留 ≥100px，不把发送区挤出屏幕（1400x900 / 900x900）",
      JSON.stringify({layWide, layNarrow}));

    // ===== 1) 看不到开头：点一下看全 → 显示完整命令 → 才能允许 =====
    await evalJs(`pick("askcut"); true`);
    await waitJs(`document.querySelector("#banner .askfull") && !document.querySelector("#banner button[data-act=approve]")`, "截断确认框不给允许、有看全按钮");
    const cut0 = await evalJs(`({text: document.querySelector("#banner .askbox").textContent,
      fullBtn: document.querySelector("#banner .askfull").textContent.trim(), allow: !!document.querySelector("#banner button[data-act=approve]")})`);
    await evalJs(`document.querySelector("#banner .askfull").click(); true`);
    await waitJs(`document.querySelector("#banner button[data-act=approve]") && document.querySelector("#banner .askbox").textContent.includes("mkdir -p out")`, "看全后显示完整命令并给允许");
    const cut1 = await evalJs(`({text: document.querySelector("#banner .askbox").textContent,
      allow: !!document.querySelector("#banner button[data-act=approve]"), fullBtn: !!document.querySelector("#banner .askfull"),
      seen: (document.querySelector("#banner button[data-act=approve]") || {dataset:{}}).dataset.seen || "",
      scroll: (() => { const b = document.querySelector("#banner .askbox"); return b.scrollHeight > b.clientHeight; })()})`);
    const actsBefore = MOCK.acts.length;
    await evalJs(`document.querySelector("#banner button[data-act=approve]").click(); true`);
    await waitJs(`document.getElementById("toast").textContent.includes("已代为确认")`, "允许已发送");
    const cutActs = MOCK.acts.slice(actsBefore);
    check(!cut0.allow && cut0.text.includes("touch out/step-9") && !cut0.text.includes("│ mkdir -p out") && cut0.fullBtn === "点一下看全" &&
      cut1.allow && !cut1.fullBtn && cut1.text.includes("mkdir -p out") && cut1.text.includes("touch out/step-15.txt") &&
      cut1.text.includes("Do you want to proceed?") && !cut1.text.includes("↑ 14 more lines") && cut1.scroll &&
      cut1.seen === FULL_CUT_SHOW &&
      cutActs.length === 1 && cutActs[0].act === "approve" && cutActs[0].name === "askcut" && cutActs[0].seen === FULL_CUT_SHOW,
      "看不到开头时先不给允许：点“点一下看全”后确认框显示完整命令（顶线命令开头到结尾，去掉“↑ N more lines”），这时才出现允许；点允许带完整 seen（不是截断的那段）",
      JSON.stringify({cut0, cut1: Object.assign({}, cut1, {seen: cut1.seen.slice(0, 40)}), cutActs: cutActs.map(a => ({act: a.act, seenOk: a.seen === FULL_CUT_SHOW}))}));

    // 确认框变了（ask_sig 变了）：看全缓存作废，允许按钮消失，重新回到“点一下看全”
    P1_ASKCUT.ask_sig = "sig-cut-changed";
    P1_ASKCUT.ask_text = CUT.replace("touch out/step-9", "touch out/step-99");
    await evalJs(`(async () => { await refresh(); drawHead(); return true; })()`);
    const cutChg = await evalJs(`({allow: !!document.querySelector("#banner button[data-act=approve]"),
      fullBtn: !!document.querySelector("#banner .askfull"), text: document.querySelector("#banner .askbox").textContent})`);
    P1_ASKCUT.ask_sig = "sig-cut"; P1_ASKCUT.ask_text = CUT;
    check(!cutChg.allow && cutChg.fullBtn && cutChg.text.includes("touch out/step-99"),
      "确认框内容变了以后，上次“看全”的结果作废，允许按钮撤掉，需重新看全", JSON.stringify(cutChg));

    // 滚动历史里拿不到开头：写明原因，仍然不给允许
    await evalJs(`(async () => { await refresh(); drawHead(); pick("askno"); return true; })()`);
    await waitJs(`document.querySelector("#banner .askfull") && document.querySelector("#banner .askfull").dataset.name === "askno" && document.getElementById("banner").textContent.includes("touch out/step-9")`, "askno 截断画面");
    await evalJs(`document.querySelector("#banner .askfull").click(); true`);
    await waitJs(`document.querySelector("#banner .field-err") && document.querySelector("#banner .field-err").textContent.includes("滚动历史")`, "拿不到开头写明原因");
    const noHist = await evalJs(`({err: document.querySelector("#banner .field-err").textContent,
      allow: !!document.querySelector("#banner button[data-act=approve]"), text: document.querySelector("#banner .askbox").textContent})`);
    check(noHist.err.includes("滚动历史里拿不到确认框的开头") && !noHist.allow && noHist.text.includes("touch out/step-9"),
      "滚动历史里拿不到开头时如实写原因（看不了全），仍然不给允许按钮", JSON.stringify(noHist));

    // ===== 4) 认不出选项的确认框进首页待确认列表；点了进会话；不给允许按钮 =====
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`document.getElementById("home").style.display === "grid" && document.querySelector('#pendingBox .pendcard[data-name="unread"]')`, "首页待确认列表");
    const pend = await evalJs(`(() => {
      const card = document.querySelector('#pendingBox .pendcard[data-name="unread"]');
      const cut = document.querySelector('#pendingBox .pendcard[data-name="askcut"]');
      return {unreadText: card.innerText, unreadAllow: !!card.querySelector("button.warn"), unreadDeny: !!card.querySelector("button"),
        project: card.dataset.project, name: card.dataset.name,
        cutFull: !!(cut && cut.querySelector("button[data-project]")), cutAllowBefore: !!(cut && cut.querySelector("button.warn"))};
    })()`);
    // 待确认卡片里也能点看全（不跳转）；看完才给允许，允许带完整 seen
    await evalJs(`document.querySelector('#pendingBox .pendcard[data-name="askcut"] button[data-project]').click(); true`);
    await waitJs(`(() => { const c = document.querySelector('#pendingBox .pendcard[data-name="askcut"]'); return c && c.querySelector("pre").textContent.includes("mkdir -p out") && c.querySelector("button.warn"); })()`, "待确认卡片看全");
    const pendFull = await evalJs(`(() => { const c = document.querySelector('#pendingBox .pendcard[data-name="askcut"]');
      return {home: HOME_VIEW, pre: c.querySelector("pre").textContent, seen: c.querySelector("button.warn").dataset.seen}; })()`);
    const beforePend = MOCK.acts.length;
    await evalJs(`document.querySelector('#pendingBox .pendcard[data-name="askcut"] button.warn').click(); true`);
    await waitJs(`document.getElementById("toast").textContent.includes("已代为确认 askcut")`, "待确认卡片允许");
    const pendAct = MOCK.acts.slice(beforePend);
    check(pend.unreadText.includes("认不出") && !pend.unreadAllow && pend.unreadDeny && pend.unreadText.includes("拒绝") &&
      pend.project === "p1" && pend.name === "unread" && pend.cutFull && !pend.cutAllowBefore &&
      pendFull.home && pendFull.pre.includes("mkdir -p out") && pendFull.pre.includes("touch out/step-15.txt") && pendFull.seen === FULL_CUT_SHOW &&
      pendAct.length === 1 && pendAct[0].act === "approve" && pendAct[0].project === "p1" && pendAct[0].seen === FULL_CUT_SHOW,
      "认不出选项的确认框进首页待确认列表（说明认不出、有拒绝、没有允许按钮）；截断框也能在卡片里点看全，看完才给允许并带完整 seen",
      JSON.stringify({pend, pendFull: Object.assign({}, pendFull, {pre: pendFull.pre.slice(0, 30), seen: pendFull.seen.slice(0, 30)}), n: pendAct.length}));

    // 点待确认卡片进会话（并选中那个会话）
    await evalJs(`document.querySelector('#pendingBox .pendcard[data-name="unread"] .psum').click(); true`);
    await waitJs(`!HOME_VIEW && CUR_PROJECT === "p1" && sel === "unread" && !!document.querySelector("#tabs .tab")`, "点待确认进会话");
    await waitJs(`document.getElementById("banner") && document.getElementById("banner").innerText.includes("认不出它的选项")`, "会话页认不出提示");
    const afterJump = await evalJs(`({home: HOME_VIEW, proj: CUR_PROJECT, sel: sel,
      allow: !!document.querySelector("#banner button[data-act=approve]"), deny: !!document.querySelector("#banner button[data-act=deny]"),
      tabSel: (document.querySelector("#tabs .tab.sel") || {}).textContent || ""})`);
    check(!afterJump.home && afterJump.proj === "p1" && afterJump.sel === "unread" && afterJump.tabSel.includes("unread") &&
      !afterJump.allow && afterJump.deny,
      "点待确认卡片进入对应项目和会话（会话页显示认不出选项、不给允许、有拒绝）", JSON.stringify(afterJump));

    // ===== 首页大总管横幅：同样可看点全 =====
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`document.getElementById("home").style.display === "grid"`, "回首页");
    Object.assign(HQ_BOSS, {st: "ask", status_label: "等你确认", ask_choice: "partial", ask_text: CUT, ask_sig: "sig-hq", running: true});
    await evalJs(`(async () => { await refreshHqState(); drawHqScreen(); renderHqBanner(); return true; })()`);
    await waitJs(`document.querySelector("#hqBanner .askfull") && !document.querySelector("#hqBanner button.warn")`, "大总管横幅截断");
    await evalJs(`document.querySelector("#hqBanner .askfull").click(); true`);
    await waitJs(`document.querySelector("#hqBanner button.warn") && document.querySelector("#hqBanner .askbox").textContent.includes("mkdir -p out")`, "大总管横幅看全");
    const beforeHq = MOCK.acts.length;
    await evalJs(`document.querySelector("#hqBanner button.warn").click(); true`);
    await waitJs(`document.getElementById("toast").textContent.includes("已代为确认 boss")`, "大总管横幅允许");
    const hqAct = MOCK.acts.slice(beforeHq);
    check(hqAct.length === 1 && hqAct[0].act === "approve" && hqAct[0].name === "boss" && hqAct[0].seen === FULL_CUT_SHOW,
      "首页大总管横幅的截断确认框也能点一下看全，允许带完整 seen", JSON.stringify({hqAct: hqAct.map(a => ({act: a.act, seenOk: a.seen === FULL_CUT_SHOW}))}));
    Object.assign(HQ_BOSS, {st: "idle", status_label: "空闲，等你派活", ask_choice: "", ask_text: "", ask_sig: ""});
    await evalJs(`(async () => { await refreshHqState(); drawHqScreen(); renderHqBanner(); return true; })()`);

    // ===== 3) 回到底部按钮不盖发送按钮（宽屏 + 窄屏，会话页 + 首页大总管） =====
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.getElementById("projectView").style.display === "grid" && !!document.querySelector("#tabs .tab")`, "回 p1");
    await evalJs(`pick("rawscroll"); true`);
    await waitJs(`document.getElementById("screen").textContent.includes("RAW-OLD-1")`, "rawscroll 屏幕");
    const hintLay = async () => evalJs(`(async () => {
      const sc = document.getElementById("screen"); sc.scrollTop = 0;
      MOCK_RAW_NEXT = (typeof MOCK_RAW_NEXT === "number" ? MOCK_RAW_NEXT : 0) + 1;
      sc.scrollTop = 0;
      await drawScreen();
      return null;
    })()`);
    // 改变屏幕内容后再次 drawScreen：用户上翻着，出现“回到底部”
    const triggerHint = async (which) => evalJs(`(async () => {
      const sc = document.getElementById("${which}");
      sc.scrollTop = 0;
      if (window.__bump === undefined) window.__bump = 0;
      window.__bump++;
      if (${JSON.stringify(which)} === "screen" && typeof refresh === "function") { /* 屏幕内容在 Node 侧改 */ }
      return true;
    })()`);
    await evalJs(`document.getElementById("screen").scrollTop = 0; true`);
    MOCK.rawText = "第二版原始屏幕\n" + Array.from({length: 70}, (_, i) => `RAW-NEW-${i + 1} ${"内容".repeat(20)}`).join("\n");
    await evalJs(`(async () => { await drawScreen(); return true; })()`);
    await waitJs(`getComputedStyle(document.getElementById("newHint")).display !== "none"`, "会话页出现回到底部按钮");
    const rects = async (btnId, sendId, inpId, scId) => evalJs(`(() => {
      const R = id => { const b = document.getElementById(id).getBoundingClientRect(); return {l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), w: Math.round(b.width), h: Math.round(b.height)}; };
      const a = R(${JSON.stringify(btnId)}), s = R(${JSON.stringify(sendId)}), i = R(${JSON.stringify(inpId)});
      const overlap = (x, y) => !(x.r <= y.l || y.r <= x.l || x.b <= y.t || y.b <= x.t);
      const sc = document.getElementById(${JSON.stringify(scId)});
      return {win: innerWidth, vh: innerHeight, btn: a, send: s, inp: i, overlapSend: overlap(a, s), overlapInput: overlap(a, i),
        inView: a.t >= 0 && a.b <= innerHeight && a.l >= 0 && a.r <= innerWidth,
        screenH: Math.round(sc.getBoundingClientRect().height), text: document.getElementById(${JSON.stringify(btnId)}).textContent.trim()};
    })()`);
    const hintWide = await rects("newHint", "inputSendBtn", "input", "screen");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900`, "窄屏 900");
    await sleep(150);
    const hintNarrow = await rects("newHint", "inputSendBtn", "input", "screen");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1400`, "回宽屏");
    check(hintWide.text.includes("回到底部") && hintWide.inView && !hintWide.overlapSend && !hintWide.overlapInput && hintWide.screenH >= 100 &&
      hintNarrow.inView && !hintNarrow.overlapSend && !hintNarrow.overlapInput && hintNarrow.screenH >= 100,
      "会话页“回到底部”按钮挪到输入区上方流程内：宽屏 1400 和窄屏 900 都不盖发送按钮和输入框，屏幕仍有可看高度",
      JSON.stringify({hintWide, hintNarrow}));

    // 首页大总管的“回到底部”同样不盖发送按钮（没有待确认卡片挡上面时）
    MOCK.noPending = true;
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`document.getElementById("home").style.display === "grid"`, "回首页测 hq 回到底部");
    await evalJs(`(async () => { await loadPending(); return true; })()`);
    await waitJs(`document.getElementById("hqScreen").textContent.includes("HQ-OLD-1")`, "大总管初始屏幕");
    await evalJs(`(async () => { await drawHqScreen(); return true; })()`);  // 回首页的那次重画做完再往上翻，不然它会滚回底部
    MOCK.hqText = "大总管新屏幕\n" + Array.from({length: 70}, (_, i) => `HQ-NEW-${i + 1} ${"内容".repeat(20)}`).join("\n");
    await evalJs(`(async () => { document.getElementById("hqScreen").scrollTop = 0; await drawHqScreen(); return true; })()`);
    await waitJs(`getComputedStyle(document.getElementById("hqNewHint")).display !== "none"`, "首页出现回到底部按钮");
    const hqHintWide = await rects("hqNewHint", "hqSendBtn", "hqInput", "hqScreen");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900`, "窄屏 900 hq");
    await sleep(150);
    const hqHintNarrow = await rects("hqNewHint", "hqSendBtn", "hqInput", "hqScreen");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1400`, "回宽屏 hq");
    check(hqHintWide.inView && !hqHintWide.overlapSend && !hqHintWide.overlapInput &&
      hqHintNarrow.inView && !hqHintNarrow.overlapSend && !hqHintNarrow.overlapInput,
      "首页大总管“回到底部”按钮同样不盖发送按钮和输入框（宽屏/窄屏）",
      JSON.stringify({hqHintWide, hqHintNarrow}));

    // ===== 6) 停用且没聊过的会话：对话页写明已停用并给启动按钮 =====
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.getElementById("projectView").style.display === "grid" && !!document.querySelector("#tabs .tab")`, "回 p1 测停用会话");
    await evalJs(`pick("stoppednew"); true`);
    await waitJs(`document.querySelector("#screen .stopped-empty") && document.querySelector('#screen button[data-start-name="stoppednew"]')`, "停用空态");
    const stop0 = await evalJs(`({text: document.getElementById("screen").textContent,
      btn: document.querySelector('#screen button[data-start-name="stoppednew"]').textContent.trim()})`);
    const beforeStop = MOCK.acts.length;
    await evalJs(`document.querySelector('#screen button[data-start-name="stoppednew"]').click(); true`);
    await waitJs(`document.querySelector("#screen .stopped-empty .field-err") && document.querySelector("#screen .stopped-empty .field-err").textContent.includes("缺少 claude 配置")`, "停用会话启动失败原处原因");
    const stop1 = await evalJs(`({text: document.getElementById("screen").textContent,
      err: document.querySelector("#screen .stopped-empty .field-err").textContent,
      btn: !!document.querySelector('#screen button[data-start-name="stoppednew"]'),
      disabled: document.querySelector('#screen button[data-start-name="stoppednew"]').disabled})`);
    const upActs = MOCK.acts.slice(beforeStop);
    check(stop0.text.includes("已停用") && !stop0.text.includes("还没启动") && stop0.btn === "启动" &&
      stop1.text.includes("已停用") && stop1.err.includes("启动失败") && stop1.err.includes("缺少 claude 配置") &&
      stop1.btn && !stop1.disabled && upActs.length === 1 && upActs[0].act === "up" && upActs[0].name === "stoppednew" && upActs[0].project === "p1",
      "停用且没聊过的会话对话页写明“已停用”并给启动按钮（不空白）；点启动发 up，失败原因原处显示、按钮恢复",
      JSON.stringify({stop0, stop1, upActs}));

    // ===== 5) 向导：总管启动后马上退出，不能说已启动；如实写原因；再点只重试启动 =====
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`document.getElementById("home").style.display === "grid"`, "回首页测向导");
    await evalJs(`(async () => { await openWizard(); return true; })()`);
    await waitJs(`document.getElementById("dWizard").open && document.getElementById("wizProv").options.length > 0`, "向导打开");
    const beforeWiz = MOCK.acts.length;
    await evalJs(`(async () => { const n = document.getElementById("wizName"); n.value = "wizfail"; n.dispatchEvent(new Event("input")); await startWizard(); return true; })()`);
    await waitJs(`document.getElementById("wizErr").textContent.length > 0`, "向导如实报启动失败");
    const w1 = await evalJs(`({open: document.getElementById("dWizard").open, err: document.getElementById("wizErr").textContent,
      toast: document.getElementById("toast").textContent, created: WIZ.created})`);
    const wizActs1 = MOCK.acts.slice(beforeWiz);
    check(w1.open && w1.err.includes("wizfail") && w1.err.includes("没启动起来") &&
      w1.err.includes("模拟启动错误：缺少运行环境") && !w1.err.includes("[hub] 启动标记") && !w1.err.includes("hub up") &&
      !w1.toast.includes("总管已启动") && w1.created && w1.created.name === "wizfail" &&
      wizActs1.filter(a => a.act === "project_new").length === 1 && wizActs1.filter(a => a.act === "up").length === 1,
      "向导：总管命令启动后马上退出时不说已启动；弹窗不关、原处写没启动起来和真实原因（无命令行提示），记住项目已建好",
      JSON.stringify({w1, wizActs: wizActs1.map(a => a.act)}));
    // 再点一次：只重试启动，不重复建项目；这次真的跑起来了 → 正常关闭并说已启动
    MOCK.wizRunning.wizfail = true;
    const beforeWiz2 = MOCK.acts.length;
    await evalJs(`(async () => { await startWizard(); return true; })()`);
    await waitJs(`!document.getElementById("dWizard").open && document.getElementById("toast").textContent.includes("总管已启动")`, "重试启动成功");
    const w2 = await evalJs(`({open: document.getElementById("dWizard").open, toast: document.getElementById("toast").textContent})`);
    const wizActs2 = MOCK.acts.slice(beforeWiz2);
    check(!w2.open && w2.toast.includes("已建好项目 wizfail") && w2.toast.includes("总管已启动") &&
      wizActs2.filter(a => a.act === "project_new").length === 0 && wizActs2.filter(a => a.act === "up").length === 1,
      "向导失败后再点只重试启动（不重复建项目）；总管真的运行起来才说已启动并关闭", JSON.stringify({w2, wizActs: wizActs2.map(a => a.act)}));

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
