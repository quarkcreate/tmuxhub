// 1.2.2 AskUserQuestion 问卷框真 Chrome 验收：
// 首页只出现一处（有待确认卡片就不再画大总管横幅；对话区不重复画按钮）；
// 问卷只写一句提示并给 ↑ ↓ ← → 回车 Esc 六个按键，按键发给对的会话，回车不先移动光标；
// 普通确认框照常能允许；360 宽 + 浅色/深色截图；假 API，不启动真 claude。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const Q_MULTI = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_question_multi.txt"), "utf8").trimEnd();
const Q_SINGLE = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_question.txt"), "utf8").trimEnd();
const TRUST = fs.readFileSync(path.join(ROOT, "tests", "sample_ask_claude_trust.txt"), "utf8").trimEnd();
const TIP = "这是问卷，请在下面的对话框里直接选";
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-122-ask-"));
const SHOTS = process.env.SHOT_DIR || path.join(SAFE_BASE, "ui-275");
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
const MOCK = {acts: [], pending: true, platform: "mac"};
function agentsFor(pr) {
  if (pr === "hq") return [baseAgent("boss", {
    boss: true, kind: "claude", provider: "claude", model: "haiku", cwd: "/mock/hq",
    st: "ask", status_label: "等你确认", ask_choice: "question", ask_text: Q_MULTI, ask_sig: "sig-hq-question"})];
  return [
    baseAgent("worker", {cwd: "/mock/p1", st: "ask", status_label: "等你确认", ask_choice: "question",
      ask_text: Q_SINGLE, ask_sig: "sig-p1-question"}),
    baseAgent("perm", {cwd: "/mock/p1", st: "ask", status_label: "等你确认", ask_choice: "ok",
      ask_text: TRUST, ask_sig: "sig-p1-perm"}),
    baseAgent("idle", {cwd: "/mock/p1"}),
  ];
}
function pendingItems() {
  if (!MOCK.pending) return [];
  const a = agentsFor("hq")[0];
  return [{project: "hq", name: "boss", kind: "claude", label: "", ask_text: a.ask_text,
    ask_choice: "question", ask_sig: a.ask_sig, ask_raw_sig: "", action: "question", reason: TIP, risk: "medium"}];
}
function screenFor(name) {
  if (name === "boss") return Q_MULTI;
  if (name === "worker") return Q_SINGLE;
  if (name === "perm") return TRUST;
  return "idle\n❯ ";
}
function projectRows() {
  return [{name: "p1", title: "项目一", status: "active", boss: "", workdir: "/mock/p1", quota: 0}];
}
function sidebarRow(p, cur) {
  const ags = agentsFor(p.name);
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 1, quota: 0,
    statuses: ags.map(a => a.st), agents: ags,
    names: ags.map(a => ({name: a.name, label: a.label || ""})),
    boss: p.boss || "", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"};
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
    return send({multi: true, project: "hq", projects: projectRows(), version: "1.2.2", backup_ok: true, backup_dir: "",
      platform: MOCK.platform, tmux_session: "hub-hq", storage_warning: "", config: {},
      chief: {paused: false, boss: "boss", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    const hqAgents = agentsFor("hq");
    return send({multi: true, project: cur, deliverd: true, platform: MOCK.platform, tmux_session: "hub-" + cur,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 1, statuses: ["ask"], agents: hqAgents,
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "ask", boss_status_label: "等你确认"},
      projects: projectRows().map(p => sidebarRow(p, cur)), archived: [],
      chief: {paused: false, boss: "boss", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || (q.get("name") === "boss" ? "hq" : "p1");
    const who = pr === "hq" ? "hq" : "p1";
    return send({project: who, platform: MOCK.platform, tmux_session: "hub-" + who, agents: agentsFor(who),
      tasks: [], log: [], running: true, deliverd: true, multi: true, version: "1.2.2",
      iterm_hint: {available: true, session: true, attached: true, show: false},
      storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
      watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "boss", running: false}});
  }
  if (u.pathname === "/api/screen") return send({text: screenFor(q.get("name") || ""), suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有找到该会话的 transcript", started: false});
  if (u.pathname === "/api/pending") return send({items: pendingItems()});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({recommend: "claude", items: []});
  if (u.pathname === "/api/config") return send({config: {
    tmp_dir: "/mock/tmp", backup_dir: "/mock/backup", backup_interval_min: 7, notify: false,
    notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: false, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, version: "1.2.2", backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/ask_full" || u.pathname === "/api/raw_ask") return send({ok: false, reason: "不支持"});
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "approve") return send({ok: true, msg: `已代为确认 ${d.name}`});
      const labels = {up: "已按 ↑", down: "已按 ↓", left: "已按 ←", right: "已按 →", enter: "已按回车", esc: "已按 Esc"};
      if (d.act === "key") return send({ok: true, msg: labels[d.key] || "已发送按键"});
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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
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
      try { dbg = await evalJs(`({hash: location.hash, body: document.body ? document.body.innerText.slice(0, 500) : "", errs: window.__browserErrors || []})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " [" + JSON.stringify(dbg) + "]");
    };
    const clickKey = async (scopeExpr, key) => {
      await evalJs(`(() => { const root = ${scopeExpr}; const b = root && root.querySelector('.askqkey[data-qkey="${key}"]'); if (!b) return false; b.click(); return true; })()`);
      await sleep(120);
    };
    await cmd("Page.navigate", {url});
    await waitJs("typeof HOME_VIEW !== 'undefined' && HOME_VIEW === true && document.querySelectorAll('#pendingBox .pendcard[data-question=\"1\"]').length === 1", "首页问卷待确认卡片");
    await waitJs("!!document.querySelector('#hqScreen') && document.getElementById('hqScreen').textContent.includes('Which fruit')", "大总管原始屏幕");

    // 1) 首页：有待确认卡片就不再显示大总管横幅；对话区不画按钮；同一框只出现一处
    const home = await evalJs(`(() => {
      const card = document.querySelector('#pendingBox .pendcard[data-question="1"]');
      const b = document.getElementById('hqBanner');
      const scr = document.getElementById('hqScreen');
      const tips = [...card.querySelectorAll('.askqtip')].map(x => x.textContent);
      return {tipTexts: tips, keys: [...card.querySelectorAll('.askqkey')].map(x => x.textContent),
        cardText: card.innerText, bannerText: b.innerText, bannerKeys: b.querySelectorAll('.askqkey').length,
        bannerHtml: b.innerHTML, screenButtons: scr.querySelectorAll('button').length,
        screenKeys: scr.querySelectorAll('.askqkey').length, screenText: scr.textContent.includes('Which fruit'),
        allowButtons: card.querySelectorAll('[data-act="approve"], .askrawallow').length};
    })()`);
    check(home.tipTexts.length === 1 && home.tipTexts[0] === TIP &&
      home.keys.length === 6 && home.keys.join(",") === "↑,↓,←,→,回车,Esc" &&
      home.cardText.includes(TIP) && !home.cardText.includes("认不出") &&
      home.allowButtons === 0 &&
      home.bannerText.trim() === "" && home.bannerKeys === 0 && home.bannerHtml.trim() === "" &&
      home.screenButtons === 0 && home.screenKeys === 0 && home.screenText === true,
      "首页只出现一处：有待确认卡片就不显示大总管横幅、对话区不重复画按钮；问卷只有提示句和 6 个按键、不给允许",
      JSON.stringify(home));

    // 2) 点击首页问卷 6 个按键：发给 boss，回车就是回车，不夹带 approve/方向键
    MOCK.acts.length = 0;
    const keyMap = {up: "↑", down: "↓", left: "←", right: "→", enter: "回车", esc: "Esc"};
    for (const [key, label] of Object.entries(keyMap)) {
      const ok = await evalJs(`(() => { const b = document.querySelector('#pendingBox .pendcard[data-question="1"] .askqkey[data-qkey="${key}"]'); if (!b || b.textContent.trim() !== "${label}") return false; b.click(); return true; })()`);
      check(ok, `首页问卷按键 ${label} 存在`, "");
      await sleep(100);
    }
    const homeActs = MOCK.acts.filter(a => a && a.act !== "none");
    check(homeActs.length === 6 && homeActs.every(a => a.act === "key" && a.project === "hq" && a.name === "boss") &&
      homeActs.map(a => a.key).join(",") === "up,down,left,right,enter,esc" &&
      !homeActs.some(a => a.act === "approve"),
      "首页问卷 6 个按键都发给对的会话 boss，回车不先移动光标", JSON.stringify(homeActs));
    const stillHome = await evalJs("HOME_VIEW === true && !location.hash.startsWith('#/p/')");
    check(stillHome, "点问卷按键不误跳进会话", "");

    // 3) 没有待确认卡片时：大总管横幅顶上，同样只有提示句和 6 个按键
    MOCK.pending = false;
    await evalJs("loadPending(); true");
    await waitJs("document.getElementById('pendingBox').innerText.trim() === '' && document.querySelectorAll('#hqBanner .askqkey').length === 6", "无待确认时大总管横幅");
    const fallback = await evalJs(`(() => { const b = document.getElementById('hqBanner');
      return {text: b.innerText, tip: b.querySelectorAll('.askqtip').length, keys: b.querySelectorAll('.askqkey').length,
        deny: [...b.querySelectorAll('button')].filter(x => x.classList.contains('askqkey') === false).length,
        allow: b.querySelectorAll('[data-act="approve"], .askrawallow').length}; })()`);
    check(fallback.tip === 1 && fallback.text.includes(TIP) && fallback.keys === 6 && fallback.deny === 0 && fallback.allow === 0,
      "没有待确认卡片时大总管横幅只写提示句 + 6 个按键", JSON.stringify(fallback));
    MOCK.acts.length = 0;
    await clickKey("document.getElementById('hqBanner')", "left");
    check(MOCK.acts.length === 1 && MOCK.acts[0].act === "key" && MOCK.acts[0].project === "hq" && MOCK.acts[0].name === "boss" && MOCK.acts[0].key === "left",
      "大总管横幅的按键也发给 boss", JSON.stringify(MOCK.acts));
    MOCK.pending = true;
    await evalJs("loadPending(); true");
    await waitJs("!!document.querySelector('#pendingBox .pendcard[data-question=\"1\"]') && document.getElementById('hqBanner').innerHTML.trim() === ''", "恢复待确认卡片后横幅隐藏");
    // 按 ↑↓ 后两处刷新有先后，指纹短暂不同：仍只能有一处
    const drift = await evalJs(`(() => { const it = window._pendingItems.find(x => x.ask_choice === "question");
      const keep = it.ask_sig; it.ask_sig = "sig-old-cursor"; renderHqBanner();
      const n = document.querySelectorAll('#hqBanner .askqkey').length; it.ask_sig = keep; renderHqBanner(); return n; })()`);
    check(drift === 0, "问卷光标移动后指纹不同，横幅也不会又冒出来", String(drift));

    // 4) 键盘：问卷支持左右键，回车也只发回车；普通确认框不支持左右键
    MOCK.acts.length = 0;
    await evalJs(`(() => { if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
      document.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', code: 'ArrowRight', bubbles: true, cancelable: true}));
      document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', bubbles: true, cancelable: true})); return true; })()`);
    await sleep(180);
    check(MOCK.acts.length === 2 && MOCK.acts[0].key === "right" && MOCK.acts[1].key === "enter" &&
      MOCK.acts.every(a => a.act === "key" && a.name === "boss" && a.project === "hq"),
      "键盘 → 和回车原样发给问卷会话，不改变选择/不代批", JSON.stringify(MOCK.acts));

    // 5) 项目页：同样只有一处问卷提示 + 6 个按键；按键发给对的会话；普通确认框照常能允许
    await evalJs("location.hash = '#/p/p1'; true");
    await waitJs("typeof HOME_VIEW !== 'undefined' && HOME_VIEW === false && CUR_PROJECT === 'p1' && S.project === 'p1' && sel === 'worker'", "进入 p1 worker");
    await waitJs("document.querySelectorAll('#banner .askqkey').length === 6 && document.getElementById('banner').innerText.includes('这是问卷') && document.getElementById('screen').textContent.includes('Which fruit')", "项目页问卷横幅和屏幕");
    const projQ = await evalJs(`(() => { const b = document.getElementById('banner'), s = document.getElementById('screen');
      return {tip: b.querySelectorAll('.askqtip').length, text: b.innerText, keys: [...b.querySelectorAll('.askqkey')].map(x => x.textContent),
        allow: b.querySelectorAll('[data-act="approve"], .askrawallow').length,
        screenKeys: s.querySelectorAll('.askqkey, button').length, screenText: s.textContent.includes('Which fruit'),
        keysBarOpen: getComputedStyle(document.getElementById('keysMore')).display !== 'none'}; })()`);
    check(projQ.tip === 1 && projQ.text.includes(TIP) && projQ.keys.join(",") === "↑,↓,←,→,回车,Esc" &&
      projQ.allow === 0 && projQ.screenKeys === 0 && projQ.screenText === true && projQ.keysBarOpen === false,
      "项目页问卷横幅只有提示句 + 6 个按键，不给允许，对话区不重复画按钮（按键栏也不重复弹开）", JSON.stringify(projQ));
    MOCK.acts.length = 0;
    await clickKey("document.getElementById('banner')", "down");
    await clickKey("document.getElementById('banner')", "right");
    await clickKey("document.getElementById('banner')", "enter");
    check(MOCK.acts.length === 3 && MOCK.acts.map(a => a.key).join(",") === "down,right,enter" &&
      MOCK.acts.every(a => a.act === "key" && a.project === "p1" && a.name === "worker"),
      "项目页问卷按键发给 p1/worker，回车不夹带别的按键", JSON.stringify(MOCK.acts));

    // 普通确认框照常可以允许
    await evalJs("pick('perm'); true");
    await waitJs("sel === 'perm' && !!document.querySelector('#banner button[data-act=\"approve\"]') && !document.querySelector('#banner .askqkey')", "普通确认框允许按钮");
    MOCK.acts.length = 0;
    await evalJs("document.querySelector('#banner button[data-act=\"approve\"]').click(); true");
    await waitJs("document.getElementById('toast').textContent.includes('已代为确认 perm')", "普通确认框允许");
    check(MOCK.acts.length === 1 && MOCK.acts[0].act === "approve" && MOCK.acts[0].project === "p1" && MOCK.acts[0].name === "perm",
      "真正的权限确认框照旧能用允许按钮允许", JSON.stringify(MOCK.acts));

    // 6) 360 宽 + 浅色/深色截图（首页问卷待确认卡片、项目页问卷横幅）
    await evalJs("location.hash = '#/'; true");
    await waitJs("HOME_VIEW === true && !!document.querySelector('#pendingBox .pendcard[data-question=\"1\"] .askqkey')", "回首页截图");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 360, height: 800, deviceScaleFactor: 1, mobile: false});
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "light"}]});
    await evalJs("(() => { const t = document.getElementById('toast'); if (t) { t.textContent = ''; t.style.display = 'none'; } return true; })()");
    await sleep(250);
    const fitLight = await evalJs(`(() => { const btns = [...document.querySelectorAll('#pendingBox .pendcard[data-question="1"] .askqkey')];
      const card = document.querySelector('#pendingBox .pendcard[data-question="1"]');
      const cr = card.getBoundingClientRect();
      return {w: innerWidth, n: btns.length, all: btns.every(b => { const r = b.getBoundingClientRect(); return r.left >= -1 && r.right <= innerWidth + 1; }),
        cardInside: cr.left >= -1 && cr.right <= innerWidth + 1,
        bg: getComputedStyle(document.body).backgroundColor, tip: card.querySelector('.askqtip').textContent}; })()`);
    check(fitLight.w === 360 && fitLight.n === 6 && fitLight.all && fitLight.cardInside && fitLight.tip === TIP,
      "360 宽首页问卷卡片和 6 个按键都在屏幕内", JSON.stringify(fitLight));
    await shot("question-home-360-light.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await sleep(250);
    const darkBg = await evalJs("getComputedStyle(document.body).backgroundColor");
    await shot("question-home-360-dark.png");
    check(darkBg !== fitLight.bg, "深色模式背景切换", JSON.stringify({light: fitLight.bg, dark: darkBg}));

    await evalJs("location.hash = '#/p/p1'; true");
    await waitJs("HOME_VIEW === false && CUR_PROJECT === 'p1' && sel === 'worker' && document.querySelectorAll('#banner .askqkey').length === 6", "项目页 360 截图");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "light"}]});
    await sleep(220);
    const fitP = await evalJs(`(() => { const btns = [...document.querySelectorAll('#banner .askqkey')];
      const br = document.getElementById('banner').getBoundingClientRect();
      return {w: innerWidth, n: btns.length, bannerW: br.width, bannerVisible: br.width > 20 && br.height > 20,
        all: btns.every(b => { const r = b.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.left >= -1 && r.right <= innerWidth + 1; }),
        tip: document.querySelector('#banner .askqtip').textContent}; })()`);
    check(fitP.w === 360 && fitP.n === 6 && fitP.bannerVisible && fitP.all && fitP.tip === TIP,
      "360 宽项目页问卷横幅和按键都在屏幕内", JSON.stringify(fitP));
    await evalJs("(() => { const t = document.getElementById('toast'); if (t) { t.textContent = ''; t.style.display = 'none'; } return true; })()");
    await shot("question-project-360-light.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await sleep(220);
    await shot("question-project-360-dark.png");

    const errors = await evalJs("window.__browserErrors || []");
    check(!errors.length, "浏览器无脚本异常", JSON.stringify(errors));
    for (const f of ["question-home-360-light.png", "question-home-360-dark.png",
                     "question-project-360-light.png", "question-project-360-dark.png"]) {
      check(fs.existsSync(path.join(SHOTS, f)), "截图已保存 " + f, SHOTS);
    }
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
