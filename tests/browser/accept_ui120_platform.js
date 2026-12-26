// 假平台浏览器验收：状态接口带平台名；Linux 换系统密钥库/文件管理器、隐藏 iTerm 改提示 tmux attach；
// Mac 文案和 iTerm 按钮一个字不变。假 API，不真的打开 iTerm/访达；Mac/Linux 各截图。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-256-tmp-"));
const SHOTS = process.env.SHOT_DIR || path.join(SAFE_BASE, "ui-256");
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
const MOCK = {platform: "linux", acts: [], keyReq: null};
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
  if (u.pathname === "/api/screen") return send({text: "", suggest: ""});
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

    // ===== Linux =====
    MOCK.platform = "linux";
    await cmd("Page.navigate", {url});
    await waitJs(`typeof PLATFORM !== "undefined" && PLATFORM === "linux"`, "Linux 平台状态");
    await openProject();
    await waitJs(`document.getElementById("banner").textContent.includes("tmux attach")`, "Linux 登录提示显示");
    const linuxUI = await evalJs(`(() => {
      const vis = el => { if (!el) return false; const cs = getComputedStyle(el); const r = el.getBoundingClientRect();
        return cs.display !== "none" && cs.visibility !== "hidden" && r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= innerHeight; };
      const hit = el => { if (!el) return false; const r = el.getBoundingClientRect(); const m = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2); return !!(m && (m === el || el.contains(m))); };
      const hb = document.getElementById("itermHeaderBtn"), hh = document.getElementById("itermHint"),
        ban = document.getElementById("banner"), kv = document.getElementById("keyVal");
      return {
        platform: PLATFORM, statePlatform: S.platform,
        header: vis(hb) && hit(hb) ? hb.textContent : "",
        hintVisible: vis(hh),
        banner: ban ? ban.textContent : "", bannerVisible: vis(ban),
        keyPlaceholder: kv ? kv.placeholder : "",
        bodyIt: (document.body.innerText || "").includes("在 iTerm 打开"),
        bodyIterm: (document.body.innerText || "").includes("iTerm 窗口没打开"),
      };
    })()`);
    const linuxCopy = await evalJs(`(() => { const old = act; let iterm = false; act = async d => { iterm = true; return ""; };
      document.getElementById("itermHeaderBtn").click(); act = old;
      return {toast: document.getElementById("toast").textContent, iterm}; })()`);
    // 打开项目菜单看 Finder 文案；菜单按钮触发的兜底 toast
    const linuxMenu = await evalJs(`(() => {
      const btn = document.querySelector('#sbProjects [data-project="p1"] .sbmenu');
      if (!btn) return {ok: false};
      btn.click();
      const m = document.getElementById("sbMenu"), f = document.getElementById("sbMenuFinderBtn");
      const txt = f ? f.textContent : "";
      const display = getComputedStyle(m).display;
      if (f) f.click();
      return {ok: true, text: txt, display, hasFinder: (m.innerText || "").includes("Finder")};
    })()`);
    await sleep(150);
    const linuxToast = await evalJs(`document.getElementById("toast").textContent`);
    // Key 弹窗：系统密钥库，不出现钥匙串
    MOCK.keyReq = {nonce: "n1", id: "deepseek"};
    await evalJs(`(async () => { await pollKeyRequest(); return true; })()`);
    await waitJs(`document.getElementById("dKey").open === true`, "Linux 安全输入弹窗");
    const linuxKey = await evalJs(`({placeholder: document.getElementById("keyVal").placeholder,
      hint: document.getElementById("keyHint").textContent})`);
    await shot("linux-key.png");
    MOCK.keyReq = null;
    await evalJs(`document.getElementById("dKey").close(); true`);
    // 发消息返回 hub attach 行：Linux toast 换成 tmux attach，不出现 iTerm
    await evalJs(`(async () => { await act({act: "send", name: "worker", text: "x"}); return true; })()`);
    const linuxActToast = await evalJs(`document.getElementById("toast").textContent`);
    await evalJs(`document.getElementById("toast").textContent = ""; true`);
    await openProject();
    await sleep(100);
    await shot("linux-project.png");
    check(linuxUI.platform === "linux" && linuxUI.statePlatform === "linux" &&
      linuxUI.header === "复制终端命令" && !linuxUI.hintVisible && linuxCopy.toast === "已复制：tmux attach -t hub-p1" && !linuxCopy.iterm &&
      linuxUI.bannerVisible && linuxUI.banner.includes("tmux attach -t hub-p1") && !linuxUI.banner.includes("在 iTerm 打开") &&
      linuxUI.keyPlaceholder.includes("系统密钥库") && !linuxUI.keyPlaceholder.includes("钥匙串") &&
      !linuxUI.bodyIt && !linuxUI.bodyIterm,
      "Linux 项目页：顶栏改成“复制终端命令”，点了复制 tmux attach -t hub-p1，不常驻提示；需要重新登录横幅也提示 tmux；Key 占位写系统密钥库；页面上看不到 iTerm",
      JSON.stringify({linuxUI, linuxCopy}));
    check(linuxMenu.ok && linuxMenu.display === "block" && linuxMenu.text === "在文件管理器中打开" &&
      !linuxMenu.hasFinder && linuxToast === "已在文件管理器打开",
      "Linux 项目菜单：在文件管理器中打开（不是 Finder），点击后的兜底提示也写文件管理器",
      JSON.stringify({linuxMenu, linuxToast}));
    check(linuxKey.placeholder.includes("系统密钥库") && !linuxKey.placeholder.includes("钥匙串") &&
      linuxKey.hint.includes("系统密钥库") && !linuxKey.hint.includes("钥匙串"),
      "Linux 安全输入 API Key 弹窗：占位和提示都写系统密钥库，不出现钥匙串",
      JSON.stringify(linuxKey));
    check(linuxActToast.includes("tmux attach -t hub-p1") && !linuxActToast.includes("iTerm"),
      "Linux 面板收到含 hub attach --tabs 的提示：改成 tmux attach -t hub-p1，不说 iTerm",
      JSON.stringify({linuxActToast}));

    // ===== Mac =====
    MOCK.platform = "mac";
    MOCK.keyReq = null;
    await cmd("Page.reload");
    await waitJs(`typeof PLATFORM !== "undefined" && PLATFORM === "mac"`, "Mac 平台状态");
    await openProject();
    await waitJs(`document.getElementById("itermHint") && getComputedStyle(document.getElementById("itermHint")).display !== "none"`, "Mac iTerm 提示显示");
    const macUI = await evalJs(`(() => {
      const vis = el => { if (!el) return false; const cs = getComputedStyle(el); const r = el.getBoundingClientRect();
        return cs.display !== "none" && cs.visibility !== "hidden" && r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= innerHeight; };
      const hit = el => { if (!el) return false; const r = el.getBoundingClientRect(); const m = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2); return !!(m && (m === el || el.contains(m))); };
      const hb = document.getElementById("itermHeaderBtn"), hh = document.getElementById("itermHint"),
        ht = document.querySelector("#itermHint > span"), hbtn = document.getElementById("itermHintBtn"),
        ban = document.getElementById("banner"), kv = document.getElementById("keyVal");
      return {
        platform: PLATFORM, statePlatform: S.platform,
        headerVisible: vis(hb), headerText: hb ? hb.textContent.trim() : "", headerHit: hit(hb),
        hintVisible: vis(hh), hintText: ht ? ht.textContent : "", hintHit: hit(hh),
        hintBtnVisible: vis(hbtn), hintBtnText: hbtn ? hbtn.textContent.trim() : "", hintBtnHit: hit(hbtn),
        banner: ban ? ban.textContent : "", bannerVisible: vis(ban),
        keyPlaceholder: kv ? kv.placeholder : "",
        bodyTmux: (document.body.innerText || "").includes("tmux attach"),
      };
    })()`);
    const macMenu = await evalJs(`(() => {
      const btn = document.querySelector('#sbProjects [data-project="p1"] .sbmenu');
      if (!btn) return {ok: false};
      btn.click();
      const m = document.getElementById("sbMenu"), f = document.getElementById("sbMenuFinderBtn");
      const txt = f ? f.textContent : "";
      const display = getComputedStyle(m).display;
      if (f) f.click();
      return {ok: true, text: txt, display, hasFileMgr: (m.innerText || "").includes("文件管理器")};
    })()`);
    await sleep(150);
    const macToast = await evalJs(`document.getElementById("toast").textContent`);
    MOCK.keyReq = {nonce: "n2", id: "deepseek"};
    await evalJs(`(async () => { await pollKeyRequest(); return true; })()`);
    await waitJs(`document.getElementById("dKey").open === true`, "Mac 安全输入弹窗");
    const macKey = await evalJs(`({placeholder: document.getElementById("keyVal").placeholder,
      hint: document.getElementById("keyHint").textContent})`);
    await shot("mac-key.png");
    MOCK.keyReq = null;
    await evalJs(`document.getElementById("dKey").close(); true`);
    await openProject();
    await sleep(100);
    await shot("mac-project.png");
    check(macUI.platform === "mac" && macUI.statePlatform === "mac" &&
      macUI.headerVisible && macUI.headerText === "在 iTerm 打开" && macUI.headerHit &&
      macUI.hintVisible && macUI.hintText === "iTerm 窗口没打开" && macUI.hintHit &&
      macUI.hintBtnVisible && macUI.hintBtnText === "在 iTerm 打开" && macUI.hintBtnHit &&
      macUI.bannerVisible && macUI.banner.includes("点“在 iTerm 打开”完成登录") && !macUI.banner.includes("tmux attach") &&
      macUI.keyPlaceholder.includes("本机钥匙串") && !macUI.bodyTmux,
      "Mac 项目页：文案和按钮一个字不变（iTerm 按钮/提示、钥匙串），不出现 tmux attach",
      JSON.stringify(macUI));
    check(macMenu.ok && macMenu.display === "block" && macMenu.text === "在 Finder 中打开" &&
      !macMenu.hasFileMgr && macToast === "已在 Finder 打开",
      "Mac 项目菜单：仍写“在 Finder 中打开”，点击后的兜底提示不变",
      JSON.stringify({macMenu, macToast}));
    check(macKey.placeholder === "粘贴 key；只写入本机钥匙串" &&
      macKey.hint.includes("只写入本机钥匙串") && !macKey.hint.includes("系统密钥库"),
      "Mac 安全输入 API Key 弹窗：仍写本机钥匙串", JSON.stringify(macKey));
    const errors = await evalJs(`window.__browserErrors || []`);
    check(errors.length === 0, "浏览器无脚本异常", JSON.stringify(errors));
    check(fs.existsSync(path.join(SHOTS, "linux-project.png")) && fs.existsSync(path.join(SHOTS, "linux-key.png")) &&
      fs.existsSync(path.join(SHOTS, "mac-project.png")) && fs.existsSync(path.join(SHOTS, "mac-key.png")),
      "Linux 和 Mac 截图已保存", SHOTS);
    console.log(`${checks.filter(c => c.ok).length}/${checks.length} 项通过`);
  } finally {
    try { ws.close(); } catch (e) {}
    try { ch.proc.kill("SIGKILL"); } catch (e) {}
    await sleep(200);
    try { server.close(); } catch (e) {}
    try { fs.rmSync(TMP, {recursive: true, force: true, maxRetries: 5, retryDelay: 100}); } catch (e) {}
  }
}
main().then(() => process.exit(process.exitCode || 0), e => { console.error(e); process.exit(1); });
