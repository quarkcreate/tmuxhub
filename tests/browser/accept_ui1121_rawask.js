// codex/agy 没认出标题的确认框：看完原始屏幕后手动允许（假 API，不启动真 codex/agy）
// 项目页 / 首页待确认 / 大总管页三处一致；原始屏幕转义/行数/滚动/签名作废/切会话不串；
// 只允许 codex/agy unknown_top、只选只允许这一次、允许带签名、失败原处提示；1280/900 宽和 640 高截图。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const CODEX = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_codex.txt"), "utf8").trimEnd();
const AGY = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_agy.txt"), "utf8").trimEnd();
const TRUST = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_trust.txt"), "utf8").trimEnd();
const EARLIER_NOTE = "只能看到这些，命令更长请到终端看";
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-238-"));
const SHOTS = path.join(SAFE_BASE, "ui-238", "out", "shots");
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
const cxText = "UPPER <b>raw</b> & <script>alert(1)</script>\n" + Array.from({length: 75}, (_, i) => `older raw line ${i}`).join("\n") + "\n" + CODEX;
const agText = Array.from({length: 35}, (_, i) => `agy older ${i}`).join("\n") + "\n" + TRUST;
const cwText = "only-wide-options upper\n" + Array.from({length: 40}, (_, i) => `wide line ${i}`).join("\n") + "\n" +
  AGY.replace("1. Yes, allow once", "1. Yes, and always allow 'npm run build'");
const hqText = "HQ raw upper <i>x</i>\n" + Array.from({length: 45}, (_, i) => `hq raw line ${i}`).join("\n") + "\n" + CODEX;
const MOCK = {
  acts: [], resolved: {}, rawDelay: 0, approveFail: "", rawCalls: [],
  agents: {
    p1: [
      baseAgent("cx", {kind: "codex", st: "ask", status_label: "等你确认", ask_text: CODEX, ask_choice: "unknown_top", ask_sig: "sig-cx", ask_raw_sig: "raw-cx-1"}),
      baseAgent("ag", {kind: "agy", st: "ask", status_label: "等你确认", ask_text: TRUST, ask_choice: "unknown_top", ask_sig: "sig-ag", ask_raw_sig: "raw-ag-1"}),
      baseAgent("cl", {kind: "claude", st: "ask", status_label: "等你确认", ask_text: "unknown title box", ask_choice: "unknown_top", ask_sig: "sig-cl"}),
      baseAgent("ol", {kind: "ollama", st: "ask", status_label: "等你确认", ask_text: "unknown title box", ask_choice: "unknown_top", ask_sig: "sig-ol"}),
      baseAgent("idle", {kind: "claude"}),
    ],
    p2: [
      baseAgent("cw", {kind: "codex", cwd: "/tmp/p2", st: "ask", status_label: "等你确认", ask_text: CODEX, ask_choice: "unknown_top", ask_sig: "sig-cw", ask_raw_sig: "raw-cw-1"}),
    ],
    hq: [
      baseAgent("boss", {kind: "codex", boss: true, cwd: "/tmp/hq", st: "ask", status_label: "等你确认", ask_text: CODEX, ask_choice: "unknown_top", ask_sig: "sig-hq", ask_raw_sig: "raw-hq-1"}),
    ],
  },
  raw: {
    "p1|cx": {ok: true, sig: "raw-cx-1", text: cxText, lines: cxText.split("\n").length, earlier_missing: false, can_allow: true, reason: ""},
    "p1|ag": {ok: true, sig: "raw-ag-1", text: agText, lines: agText.split("\n").length, earlier_missing: true, can_allow: true, reason: ""},
    "p2|cw": {ok: true, sig: "raw-cw-1", text: cwText, lines: cwText.split("\n").length, earlier_missing: false, can_allow: false, reason: ""},
    "hq|boss": {ok: true, sig: "raw-hq-1", text: hqText, lines: hqText.split("\n").length, earlier_missing: false, can_allow: true, reason: ""},
  },
};
function projectRows() {
  return [{name: "p1", title: "项目一", status: "active", boss: "", workdir: "/tmp/p1", quota: 0},
    {name: "p2", title: "项目二", status: "active", boss: "", workdir: "/tmp/p2", quota: 0}];
}
function agentsFor(pr) {
  return (MOCK.agents[pr] || []).map(a => {
    if (MOCK.resolved[pr + "|" + a.name]) return Object.assign({}, a, {st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", ask_raw_sig: ""});
    return Object.assign({}, a);
  });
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
  for (const pr of ["p1", "p2"]) {  // 首页有待确认大总管卡片时横幅会收起，这里专门验大总管横幅
    for (const a of agentsFor(pr)) {
      if (a.st !== "ask") continue;
      out.push({project: pr, name: a.name, kind: a.kind, label: a.label || "", ask_text: a.ask_text,
        ask_choice: a.ask_choice, ask_sig: a.ask_sig, ask_raw_sig: a.ask_raw_sig || "",
        action: "ask_user", reason: "没认出确认框的标题", risk: "medium"});
    }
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
  const later = (ms, fn) => ms ? setTimeout(fn, ms) : fn();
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
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["ask"], agents: agentsFor("hq"),
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "ask", boss_status_label: "等你确认"},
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
    const pr = q.get("project") || "p1", nm = q.get("name") || "";
    MOCK.rawCalls.push(pr + "|" + nm);
    const r = MOCK.raw[pr + "|" + nm];
    const resp = r || {ok: false, text: "", lines: 0, earlier_missing: false, sig: "", can_allow: false, reason: "没有原始屏幕"};
    return later(MOCK.rawDelay, () => send(resp));
  }
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "approve_raw") {
        if (MOCK.approveFail) return send({ok: true, msg: MOCK.approveFail});
        MOCK.resolved[(d.project || "p1") + "|" + d.name] = true;
        return send({ok: true, msg: "已代为确认 " + d.name});
      }
      if (d.act === "key" || d.act === "deny") return send({ok: true, msg: "已按 Esc"});
      return send({ok: true, msg: ""});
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
  const shot = async (name) => {
    const r = await cmd("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(SHOTS, name), Buffer.from(r.result.data, "base64"));
  };
  return {ws, cmd, evalJs, shot};
}
function bumpSig(pr, name, sig) {  // 模拟上半截变了：对话框文本/ask_sig 不变，只改全屏原始签名
  const a = (MOCK.agents[pr] || []).find(x => x.name === name);
  if (a) a.ask_raw_sig = sig;
  const r = MOCK.raw[pr + "|" + name];
  if (r) r.sig = sig;
}
async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  const {ws, cmd, evalJs, shot} = await cdp(ch.port);
  try {
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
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
    await waitJs(`!!document.getElementById("home") && typeof META !== "undefined" && Array.isArray(META.projects)`, "页面加载");
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 4`, "p1 加载");

    // 1) 只给 codex/agy unknown_top “看原始屏幕”，claude/ollama 保持现状不给；打开前没有允许
    const vis1 = await evalJs(`(async () => {
      const out = {};
      for (const n of ["cx", "ag", "cl", "ol"]) {
        pick(n);
        const b = document.getElementById("banner");
        // 横幅要等取数回来才重画，电脑忙时不止 60 毫秒：等到上面的按钮都是这个会话的
        for (let i = 0; i < 100; i++) {
          await new Promise(r => setTimeout(r, 60));
          const own = [...b.querySelectorAll("[data-name]")];
          if (own.length && own.every(x => x.dataset.name === n)) break;
        }
        out[n] = {rawBtn: !!b.querySelector(".askrawbtn"), allow: !!b.querySelector(".askrawallow"),
          rawPre: !!b.querySelector(".askrawscreen")};
      }
      pick("cx"); await new Promise(r => setTimeout(r, 60));
      return out;
    })()`);
    check(vis1.cx.rawBtn && vis1.cx.allow === false && vis1.cx.rawPre === false &&
      vis1.ag.rawBtn && vis1.cl.rawBtn === false && vis1.ol.rawBtn === false && !vis1.cl.allow && !vis1.ol.allow,
      "只有 codex/agy 的 unknown_top 确认框给“看原始屏幕”按钮；claude/ollama 不给；打开前没有“我看过了，允许”", JSON.stringify(vis1));

    // 2) 首页待确认列表和大总管页也一致
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true && document.querySelectorAll("#pendingBox .pendcard").length >= 4 && !!document.querySelector("#hqBanner .askrawbtn")`, "首页待确认与大总管页就绪");
    const homeBtns = await evalJs(`(() => {
      const card = n => document.querySelector('#pendingBox .pendcard[data-name="' + n + '"]');
      const hb = document.getElementById("hqBanner");
      return {cx: !!card("cx") && !!card("cx").querySelector(".askrawbtn"),
        ag: !!card("ag") && !!card("ag").querySelector(".askrawbtn"),
        cl: !!card("cl") && !!card("cl").querySelector(".askrawbtn"),
        ol: !!card("ol") && !!card("ol").querySelector(".askrawbtn"),
        hq: !!hb.querySelector(".askrawbtn"), allowAny: document.querySelectorAll(".askrawallow").length};
    })()`);
    check(homeBtns.cx && homeBtns.ag && !homeBtns.cl && !homeBtns.ol && homeBtns.hq && homeBtns.allowAny === 0,
      "首页待确认列表、大总管页与项目页一致：只有 codex/agy 给“看原始屏幕”，打开前没有允许", JSON.stringify(homeBtns));

    // 3) 大总管页点开原始屏幕：纯文本转义、行数、允许在下面、拒绝旁边
    await evalJs(`document.querySelector("#hqBanner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#hqBanner .askrawscreen") && !!document.querySelector("#hqBanner .askrawallow")`, "大总管页原始屏幕打开");
    const hqRaw = await evalJs(`(() => {
      const box = document.getElementById("hqBanner"), pre = box.querySelector(".askrawscreen"),
        allow = box.querySelector(".askrawallow"), deny = [...box.querySelectorAll("button")].find(b => b.textContent.trim() === "拒绝");
      const pr = pre.getBoundingClientRect(), ar = allow ? allow.getBoundingClientRect() : null;
      return {text: pre.textContent, inner: pre.innerHTML, meta: box.querySelector(".askrawmeta").textContent,
        allowText: allow ? allow.textContent.trim() : "", denyText: deny ? deny.textContent.trim() : "",
        allowBelow: ar ? ar.top >= pr.bottom - 1 : false,
        escaped: pre.textContent.includes("<i>x</i>") && !pre.querySelector("i") && !pre.querySelector("script")};
    })()`);
    check(hqRaw.meta.includes("已显示") && hqRaw.meta.includes("行") && hqRaw.allowText === "我看过了，允许" &&
      hqRaw.denyText === "拒绝" && hqRaw.allowBelow && hqRaw.escaped && hqRaw.text.includes("HQ raw upper <i>x</i>"),
      "大总管页原始屏幕：纯文本转义、写明显示多少行，允许按钮在原始屏幕下面、拒绝在旁边", JSON.stringify(hqRaw));
    // 签名变了，大总管页已打开的原始屏幕作废并收起允许
    bumpSig("hq", "boss", "raw-hq-2");
    await evalJs(`(async () => { await refreshHqState(); return true; })()`);
    await waitJs(`!document.querySelector("#hqBanner .askrawscreen") && !document.querySelector("#hqBanner .askrawallow") && !!document.querySelector("#hqBanner .askrawbtn")`, "大总管页签名变化后收起原始屏幕");
    check(true, "大总管页：签名变了，已打开的原始屏幕立刻作废并收起允许按钮", "");

    // 首页待确认卡片：打开后签名变了也作废
    MOCK.agents.hq.find(a => a.name === "boss").ask_raw_sig = "raw-hq-1";
    MOCK.raw["hq|boss"].sig = "raw-hq-1";
    await evalJs(`(async () => { await refreshHqState(); await loadPending(); return true; })()`);
    await waitJs(`!!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawbtn')`, "待确认卡片就绪");
    await evalJs(`document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawbtn').click(); true`);
    await waitJs(`!!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawscreen') && !!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawallow')`, "待确认列表原始屏幕打开");
    bumpSig("p1", "cx", "raw-cx-pending-2");
    await evalJs(`(async () => { await loadPending(); return true; })()`);
    await waitJs(`!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawscreen') && !document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawallow') && !!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawbtn')`, "待确认列表签名变化后收起");
    check(true, "首页待确认列表：签名变了，已打开的原始屏幕作废并收起允许按钮", "");
    // 恢复 p1 cx 状态
    MOCK.agents.p1.find(a => a.name === "cx").ask_raw_sig = "raw-cx-1";
    MOCK.raw["p1|cx"].sig = "raw-cx-1";
    await evalJs(`(async () => { await loadPending(); return true; })()`);

    // 4) 项目页：点开原始屏幕，默认滚到最底、能往上滚、重画保持位置；行数/提示；allow/deny
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 4`, "回 p1");
    await evalJs(`pick("cx"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawbtn")`, "cx 看原始屏幕按钮");
    MOCK.rawDelay = 200;
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawscreen")`, "原始屏幕打开", 10000);
    MOCK.rawDelay = 0;
    const raw4 = await evalJs(`(() => {
      const pre = document.querySelector("#banner .askrawscreen");
      const txt = pre.textContent, lines = txt.split("\\n").length;
      const atBottom = pre.scrollHeight <= pre.clientHeight + 1 || pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 2;
      const meta = document.querySelector("#banner .askrawmeta").textContent;
      pre.scrollTop = 0;
      return {lines, atBottom, scrollable: pre.scrollHeight > pre.clientHeight,
        meta, escaped: !pre.querySelector("b") && !pre.querySelector("script") && txt.includes("<b>raw</b>"),
        white: getComputedStyle(pre).whiteSpace, overflow: getComputedStyle(pre).overflowY,
        allow: !!document.querySelector("#banner .askrawallow")};
    })()`);
    await evalJs(`(async () => { await refresh(); return true; })()`);
    await sleep(100);
    const raw4b = await evalJs(`({top: document.querySelector("#banner .askrawscreen").scrollTop,
      has: !!document.querySelector("#banner .askrawscreen")})`);
    check(raw4.lines >= 40 && raw4.lines <= 300 && raw4.atBottom && raw4.scrollable && raw4.escaped &&
      raw4.meta.includes("已显示 " + raw4.lines + " 行") && raw4.white === "pre" && raw4.overflow === "auto" &&
      raw4.allow && raw4b.has && raw4b.top === 0,
      "项目页原始屏幕：整段纯文本转义、等宽不折叠、写明行数、默认停在最底部且能往上滚（重画不跳回）", JSON.stringify({raw4, raw4b}));

    // 5) 拿不到更早内容时写明“只能看到这些，命令更长请到终端看”；agy 信任框也能允许
    await evalJs(`pick("ag"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawbtn")`, "ag 看原始屏幕按钮");
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawscreen") && !!document.querySelector("#banner .askrawallow")`, "ag 原始屏幕打开");
    const agRaw = await evalJs(`({meta: document.querySelector("#banner .askrawmeta").textContent,
      allow: document.querySelector("#banner .askrawallow") ? document.querySelector("#banner .askrawallow").textContent.trim() : "",
      text: document.querySelector("#banner .askrawscreen").textContent})`);
    check(agRaw.meta.includes(EARLIER_NOTE) && agRaw.allow === "我看过了，允许" && agRaw.text.includes("Trust this folder"),
      "拿不到更早内容时写明“只能看到这些，命令更长请到终端看”；agy 信任文件夹框看完也能允许", JSON.stringify(agRaw));

    // 6) 切换会话不串：cx 开着 cx 的原始屏幕，切到 ag 不显示 cx 的内容/允许；切回 cx 仍是 cx 内容
    await evalJs(`pick("cx"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawscreen") && document.querySelector("#banner .askrawscreen").textContent.includes("UPPER <b>raw</b>")`, "cx 原始屏幕");
    await evalJs(`pick("ag"); true`);
    await sleep(100);
    const switchAg = await evalJs(`({raw: !!document.querySelector("#banner .askrawscreen"),
      cx: document.getElementById("banner").textContent.includes("UPPER <b>raw</b>"),
      ag: document.querySelector("#banner .askrawscreen") ? document.querySelector("#banner .askrawscreen").textContent.includes("agy older") : false,
      html: document.getElementById("banner").textContent})`);
    await evalJs(`pick("cx"); true`);
    await sleep(100);
    const switchCx = await evalJs(`({raw: !!document.querySelector("#banner .askrawscreen"),
      cx: document.querySelector("#banner .askrawscreen") ? document.querySelector("#banner .askrawscreen").textContent.includes("UPPER <b>raw</b>") : false,
      ag: document.getElementById("banner").textContent.includes("agy older")})`);
    check(!switchAg.cx && (!switchAg.raw || switchAg.ag) && switchCx.raw && switchCx.cx && !switchCx.ag,
      "切换会话不串：不同会话的原始屏幕/允许按钮互不串（各自显示自己的内容）", JSON.stringify({switchAg: {raw: switchAg.raw, cx: switchAg.cx, ag: switchAg.ag}, switchCx}));

    // 7) 签名变了：项目页已打开的原始屏幕作废、允许收起、按钮回来
    bumpSig("p1", "cx", "raw-cx-2");
    await evalJs(`(async () => { await refresh(); return true; })()`);
    await waitJs(`!document.querySelector("#banner .askrawscreen") && !document.querySelector("#banner .askrawallow") && !!document.querySelector("#banner .askrawbtn")`, "项目页签名变化收起原始屏幕");
    check(true, "项目页：签名变了（上半截变了框没变），已打开的原始屏幕作废并收起允许按钮", "");
    // 首页留下的待确认数据还是旧签名（没有 loadPending）：换框后再点仍要打得开
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawscreen") && !!document.querySelector("#banner .askrawallow")`, "换框后再次打开原始屏幕");
    check(true, "项目页：换过确认框后，再点“看原始屏幕”能打开", "");

    // 8) 只有宽授权选项：原始屏幕能看，但不给“我看过了，允许”，拒绝保留
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`S.project === "p2" && !!document.querySelector("#banner .askrawbtn")`, "p2 cw 就绪");
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawscreen")`, "cw 原始屏幕打开");
    const wide = await evalJs(`({pre: !!document.querySelector("#banner .askrawscreen"),
      allow: !!document.querySelector("#banner .askrawallow"),
      deny: [...document.querySelectorAll("#banner button")].some(b => b.textContent.trim() === "拒绝")})`);
    check(wide.pre && !wide.allow && wide.deny,
      "只有更宽授权选项（没有“只允许这一次”）时不给“我看过了，允许”，保留“拒绝”", JSON.stringify(wide));

    // 9) 点“我看过了，允许”：带签名只发一次；成功关闭；失败在原处提示并收起允许
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 4`, "回 p1 测允许");
    // 重新设 cx 状态，打开原始屏幕
    MOCK.resolved = {};
    const cxAgent = MOCK.agents.p1.find(a => a.name === "cx");
    cxAgent.ask_raw_sig = "raw-cx-allow";
    MOCK.raw["p1|cx"].sig = "raw-cx-allow";
    await evalJs(`(async () => { await refresh(); await loadPending(); return true; })()`);
    await evalJs(`pick("cx"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawbtn")`, "cx 允许前按钮");
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawallow")`, "cx 允许按钮");
    MOCK.acts.length = 0;
    await evalJs(`document.querySelector("#banner .askrawallow").click(); true`);
    await waitJs(`!document.querySelector("#banner .askrawscreen") && !document.querySelector("#banner .askrawallow")`, "允许成功后原始屏幕收起", 10000);
    const acts9 = MOCK.acts.filter(a => a.act === "approve_raw");
    const a9 = acts9[0] || {};
    const allow9 = await evalJs(`({toast: document.getElementById("toast").textContent,
      raw: !!document.querySelector("#banner .askrawscreen")})`);
    check(acts9.length === 1 && a9.name === "cx" && a9.project === "p1" && a9.raw_sig === "raw-cx-allow" &&
      !("sig" in a9) && !allow9.raw && allow9.toast.includes("已代为确认"),
      "点“我看过了，允许”带回签名（只发一次）；成功后原始屏幕和允许按钮消失", JSON.stringify({acts9, allow9}));

    // 10) 后端提示屏幕变了：原处提示“屏幕刚才变了，请重新看”，作废原始屏幕/允许按钮
    MOCK.resolved = {};
    const cxA = MOCK.agents.p1.find(a => a.name === "cx");
    cxA.ask_raw_sig = "raw-cx-mismatch";
    MOCK.raw["p1|cx"].sig = "raw-cx-mismatch";
    await evalJs(`(async () => { await refresh(); await loadPending(); return true; })()`);
    await evalJs(`pick("cx"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawbtn")`, "cx 失配前按钮");
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawallow")`, "cx 失配前允许按钮");
    MOCK.approveFail = "屏幕刚才变了，请重新看";
    await evalJs(`document.querySelector("#banner .askrawallow").click(); true`);
    await waitJs(`!document.querySelector("#banner .askrawscreen") && !document.querySelector("#banner .askrawallow")`, "失配后收起", 10000);
    await sleep(120);
    const mismatch = await evalJs(`({text: document.getElementById("banner").textContent,
      toast: document.getElementById("toast").textContent, btn: !!document.querySelector("#banner .askrawbtn")})`);
    MOCK.approveFail = "";
    check(mismatch.text.includes("屏幕刚才变了，请重新看") && mismatch.toast.includes("屏幕刚才变了，请重新看") && mismatch.btn,
      "后端发现屏幕变了：提示“屏幕刚才变了，请重新看”，不按回车，收起允许按钮", JSON.stringify(mismatch));

    // 11) 1280 宽、900 宽、640 高：原始屏幕打开时发送框和按钮都看得见；截图
    MOCK.resolved = {};
    const cxa = MOCK.agents.p1.find(a => a.name === "cx");
    cxa.ask_raw_sig = "raw-cx-final";
    MOCK.raw["p1|cx"].sig = "raw-cx-final";
    await evalJs(`(async () => { await refresh(); await loadPending(); return true; })()`);
    await evalJs(`pick("cx"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawbtn")`, "截图前按钮");
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawallow") && !!document.querySelector("#banner .askrawscreen")`, "截图前原始屏幕");
    await evalJs(`document.getElementById("toast").style.opacity = "0"; true`);
    await sleep(120);
    const rectInfo = async () => evalJs(`(() => {
      const rrEl = e => { if (!e) return null; const b = e.getBoundingClientRect(); return {l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height}; };
      const rr = sel => rrEl(document.querySelector(sel));
      const a = document.querySelector("#banner .askrawallow");
      const d = [...document.querySelectorAll("#banner button")].find(b => b.textContent.trim() === "拒绝");
      const allow = rrEl(a), deny = rrEl(d), inp = rr("#inputrow"), pre = rr("#banner .askrawscreen");
      const btnOk = e => { if (!e) return false; const b = e.getBoundingClientRect(); const m = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2); return !!(m && (m === e || e.contains(m))); };
      return {win: innerWidth, h: innerHeight, allow, deny, input: inp, pre,
        allowVisible: !!(allow && allow.t >= 0 && allow.b <= innerHeight + 1 && btnOk(a)),
        denyVisible: !!(deny && deny.t >= 0 && deny.b <= innerHeight + 1 && btnOk(d)),
        inputVisible: !!(inp && inp.t >= 0 && inp.b <= innerHeight + 1),
        preAboveInput: !!(pre && inp && pre.b <= inp.t + 1 || allow && inp && allow.b <= inp.t + 1)};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1280`, "1280 宽");
    await sleep(200);
    const l1280 = await rectInfo();
    await shot("rawask-1280.png");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 800, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900`, "900 宽");
    await sleep(200);
    const l900 = await rectInfo();
    await shot("rawask-900.png");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 640, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1280 && innerHeight === 640`, "1280x640 高");
    await sleep(200);
    const l640 = await rectInfo();
    await shot("rawask-640h.png");
    check(l1280.win === 1280 && l1280.allowVisible && l1280.denyVisible && l1280.inputVisible &&
      l900.win === 900 && l900.allowVisible && l900.denyVisible && l900.inputVisible &&
      l640.win === 1280 && l640.h === 640 && l640.allowVisible && l640.denyVisible && l640.inputVisible,
      "1280 宽、900 宽、640 高：原始屏幕打开时允许/拒绝按钮和发送框都看得见、点得到", JSON.stringify({l1280, l900, l640}));

    const errors = await evalJs(`window.__browserErrors || []`);
    check(!errors.length, "浏览器无脚本异常", JSON.stringify(errors));
    check(fs.existsSync(path.join(SHOTS, "rawask-1280.png")) && fs.existsSync(path.join(SHOTS, "rawask-900.png")) &&
      fs.existsSync(path.join(SHOTS, "rawask-640h.png")), "三张截图已保存", SHOTS);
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
