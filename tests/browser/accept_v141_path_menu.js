// 点文件路径的小菜单：项数、键盘、Esc、点别处、拖选、窄屏。假 API，不打开任何程序或访达。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-310-tmp-"));
const SHOTS = process.env.SHOT_DIR || path.join(SAFE_BASE, "ui-310");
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
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/mock/p1", session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", ask_raw_sig: "",
  boss: false, pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false, running: true,
  started: true, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const MOCK = {platform: "mac", acts: [], keyReq: null, asked: [], delay: 0};
const LONG = "/Users/x/work/" + "很长的目录名".repeat(12) + "/报告 终稿.pdf";
const SCREEN = `看 "/Users/x/work/报告 a.pdf" 和 /Users/x/work/run.sh 还有 /Users/x/work/gone.txt\n` + " ".repeat(60) + `"${LONG}"`;
function projectRows() {
  return [{name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/mock/p1", quota: 0}];
}
function agentsFor(pr) {
  return [baseAgent("worker", {boss: true, cwd: "/mock/" + pr, st: "needs_login", status_label: "需要重新登录"})];
}
function stateFor(pr) {
  const linux = MOCK.platform === "linux";
  return {project: pr, platform: MOCK.platform, tmux_session: "hub-" + pr,
    agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    version: "1.2.0", iterm_hint: {available: !linux, session: true, attached: false, show: true},
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "worker", running: false}};
}
function sidebarRow(p, cur) {
  const ags = p.name === cur ? agentsFor(p.name) : [];
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0,
    statuses: ags.map(a => a.st), agents: ags,
    names: ags.map(a => ({name: a.name, label: a.label || ""})),
    boss: "worker", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "needs_login", boss_status_label: "需要重新登录"};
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
    return send({multi: true, project: "hq", projects: projectRows(), version: "1.2.0", backup_ok: true, backup_dir: "",
      platform: MOCK.platform, tmux_session: "hub-hq",
      storage_warning: "", config: {}, chief: {paused: false, boss: "worker", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true, platform: MOCK.platform, tmux_session: "hub-" + cur,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: agentsFor("hq"),
        boss: "worker", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"},
      projects: projectRows().map(p => sidebarRow(p, cur)), archived: [],
      chief: {paused: false, boss: "worker", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || (q.get("name") === "worker" ? "p1" : "hq");
    return send(stateFor(pr === "hq" ? "hq" : "p1"));
  }
  if (u.pathname === "/api/screen") return send({text: SCREEN, suggest: ""});
  if (u.pathname === "/api/path_info") {
    const p = q.get("path"); MOCK.asked.push({path: p, name: q.get("name")});
    const gone = p.includes("gone"), open = p.endsWith(".pdf");
    const info = {ok: !gone, error: gone ? "文件不存在或已移动" : "", exists: !gone, path: "/real" + p, can_open: open, can_reveal: !gone};
    return setTimeout(() => send(info), MOCK.delay);
  }
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有找到该会话的 transcript", started: false});
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({recommend: "claude", items: []});
  if (u.pathname === "/api/config") return send({config: {
    tmp_dir: "/mock/tmp", backup_dir: "/mock/backup", backup_interval_min: 7, notify: true,
    notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: false, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, version: "1.2.0", backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send(MOCK.keyReq || {});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "open_workdir") return send({ok: true, msg: ""});  // 测前端无 msg 的兜底文案
      if (d.act === "send") return send({ok: true, msg: "worker: 已在运行\nhub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）"});
      if (d.act === "iterm") return send({ok: true, msg: "已在 iTerm2 中打开（每个会话一个标签页；关掉窗口会话仍在后台）"});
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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    const waitJs = async (expr, desc, ms = 10000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(80);
      }
      let dbg = null;
      try { dbg = await evalJs(`({hash: location.hash, platform: typeof PLATFORM !== "undefined" ? PLATFORM : null, errs: window.__browserErrors || [], body: document.body ? document.body.innerText.slice(0, 300) : ""})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " [" + JSON.stringify(dbg) + "]");
    };
    const openProject = async () => {
      await evalJs(`location.hash = "#/p/p1"; true`);
      await waitJs(`HOME_VIEW === false && S.project === "p1" && S.agents && S.agents.some(a => a.name === "worker")`, "p1 项目页");
    };

    await cmd("Page.enable");
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source: "window.__browserErrors=[];addEventListener('error',e=>window.__browserErrors.push(String(e.message)));addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url});
    await waitJs(`typeof PLATFORM !== "undefined" && S.projects !== null`, "页面");
    await openProject();
    await waitJs(`document.querySelectorAll("#screen .plink").length === 4`, "路径链接");
    await evalJs(`Object.defineProperty(navigator, "clipboard", {value: {writeText: t => (window.__copied = t, Promise.resolve())}, configurable: true}); true`);
    const state = `(() => { const m = document.getElementById("pathMenu"), r = m.getBoundingClientRect();
      return {shown: getComputedStyle(m).display !== "none",
        items: [...m.querySelectorAll("button")].filter(b => b.style.display !== "none").map(b => b.textContent),
        focus: document.activeElement.textContent, note: document.getElementById("pathMenuNote").textContent,
        inside: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight}; })()`;
    const link = i => `document.querySelectorAll("#screen .plink")[${i}]`;
    const click = i => evalJs(`(() => { getSelection().removeAllRanges(); const e = ${link(i)}, r = e.getBoundingClientRect();
      e.dispatchEvent(new MouseEvent("click", {bubbles: true, clientX: r.left + 3, clientY: r.top + 3})); return true; })()`);
    const open = () => waitJs(`getComputedStyle(document.getElementById("pathMenu")).display !== "none"`, "菜单");
    const key = async k => { const code = {Escape: 27, ArrowDown: 40, ArrowUp: 38, Enter: 13}[k];
      await cmd("Input.dispatchKeyEvent", {type: "keyDown", key: k, code: k, windowsVirtualKeyCode: code, text: k === "Enter" ? "\r" : undefined});
      await cmd("Input.dispatchKeyEvent", {type: "keyUp", key: k, code: k, windowsVirtualKeyCode: code}); };
    const acts = () => MOCK.acts.filter(a => a.act === "open_file" || a.act === "reveal_path");

    await click(0); await open();
    let m = await evalJs(state);
    check(m.items.join("|") === "打开文件|在访达中显示|拷贝路径" && m.focus === "打开文件" && m.inside, "文档：三项，焦点在第一项", JSON.stringify(m));
    check(acts().length === 0, "只是点一下路径：不打开也不显示", JSON.stringify(acts()));
    await shot("menu.png");
    await key("ArrowDown"); const f1 = (await evalJs(state)).focus;
    await key("ArrowUp"); await key("ArrowUp"); const f2 = (await evalJs(state)).focus;
    check(f1 === "在访达中显示" && f2 === "拷贝路径", "方向键循环移动", f1 + " / " + f2);
    await key("Escape"); m = await evalJs(state);
    check(!m.shown && await evalJs(`document.activeElement === ${link(0)}`), "Esc 关闭，焦点回到路径", JSON.stringify(m));
    await key("Enter"); await open(); await sleep(150);
    check(acts().length === 0, "在路径上按回车只弹菜单", JSON.stringify(acts()));
    await key("Enter"); await sleep(300);
    check(acts().length === 1 && acts()[0].act === "open_file" && acts()[0].path === "/Users/x/work/报告 a.pdf" && acts()[0].name === "worker",
      "回车选“打开文件”，发的是原路径和会话名", JSON.stringify(acts()));

    await click(1); await open(); m = await evalJs(state);
    check(m.items.join("|") === "在访达中显示|拷贝路径", "脚本：没有“打开”", JSON.stringify(m));
    await evalJs(`document.getElementById("pathMenuCopy").click(); true`);
    check(await evalJs(`window.__copied === "/real/Users/x/work/run.sh"`) && !(await evalJs(state)).shown, "拷贝后台给的完整路径，不带引号");

    await click(2); await open(); m = await evalJs(state);
    check(m.items.join("|") === "拷贝路径" && m.note === "文件已经不在了", "文件不在了：只能拷贝，有说明", JSON.stringify(m));
    await evalJs(`document.body.click(); true`);
    check(!(await evalJs(state)).shown, "点别处关闭");

    const n = MOCK.asked.length;
    await evalJs(`(() => { const e = ${link(0)}, r = document.createRange(); r.selectNodeContents(e);
      getSelection().removeAllRanges(); getSelection().addRange(r); e.dispatchEvent(new MouseEvent("click", {bubbles: true})); return true; })()`);
    await sleep(200);
    check(MOCK.asked.length === n && !(await evalJs(state)).shown, "拖选文字时不弹", String(MOCK.asked.length - n));

    // 真的鼠标事件：从路径开头按下往右拖，在路径里松手、拖到路径外松手，都要选中文字而且不弹菜单
    for (const [name, extra] of [["在路径里松手", -4], ["拖到路径外松手", 40]]) {
      await evalJs(`(() => { getSelection().removeAllRanges(); document.activeElement.blur(); ${link(0)}.scrollIntoView({block: "center"}); return true; })()`);
      const r = await evalJs(`(() => { const r = ${link(0)}.getClientRects()[0]; return {l: r.left, r: r.right, y: (r.top + r.bottom) / 2}; })()`);
      const mouse = (type, x) => cmd("Input.dispatchMouseEvent", {type, x, y: r.y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1});
      await mouse("mousePressed", r.l + 2);
      for (let i = 1; i <= 5; i++) await mouse("mouseMoved", r.l + 2 + (r.r + extra - r.l - 2) * i / 5);
      await mouse("mouseReleased", r.r + extra);
      await sleep(200);
      const got = await evalJs(`getSelection().toString()`);
      check(got.length > 5 && !(await evalJs(state)).shown, "从路径开头拖选，" + name, JSON.stringify(got));
    }
    await evalJs(`getSelection().removeAllRanges(); true`);
    check(await evalJs(`${link(0)}.tabIndex === 0`), "拖选之后仍能用键盘选到路径");
    const c = await evalJs(`(() => { const r = ${link(0)}.getClientRects()[0]; return {x: r.left + 8, y: (r.top + r.bottom) / 2}; })()`);
    for (const type of ["mousePressed", "mouseReleased"]) await cmd("Input.dispatchMouseEvent", {type, x: c.x, y: c.y, button: "left", clickCount: 1});
    await open();
    await key("Escape");
    check(await evalJs(`document.activeElement === ${link(0)}`), "真鼠标点一下弹菜单，Esc 后焦点回到路径");

    MOCK.delay = 400;
    await click(0); await sleep(80); await key("Escape"); await sleep(600);
    check(!(await evalJs(state)).shown, "还在问的时候按 Esc：回来也不弹");
    MOCK.delay = 0;

    await cmd("Emulation.setDeviceMetricsOverride", {width: 360, height: 420, deviceScaleFactor: 1, mobile: false});
    await sleep(200);
    await evalJs(`(() => { getSelection().removeAllRanges(); ${link(3)}.dispatchEvent(new MouseEvent("click", {bubbles: true, clientX: 355, clientY: 415})); return true; })()`);
    await open(); m = await evalJs(state);
    check(m.inside && m.items.length === 3, "窄屏、长路径、点在右下角：菜单不出屏", JSON.stringify(m));
    await shot("menu-narrow.png");
    const errs = await evalJs(`window.__browserErrors`);
    check(errs.length === 0, "页面没有报错", JSON.stringify(errs));
  } finally {
    ws.close();
    ch.proc.kill();
    server.close();
    await sleep(300);
    try { fs.rmSync(TMP, {recursive: true, force: true}); } catch (e) {}
  }
  console.log(`${checks.filter(c => c.ok).length}/${checks.length} 项通过`);
}
main().then(() => process.exit(process.exitCode || 0), e => { console.error(e); process.exit(1); });
