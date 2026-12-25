// 1.1.19 三个小毛病验收（真浏览器 + 后端真实返回格式）：
// 1 侧栏长项目名 + 单会话额度标签可读；2 界面提示/报错去掉 hub 命令行字样并保留原因/未知原文；
// 3 从没启动过的会话对话区显示“还没启动”和启动按钮，失败原因原处显示，运行中空内容不误判。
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
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-195-"));
const SHOT_DIR = process.env.SHOT_DIR || path.join(SAFE_BASE, "qa-195", "shots");
fs.mkdirSync(SHOT_DIR, {recursive: true});
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

const agent = (name, extra = {}) => Object.assign({
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/tmp/" + name,
  session: "1234abcd", st: "idle", status_label: "空闲，等你派活", ask_text: "", boss: false,
  pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false,
  running: true, started: true, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);

const A_WORKER = agent("worker", {session: "worker12"});
const A_NEWBIE = agent("newbie", {session: "abcd1234", st: "off", status_label: "未运行", running: false, started: false});
const A_RUNEMPTY = agent("runempty", {session: "runempty", st: "idle", status_label: "空闲，等你派活", running: true, started: true});
const A_EXITED = agent("exited", {session: "exited12", st: "off", status_label: "已退出", running: false, started: true});
const A_BOSS = agent("boss", {session: "boss1234", boss: true});
const A_P2 = agent("p2a", {session: "p2agent1"});
const STATES = {
  p1: {project: "p1", agents: [A_WORKER, A_NEWBIE, A_RUNEMPTY, A_EXITED], tasks: []},
  p2: {project: "p2", agents: [A_P2], tasks: []},
  hq: {project: "hq", agents: [A_BOSS], tasks: []}
};
const resetAt = Math.floor(Date.now() / 1000) + 3600;
const MESSAGES = {
  worker: [{kind: "ai", text: "已有对话内容", from: ""}],
  boss: [{kind: "ai", text: "大总管已有对话", from: ""}],
  p2a: [{kind: "ai", text: "P2 已有对话", from: ""}]
};
let NEWBIE_RUNNING = false;
let LET_UP_SUCCEED = false;
const ACTS = [];

function sidebarProject(name) {
  if (name === "p1") return {
    name: "p1", title: "市场调研与竞品分析报告", workdir: "/tmp/p1", pending: 0, quota: 1,
    quota_sessions: [{name: "q1", reset_at: resetAt}], statuses: ["off", "idle"],
    agents: [A_WORKER, A_NEWBIE, A_RUNEMPTY, A_EXITED]
  };
  return {
    name: "p2", title: "alpha", workdir: "/tmp/p2", pending: 0, quota: 1,
    quota_sessions: [{name: "q2", reset_at: resetAt}], statuses: ["idle"], agents: [A_P2]
  };
}
function stateFor(pr) {
  const s = STATES[pr] || STATES.p1;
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
      projects: [
        {name: "p1", title: "市场调研与竞品分析报告", status: "active", workdir: "/tmp/p1", boss: "worker", quota: 1},
        {name: "p2", title: "alpha", status: "active", workdir: "/tmp/p2", boss: "p2a", quota: 1}
      ]});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "p1";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: []},
      projects: [sidebarProject("p1"), sidebarProject("p2")], archived: []});
  }
  if (u.pathname === "/api/state") return send(stateFor(q.get("project") || "p1"));
  if (u.pathname === "/api/screen") {
    const name = q.get("name") || "";
    if (name === "exited") return send({text: "[hub] exited 已退出，hub up exited 可重开", suggest: ""});
    if (name === "newbie") return send({text: "", suggest: ""});
    if (name === "runempty") return send({text: "", suggest: ""});
    return send({text: "RAW-" + name, suggest: ""});
  }
  if (u.pathname === "/api/conversation") {
    const name = q.get("name") || "";
    if (name === "newbie") {
      return send({available: false, reason: "没有找到该会话的 transcript（agy/codex 或尚未产生记录）",
        started: NEWBIE_RUNNING});
    }
    if (name === "runempty") {
      return send({available: false, reason: "没有找到该会话的 transcript（agy/codex 或尚未产生记录）", started: true});
    }
    if (name === "exited") {
      return send({available: false, reason: "没有找到该会话的 transcript（agy/codex 或尚未产生记录）", started: true});
    }
    const msgs = MESSAGES[name];
    if (msgs) return send({available: true, messages: msgs, started: true});
    return send({available: false, reason: "没有会话记录", started: false});
  }
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({items: [], recommend: ""});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/slash") return send({items: [], verified: false});
  if (u.pathname === "/api/config") return send({config: {tmp_dir: "/tmp/hub-tmp", backup_dir: "/tmp/backup", backup_interval_min: 5,
    notify: true, notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: true, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/_acts") return send(ACTS);
  if (u.pathname === "/api/act") {
    body().then(d => {
      ACTS.push(d);
      if (d.act === "up" && d.name === "newbie") {
        if (!LET_UP_SUCCEED) {
          return send({ok: true, msg: "newbie: 启动失败——缺少 claude 的 API Key：先运行 hub provider set-key claude\n" +
            "hub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）"});
        }
        NEWBIE_RUNNING = true;
        A_NEWBIE.running = true; A_NEWBIE.started = true; A_NEWBIE.st = "idle"; A_NEWBIE.status_label = "空闲，等你派活";
        return send({ok: true, msg: "newbie: 新建会话\nhub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）"});
      }
      if (d.act === "up" && d.name === "worker") {
        return send({ok: true, msg: "worker: 已在运行\nhub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）"});
      }
      if (d.act === "send") {
        if (String(d.text || "").includes("UNKNOWN")) return send({ok: true, msg: "发送失败：未知错误 E_XYZ 原样保留"});
        return send({ok: true, msg: "worker: 对方还没启动，消息已排队；在面板点[启动]或运行 hub up worker。"});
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
    "--disable-extensions", "--disable-background-networking",
    "--use-mock-keychain", "--password-store=basic",
    "--remote-debugging-port=0", "--user-data-dir=" + userDir, "about:blank"
  ], {stdio: ["ignore", "ignore", "pipe"]});
  let err = "";
  p.stderr.on("data", d => { err += d.toString(); });
  const portFile = path.join(userDir, "DevToolsActivePort");
  return (async () => {
    for (let i = 0; i < 120; i++) {
      if (fs.existsSync(portFile)) {
        const port = fs.readFileSync(portFile, "utf8").split("\n")[0].trim();
        if (port) return {proc: p, port, userDir};
      }
      if (p.exitCode !== null) throw new Error("Chrome 退出：" + err.slice(-800));
      await sleep(50);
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
  const waitJs = async (expr, desc, ms = 6000) => {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      try { if (await evalJs(expr)) return true; } catch (e) {}
      await sleep(40);
    }
    throw new Error("等待超时：" + desc);
  };
  const screenshot = async name => {
    const r = await cmd("Page.captureScreenshot", {format: "png"});
    const data = r.result && r.result.data;
    if (!data) throw new Error("截图失败：" + name);
    const f = path.join(SHOT_DIR, name);
    const buf = Buffer.from(data, "base64");
    fs.writeFileSync(f, buf);
    return {path: f, size: buf.length};
  };
  return {ws, cmd, evalJs, waitJs, screenshot};
}

function layoutInfo(id) {
  return `(() => {
    const row = document.querySelector('#sbProjects [data-project="${id}"]');
    if (!row) return null;
    const nm = row.querySelector('.sbname'), tag = row.querySelector('.sbtag-quota');
    if (!nm || !tag) return null;
    const sh = tag.querySelector('.st-short'), tm = tag.querySelector('.st-time');
    const rr = row.getBoundingClientRect(), nr = nm.getBoundingClientRect(), tr = tag.getBoundingClientRect();
    const sr = sh.getBoundingClientRect(), mr = tm.getBoundingClientRect();
    const ncs = getComputedStyle(nm), side = document.getElementById('sidebar').getBoundingClientRect();
    return {win: innerWidth, sideW: Math.round(side.width), rowW: Math.round(rr.width),
      rowSW: row.scrollWidth, rowCW: row.clientWidth,
      name: nm.textContent, nameW: Math.round(nr.width), nameSW: nm.scrollWidth, nameCW: nm.clientWidth,
      nameRight: Math.round(nr.right), nameOverflow: ncs.overflow, nameEllipsis: ncs.textOverflow,
      short: sh.textContent, shortW: Math.round(sr.width), shortSW: sh.scrollWidth, shortCW: sh.clientWidth,
      shortLeft: Math.round(sr.left), shortRight: Math.round(sr.right),
      timeW: Math.round(mr.width), timeSW: tm.scrollWidth, timeCW: tm.clientWidth,
      tagW: Math.round(tr.width), tagLeft: Math.round(tr.left), tagRight: Math.round(tr.right),
      rowRight: Math.round(rr.right), tagTitle: tag.title,
      shortVisible: sr.width > 8 && sr.right <= tr.right + 1 && sr.left >= tr.left - 1 && sh.scrollWidth <= sh.clientWidth + 1};
  })()`;
}

async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  const {ws, cmd, evalJs, waitJs, screenshot} = await cdp(ch.port);
  try {
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url});
    await waitJs(`matchMedia('(prefers-color-scheme: dark)').matches && document.querySelectorAll('#sbProjects [data-project]').length >= 2`, "首页加载");
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length >= 4 && document.querySelector('#sbProjects [data-project="p1"] .sbtag-quota')`, "项目页侧栏加载");
    await evalJs(`pick("worker")`);
    await waitJs(`document.getElementById("screen").textContent.includes("已有对话内容")`, "worker 对话加载");

    // 1) 侧栏长项目名 + 单会话额度标签 @900 深色/浅色；窄侧栏 210px
    const dark = await evalJs(layoutInfo("p1"));
    const shotSideDark = await screenshot("side-long-dark-900.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "light"}]});
    await waitJs(`!matchMedia('(prefers-color-scheme: dark)').matches`, "切换浅色");
    const light = await evalJs(layoutInfo("p1"));
    const shotSideLight = await screenshot("side-long-light-900.png");
    const okLayout = x => !!x && x.win === 900 && x.sideW === 230 &&
      x.name.includes("市场调研与竞品分析报告") && x.nameW >= 40 &&
      x.nameOverflow === "hidden" && x.nameEllipsis === "ellipsis" &&
      x.short.startsWith("q1 额度用完") && x.shortW >= 40 && x.shortSW <= x.shortCW && x.shortVisible &&
      x.tagW >= 56 && x.tagW <= 80 && x.tagLeft >= x.nameRight - 1 &&
      x.tagRight <= x.rowRight + 1 && x.rowSW <= x.rowCW + 1 &&
      x.tagTitle.includes("q1 额度用完") && x.tagTitle.includes("恢复");
    check(okLayout(dark) && okLayout(light) && shotSideDark.size > 1000 && shotSideLight.size > 1000,
      "侧栏长项目名 + 单会话额度标签：900px 浅/深色下“q1 额度用完”完整可读、项目名可见并省略、无溢出",
      JSON.stringify({dark, light, shotSideDark, shotSideLight}));

    // 会话名长（boss / ollama-DS）：缩会话名，“额度用完”必须完整露出
    const stateSeen = async () => { const r = []; for (const who of ["boss", "ollama-DS", "一个很长的会话显示名"]) r.push(await evalJs(`(() => {
      const tag = document.querySelector('#sbProjects [data-project="p1"] .sbtag-quota'), sh = tag.querySelector(".st-short"), old = sh.innerHTML;
      sh.innerHTML = quotaShortHtml(${JSON.stringify(who + " 额度用完")});
      const s = sh.querySelector(".st-state"), a = s.getBoundingClientRect(), t = tag.getBoundingClientRect(), row = tag.closest("[data-project]");
      const rg = document.createRange(); rg.selectNodeContents(s); const w = rg.getBoundingClientRect();
      const out = {text: sh.textContent, ok: a.width > 30 && w.right <= t.right + 0.5 && w.left >= t.left - 0.5 && row.scrollWidth <= row.clientWidth + 1};
      sh.innerHTML = old; return out; })()`)); return r; };
    const seen900 = await stateSeen();
    check(seen900.length === 3 && seen900.every(x => x.ok && x.text.endsWith(" 额度用完")),
      "会话名再长，侧栏标签里的“额度用完”也完整露出", JSON.stringify(seen900));

    // 窄侧栏（<900px 手动展开为 210px）
    await cmd("Emulation.setDeviceMetricsOverride", {width: 800, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 800`, "切到 800px");
    // 窄了会自动收起，比 innerWidth 变化晚一拍：等它收起再展开，不然展开后又被收回去
    await waitJs(`document.body.classList.contains("sidebar-collapsed")`, "窄屏自动收起");
    await evalJs(`document.getElementById("sbToggle").click()`);
    await waitJs(`!document.body.classList.contains("sidebar-collapsed") && Math.round(document.getElementById("sidebar").getBoundingClientRect().width) === 210`, "窄侧栏展开");
    const narrow = await evalJs(layoutInfo("p1"));
    const okNarrow = !!narrow && narrow.sideW === 210 && narrow.nameW >= 34 &&
      narrow.short.startsWith("q1 额度用完") && narrow.shortVisible && narrow.tagW >= 54 &&
      narrow.tagRight <= narrow.rowRight + 1 && narrow.rowSW <= narrow.rowCW + 1;
    const shotNarrow = await screenshot("side-long-light-800.png");
    check(okNarrow && shotNarrow.size > 1000,
      "窄侧栏 210px：额度标签仍完整可读、项目名仍可见并省略、行不溢出",
      JSON.stringify({narrow, shotNarrow}));

    // 回到 900px 继续后续检查
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 900, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 900 && !document.body.classList.contains("sidebar-collapsed")`, "回到 900px");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await waitJs(`matchMedia('(prefers-color-scheme: dark)').matches`, "切回深色");

    // 3a) 从没启动过的会话：显示还没启动 + 启动按钮；启动失败原处写原因且不丢原因、不带命令行
    await evalJs(`pick("newbie")`);
    await waitJs(`document.querySelector("#screen .never-started") && document.getElementById("screen").textContent.includes("还没启动") && document.querySelector('#screen button[data-start-name="newbie"]')`, "未启动空态");
    const emptyDark = await screenshot("empty-never-dark-900.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "light"}]});
    await waitJs(`!matchMedia('(prefers-color-scheme: dark)').matches`, "空态切浅色");
    const emptyLight = await screenshot("empty-never-light-900.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await waitJs(`matchMedia('(prefers-color-scheme: dark)').matches`, "空态切回深色");
    await evalJs(`document.querySelector('#screen button[data-start-name="newbie"]').click()`);
    await waitJs(`document.querySelector("#screen .never-started .field-err") && document.querySelector("#screen .never-started .field-err").textContent.includes("缺少 claude 的 API Key") && document.querySelector('#screen button[data-start-name="newbie"]') && !document.querySelector('#screen button[data-start-name="newbie"]').disabled`, "启动失败原处显示原因");
    const failState = await evalJs(`(() => {
      const box = document.querySelector("#screen .never-started");
      const err = box && box.querySelector(".field-err");
      return {text: document.getElementById("screen").textContent, err: err ? err.textContent : "",
        toast: document.getElementById("toast").textContent,
        hasBtn: !!document.querySelector('#screen button[data-start-name="newbie"]')};
    })()`);
    const shotFailDark = await screenshot("empty-fail-dark-900.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "light"}]});
    await waitJs(`!matchMedia('(prefers-color-scheme: dark)').matches`, "失败态切浅色");
    const shotFailLight = await screenshot("empty-fail-light-900.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await waitJs(`matchMedia('(prefers-color-scheme: dark)').matches`, "失败态切回深色");
    check(!!failState.err && failState.err.includes("启动失败") && failState.err.includes("缺少 claude 的 API Key") &&
      !failState.err.includes("hub provider set-key") && !failState.err.includes("hub attach") &&
      !failState.err.includes("hub up") && failState.err.includes("快速接入") &&
      failState.hasBtn && failState.text.includes("还没启动") &&
      (!failState.toast || !failState.toast.includes("已创建并启动")) &&
      shotFailDark.size > 1000 && shotFailLight.size > 1000,
      "从没启动的会话：对话区写“还没启动”+启动按钮；启动失败原因原位显示、无 hub 命令行、不误报成功",
      JSON.stringify({failState, emptyDark, emptyLight, shotFailDark, shotFailLight}));

    // 3b) 启动成功后运行中但暂时没内容：不能误显示成没启动，启动按钮消失
    LET_UP_SUCCEED = true;
    await evalJs(`document.querySelector('#screen button[data-start-name="newbie"]').click()`);
    await waitJs(`!document.querySelector("#screen .never-started") && document.getElementById("screen").textContent.includes("会话正在运行") && !document.querySelector('#screen button[data-start-name="newbie"]')`, "启动成功后的运行中空内容");
    const startedState = await evalJs(`({text: document.getElementById("screen").textContent, toast: document.getElementById("toast").textContent})`);
    check(startedState.text.includes("会话正在运行") && !startedState.text.includes("还没启动") &&
      startedState.toast.includes("新建会话") && !startedState.toast.includes("hub attach"),
      "启动成功后暂时没内容：显示运行中空态，不误判没启动；成功提示保留且无 hub attach",
      JSON.stringify(startedState));

    // 3c) 原本就在运行但没内容的会话同样不误判；已退出会话原始屏幕的 hub up 也转换
    await evalJs(`pick("runempty")`);
    await waitJs(`document.getElementById("screen").textContent.includes("会话正在运行") && !document.querySelector("#screen .never-started") && !document.querySelector('#screen button[data-start-name]')`, "运行中空内容会话");
    await evalJs(`pick("exited")`);
    await waitJs(`document.getElementById("screen").textContent.includes("点“恢复”重开")`, "已退出原始屏幕转换");
    const exitState = await evalJs(`({text: document.getElementById("screen").textContent})`);
    check(exitState.text.includes("可在面板点“恢复”重开") && !exitState.text.includes("hub up"),
      "已退出会话屏幕：hub up 提示换成面板点“恢复”，其余内容保留",
      JSON.stringify(exitState));

    // 2) 提示/报错转换：成功动作的 hub attach 文本转换；send 排队提示转换；未知文字原样显示
    await evalJs(`document.getElementById("toast").textContent = ""`);
    await evalJs(`act({act: "up", name: "worker"})`);
    await waitJs(`document.getElementById("toast").textContent.includes("已在运行")`, "成功动作 toast 转换");
    const toastUp = await evalJs(`document.getElementById("toast").textContent`);
    await evalJs(`document.getElementById("toast").textContent = ""`);
    await evalJs(`act({act: "send", name: "worker", text: "QUEUED"})`);
    await waitJs(`document.getElementById("toast").textContent.includes("消息已排队")`, "排队提示 toast");
    const toastQueued = await evalJs(`document.getElementById("toast").textContent`);
    await evalJs(`document.getElementById("toast").textContent = ""`);
    await evalJs(`act({act: "send", name: "worker", text: "UNKNOWN"})`);
    await waitJs(`document.getElementById("toast").textContent === "发送失败：未知错误 E_XYZ 原样保留"`, "未知文字原样 toast");
    const toastUnknown = await evalJs(`document.getElementById("toast").textContent`);
    const visibleHints = await evalJs(`(() => {
      const t = document.body.innerText || "";
      return {web: t.includes("hub web"), approve: t.includes("hub approve"), ask: t.includes("hub ask-info"),
        up: t.includes("hub up"), attach: t.includes("hub attach")};
    })()`);
    check(toastUp.includes("worker: 已在运行") && !toastUp.includes("hub attach") &&
      toastQueued.includes("对方还没启动，消息已排队") && toastQueued.includes("在面板点[启动]") && !toastQueued.includes("hub up") &&
      toastUnknown === "发送失败：未知错误 E_XYZ 原样保留" &&
      !visibleHints.web && !visibleHints.approve && !visibleHints.ask,
      "面板提示/报错：已知 hub 命令提示换成点哪里（启动/快速接入/在 iTerm 打开），失败原因和未知原文不变，静态提示无命令字样",
      JSON.stringify({toastUp, toastQueued, toastUnknown, visibleHints}));

    const errs = await evalJs(`window.__browserErrors || []`);
    check(errs.length === 0, "浏览器无脚本异常", JSON.stringify(errs));
  } finally {
    try { ws.close(); } catch (e) {}
    try { server.close(); } catch (e) {}
    try { ch.proc.kill("SIGTERM"); } catch (e) {}
  }
  const passed = checks.filter(x => x.ok).length;
  console.log(`\n${passed}/${checks.length} 项通过`);
  console.log(`SHOTS ${SHOT_DIR}`);
  process.exit(process.exitCode || 0);
}

main().catch(e => { console.error("ERROR", e && e.stack || e); process.exit(1); });
