// 1.1.22 界面四处小修（假 API，不启动真实会话/tmux）：
// 1 新建会话/改名显示名重复当场提示（不拦）；首页按所选项目 names 比，换项目重比
// 2 看原始屏幕不能允许时显示后端 reason，没有才用默认句（项目页、首页待确认、大总管页）
// 3 首页待确认命令框轮询重画保持滚动位置，换确认框才归零
// 4 新建项目勾选“创建后启动团队”按启动结果如实提示；不勾保持原话
// 截图放测试临时根下 ui-1122/。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const CODEX = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_codex.txt"), "utf8").trimEnd();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const SHOTS = path.join(SAFE_BASE, "ui-1122");
fs.mkdirSync(SHOTS, {recursive: true});
const TMP = fs.mkdtempSync(path.join(SHOTS, "tmp-"));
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
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/mock/p1", session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", ask_raw_sig: "",
  boss: false, pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false, running: true,
  started: true, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const LONG_ASK = Array.from({length: 80}, (_, i) => `command ${i}: echo line-${i} && true`).join("\n");
const RAW_DEFAULT = "这个确认框没有“只允许这一次”的选项，不能从这里允许。";
const MOCK = {
  acts: [], labels: [],
  rawReason: {
    "p1|cx": "这个框只能到终端里手动确认（假后端 reason：项目页/首页）",
    "hq|boss": "大总管这个框只能手动确认（假后端 reason：大总管页）",
    "p2|plain": "",
  },
};
function agentsFor(pr) {
  const up = name => baseAgent(name, {boss: name === "boss", cwd: "/mock/work/" + pr, st: "idle", status_label: "空闲"});
  const dead = name => Object.assign(up(name), {st: "off", status_label: "已退出", running: false, started: false});
  if (pr === "upok") return [up("boss"), up("writer")];
  if (pr === "updead") return [dead("boss")];
  if (pr === "uphalf") return [up("boss"), dead("writer")];
  if (pr === "hq") return [
    baseAgent("boss", {kind: "codex", boss: true, cwd: "/mock/hq", st: "ask", status_label: "等你确认",
      ask_text: CODEX, ask_choice: "unknown_top", ask_sig: "hq-sig", ask_raw_sig: "hq-raw"}),
  ];
  if (pr === "p1") return [
    baseAgent("cx", {kind: "codex", cwd: "/mock/p1", st: "ask", status_label: "等你确认",
      ask_text: CODEX, ask_choice: "unknown_top", ask_sig: "cx-sig", ask_raw_sig: "cx-raw"}),
    baseAgent("askcut", {kind: "claude", cwd: "/mock/p1", st: "ask", status_label: "等你确认",
      ask_text: MOCK.askcutText || LONG_ASK, ask_choice: "ok", ask_sig: MOCK.askcutSig || "askcut-sig"}),
    baseAgent("writer", {kind: "claude", label: "写手", cwd: "/mock/p1"}),
    baseAgent("qian", {kind: "claude", label: "前端", cwd: "/mock/p1"}),
  ];
  if (pr === "p2") return [
    baseAgent("plain", {kind: "codex", cwd: "/mock/p2", st: "ask", status_label: "等你确认",
      ask_text: CODEX, ask_choice: "unknown_top", ask_sig: "plain-sig", ask_raw_sig: "plain-raw"}),
    baseAgent("helper", {kind: "claude", label: "助手", cwd: "/mock/p2"}),
  ];
  return [];
}
function projectRows() {
  return [{name: "p1", title: "项目一", status: "active", boss: "writer", workdir: "/mock/p1", quota: 0},
    {name: "p2", title: "项目二", status: "active", boss: "helper", workdir: "/mock/p2", quota: 0}];
}
function stateFor(pr) {
  return {project: pr, agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    version: "1.1.22", iterm_hint: {available: true, session: true, attached: true, show: false},
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "boss", running: false}};
}
function sidebarRow(p, cur) {
  const ags = agentsFor(p.name);
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0,
    statuses: ags.map(a => a.st), agents: p.name === cur ? ags : [],
    names: ags.map(a => ({name: a.name, label: a.label || ""})),
    boss: p.boss || "", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"};
}
function pendingItems() {
  const out = [];
  for (const pr of ["p1", "p2"]) for (const a of agentsFor(pr)) {  // 大总管有待确认卡片时横幅会收起，这里单独验大总管横幅
    if (a.st !== "ask") continue;
    out.push({project: pr, name: a.name, kind: a.kind, label: a.label || "", ask_text: a.ask_text,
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
    return send({multi: true, project: "hq", projects: projectRows(), version: "1.1.22", backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: {paused: false, boss: "boss", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["ask"], agents: agentsFor("hq"),
        names: agentsFor("hq").map(a => ({name: a.name, label: a.label || ""})),
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "ask", boss_status_label: "等你确认"},
      projects: projectRows().map(p => sidebarRow(p, cur)), archived: [],
      chief: {paused: false, boss: "boss", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || (q.get("name") === "boss" ? "hq" : "p1");
    return send(stateFor(pr));
  }
  if (u.pathname === "/api/screen") return send({suggest: "", text:
    q.get("project") === "updead" ? "[hub] 启动标记 boss\nzsh: command not found: claude\n[hub] boss 已退出" :
    q.get("project") === "upok" || q.get("project") === "uphalf" ? "Claude Code ready" : ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有找到该会话的 transcript", started: false});
  if (u.pathname === "/api/pending") return send({items: pendingItems()});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({recommend: "claude", items: []});
  if (u.pathname === "/api/config") return send({config: {
    tmp_dir: "/mock/tmp", backup_dir: "/mock/backup", backup_interval_min: 7, notify: true,
    notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: false, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, version: "1.1.22", backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/_labels") return send(MOCK.labels);
  if (u.pathname === "/api/raw_ask") {
    const pr = q.get("project") || "hq", nm = q.get("name") || "";
    const a = agentsFor(pr).find(x => x.name === nm) || {};
    const text = `RAW <b>escaped</b> ${pr}/${nm}\n` +
      Array.from({length: 14}, (_, i) => `raw screen line ${i} for ${nm}`).join("\n") + "\n" + CODEX;
    return send({ok: true, text, lines: text.split("\n").length, earlier_missing: false,
      sig: a.ask_raw_sig || "raw", can_allow: false,
      reason: Object.prototype.hasOwnProperty.call(MOCK.rawReason, pr + "|" + nm) ? MOCK.rawReason[pr + "|" + nm] : ""});
  }
  if (u.pathname === "/api/label") {
    body().then(d => {
      MOCK.labels.push(d);
      return send({ok: true, label: d.label || ""});
    });
    return;
  }
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "project_new") {
        return send({ok: true, msg: `已登记 boss（claude / opus）。hub up boss 启动\n项目 ${d.name} 已创建：/mock/projects/${d.name}（工作目录 ${d.workdir}）`});
      }
      if (d.act === "up") {
        if (d.project === "upfail") return send({ok: true, msg: "boss: 启动失败——找不到 claude 命令"});
        if (d.project === "upok") return send({ok: true, msg: "boss: 新建会话\nwriter: 恢复会话"});
        return send({ok: true, msg: "boss: 新建会话"});
      }
      if (d.act === "add") return send({ok: true, msg: `已登记 ${d.name}（claude）。hub up ${d.name} 启动\n${d.name}: 新建会话`});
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
  const shot = async name => {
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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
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
    await waitJs(`HOME_VIEW === true && document.getElementById("home").style.display === "grid" && SIDEBAR && SIDEBAR.projects && SIDEBAR.projects.length === 2`, "首页和侧栏加载");

    // ===== 1) 新建会话显示名重复：名字下面当场写和谁重名；换项目重新比；不拦创建 =====
    const dupP1 = await evalJs(`(async () => {
      await openAgent();
      const sel = document.getElementById("aProject"), inp = document.getElementById("aName"), w = document.getElementById("aNameWarn");
      sel.value = "p1"; sel.dispatchEvent(new Event("change", {bubbles: true}));
      inp.value = "写手"; inp.dispatchEvent(new Event("input", {bubbles: true}));
      const wr = w.getBoundingClientRect(), ir = inp.getBoundingClientRect(), dr = document.getElementById("dAgent").getBoundingClientRect();
      const mid = document.elementFromPoint((wr.left + wr.right) / 2, (wr.top + wr.bottom) / 2);
      return {text: w.textContent, display: getComputedStyle(w).display,
        below: wr.top >= ir.bottom - 1, inDialog: wr.top >= dr.top && wr.bottom <= dr.bottom,
        visible: wr.width > 0 && wr.height > 0 && wr.top >= 0 && wr.bottom <= innerHeight, hit: !!mid && (mid === w || w.contains(mid)),
        cwd: document.getElementById("aCwd").value};
    })()`);
    await shot("01-name-dup-p1.png");
    check(dupP1.text === "和 写手 重名" && dupP1.display !== "none" && dupP1.below && dupP1.inDialog &&
      dupP1.visible && dupP1.hit && dupP1.cwd === "/mock/p1",
      "新建会话：中文显示名和项目里已有会话重名时，名字下面当场写明“和 写手 重名”，直接看得见",
      JSON.stringify(dupP1));

    const dupP2 = await evalJs(`(() => {
      const sel = document.getElementById("aProject"), inp = document.getElementById("aName"), w = document.getElementById("aNameWarn");
      sel.value = "p2"; sel.dispatchEvent(new Event("change", {bubbles: true}));
      const cleared = {text: w.textContent, display: getComputedStyle(w).display};
      inp.value = "助手"; inp.dispatchEvent(new Event("input", {bubbles: true}));
      const wr = w.getBoundingClientRect();
      return {cleared, text: w.textContent, display: getComputedStyle(w).display,
        visible: wr.width > 0 && wr.height > 0 && wr.top >= 0 && wr.bottom <= innerHeight,
        cwd: document.getElementById("aCwd").value};
    })()`);
    await shot("02-name-dup-p2.png");
    check(dupP2.cleared.text === "" && dupP2.cleared.display === "none" &&
      dupP2.text === "和 助手 重名" && dupP2.display !== "none" && dupP2.visible && dupP2.cwd === "/mock/p2",
      "首页新建会话换项目时重新按新项目的名单比：换到 p2 后旧的“写手”提示消失，输入“助手”当场提示和 p2 的助手重名",
      JSON.stringify(dupP2));

    MOCK.acts.length = 0;
    await evalJs(`document.getElementById("aCreateBtn").click(); true`);
    await waitJs(`!document.getElementById("dAgent").open`, "重名提示不拦创建：弹窗关闭");
    const addDup = await evalJs(`fetch("/api/_acts").then(r => r.json()).then(a => a.filter(x => x.act === "add").slice(-1)[0] || {})`);
    check(addDup.project === "p2" && addDup.label === "助手" && addDup.name && addDup.name !== "helper",
      "显示名重名只提示不拦：仍能点“创建并启动”，自动英文名避开已有 helper，创建发到所选 p2",
      JSON.stringify(addDup));

    // 改名：和同一项目别的会话显示名重复，当场提示且仍能保存
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`!HOME_VIEW && S.project === "p1" && S.agents.some(a => a.name === "writer")`, "进入 p1 项目页");
    const ren = await evalJs(`(() => {
      openLabel("writer");
      const inp = document.getElementById("labelInput"), m = document.getElementById("labelMsg");
      inp.value = "前端"; inp.dispatchEvent(new Event("input", {bubbles: true}));
      const mr = m.getBoundingClientRect(), ir = inp.getBoundingClientRect();
      const mid = document.elementFromPoint((mr.left + mr.right) / 2, (mr.top + mr.bottom) / 2);
      return {open: document.getElementById("dLabel").open, text: m.textContent, color: getComputedStyle(m).color,
        below: mr.top >= ir.bottom - 1, visible: mr.width > 0 && mr.height > 0 && mr.top >= 0 && mr.bottom <= innerHeight,
        hit: !!mid && (mid === m || m.contains(mid))};
    })()`);
    await shot("03-rename-dup.png");
    check(ren.open && ren.text.includes("和 前端 重名") && ren.text.includes("仍可保存") && ren.below && ren.visible && ren.hit,
      "改名：输入和同一项目别的会话重名的显示名“前端”，名字下面当场提示“和 前端 重名（仍可保存）”且直接看得见",
      JSON.stringify(ren));
    MOCK.labels.length = 0;
    await evalJs(`document.getElementById("dLabel").querySelector("button.primary").click(); true`);
    await waitJs(`!document.getElementById("dLabel").open`, "重名提示仍可保存");
    const savedLabel = await evalJs(`fetch("/api/_labels").then(r => r.json()).then(a => a.slice(-1)[0] || {})`);
    check(savedLabel.name === "writer" && savedLabel.label === "前端",
      "改名重名只提示不拦：点保存照常提交 /api/label", JSON.stringify(savedLabel));
    await evalJs(`document.getElementById("toast").style.opacity = 0; true`);  // 清掉上一项提示，截图只看本项

    // ===== 2) 看原始屏幕不能允许：三处显示后端 reason；没给 reason 才用默认句 =====
    await evalJs(`pick("cx"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawbtn")`, "项目页 cx 看原始屏幕按钮");
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawscreen")`, "项目页原始屏幕打开");
    const rawProj = await evalJs(`(() => {
      const b = document.getElementById("banner"), h = b.querySelector(".askrawactions .hint");
      const allow = b.querySelector(".askrawallow"), deny = b.querySelector(".askrawactions button");
      const rr = h ? h.getBoundingClientRect() : null, dr = deny ? deny.getBoundingClientRect() : null;
      const mid = rr ? document.elementFromPoint((rr.left + rr.right) / 2, (rr.top + rr.bottom) / 2) : null;
      const dmid = dr ? document.elementFromPoint((dr.left + dr.right) / 2, (dr.top + dr.bottom) / 2) : null;
      return {hint: h ? h.textContent : "", allow: !!allow, deny: !!deny,
        visible: !!rr && rr.width > 0 && rr.height > 0 && rr.top >= 0 && rr.bottom <= innerHeight,
        hit: !!mid && (mid === h || h.contains(mid)),
        denyVisible: !!dr && dr.width > 0 && dr.height > 0 && dr.top >= 0 && dr.bottom <= innerHeight && !!dmid && (dmid === deny || deny.contains(dmid))};
    })()`);
    await shot("04-raw-reason-project.png");
    check(rawProj.hint === MOCK.rawReason["p1|cx"] && !rawProj.hint.includes("没有“只允许这一次”") &&
      !rawProj.allow && rawProj.deny && rawProj.visible && rawProj.hit && rawProj.denyVisible,
      "项目页原始屏幕不能允许时：显示后端 reason（不是默认句），没有允许按钮，拒绝按钮直接看得见可点",
      JSON.stringify(rawProj));

    await evalJs(`ASK_RAW = {}; ASK_RAW_MSG = {}; location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true && document.querySelectorAll("#pendingBox .pendcard").length >= 3 && !!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawbtn')`, "首页待确认 cx 原始屏幕按钮");
    await evalJs(`(() => { const c = document.querySelector('#pendingBox .pendcard[data-name="cx"]'); c.scrollIntoView({block: "center"}); c.querySelector(".askrawbtn").click(); return true; })()`);
    await waitJs(`!!document.querySelector('#pendingBox .pendcard[data-name="cx"] .askrawscreen')`, "首页待确认原始屏幕打开");
    const rawPend = await evalJs(`(() => {
      const c = document.querySelector('#pendingBox .pendcard[data-name="cx"]');
      c.scrollIntoView({block: "center"});
      const h = c.querySelector(".askrawactions .hint"), allow = c.querySelector(".askrawallow"), deny = c.querySelector(".askrawactions button");
      const rr = h ? h.getBoundingClientRect() : null, dr = deny ? deny.getBoundingClientRect() : null;
      const mid = rr ? document.elementFromPoint((rr.left + rr.right) / 2, (rr.top + rr.bottom) / 2) : null;
      const dmid = dr ? document.elementFromPoint((dr.left + dr.right) / 2, (dr.top + dr.bottom) / 2) : null;
      return {hint: h ? h.textContent : "", allow: !!allow, deny: !!deny,
        visible: !!rr && rr.width > 0 && rr.height > 0 && rr.top >= 0 && rr.bottom <= innerHeight,
        hit: !!mid && (mid === h || h.contains(mid)),
        denyVisible: !!dr && dr.width > 0 && dr.height > 0 && dr.top >= 0 && dr.bottom <= innerHeight && !!dmid && (dmid === deny || deny.contains(dmid))};
    })()`);
    await shot("05-raw-reason-pending.png");
    check(rawPend.hint === MOCK.rawReason["p1|cx"] && !rawPend.allow && rawPend.deny &&
      rawPend.visible && rawPend.hit && rawPend.denyVisible,
      "首页待确认卡片原始屏幕不能允许时：和项目页一致显示后端 reason，没有允许按钮，拒绝按钮直接看得见",
      JSON.stringify(rawPend));

    await waitJs(`!!document.querySelector("#hqBanner .askrawbtn")`, "大总管横幅看原始屏幕按钮");
    await evalJs(`(() => { const b = document.getElementById("hqBanner"); b.scrollIntoView({block: "center"}); b.querySelector(".askrawbtn").click(); return true; })()`);
    await waitJs(`!!document.querySelector("#hqBanner .askrawscreen")`, "大总管页原始屏幕打开");
    const rawHq = await evalJs(`(() => {
      const b = document.getElementById("hqBanner");
      b.scrollIntoView({block: "center"});
      const h = b.querySelector(".askrawactions .hint");
      const allow = b.querySelector(".askrawallow"), deny = b.querySelector(".askrawactions button");
      const rr = h ? h.getBoundingClientRect() : null, dr = deny ? deny.getBoundingClientRect() : null;
      const mid = rr ? document.elementFromPoint((rr.left + rr.right) / 2, (rr.top + rr.bottom) / 2) : null;
      const dmid = dr ? document.elementFromPoint((dr.left + dr.right) / 2, (dr.top + dr.bottom) / 2) : null;
      return {hint: h ? h.textContent : "", allow: !!allow, deny: !!deny,
        visible: !!rr && rr.width > 0 && rr.height > 0 && rr.top >= 0 && rr.bottom <= innerHeight,
        hit: !!mid && (mid === h || h.contains(mid)),
        denyVisible: !!dr && dr.width > 0 && dr.height > 0 && dr.top >= 0 && dr.bottom <= innerHeight && !!dmid && (dmid === deny || deny.contains(dmid))};
    })()`);
    await shot("06-raw-reason-hq.png");
    check(rawHq.hint === MOCK.rawReason["hq|boss"] && !rawHq.allow && rawHq.deny &&
      rawHq.visible && rawHq.hit && rawHq.denyVisible,
      "大总管页原始屏幕不能允许时：显示后端给的 reason（不是默认句），没有允许按钮，拒绝按钮直接看得见",
      JSON.stringify(rawHq));

    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`!HOME_VIEW && S.project === "p2" && !!document.querySelector("#banner .askrawbtn")`, "p2 项目页原始屏幕按钮");
    await evalJs(`pick("plain"); true`);
    await waitJs(`!!document.querySelector("#banner .askrawbtn")`, "p2 plain 看原始屏幕按钮");
    await evalJs(`document.querySelector("#banner .askrawbtn").click(); true`);
    await waitJs(`!!document.querySelector("#banner .askrawscreen")`, "p2 plain 原始屏幕打开");
    const rawDefault = await evalJs(`(() => {
      const b = document.getElementById("banner"), h = b.querySelector(".askrawactions .hint");
      const rr = h ? h.getBoundingClientRect() : null;
      return {hint: h ? h.textContent : "", allow: !!b.querySelector(".askrawallow"),
        visible: !!rr && rr.width > 0 && rr.height > 0 && rr.top >= 0 && rr.bottom <= innerHeight};
    })()`);
    await shot("07-raw-default.png");
    check(rawDefault.hint === RAW_DEFAULT && !rawDefault.allow && rawDefault.visible,
      "后端没给 reason 时才用原来的默认句“这个确认框没有只允许这一次的选项，不能从这里允许。”",
      JSON.stringify(rawDefault));

    // ===== 3) 首页待确认命令框轮询重画：保持滚动位置；换确认框归零 =====
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true && !!document.querySelector('#pendingBox .pendcard[data-name="askcut"] pre.pendask')`, "首页待确认 askcut 命令框");
    const scrollBefore = await evalJs(`(() => {
      const c = document.querySelector('#pendingBox .pendcard[data-name="askcut"]');
      c.scrollIntoView({block: "center"});
      const pre = c.querySelector("pre.pendask");
      const max = pre.scrollHeight - pre.clientHeight;
      const target = Math.min(140, max);
      pre.scrollTop = target;
      return {top: pre.scrollTop, target, max, h: pre.clientHeight, sh: pre.scrollHeight, key: pre.dataset.pendKey,
        visible: pre.getBoundingClientRect().top >= 0 && pre.getBoundingClientRect().bottom <= innerHeight};
    })()`);
    await evalJs(`(async () => { await loadPending(); return true; })()`);
    const scrollSame = await evalJs(`(() => {
      const pre = document.querySelector('#pendingBox .pendcard[data-name="askcut"] pre.pendask');
      const r = pre.getBoundingClientRect();
      return {top: pre.scrollTop, key: pre.dataset.pendKey, visible: r.top >= 0 && r.bottom <= innerHeight};
    })()`);
    await shot("08-pending-scroll.png");
    check(scrollBefore.max > 50 && scrollBefore.top > 0 &&
      scrollSame.key === scrollBefore.key && Math.abs(scrollSame.top - scrollBefore.top) <= 1,
      "首页待确认命令框往下滚过后，轮询重新拿到列表重画仍保持滚动位置",
      JSON.stringify({scrollBefore, scrollSame}));

    MOCK.askcutSig = "askcut-sig-2";
    MOCK.askcutText = Array.from({length: 60}, (_, i) => `new box ${i}: echo fresh-${i}`).join("\n");
    await evalJs(`(async () => { await loadPending(); return true; })()`);
    const scrollNew = await evalJs(`(() => {
      const pre = document.querySelector('#pendingBox .pendcard[data-name="askcut"] pre.pendask');
      if (!pre) return null;
      return {top: pre.scrollTop, key: pre.dataset.pendKey,
        text: pre.textContent.slice(0, 40)};
    })()`);
    check(!!scrollNew && scrollNew.top === 0 && scrollNew.key !== scrollBefore.key,
      "首页待确认换成另一个确认框（ask_sig 变了）后才把命令框滚动位置归零",
      JSON.stringify({scrollBefore, scrollNew}));

    // ===== 4) 新建项目勾选启动团队：按 up 结果如实说；不勾保持原话 =====
    const createProj = async (name, up) => {
      await evalJs(`location.hash = "#/"; true`);
      await waitJs(`HOME_VIEW === true && document.getElementById("home").style.display === "grid"`, "回首页新建项目");
      await evalJs(`openProject(); true`);
      await waitJs(`!document.getElementById("pCreateBtn").disabled && document.getElementById("pLoadBar").style.display === "none"`, "新建项目加载完");
      await evalJs(`(() => {
        const n = document.getElementById("pName"); n.value = ${JSON.stringify(name)}; n.dispatchEvent(new Event("input", {bubbles: true}));
        const w = document.getElementById("pWorkdir"); w.value = "/mock/work/${name}"; w.dispatchEvent(new Event("input", {bubbles: true}));
        document.getElementById("pUp").checked = ${up ? "true" : "false"};
        createProject();
        return true;
      })()`);
    };
    MOCK.acts.length = 0;
    await createProj("upok", true);
    await waitJs(`!document.getElementById("dProject").open && document.getElementById("toast").textContent.includes("项目 upok 已创建，团队已启动")`, "勾选启动团队成功提示");
    await sleep(260);  // 等 toast 淡入后再看是否真的看得见
    const upOk = await evalJs(`({toast: document.getElementById("toast").textContent, opacity: getComputedStyle(document.getElementById("toast")).opacity})`);
    const upOkActs = await evalJs(`fetch("/api/_acts").then(r => r.json())`);
    await shot("09-project-up-ok.png");
    check(upOk.toast === "项目 upok 已创建，团队已启动" && !upOk.toast.includes("点“启动”即可启动") &&
      Number(upOk.opacity) > 0.9 && upOkActs.some(a => a.act === "up" && a.project === "upok"),
      "新建项目勾选“创建后启动团队”且启动成功：提示如实说“项目 upok 已创建，团队已启动”，不再写点启动即可启动，直接看得见",
      JSON.stringify({upOk, acts: upOkActs}));

    await createProj("upfail", true);
    await waitJs(`!document.getElementById("dProject").open && document.getElementById("toast").textContent.includes("项目 upfail 已创建，但")`, "勾选启动团队失败提示");
    await sleep(260);
    const upFail = await evalJs(`({toast: document.getElementById("toast").textContent, opacity: getComputedStyle(document.getElementById("toast")).opacity})`);
    await shot("10-project-up-fail.png");
    check(upFail.toast === "项目 upfail 已创建，但团队没启动起来：找不到 claude 命令" &&
      !upFail.toast.includes("点“启动”即可启动") && Number(upFail.opacity) > 0.9,
      "新建项目勾选启动团队但启动失败：如实提示“项目 upfail 已创建，但团队没启动起来：找不到 claude 命令”，不说已启动",
      JSON.stringify(upFail));

    // hub up 说“新建会话”，其实命令找不到、马上退出：不能说已启动，要写原因
    for (const [name, want] of [["updead", "command not found"], ["uphalf", "writer 没有运行起来"]]) {
      await createProj(name, true);
      await waitJs(`location.hash === "#/p/${name}"`, "不等启动结果，先进项目页");
      await waitJs(`/^项目 ${name} 已创建，(但|团队)/.test(document.getElementById("toast").textContent)`, name + " 启动结果");
      await sleep(260);
      const dead = await evalJs(`({toast: document.getElementById("toast").textContent, opacity: getComputedStyle(document.getElementById("toast")).opacity})`);
      check(dead.toast.includes("但团队没启动起来") && dead.toast.includes(want) && Number(dead.opacity) > 0.9,
        "启动后又退出（" + name + "）：如实说没启动起来并写原因", JSON.stringify(dead));
    }

    await createProj("noup", false);
    await waitJs(`!document.getElementById("dProject").open && document.getElementById("toast").textContent.includes("项目 noup 已创建")`, "不勾启动团队保持原话");
    await sleep(260);
    const noUp = await evalJs(`({toast: document.getElementById("toast").textContent, opacity: getComputedStyle(document.getElementById("toast")).opacity})`);
    const noUpActs = await evalJs(`fetch("/api/_acts").then(r => r.json())`);
    await shot("11-project-no-up.png");
    check(noUp.toast.includes("点“启动”即可启动") && noUp.toast.includes("项目 noup 已创建") &&
      !noUpActs.some(a => a.act === "up" && a.project === "noup") && Number(noUp.opacity) > 0.9,
      "新建项目没勾“创建后启动团队”：保持原话（点“启动”即可启动），也不调用 up",
      JSON.stringify({noUp, acts: noUpActs}));

    const errors = await evalJs(`window.__browserErrors || []`);
    check(errors.length === 0, "浏览器无脚本异常", JSON.stringify(errors));
    console.log(`${checks.filter(c => c.ok).length}/${checks.length} 项通过`);
  } finally {
    try { ws.close(); } catch (e) {}
    try { ch.proc.kill("SIGKILL"); } catch (e) {}
    try { server.close(); } catch (e) {}
    await sleep(200);
    try { fs.rmSync(TMP, {recursive: true, force: true, maxRetries: 5, retryDelay: 100}); } catch (e) {}
  }
}
main().then(() => process.exit(process.exitCode || 0), e => { console.error(e); process.exit(1); });
