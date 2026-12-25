// 项目页顶部“iTerm 窗口没打开”提示（假 API，绝不真的打开 iTerm）：
// 显示/隐藏条件、页面刚开未拿到数据不显示、切换项目不串、连点只发一次、失败原处说原因、1280/375 宽布局与截图。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-231-"));
const SHOTS = path.join(SAFE_BASE, "ui-231", "out", "shots");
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
  st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", boss: true,
  pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0, switch_unconfirmed: false,
  switch_suspect: "", stopped: false, quota_recovering: false, running: true, started: true, images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const HINT_TRUE = {available: true, session: true, attached: false, show: true};
const HINT_ATTACHED = {available: true, session: true, attached: true, show: false};
const MOCK = {
  acts: [], hint: {p1: HINT_TRUE, p2: HINT_ATTACHED, hq: HINT_TRUE},
  stateDelay: {p1: 0, p2: 0, hq: 0}, itermDelay: 0, itermFail: "", pendingResolve: null,
};
function projectRows() {
  return [{name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/tmp/p1", quota: 0},
    {name: "p2", title: "项目二", status: "active", boss: "worker", workdir: "/tmp/p2", quota: 0}];
}
function agentsFor(pr) { return [baseAgent("worker", {cwd: "/tmp/" + pr})]; }
function stateFor(pr) {
  return {project: pr, agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    version: "1.1.21", iterm_hint: MOCK.hint[pr] || HINT_ATTACHED,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "worker", running: false}};
}
function sidebarRow(p, cur) {
  const ags = p.name === cur ? agentsFor(p.name) : [];
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0,
    statuses: ags.map(a => a.st), agents: ags, boss: "worker", boss_label: "", boss_stopped: false,
    boss_running: true, boss_status: "idle", boss_status_label: "空闲"};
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
      storage_warning: "", config: {}, chief: {paused: false, boss: "worker", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: agentsFor("hq"),
        boss: "worker", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"},
      projects: projectRows().map(p => sidebarRow(p, cur)), archived: [],
      chief: {paused: false, boss: "worker", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || (q.get("name") === "worker" ? "p1" : "hq");
    const key = pr === "hq" ? "hq" : pr;
    return later(MOCK.stateDelay[key] || 0, () => send(stateFor(key)));
  }
  if (u.pathname === "/api/screen") return send({text: "", suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有找到该会话的 transcript", started: false});
  if (u.pathname === "/api/pending") return send({items: []});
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
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "iterm") {
        const done = () => {
          if (MOCK.itermFail) return send({ok: true, msg: MOCK.itermFail});
          const pr = d.project || "p1";
          MOCK.hint[pr] = HINT_ATTACHED;
          return send({ok: true, msg: "已在 iTerm2 中打开（每个会话一个标签页；关掉窗口会话仍在后台）"});
        };
        if (MOCK.itermDelay) return later(MOCK.itermDelay, done);
        return done();
      }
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

    // 1) 首页不显示提示（即使 hq 数据说 show:true）
    await sleep(250);
    const homeHint = await evalJs(`(() => { const el = document.getElementById("itermHint");
      return {exists: !!el, visible: !!(el && el.offsetParent !== null && getComputedStyle(el).display !== "none"),
        body: document.body.innerText.includes("iTerm 窗口没打开")}; })()`);
    check(!homeHint.visible && !homeHint.body,
      "首页不显示“iTerm 窗口没打开”提示（侧栏和首页都不加）", JSON.stringify(homeHint));

    // 2) 打开项目页：刚切过去还没拿到数据时不显示；拿到数据后显示
    MOCK.stateDelay.p1 = 400;
    await evalJs(`location.hash = "#/p/p1"; true`);
    await sleep(60);
    const beforeData = await evalJs(`(() => { const el = document.getElementById("itermHint");
      return {visible: !!(el && el.offsetParent !== null && getComputedStyle(el).display !== "none")}; })()`);
    await waitJs(`document.getElementById("itermHint") && getComputedStyle(document.getElementById("itermHint")).display !== "none" &&
      document.getElementById("itermHint").textContent.includes("iTerm 窗口没打开")`, "数据回来后显示 iTerm 提示");
    MOCK.stateDelay.p1 = 0;
    const shown = await evalJs(`(() => {
      const el = document.getElementById("itermHint"), btn = document.getElementById("itermHintBtn");
      const hdr = [...document.querySelectorAll("header button")].map(b => b.textContent.trim());
      const hr = el.getBoundingClientRect(), br = btn.getBoundingClientRect();
      return {text: el.textContent.trim(), btn: btn ? btn.textContent.trim() : "", btnId: !!btn,
        headerOriginal: hdr.includes("在 iTerm 打开"), display: getComputedStyle(el).display,
        oneLine: Math.abs((br.top + br.height / 2) - (hr.top + hr.height / 2)) < 8 && hr.height < 48,
        inProject: !!el.closest("#projectView")};
    })()`);
    check(!beforeData.visible && shown.display !== "none" && shown.text.includes("iTerm 窗口没打开") &&
      shown.btn === "在 iTerm 打开" && shown.btnId && shown.headerOriginal && shown.oneLine && shown.inProject,
      "项目页：刚打开没数据时不显示；会话在且没客户端接入时一行显示“iTerm 窗口没打开”+按钮；顶部原按钮保留",
      JSON.stringify({beforeData, shown}));

    // 3) 切换项目不串：p2 已接入不显示；切回 p1 显示
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`S.project === "p2" && document.querySelectorAll("#tabs .tab").length >= 1`, "切到 p2");
    await sleep(120);
    const p2Hidden = await evalJs(`getComputedStyle(document.getElementById("itermHint")).display === "none"`);
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && getComputedStyle(document.getElementById("itermHint")).display !== "none"`, "切回 p1 再显示");
    check(p2Hidden, "切换到已接入的项目：提示隐藏，不串上一个项目的状态", String(p2Hidden));

    // 4) 旧项目晚到响应不把新项目的提示带出来
    MOCK.stateDelay.p1 = 500;
    await evalJs(`location.hash = "#/p/p1"; true`);
    await sleep(60);
    MOCK.stateDelay.p2 = 0;
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`S.project === "p2"`, "快速切到 p2");
    await sleep(700);
    const lateHidden = await evalJs(`({project: S.project, hidden: getComputedStyle(document.getElementById("itermHint")).display === "none"})`);
    MOCK.stateDelay.p1 = 0;
    check(lateHidden.project === "p2" && lateHidden.hidden,
      "切换项目晚到的旧响应不串提示（p1 的晚到数据不影响 p2 隐藏）", JSON.stringify(lateHidden));

    // 5) 隐藏条件：show:false 的几种数据都不显示
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && getComputedStyle(document.getElementById("itermHint")).display !== "none"`, "回 p1 显示");
    const hideStates = [
      ["已接入", HINT_ATTACHED],
      ["会话没起来", {available: true, session: false, attached: null, show: false}],
      ["命令失败", {available: true, session: true, attached: null, show: false}],
      ["没装 iTerm", {available: false, session: true, attached: null, show: false}],
    ];
    let hideOk = true, hideDetail = [];
    for (const [label, hint] of hideStates) {
      MOCK.hint.p1 = hint;
      await evalJs(`(async () => { await refresh(); return true; })()`);
      await sleep(80);
      const vis = await evalJs(`getComputedStyle(document.getElementById("itermHint")).display !== "none"`);
      hideDetail.push([label, vis]);
      if (vis) hideOk = false;
    }
    MOCK.hint.p1 = HINT_TRUE;
    await evalJs(`(async () => { await refresh(); return true; })()`);
    await waitJs(`getComputedStyle(document.getElementById("itermHint")).display !== "none"`, "恢复显示");
    check(hideOk, "已接入 / 会话没起来 / 命令失败不确定 / 没装 iTerm 时都不显示", JSON.stringify(hideDetail));

    // 6) 点击后按钮变灰、连点只发一次、成功后提示消失
    MOCK.itermFail = ""; MOCK.itermDelay = 350;
    const beforeActs = MOCK.acts.filter(a => a.act === "iterm").length;
    const clickState = await evalJs(`(() => {
      const btn = document.getElementById("itermHintBtn");
      btn.click(); btn.click();
      return {disabled: btn.disabled, opacity: parseFloat(getComputedStyle(btn).opacity)};
    })()`);
    await sleep(80);
    const duringActs = MOCK.acts.filter(a => a.act === "iterm").length - beforeActs;
    const duringState = await evalJs(`({disabled: document.getElementById("itermHintBtn").disabled,
      hint: getComputedStyle(document.getElementById("itermHint")).display !== "none"})`);
    await sleep(450);
    const afterSuccess = await evalJs(`({hint: getComputedStyle(document.getElementById("itermHint")).display !== "none",
      err: document.getElementById("itermHintErr").textContent})`);
    MOCK.itermDelay = 0;
    const totalActs = MOCK.acts.filter(a => a.act === "iterm").length - beforeActs;
    const itermAct = MOCK.acts.filter(a => a.act === "iterm").slice(-1)[0] || {};
    check(clickState.disabled && clickState.opacity < 0.9 && duringState.disabled && duringState.hint &&
      duringActs === 1 && !afterSuccess.hint && afterSuccess.err === "" && totalActs === 1 &&
      itermAct.project === "p1",
      "点了以后按钮变灰防连点，连点只发一次 iterm（当前项目）；接上后提示自己消失", JSON.stringify({clickState, duringState, duringActs, afterSuccess, totalActs, itermAct}));

    // 7) 失败在原处说原因，按钮恢复可点，提示还在
    MOCK.hint.p1 = HINT_TRUE;
    await evalJs(`(async () => { await refresh(); return true; })()`);
    await waitJs(`getComputedStyle(document.getElementById("itermHint")).display !== "none"`, "失败前提示显示");
    MOCK.itermFail = "调度台没在运行，先 hub up";
    const b2 = MOCK.acts.filter(a => a.act === "iterm").length;
    await evalJs(`document.getElementById("itermHintBtn").click(); true`);
    await waitJs(`document.getElementById("itermHintErr").textContent.length > 0`, "失败原因显示在原处");
    const failState = await evalJs(`({hint: getComputedStyle(document.getElementById("itermHint")).display !== "none",
      err: document.getElementById("itermHintErr").textContent,
      disabled: document.getElementById("itermHintBtn").disabled,
      btnText: document.getElementById("itermHintBtn").textContent})`);
    MOCK.itermFail = "";
    const afterFailActs = MOCK.acts.filter(a => a.act === "iterm").length - b2;
    check(failState.hint && failState.err.includes("没在运行") && !failState.disabled &&
      failState.btnText.includes("在 iTerm 打开") && afterFailActs === 1,
      "打开失败在原处写明原因，提示保留，按钮恢复可点", JSON.stringify(failState));

    // 8) 1280 宽布局 + 截图；按钮可点，不遮挡输入框/屏幕
    // 重新进项目清掉上一次失败提示，截干净画面
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`S.project === "p2"`, "截图前切到 p2");
    MOCK.hint.p1 = HINT_TRUE;
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && getComputedStyle(document.getElementById("itermHint")).display !== "none"`, "1280 显示提示");
    await sleep(120);
    const lay1280 = await evalJs(`(() => {
      const r = id => { const e = document.getElementById(id); const b = e.getBoundingClientRect(); return {l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height}; };
      const h = r("itermHint"), inp = r("inputrow"), btn = document.getElementById("itermHintBtn");
      const bb = btn.getBoundingClientRect(), hb = document.getElementById("itermHint").getBoundingClientRect();
      const mid = document.elementFromPoint(bb.left + bb.width / 2, bb.top + bb.height / 2);
      return {win: innerWidth, hint: h, input: inp, scrollW: document.documentElement.scrollWidth,
        singleLine: Math.abs((bb.top + bb.height / 2) - (hb.top + hb.height / 2)) < 8,
        clickable: !!(mid && (mid === btn || btn.contains(mid))),
        noOverlapInput: h.b <= inp.t + 1, inputVisible: inp.b <= innerHeight + 1 && inp.t >= 0};
    })()`);
    await shot("iterm-hint-1280.png");
    check(lay1280.win === 1280 && lay1280.singleLine && lay1280.clickable && lay1280.noOverlapInput && lay1280.inputVisible &&
      lay1280.scrollW <= 1281,
      "1280 宽：一行提示不遮挡输入框、按钮可点、页面不横向溢出", JSON.stringify(lay1280));

    // 9) 375 宽布局 + 截图
    await cmd("Emulation.setDeviceMetricsOverride", {width: 375, height: 720, deviceScaleFactor: 1, mobile: false});
    await waitJs(`innerWidth === 375`, "切到 375 宽");
    await sleep(250);
    const lay375 = await evalJs(`(() => {
      const r = id => { const e = document.getElementById(id); if (!e) return null; const b = e.getBoundingClientRect(); return {l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height}; };
      const el = document.getElementById("itermHint"), h = r("itermHint"), inp = r("inputrow");
      const btn = document.getElementById("itermHintBtn"), bb = btn ? btn.getBoundingClientRect() : null, hb = el.getBoundingClientRect();
      const mid = bb ? document.elementFromPoint(bb.left + bb.width / 2, bb.top + bb.height / 2) : null;
      return {win: innerWidth, hint: h, input: inp,
        hintScroll: el.scrollWidth, hintClient: el.clientWidth,
        singleLine: bb ? Math.abs((bb.top + bb.height / 2) - (hb.top + hb.height / 2)) < 10 : false,
        clickable: !!(mid && (mid === btn || btn.contains(mid))),
        noOverlapInput: h && inp ? (h.b <= inp.t + 1 || h.r <= inp.l + 1) : false,
        hintInView: h ? h.l >= -1 && h.r <= innerWidth + 1 : false,
        err: document.getElementById("itermHintErr").textContent};
    })()`);
    await shot("iterm-hint-375.png");
    check(lay375.win === 375 && lay375.singleLine && lay375.clickable && lay375.noOverlapInput &&
      lay375.hintInView && lay375.hintScroll <= lay375.hintClient + 1 && lay375.hint.h < 48 && lay375.err === "",
      "375 宽：提示仍在一行内、按钮可点、不遮挡输入框/确认框、不横向溢出", JSON.stringify(lay375));

    const errors = await evalJs(`window.__browserErrors || []`);
    check(!errors.length, "浏览器无脚本异常", JSON.stringify(errors));
    check(fs.existsSync(path.join(SHOTS, "iterm-hint-1280.png")) && fs.existsSync(path.join(SHOTS, "iterm-hint-375.png")),
      "1280 和 375 宽截图已保存", SHOTS);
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
