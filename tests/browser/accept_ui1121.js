// 1.1.21 界面小毛病真浏览器验收（假 API 按真实返回格式）：
// 1 设置/新建项目点了马上弹出、正在读取、失败可重试、加载前不能保存、不覆盖用户已填字段
// 2 新建项目默认只留项目名/工作目录/厂商，其余进“更多选项”，报错自动展开，浏览按钮不折行
// 3 900 宽原始屏幕标签不压会话标签
// 4 空项目侧栏“＋ 新会话”是按钮样式
// 5 首页大总管没启动：先显示正在读取，再给启动按钮，不先闪错误说法
// 6 启动过但没聊过、再停用的会话：写明状态和下一步
// 7 矮屏 + 确认框 + 排队 2 条以上：发送框、允许/拒绝始终可见，中间自己滚动
// 8 看全后换了确认框（只有看不到的顶部不同）：旧全文和允许立刻收起
// 9 向导：启动 3 秒后才退出的会话如实报没启动成功并给原因，重试只重启
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const CUT = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_cut.txt"), "utf8").trimEnd();
const LONG = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_long.txt"), "utf8").trimEnd();
const PREFIX = ["─".repeat(80), " Bash command", " Create out directory and 15 empty step files", "", "╌".repeat(80),
  " │ mkdir -p out && \\", ...Array.from({length: 8}, (_, i) => ` │ touch out/step-${i + 1}.txt && \\`)].join("\n");
const FULL_SCREEN = PREFIX + "\n" + CUT;
const FULL_SHOW = FULL_SCREEN.split("\n").filter(l => l.trim() && !/^─{20,}/.test(l) && !/more lines/.test(l) && !/^\s*tab to amend/.test(l)).join("\n");
const NEW_SCREEN = FULL_SCREEN.replace("mkdir -p out", "rm -rf /srv/prod");
const NEW_SHOW = FULL_SHOW.replace("mkdir -p out", "rm -rf /srv/prod");
const RAW_TEXT = "RAW-ONLY 演示屏幕\n" + Array.from({length: 45}, (_, i) => `raw line ${i + 1} ${"内容".repeat(12)}`).join("\n");
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-1121-"));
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
const cfgData = () => ({
  tmp_dir: "/tmp/hub-tmp", backup_dir: "/tmp/backup", backup_interval_min: 7, notify: false,
  notify_muted_projects: ["p1"], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 11,
  watchdog_task_stale_min: 31, report_silence_min: 61, watchdog_recover_boss: true, approve_on_behalf: true,
  auto_approve_low_risk: true, auto_accept_workdir: true, approve_rules: {allow_prefixes: ["ls"]}, backup_ok: true, backup_dir: ""
});
const MOCK = {
  acts: [], cfgDelay: 0, cfgFail: false, cfgCount: 0,
  optDelay: 0, optFail: "", projectNewFail: "",
  queuedCount: 0, hqDelay: 0,
  askcutScreen: FULL_SCREEN, askcutFull: FULL_SHOW,
  wizExitAfter: false, wizStart: 0, wizExitAt: 0, wizProjects: [],
};
const P1_ASKLONG = baseAgent("asklong", {st: "ask", status_label: "等你确认", ask_choice: "ok", ask_text: LONG, ask_sig: "sig-long"});
const P1_ASKCUT = baseAgent("askcut", {st: "ask", status_label: "等你确认", ask_choice: "partial", ask_text: CUT, ask_sig: "sig-cut"});
const P1_STOPPED = baseAgent("stoppedstarted", {st: "off", status_label: "已退出", running: false, started: true, stopped: true});
const P1_RAW = baseAgent("rawagent", {st: "idle", status_label: "空闲，等你派活", running: true, started: true});
const P1_WORKER = baseAgent("worker", {boss: true, st: "idle", status_label: "空闲，等你派活"});
const HQ_BOSS = baseAgent("boss", {boss: true, st: "off", status_label: "未运行", running: false, started: false, stopped: false});

function agentsFor(pr) {
  if (pr === "hq") return [HQ_BOSS];
  if (pr === "p2") return [];
  if (pr === "wizexit") {
    const now = Date.now();
    const exited = MOCK.wizExitAt && now >= MOCK.wizExitAt;
    return [baseAgent("boss", {boss: true, st: exited ? "off" : "idle", status_label: exited ? "已退出" : "空闲，等你派活",
      running: !exited, started: true})];
  }
  return [P1_WORKER, P1_ASKLONG, P1_ASKCUT, P1_STOPPED, P1_RAW];
}
function projectRows() {
  const rows = [{name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/tmp/p1", quota: 0},
    {name: "p2", title: "项目二", status: "active", boss: "", workdir: "/tmp/p2", quota: 0}];
  for (const nm of MOCK.wizProjects) rows.push({name: nm, title: nm, status: "active", boss: "boss", workdir: "/tmp/" + nm, quota: 0});
  return rows;
}
function sidebarRow(p, cur) {
  const ags = p.name === cur ? agentsFor(p.name) : [];
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0,
    statuses: ags.map(a => a.st), agents: ags, boss: p.boss || "", boss_label: "", boss_stopped: false,
    boss_running: true, boss_status: "idle", boss_status_label: "空闲"};
}
function stateFor(pr) {
  return {project: pr, agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "boss", running: false}};
}
function screenFor(pr, name) {
  if (pr === "hq" && name === "boss") return "";
  if (pr === "wizexit" && name === "boss") {
    if (MOCK.wizExitAt && Date.now() >= MOCK.wizExitAt)
      return "[hub] 启动标记 boss\n模拟：3 秒后退出\n[hub] boss 已退出，hub up boss 可重开\nsh-3.2$";
    return MOCK.wizStart ? "Claude Code 已启动\n❯ " : "[hub] 启动标记 boss";
  }
  if (name === "askcut") return MOCK.askcutScreen;
  if (name === "asklong") return LONG;
  if (name === "rawagent") return RAW_TEXT;
  return "";
}
function queued() {
  const n = MOCK.queuedCount;
  return {count: n, items: Array.from({length: n}, (_, i) => ({
    id: "q" + (i + 1), no: i + 1, from: "p2/w" + (i + 1), ts: "2026-12-23 10:04:00",
    text: "排队的第 " + (i + 1) + " 条消息", status: "queued", status_label: "排队中",
    reason: "输入框里有你没发完的字，暂时没有自动发送"}))};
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
    return send({multi: true, project: "hq", projects: projectRows(), backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: {paused: false, boss: "boss", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["off"], agents: [],
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: false, boss_status: "off", boss_status_label: "未运行"},
      projects: projectRows().map(p => sidebarRow(p, cur)), archived: [],
      chief: {paused: false, boss: "boss", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || "p1";
    return later(pr === "hq" ? MOCK.hqDelay : 0, () => send(stateFor(pr)));
  }
  if (u.pathname === "/api/screen") {
    const pr = q.get("project") || (q.get("name") === "boss" ? "hq" : "p1");
    return send({text: screenFor(pr, q.get("name") || ""), suggest: ""});
  }
  if (u.pathname === "/api/conversation") {
    const nm = q.get("name") || "";
    if (nm === "stoppedstarted") return send({available: false, reason: "没有找到该会话的 transcript", started: true});
    if (nm === "boss") return send({available: false, reason: "没有找到该会话的 transcript", started: false});
    if (nm === "rawagent" || nm === "asklong" || nm === "askcut" || nm === "worker")
      return send({available: false, reason: "没有找到该会话的 transcript", started: true});
    return send({available: true, messages: [], started: true});
  }
  if (u.pathname === "/api/ask_full") {
    const nm = q.get("name") || "";
    if (nm === "askcut") return send({ok: true, text: MOCK.askcutFull, choice: "ok", sig: "sig-cut"});
    if (nm === "asklong") return send({ok: true, text: LONG, choice: "ok", sig: "sig-long"});
    return send({ok: false, text: "", choice: "", sig: "", reason: "屏幕上没有可看全的确认框"});
  }
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/queued") return send(Object.assign({project: q.get("project") || "", name: q.get("name") || ""}, queued()));
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") {
    return later(MOCK.optDelay, () => MOCK.optFail === "providers" ? send({error: "模拟：厂商读取失败"}, 500) : send(PROVIDERS));
  }
  if (u.pathname === "/api/teams") {
    return later(MOCK.optDelay, () => MOCK.optFail === "teams" ? send({error: "模拟：模板读取失败"}, 500) : send([
      {id: "t1", name: "模板一", desc: "", members: [{name: "boss", provider: "claude", model: "opus", role: "总管", boss: true}]}]));
  }
  if (u.pathname === "/api/quickconnect") {
    return later(MOCK.optDelay, () => MOCK.optFail === "quick" ? send({error: "模拟：检测失败"}, 500) : send({recommend: "claude", items: [
      {id: "claude", name: "Claude", kind: "account", installed: true, logged_in: true, available: true, has_key: false, note: "已登录"}]}));
  }
  if (u.pathname === "/api/config") {
    const n = ++MOCK.cfgCount;
    return later(MOCK.cfgDelay, () => MOCK.cfgFail ? send({error: "模拟：配置读取失败"}, 500)
      : send({config: cfgData(), backup_ok: true, backup_dir: ""}));
  }
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "config_set") return send({ok: true, msg: `${d.key} = ${d.value}`});
      if (d.act === "approve") return send({ok: true, msg: "已代为确认 " + d.name});
      if (d.act === "project_new") {
        if (MOCK.projectNewFail) return send({ok: true, msg: MOCK.projectNewFail});
        MOCK.wizProjects.push(d.name);
        return send({ok: true, msg: "已登记 boss（claude / opus）。hub up boss 启动\n项目 " + d.name + " 已创建：/mock/projects/" + d.name + "（工作目录 " + d.workdir + "）"});
      }
      if (d.act === "up") {
        if (d.project === "wizexit") {
          MOCK.wizStart = Date.now();
          MOCK.wizExitAt = MOCK.wizExitAfter ? MOCK.wizStart + 3200 : 0;
          return send({ok: true, msg: "boss: 新建会话"});
        }
        return send({ok: true, msg: "boss: 启动失败——模拟：还没接好"});
      }
      if (d.act === "add") return send({ok: true, msg: "已登记 " + d.name + "。"});
      if (d.act === "send") return send({ok: true, msg: (d.name || "boss") + ": 已排队（abc12345），对方空闲时送达"});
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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    MOCK.hqDelay = 900;  // 首页大总管状态慢回来，先看“正在读取”
    await cmd("Page.navigate", {url});
    const waitJs = async (expr, desc, ms = 10000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(100);
      }
      let dbg = null;
      try { dbg = await evalJs(`({hash: location.hash, errs: window.__browserErrors || [], body: document.body ? document.body.innerText.slice(0, 300) : ""})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " [" + JSON.stringify(dbg) + "]");
    };

    // ===== 5) 首页大总管没启动：先“正在读取”，再给启动按钮；不能先闪错误说法 =====
    await waitJs(`document.getElementById("hqScreen") && document.getElementById("hqScreen").textContent.includes("正在读取")`, "首页先显示正在读取");
    await evalJs(`(() => { window.__hqSnaps = []; const el = document.getElementById("hqScreen");
      window.__hqObs = new MutationObserver(() => window.__hqSnaps.push(el.textContent.slice(0, 200)));
      window.__hqObs.observe(document.getElementById("homeLeft"), {childList: true, subtree: true, characterData: true}); return true; })()`);
    await waitJs(`!!document.querySelector('#hqConv button[data-start-name="boss"]') && document.getElementById("hqConv").textContent.includes("还没启动")`, "状态回来后给启动按钮");
    await sleep(200);
    const hq5 = await evalJs(`(() => { window.__hqObs.disconnect();
      const snaps = (window.__hqSnaps || []).concat([document.getElementById("hqConv").textContent]);
      return {snaps, bad: snaps.filter(s => /可到项目视图点|大总管未运行/.test(s)).length,
        btn: !!document.querySelector('#hqConv button[data-start-name="boss"]'), conv: document.getElementById("hqConv").textContent};
    })()`);
    check(hq5.btn && hq5.conv.includes("还没启动") && hq5.bad === 0,
      "首页大总管没启动：没拿到确切状态前只显示“正在读取”，不先闪“可到项目视图点恢复”；状态回来后给启动按钮",
      JSON.stringify({bad: hq5.bad, snaps: hq5.snaps.slice(-4), conv: hq5.conv}));

    // ===== 4) 空项目侧栏的“＋ 新会话”是按钮样式，不是蓝色下划线链接 =====
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`document.querySelector('#sbProjects .sbnosession') && document.querySelector('#sbProjects .sbnosession button')`, "空项目侧栏新会话按钮");
    const sb4 = await evalJs(`(() => {
      const box = document.querySelector("#sbProjects .sbnosession"), btn = box.querySelector("button");
      const cs = getComputedStyle(btn);
      return {tag: btn.tagName, text: btn.textContent.trim(), links: box.querySelectorAll("a").length,
        deco: cs.textDecorationLine || cs.textDecoration, color: cs.color, border: cs.borderTopWidth,
        cursor: cs.cursor};
    })()`);
    await evalJs(`document.querySelector('#sbProjects .sbnosession button').click(); true`);
    await waitJs(`document.getElementById("dAgent").open`, "点侧栏新会话按钮打开新建会话");
    await evalJs(`dAgent.close(); true`);
    check(sb4.tag === "BUTTON" && sb4.text.includes("新会话") && sb4.links === 0 &&
      !/underline/.test(sb4.deco) && sb4.color !== "rgb(0, 0, 238)" && sb4.border !== "0px",
      "空项目侧栏的“＋ 新会话”改成和别处一致的按钮（不是浏览器默认蓝色下划线链接），点了能开新建会话",
      JSON.stringify(sb4));

    // ===== 3) 900 宽：原始屏幕标签不压会话标签，都看得见、点得到 =====
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900`, "切到 900 宽");
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.getElementById("projectView").style.display === "grid" && document.querySelectorAll("#tabs .tab").length >= 4`, "回 p1 标签栏");
    await evalJs(`pick("rawagent"); true`);
    await waitJs(`getComputedStyle(document.getElementById("rawTag")).display !== "none" && document.getElementById("screen").textContent.includes("RAW-ONLY")`, "原始屏幕标签出现");
    await sleep(200);
    const r3 = await evalJs(`(() => {
      const rr = id => { const e = document.getElementById(id); const b = e.getBoundingClientRect(); return {l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), w: Math.round(b.width), h: Math.round(b.height)}; };
      const tag = rr("rawTag"), tabs = rr("tabs"), tabsEl = document.getElementById("tabs");
      const overlaps = [...document.querySelectorAll("#tabs .tab")].map(el => {
        el.scrollIntoView({block: "nearest", inline: "center"});
        const b = el.getBoundingClientRect();
        const t2 = rr("rawTag");
        const hit = !(t2.r <= b.left || b.right <= t2.l || t2.b <= b.top || b.bottom <= t2.t);
        const cx = b.left + b.width / 2, cy = b.top + b.height / 2;
        const top = document.elementFromPoint(cx, cy);
        return {name: el.dataset.name, hit, clickable: !!(top && (top === el || el.contains(top) || top.closest(".tab") === el)), text: el.textContent.trim()};
      });
      const tagAfter = rr("rawTag");
      return {win: innerWidth, tag: tagAfter, tabs, tabsScroll: tabsEl.scrollWidth, tabsClient: tabsEl.clientWidth,
        tagText: document.getElementById("rawTag").textContent.trim(), overlaps,
        tagVisible: getComputedStyle(document.getElementById("rawTag")).display !== "none"};
    })()`);
    check(r3.tagVisible && r3.tagText === "原始屏幕" && r3.tabs.r > 0 && r3.overlaps.length >= 4 &&
      r3.overlaps.every(x => !x.hit && x.clickable),
      "900 宽下“原始屏幕”标签不压住会话标签：所有会话标签都能滚到、看得见、点得到（标签不被遮挡）",
      JSON.stringify(r3));
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1400`, "回 1400 宽");

    // ===== 6) 启动过但没聊过、再停用的会话：写明状态和下一步 =====
    await evalJs(`pick("stoppedstarted"); true`);
    await waitJs(`!!document.querySelector("#screen .stopped-empty")`, "启动过又停用的空态");
    const st6 = await evalJs(`({text: document.getElementById("screen").textContent,
      btn: (document.querySelector('#screen button[data-start-name="stoppedstarted"]') || {}).textContent || ""})`);
    check(st6.text.includes("已停用") && st6.text.includes("没有在运行") && st6.text.includes("点“启动”") && st6.btn.trim() === "启动",
      "启动过但没聊过、再停用的会话：对话页写清“已停用、没在运行”，并指明点“启动”重新启用",
      JSON.stringify(st6));

    // ===== 1) 设置：点了马上弹、正在读取、失败重试、加载前不能保存、不覆盖用户已填 =====
    MOCK.cfgDelay = 700; MOCK.cfgFail = false; MOCK.acts.length = 0;
    const set1a = await evalJs(`(async () => {
      const p = openSettings();  // 不 await：看是否马上弹出
      const imm = {open: document.getElementById("dSettings").open,
        msg: document.getElementById("cfgLoadMsg").textContent,
        bar: getComputedStyle(document.getElementById("cfgLoadBar")).display,
        disabled: document.getElementById("cfgSaveBtn").disabled};
      document.getElementById("cfgBackup").value = "用户填的目录";
      document.getElementById("cfgBackup").dispatchEvent(new Event("input", {bubbles: true}));
      document.getElementById("cfgNotify").checked = true;
      document.getElementById("cfgNotify").dispatchEvent(new Event("change", {bubbles: true}));
      await p;
      return {imm, backup: document.getElementById("cfgBackup").value, notify: document.getElementById("cfgNotify").checked,
        interval: document.getElementById("cfgInterval").value, tmp: document.getElementById("cfgTmp").value,
        muted: document.querySelectorAll("#cfgMuteProjects input:checked").length,
        bar: getComputedStyle(document.getElementById("cfgLoadBar")).display,
        disabled: document.getElementById("cfgSaveBtn").disabled};
    })()`);
    const setActs1 = await evalJs(`(async () => { await saveConfig(); return (await (await fetch("/api/_acts")).json()).filter(a => a.act === "config_set"); })()`);
    check(set1a.imm.open && set1a.imm.bar !== "none" && set1a.imm.msg.includes("正在读取") && set1a.imm.disabled &&
      set1a.backup === "用户填的目录" && set1a.notify === true && set1a.interval === "7" && set1a.tmp === "/tmp/hub-tmp" &&
      set1a.muted === 1 && set1a.bar === "none" && !set1a.disabled &&
      setActs1.some(a => a.key === "backup_dir" && a.value === "用户填的目录") &&
      setActs1.some(a => a.key === "notify" && a.value === "true"),
      "设置点了马上弹出并显示“正在读取”，加载完才可保存；用户先填的备份目录和通知勾选不被后到的数据覆盖，其余字段照常填上",
      JSON.stringify({set1a, backupSaved: setActs1.find(a => a.key === "backup_dir")}));
    // 两个放宽确认的开关：后台嘴上说存好了、实际没变时，显示读回来的真实值并说没存上
    const setReal = await evalJs(`(async () => { const c = document.getElementById("cfgAutoAccept"); c.checked = false; await saveConfig();
      return {now: c.checked, hint: document.getElementById("cfgHint").textContent}; })()`);
    check(setReal.now === true && setReal.hint.includes("没存上") && setReal.hint.includes("自动放行（现在是开）"),
      "自动放行没真存上时，勾选框变回后台的真实值，并写明没存上", JSON.stringify(setReal));
    // 读取失败：弹窗里说明 + 重试；失败/加载中不能保存
    MOCK.cfgDelay = 300; MOCK.cfgFail = true; MOCK.acts.length = 0;
    await evalJs(`openSettings(); true`);
    await waitJs(`document.getElementById("cfgLoadBar").textContent.includes("读取设置失败") && document.getElementById("cfgRetryBtn").style.display !== "none"`, "设置读取失败原处提示");
    const setFail = await evalJs(`(async () => { await saveConfig(); return {open: document.getElementById("dSettings").open,
      msg: document.getElementById("cfgLoadMsg").textContent, retry: document.getElementById("cfgRetryBtn").style.display,
      disabled: document.getElementById("cfgSaveBtn").disabled}; })()`);
    const setActs0 = (await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.act==="config_set").length)`));
    MOCK.cfgFail = false; MOCK.cfgDelay = 100;
    await evalJs(`document.getElementById("cfgRetryBtn").click(); true`);
    await waitJs(`!document.getElementById("cfgSaveBtn").disabled && getComputedStyle(document.getElementById("cfgLoadBar")).display === "none"`, "设置重试成功");
    const setRetry = await evalJs(`({interval: document.getElementById("cfgInterval").value, disabled: document.getElementById("cfgSaveBtn").disabled,
      msg: document.getElementById("cfgLoadMsg").textContent})`);
    await evalJs(`dSettings.close(); true`);
    check(setFail.open && setFail.msg.includes("读取设置失败") && (setFail.msg.includes("500") || setFail.msg.includes("模拟")) && setFail.retry !== "none" && setFail.disabled && setActs0 === 0 &&
      setRetry.interval === "7" && !setRetry.disabled && setRetry.msg === "",
      "设置读取失败：弹窗里写明原因并给“重试”，失败/加载完之前点保存不会写入；重试成功后内容填上、可保存",
      JSON.stringify({setFail, setActs0, setRetry}));

    // ===== 1)+2) 新建项目：马上弹出、正在读取、失败重试、不覆盖已填；默认只留项目名/工作目录/厂商 =====
    MOCK.optDelay = 700; MOCK.optFail = ""; MOCK.projectNewFail = "";
    const projA = await evalJs(`(async () => {
      const p = openProject();
      const imm = {open: document.getElementById("dProject").open,
        msg: document.getElementById("pLoadMsg").textContent,
        bar: getComputedStyle(document.getElementById("pLoadBar")).display,
        disabled: document.getElementById("pCreateBtn").disabled,
        more: document.getElementById("pMore").open,
        titleInMore: !!document.getElementById("pTitle").closest("#pMore"),
        goalInMore: !!document.getElementById("pGoal").closest("#pMore"),
        teamInMore: !!document.getElementById("pTeam").closest("#pMore"),
        mkdirInMore: !!document.getElementById("pMkdir").closest("#pMore"),
        upInMore: !!document.getElementById("pUp").closest("#pMore"),
        summary: document.querySelector("#pMore summary").textContent.trim(),
        visibleTop: !document.getElementById("pTitle").closest("#pMore") ? false : !document.getElementById("pMore").open,
        browse: (() => { const b = document.querySelector("#dProject .browserow button"), r = b.getBoundingClientRect(), cs = getComputedStyle(b);
          return {text: b.textContent.trim(), h: Math.round(r.height), ws: cs.whiteSpace, rects: b.getClientRects().length}; })()};
      const n = document.getElementById("pName"); n.value = "myproj"; n.dispatchEvent(new Event("input", {bubbles: true}));
      document.getElementById("pWorkdir").value = "/Users/me/myproj"; document.getElementById("pWorkdir").dispatchEvent(new Event("input", {bubbles: true}));
      document.getElementById("pMore").open = true;
      document.getElementById("pTitle").value = "我的标题";
      await p;
      return {imm, name: n.value, wd: document.getElementById("pWorkdir").value, title: document.getElementById("pTitle").value,
        bossOpts: [...document.getElementById("pBossProv").options].map(o => o.value),
        teamOpts: [...document.getElementById("pTeam").options].map(o => o.value),
        bar: getComputedStyle(document.getElementById("pLoadBar")).display, disabled: document.getElementById("pCreateBtn").disabled};
    })()`);
    check(projA.imm.open && projA.imm.bar !== "none" && projA.imm.msg.includes("正在读取") && projA.imm.disabled &&
      projA.imm.more === false && projA.imm.titleInMore && projA.imm.goalInMore && projA.imm.teamInMore &&
      projA.imm.mkdirInMore && projA.imm.upInMore && projA.imm.summary === "更多选项" &&
      projA.imm.browse.text === "浏览…" && projA.imm.browse.h <= 34 && projA.imm.browse.ws === "nowrap" && projA.imm.browse.rects === 1 &&
      projA.name === "myproj" && projA.wd === "/Users/me/myproj" && projA.title === "我的标题" &&
      projA.bossOpts.includes("claude") && projA.teamOpts.includes("t1") && projA.bar === "none" && !projA.disabled,
      "新建项目：默认只留项目名/工作目录/模型厂商（标题、目标、模板、目录不存在时创建、创建后启动都在折叠的“更多选项”里，写法和新建会话一致），浏览按钮不折行；点了马上弹出显示“正在读取”，加载完才可创建，用户先填的名字/目录/标题不被覆盖",
      JSON.stringify(projA));
    // 里面的字段报错自动展开
    await evalJs(`document.getElementById("pMore").open = false; document.getElementById("pMore").open = false; true`);
    MOCK.projectNewFail = "工作目录不存在：/Users/me/myproj（加 --mkdir 可创建）";
    await evalJs(`createProject(); true`);
    await waitJs(`document.getElementById("pErr").textContent.includes("目录不存在")`, "新建项目报错");
    const errMore1 = await evalJs(`({more: document.getElementById("pMore").open, err: document.getElementById("pErr").textContent})`);
    MOCK.projectNewFail = "出错：团队模板不可用";
    await evalJs(`document.getElementById("pMore").open = false; createProject(); true`);
    await waitJs(`document.getElementById("pErr").textContent.includes("团队模板")`, "新建项目团队模板报错");
    const errMore2 = await evalJs(`({more: document.getElementById("pMore").open, err: document.getElementById("pErr").textContent})`);
    MOCK.projectNewFail = "";
    await evalJs(`dProject.close(); true`);
    check(errMore1.more && errMore1.err.includes("目录不存在") && errMore2.more && errMore2.err.includes("团队模板"),
      "新建项目“更多选项”里的字段报错（目录不存在要勾选创建 / 团队模板不可用）时自动展开“更多选项”", JSON.stringify({errMore1, errMore2}));
    // 读取失败 + 重试 + 失败前不能创建、已填内容保留
    MOCK.optDelay = 300; MOCK.optFail = "providers"; MOCK.acts.length = 0;
    await evalJs(`openProject(); true`);
    await waitJs(`document.getElementById("pLoadBar").textContent.includes("读取厂商清单失败") && document.getElementById("pLoadRetry").style.display !== "none"`, "新建项目读取失败原处提示");
    const projFail = await evalJs(`(async () => {
      const n = document.getElementById("pName"); n.value = "keepme"; n.dispatchEvent(new Event("input", {bubbles: true}));
      await createProject();
      return {open: document.getElementById("dProject").open, msg: document.getElementById("pLoadMsg").textContent,
        retry: document.getElementById("pLoadRetry").style.display, disabled: document.getElementById("pCreateBtn").disabled};
    })()`);
    const projActs0 = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.act==="project_new").length)`);
    MOCK.optFail = "quick"; MOCK.optDelay = 100;  // 快速接入检测失败不挡新建
    await evalJs(`document.getElementById("pLoadRetry").click(); true`);
    await waitJs(`!document.getElementById("pCreateBtn").disabled && getComputedStyle(document.getElementById("pLoadBar")).display === "none"`, "新建项目重试成功（快速接入检测失败也不挡）");
    MOCK.optFail = "";
    const projRetry = await evalJs(`({name: document.getElementById("pName").value, wd: document.getElementById("pWorkdir").value,
      bossOpts: [...document.getElementById("pBossProv").options].map(o => o.value), disabled: document.getElementById("pCreateBtn").disabled})`);
    await evalJs(`dProject.close(); true`);
    check(projFail.open && projFail.msg.includes("读取厂商清单失败") && projFail.retry !== "none" && projFail.disabled && projActs0 === 0 &&
      projRetry.name === "keepme" && projRetry.wd.includes("keepme") && projRetry.bossOpts.includes("claude") && !projRetry.disabled,
      "新建项目读取失败：弹窗里写明原因并给“重试”，加载完之前点创建不发请求；重试成功后下拉填上，用户先填的项目名/目录还在",
      JSON.stringify({projFail, projActs0, projRetry}));

    // ===== 7) 矮屏（高 600）+ 确认框 + 排队 3 条：发送框、允许/拒绝始终可见，中间自己滚动 =====
    MOCK.queuedCount = 3;
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.getElementById("projectView").style.display === "grid" && !!document.querySelector("#tabs .tab")`, "回 p1 测矮屏");
    await evalJs(`pick("asklong"); true`);
    await waitJs(`document.querySelectorAll("#queuedBox .qitem").length === 3 && document.querySelector("#banner button[data-act=approve]")`, "确认框和排队列表都在");
    const layCheck = async () => evalJs(`(() => {
      const R = id => { const e = document.getElementById(id); const b = e.getBoundingClientRect(); return {t: Math.round(b.top), b: Math.round(b.bottom), l: Math.round(b.left), r: Math.round(b.right), h: Math.round(b.height)}; };
      const allow = document.querySelector("#banner button[data-act=approve]"), deny = document.querySelector("#banner button[data-act=deny]");
      const ar = allow.getBoundingClientRect(), dr = deny.getBoundingClientRect();
      const mid = document.getElementById("midScroll"), cs = getComputedStyle(mid);
      const inp = R("input"), send = R("inputSendBtn");
      return {win: innerWidth, vh: innerHeight,
        allow: {t: Math.round(ar.top), b: Math.round(ar.bottom), w: Math.round(ar.width)},
        deny: {t: Math.round(dr.top), b: Math.round(dr.bottom), w: Math.round(dr.width)},
        input: inp, send, sendBtn: document.getElementById("inputSendBtn").textContent.trim(),
        mid: {h: Math.round(mid.getBoundingClientRect().height), sh: mid.scrollHeight, ch: mid.clientHeight, oy: cs.overflowY},
        qitems: document.querySelectorAll("#queuedBox .qitem").length,
        screenH: Math.round(document.getElementById("screen").getBoundingClientRect().height),
        docScroll: document.documentElement.scrollHeight > innerHeight + 1};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 600, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1400 && innerHeight === 600`, "1400x600");
    await sleep(250);
    const lay1400 = await layCheck();
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 600, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900 && innerHeight === 600`, "900x600");
    await sleep(250);
    const lay900 = await layCheck();
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900 && innerHeight === 900`, "900x900");
    await sleep(250);
    const layNarrow = await layCheck();
    check(layNarrow.mid.h >= 90 && layNarrow.send.b <= layNarrow.vh && layNarrow.allow.b <= layNarrow.vh,
      "900x900、确认框开着时：下面的会话屏幕至少留 90 像素高", JSON.stringify(layNarrow));
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 1400 && innerHeight === 900`, "回 1400x900");
    const goodShort = L => L.qitems === 3 && L.allow.w > 0 && L.deny.w > 0 &&
      L.allow.t >= 0 && L.allow.b <= L.vh && L.deny.t >= 0 && L.deny.b <= L.vh &&
      L.input.t >= 0 && L.input.b <= L.vh && L.send.t >= 0 && L.send.b <= L.vh && L.sendBtn === "发送" &&
      L.mid.oy === "auto" && L.mid.sh > L.mid.ch + 20;
    check(goodShort(lay1400) && goodShort(lay900),
      "矮屏高 600、确认框开着又排队 3 条时：允许/拒绝按钮和发送框始终在屏幕内，中间内容区自己滚动（1400 和 900 宽）",
      JSON.stringify({lay1400, lay900}));
    MOCK.queuedCount = 0;

    // ===== 8) 看全后换成另一个确认框（只有看不到的顶部不同）：旧全文和允许立刻收起 =====
    MOCK.askcutScreen = FULL_SCREEN; MOCK.askcutFull = FULL_SHOW;
    await evalJs(`(async () => { await refresh(); drawHead(); pick("askcut"); return true; })()`);
    await waitJs(`document.querySelector("#banner .askfull") && !document.querySelector("#banner button[data-act=approve]")`, "askcut 截断框");
    await evalJs(`document.querySelector("#banner .askfull").click(); true`);
    await waitJs(`document.querySelector("#banner button[data-act=approve]") && document.querySelector("#banner .askbox").textContent.includes("mkdir -p out")`, "askcut 看全");
    MOCK.askcutScreen = NEW_SCREEN;  // 可见部分一模一样，只有滚出去的顶部命令变了；状态里的 ask_text/ask_sig 不变
    await evalJs(`(async () => { await drawScreen(); return true; })()`);
    const cut8 = await evalJs(`({allow: !!document.querySelector("#banner button[data-act=approve]"),
      fullBtn: !!document.querySelector("#banner .askfull"), text: document.querySelector("#banner .askbox").textContent})`);
    await evalJs(`(async () => { await refresh(); drawHead(); return true; })()`);
    const cut8b = await evalJs(`({allow: !!document.querySelector("#banner button[data-act=approve]"), text: document.querySelector("#banner .askbox").textContent})`);
    check(!cut8.allow && cut8.fullBtn && !cut8.text.includes("│ mkdir -p out") && !cut8b.allow && !cut8b.text.includes("│ mkdir -p out"),
      "看全文后换成另一个确认框（可见部分一样、滚出去的顶部命令不同）：屏幕一刷新旧全文和允许就收起，回到“点一下看全”，点不了允许",
      JSON.stringify({cut8: {allow: cut8.allow, fullBtn: cut8.fullBtn}, cut8b}));
    MOCK.askcutFull = NEW_SHOW;
    await evalJs(`document.querySelector("#banner .askfull").click(); true`);
    await waitJs(`document.querySelector("#banner button[data-act=approve]") && document.querySelector("#banner .askbox").textContent.includes("rm -rf /srv/prod")`, "新框看全");
    const beforeApprove8 = MOCK.acts.length;
    await evalJs(`document.querySelector("#banner button[data-act=approve]").click(); true`);
    await waitJs(`document.getElementById("toast").textContent.includes("已代为确认 askcut")`, "新框允许");
    const act8 = MOCK.acts.slice(beforeApprove8);
    check(act8.length === 1 && act8[0].act === "approve" && act8[0].seen === NEW_SHOW,
      "重新看全拿到的是新确认框的完整命令，允许带新完整内容（不是旧命令）", JSON.stringify({n: act8.length, newSeen: act8[0] && act8[0].seen === NEW_SHOW}));
    MOCK.askcutScreen = FULL_SCREEN; MOCK.askcutFull = FULL_SHOW;

    // ===== 9) 首次使用向导：启动 3 秒后才退出的会话不能算已启动 =====
    MOCK.wizExitAfter = true; MOCK.wizExitAt = 0; MOCK.wizStart = 0; MOCK.acts.length = 0;
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`document.getElementById("home").style.display === "grid"`, "回首页测向导");
    await evalJs(`(async () => { await openWizard(); return true; })()`);
    await waitJs(`document.getElementById("dWizard").open && document.getElementById("wizProv").options.length > 0`, "向导打开");
    await evalJs(`(async () => { const n = document.getElementById("wizName"); n.value = "wizexit"; n.dispatchEvent(new Event("input"));
      const wd = document.getElementById("wizWorkdir"); wd.value = "/tmp/wizexit"; wd.dispatchEvent(new Event("input"));
      await startWizard(); return true; })()`);
    await waitJs(`document.getElementById("wizErr").textContent.includes("没启动起来")`, "向导如实报 3 秒后退出");
    const w9 = await evalJs(`({open: document.getElementById("dWizard").open, err: document.getElementById("wizErr").textContent,
      toast: document.getElementById("toast").textContent, btn: document.getElementById("wizCreateBtn").textContent.trim(),
      disabled: document.getElementById("wizCreateBtn").disabled, created: WIZ.created})`);
    const w9a = MOCK.acts.map(a => a.act);
    MOCK.wizExitAfter = false;
    await evalJs(`(async () => { await startWizard(); return true; })()`);
    await waitJs(`!document.getElementById("dWizard").open && document.getElementById("toast").textContent.includes("总管已启动")`, "向导重试成功", 12000);
    const w9b = await evalJs(`({toast: document.getElementById("toast").textContent})`);
    const w9bActs = MOCK.acts.map(a => a.act);
    check(w9.open && w9.err.includes("wizexit") && w9.err.includes("没启动起来") && w9.err.includes("模拟：3 秒后退出") &&
      !w9.toast.includes("总管已启动") && w9.btn === "创建并启动" && !w9.disabled && w9.created && w9.created.name === "wizexit" &&
      w9a.filter(x => x === "project_new").length === 1 && w9a.filter(x => x === "up").length === 1 &&
      w9b.toast.includes("已建好项目 wizexit") && w9b.toast.includes("总管已启动") &&
      w9bActs.filter(x => x === "project_new").length === 1 && w9bActs.filter(x => x === "up").length === 2,
      "向导：启动 3 秒后才退出的会话仍会被继续观察，退出了就改成“没启动起来”+原因和重试提示，不说已启动；重试只重启（不再建项目）",
      JSON.stringify({w9, w9a, w9b, w9bActs}));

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
