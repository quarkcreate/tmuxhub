// 1.2.3 设置页浏览器选择：真 Chrome 点击保存、已卸载浏览器显示说明、360 宽浅色/深色截图；假 API，不打开真浏览器。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-276-tmp-"));
const SHOTS = process.env.SHOT_DIR || path.join(SAFE_BASE, "ui-276");
fs.mkdirSync(SHOTS, {recursive: true});
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}
const MOCK = {
  acts: [],
  config: {
    tmp_dir: "/mock/tmp", backup_dir: "/mock/backup", backup_interval_min: 7, notify: true,
    notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: false,
    approve_on_behalf: true, auto_approve_low_risk: false, auto_accept_workdir: true,
    approve_rules: {}, browser: "Chrome",
  },
  browsers: ["Safari", "Chrome", "Firefox", "Opera"],
  supported: ["Safari", "Chrome", "Edge", "Firefox", "Opera", "Arc"],
};
const providers = (() => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, "providers.json"), "utf8"));
  return Object.entries(cfg).filter(([, p]) => p && typeof p === "object" && p.kind)
    .map(([, p]) => Object.assign({}, p, {has_key: p.id === "claude" ? true : !p.needs_key}));
})();
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1");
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
    return send({multi: true, project: "hq", projects: [], version: "1.2.3", backup_ok: true, backup_dir: "",
      platform: "mac", tmux_session: "hub-hq", storage_warning: "", config: {},
      chief: {paused: false, boss: "", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    return send({multi: true, project: "hq", deliverd: true, platform: "mac", tmux_session: "hub-hq",
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: [], agents: [], boss: "", boss_stopped: false},
      projects: [], archived: [], chief: {paused: false, boss: "", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") return send({project: "hq", platform: "mac", agents: [], tasks: [], log: [],
    running: true, deliverd: true, multi: true, version: "1.2.3", storage_warning: "", backup_ok: true,
    chief: {paused: false, boss: "", running: false}});
  if (u.pathname === "/api/screen") return send({text: "", suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "", started: false});
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/queued") return send({project: "hq", name: "", count: 0, items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") return send(providers);
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({recommend: "claude", items: []});
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/config") {
    return send({config: JSON.parse(JSON.stringify(MOCK.config)), version: "1.2.3", backup_ok: true,
      backup_dir: "", browsers: MOCK.browsers.slice(), supported_browsers: MOCK.supported.slice()});
  }
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "config_set") {
        if (d.key in MOCK.config) MOCK.config[d.key] = d.value;
        return send({ok: true, msg: `${d.key} = ${d.value}`});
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
  const shot = async name => {
    const r = await cmd("Page.captureScreenshot", {format: "png"});
    const buf = Buffer.from(r.result.data, "base64");
    fs.writeFileSync(path.join(SHOTS, name), buf);
    return buf.length;
  };
  await cmd("Page.enable");
  return {ws, cmd, evalJs, shot};
}
async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  const {ws, cmd, evalJs, shot} = await cdp(ch.port);
  try {
    await cmd("Emulation.setDeviceMetricsOverride", {width: 360, height: 760, deviceScaleFactor: 1, mobile: false});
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
      throw new Error("等不到：" + desc);
    };
    await cmd("Page.navigate", {url});
    await waitJs(`document.readyState === "complete" && typeof openSettings === "function"`, "页面加载");

    // 1) 设置页下拉：只有系统默认 + 本机已装（Safari/Chrome/Firefox/Opera），当前 Chrome 选中
    await evalJs(`(async () => { await openSettings(); })()`);
    await waitJs(`document.getElementById("dSettings").open && !document.getElementById("cfgSaveBtn").disabled`, "设置加载");
    const first = await evalJs(`(() => {
      const dlg = document.getElementById("dSettings"), sel = document.getElementById("cfgBrowser");
      const r = dlg.getBoundingClientRect(), sr = sel.getBoundingClientRect();
      const label = [...dlg.querySelectorAll("label")].find(x => x.textContent.trim() === "用哪个浏览器打开面板");
      const cs = getComputedStyle(sel), ds = getComputedStyle(dlg);
      return {label: label ? label.textContent.trim() : "", options: [...sel.options].map(o => ({v:o.value,t:o.textContent.trim()})),
        value: sel.value, hint: document.getElementById("cfgBrowserHint").textContent,
        left: r.left, right: r.right, width: r.width, viewport: innerWidth,
        dlgScrollW: dlg.scrollWidth, dlgClientW: dlg.clientWidth,
        selW: sr.width, selBg: cs.backgroundColor, dlgBg: ds.backgroundColor};
    })()`);
    check(first.label === "用哪个浏览器打开面板" &&
      first.options.map(o => o.t).join("|") === "系统默认|Safari|Chrome|Firefox|Opera" &&
      first.value === "Chrome" && first.hint.includes("系统默认浏览器") &&
      first.left >= -1 && first.right <= first.viewport + 1 && first.dlgScrollW <= first.dlgClientW + 1 &&
      first.selW > 180 && first.selW <= first.viewport,
      "设置页有“用哪个浏览器打开面板”下拉：只列本机已装浏览器和系统默认，当前值选中；360 宽不横向溢出",
      JSON.stringify(first));
    const shotLight1 = await shot("browser-setting-360-light.png");

    // 2) 真点击选择 Firefox 并保存：发出 config_set browser=Firefox
    await evalJs(`(() => { const s = document.getElementById("cfgBrowser"); s.value = "Firefox"; s.dispatchEvent(new Event("change", {bubbles: true})); document.getElementById("cfgSaveBtn").click(); return true; })()`);
    await waitJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.some(x=>x.act==="config_set" && x.key==="browser" && x.value==="Firefox"))`, "保存浏览器设置");
    const saved = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.act==="config_set" && x.key==="browser"))`);
    check(saved.length === 1 && saved[0].value === "Firefox" && MOCK.config.browser === "Firefox",
      "点保存后把 browser=Firefox 存进配置", JSON.stringify(saved));

    // 3) 已设浏览器后来卸载：保留 Arc 选项并说明，不自动换别的；改成系统默认保存空值
    MOCK.config.browser = "Arc";
    MOCK.browsers = ["Safari", "Chrome", "Firefox", "Opera"];
    await evalJs(`(async () => { document.getElementById("dSettings").close(); await openSettings(); })()`);
    await waitJs(`document.getElementById("dSettings").open && !document.getElementById("cfgSaveBtn").disabled`, "卸载场景设置加载");
    const gone = await evalJs(`(() => {
      const s = document.getElementById("cfgBrowser"), h = document.getElementById("cfgBrowserHint");
      return {value: s.value, selectedText: s.options[s.selectedIndex] ? s.options[s.selectedIndex].textContent.trim() : "",
        hasArc: [...s.options].some(o => o.value === "Arc"), texts: [...s.options].map(o => o.textContent.trim()),
        hint: h.textContent, hintColor: getComputedStyle(h).color};
    })()`);
    check(gone.value === "Arc" && gone.hasArc && gone.selectedText.includes("Arc") && gone.selectedText.includes("未安装") &&
      gone.hint.includes("Arc") && gone.hint.includes("本机没有找到") && gone.hint.includes("可能已卸载") &&
      gone.hint.includes("不会自动改用别的浏览器") && !gone.texts.some(t => t.includes("Edge")),
      "已设浏览器后来卸载：下拉保留显示并说明不会自动改用别的，不假装已装", JSON.stringify(gone));
    MOCK.acts.length = 0;
    await evalJs(`(() => { const s = document.getElementById("cfgBrowser"); s.value = ""; s.dispatchEvent(new Event("change", {bubbles: true})); document.getElementById("cfgSaveBtn").click(); return true; })()`);
    await waitJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.some(x=>x.act==="config_set" && x.key==="browser" && x.value===""))`, "保存系统默认");
    check(MOCK.config.browser === "", "选择系统默认保存空值，恢复系统默认浏览器", JSON.stringify(MOCK.acts.filter(x=>x.key==="browser")));

    // 4) 深色 360 宽：保留已卸载说明，背景跟随深色，截图
    MOCK.config.browser = "Arc";
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await waitJs(`matchMedia('(prefers-color-scheme: dark)').matches`, "切深色");
    await evalJs(`(async () => { document.getElementById("dSettings").close(); await openSettings(); })()`);
    await waitJs(`document.getElementById("dSettings").open && !document.getElementById("cfgSaveBtn").disabled && document.getElementById("cfgBrowser").value === "Arc"`, "深色设置加载");
    const dark = await evalJs(`(() => {
      const dlg = document.getElementById("dSettings"), sel = document.getElementById("cfgBrowser"), hint = document.getElementById("cfgBrowserHint");
      const r = dlg.getBoundingClientRect(), ds = getComputedStyle(dlg), ss = getComputedStyle(sel);
      return {left: r.left, right: r.right, viewport: innerWidth,
        dlgScrollW: dlg.scrollWidth, dlgClientW: dlg.clientWidth,
        dlgBg: ds.backgroundColor, selBg: ss.backgroundColor, selColor: ss.color,
        hint: hint.textContent, hintColor: getComputedStyle(hint).color, shotHint: document.getElementById("cfgBrowserHint").getBoundingClientRect().width};
    })()`);
    const shotDark = await shot("browser-setting-360-dark.png");
    const isWhite = c => /^rgb\(255,\s*255,\s*255\)$/.test(c);
    check(dark.left >= -1 && dark.right <= dark.viewport + 1 && dark.dlgScrollW <= dark.dlgClientW + 1 &&
      !isWhite(dark.dlgBg) && !isWhite(dark.selBg) && dark.dlgBg !== first.dlgBg && dark.selBg !== first.selBg &&
      dark.hint.includes("可能已卸载") && dark.shotHint > 200 &&
      shotLight1 > 1000 && shotDark > 1000,
      "深色模式 360 宽：下拉/弹窗跟随深色，已卸载说明仍可见，浅色/深色截图已保存",
      JSON.stringify({dark, firstBg: {dlg: first.dlgBg, sel: first.selBg}, shotLight1, shotDark}));
    const errs = await evalJs(`window.__browserErrors || []`);
    check(errs.length === 0, "页面没有 JS 错误", JSON.stringify(errs));
  } finally {
    try { ws.close(); } catch (e) {}
    try { ch.proc.kill(); } catch (e) {}
    try { server.close(); } catch (e) {}
    try { fs.rmSync(TMP, {recursive: true, force: true}); } catch (e) {}
  }
  const passed = checks.filter(c => c.ok).length;
  console.log(`${passed}/${checks.length} 项通过`);
}
main().then(() => process.exit(process.exitCode || 0), e => { console.error(e.stack || e); process.exit(1); });
