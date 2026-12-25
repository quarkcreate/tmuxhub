// 大总管界面第二批验收（真浏览器 + 后端真实返回格式）：
// 1 新手向导只建一个项目+总管（project_new，项目名/工作目录/厂商/模型，工作目录默认跟着名字变、改过不覆盖）
// 2 厂商只列能用的；一个都没有引导去快速接入，接好回来已填内容还在（Key 保存失败停下、原处原因、不清空、不显示 Key）
// 3 老用户已有项目不自动弹向导；只有“除 hq 外没有任何项目”才弹
// 4 提示卡：多项目+大总管暂停时出现一次，打开大总管/暂不（暂不进后端，刷新/换浏览器不再出现）
// 5 C3 新建会话选到没配 Key 的厂商不再就地填 Key，改为说明+去快速接入；回来名字/目录/模型都在；关弹窗重开不串旧内容
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-wizard-"));
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

const BASE_PROVIDERS = (() => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, "providers.json"), "utf8"));
  return Object.entries(cfg).filter(([, p]) => p && typeof p === "object" && p.kind)
    .map(([, p]) => Object.assign({}, p, {has_key: !p.needs_key}));
})();
const CODEX_IDS = (BASE_PROVIDERS.find(p => p.id === "codex") || {}).models || [];

const hqRow = () => ({name: "hq", title: "大总管", status: "active", boss: "boss", agents: 1, online: 1,
  tasks: {"进行中": 0, "受阻": 0, "待验收": 0, "完成": 0}, quota: 0, last: "", workdir: "/mock/hq"});
const projRow = (name, extra = {}) => Object.assign({name, title: name, status: "active", boss: "boss", agents: 1, online: 1,
  tasks: {"进行中": 0, "受阻": 0, "待验收": 0, "完成": 0}, quota: 0, last: "", workdir: "/mock/" + name}, extra);

const MOCK = {
  projects: [hqRow()],
  chief: {paused: true, boss: "boss", label: "", running: false, default_paused: true, manual_paused: false},
  chiefHint: {show: false, dismissed: false},
  keyed: {},
  q: {claude: true, codex: true},
  lastKey: "",
  upCount: {},
  upFail: {},
  dismissFail: false,
  acts: [],
};

function agent(name, extra) {
  return Object.assign({
    name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/mock/" + name, session: "s1",
    st: "idle", status_label: "空闲，等你派活", ask_text: "", boss: false, pending: "", summary_resumed: false,
    helper: false, model_error: "", queued: 0, switch_unconfirmed: false, switch_suspect: "", stopped: false,
    quota_recovering: false, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
  }, extra || {});
}
function stateFor(pr) {
  let agents = [];
  if (pr === "hq") agents = [agent("boss", {boss: true, st: MOCK.chief.paused ? "off" : "idle", stopped: !!MOCK.chief.paused})];
  else if (pr === "p1") agents = [agent("worker", {boss: true})];
  else if ((MOCK.projects || []).some(p => p.name === pr)) agents = [agent("boss", {boss: true})];
  return {project: pr, agents, tasks: [], log: [], running: true, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: MOCK.chief, chief_hint: MOCK.chiefHint, user_unread: 0};
}
function sidebarRow(p) {
  const isHq = p.name === "hq";
  return {name: p.name, title: p.title || p.name, workdir: p.workdir || "",
    pending: 0, deliverd: true, statuses: isHq && MOCK.chief.paused ? ["off"] : ["idle"],
    agents: [], boss: p.boss || "", boss_label: "", boss_stopped: isHq ? !!MOCK.chief.paused : false,
    boss_running: isHq ? !MOCK.chief.paused : !!p.boss, boss_status: isHq && MOCK.chief.paused ? "off" : "idle",
    boss_status_label: isHq && MOCK.chief.paused ? "已退出" : "空闲", online: p.online || 0, agents_count: p.agents || 0,
    quota: 0, quota_sessions: [], tasks: {}, last: "", backup_fail: false};
}
function providersPayload() {
  return BASE_PROVIDERS.map(p => Object.assign({}, p, {has_key: p.needs_key ? !!MOCK.keyed[p.id] : true}));
}
function quickPayload() {
  return {recommend: "claude", items: [
    {id: "claude", name: "Claude", kind: "account", installed: true, logged_in: !!MOCK.q.claude, has_key: false,
      available: !!MOCK.q.claude, note: MOCK.q.claude ? "已登录，可直接用" : "已安装，点登录"},
    {id: "codex", name: "Codex", kind: "account", installed: true, logged_in: !!MOCK.q.codex, has_key: false,
      available: !!MOCK.q.codex, note: MOCK.q.codex ? "已登录，可直接用" : "已安装，点登录"},
    {id: "agy", name: "agy", kind: "account", installed: true, logged_in: false, has_key: false, available: false, note: "已安装，点登录"},
    {id: "ollama", name: "Ollama", kind: "account", installed: true, logged_in: false, has_key: false, available: false, note: "没检测到本地 ollama"},
    {id: "deepseek", name: "DeepSeek", kind: "api", has_key: !!MOCK.keyed.deepseek, available: !!MOCK.keyed.deepseek,
      note: MOCK.keyed.deepseek ? "已配置 key" : "粘贴 API Key 接入"},
  ]};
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
    return send({multi: true, project: "hq", projects: MOCK.projects, backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: MOCK.chief, chief_hint: MOCK.chiefHint, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    const hq = (MOCK.projects || []).find(p => p.name === "hq");
    return send({multi: true, project: cur, deliverd: true, hq: hq ? sidebarRow(hq) : null,
      projects: (MOCK.projects || []).filter(p => p.name !== "hq").map(sidebarRow),
      archived: [], chief: MOCK.chief, chief_hint: MOCK.chiefHint, user_unread: 0});
  }
  if (u.pathname === "/api/state") return send(stateFor(q.get("project") || "hq"));
  if (u.pathname === "/api/screen") return send({text: "RAW-" + (q.get("name") || ""), suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有会话记录"});
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
  if (u.pathname === "/api/providers") return send(providersPayload());
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send(quickPayload());
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/config") return send({config: {tmp_dir: "/tmp/hub-tmp"}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "setkey") {
        const k = String(d.key || "");
        if (/bad/.test(k)) return send({ok: true, msg: "保存失败：钥匙串拒绝 " + k});  // 真实后端：HTTP 200 + ok:true + 失败文字
        MOCK.keyed[d.id] = true; MOCK.lastKey = k;
        return send({ok: true, msg: "已保存 " + d.id + " 的 key 到钥匙串"});
      }
      if (d.act === "ptest") return send({ok: true, msg: /okkey/.test(MOCK.lastKey) ? "连接正常" : ("测试连接失败：密钥 " + MOCK.lastKey + " 无效")});
      if (d.act === "project_new" && d.name === "slowproj" && !d._late) {  // 建得慢：等测试放行
        MOCK.release = () => send({ok: true, msg: "已登记 boss（claude / opus）。hub up boss 启动\n项目 slowproj 已创建：/r/slowproj"});
        return;
      }
      if (d.act === "project_new") {
        const nm = String(d.name || "");
        if ((MOCK.projects || []).some(p => p.name === nm)) return send({ok: true, msg: "项目 " + nm + " 已存在"});
        if (MOCK.partial && MOCK.partial[nm]) return send({ok: true, msg: MOCK.partial[nm]});
        MOCK.projects.push(Object.assign(projRow(nm), {workdir: d.workdir || "", boss: "boss"}));
        return send({ok: true, msg: "已登记 boss（" + (d.boss_provider || "claude") + " / " + (d.boss_model || "默认") +
          "）。hub up boss 启动\n项目 " + nm + " 已创建：/mock/projects/" + nm + "（工作目录 " + d.workdir + "）"});
      }
      if (d.act === "up") {
        const nm = String(d.project || "");
        MOCK.upCount[nm] = (MOCK.upCount[nm] || 0) + 1;
        if (MOCK.upFail[nm] && MOCK.upCount[nm] === 1) return send({ok: true, msg: MOCK.upFail[nm]});
        return send({ok: true, msg: "boss: 新建会话"});
      }
      if (d.act === "chief_resume") {
        MOCK.chief = Object.assign({}, MOCK.chief, {paused: false, running: true});
        if (MOCK.chiefHint && MOCK.chiefHint.show) MOCK.chiefHint = {show: false, dismissed: MOCK.chiefHint.dismissed};
        return send({ok: true, msg: "已开启大总管"});
      }
      if (d.act === "chief_pause") {
        MOCK.chief = Object.assign({}, MOCK.chief, {paused: true, running: false});
        return send({ok: true, msg: "已暂停大总管"});
      }
      if (d.act === "chief_hint_dismiss") {
        if (MOCK.dismissFail) return send({ok: true, msg: "出错：模拟保存失败"});  // 真实后端也可能 200 + ok:true + 失败文字
        MOCK.chiefHint = {show: false, dismissed: true};
        return send({ok: true, msg: "已暂不提示"});
      }
      if (d.act === "add") return send({ok: true, msg: "已登记 " + d.name + "（" + (d.provider || "claude") + "）。"});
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
  const BASE = `http://127.0.0.1:${server.address().port}`;
  const url = BASE + "/#token=testtoken";
  const ch = await chrome();
  const {ws, cmd, evalJs} = await cdp(ch.port);
  try {
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    const waitJs = async (expr, desc, ms = 8000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(100);
      }
      let dbg = null;
      try { dbg = await evalJs(`({hash: location.hash, errs: window.__browserErrors || [], wiz: (() => { const d = document.getElementById("dWizard"); return d ? d.open : null; })(),
        provWrap: document.getElementById("wizProvWrap") && document.getElementById("wizProvWrap").style.display,
        noProv: document.getElementById("wizNoProv") && document.getElementById("wizNoProv").style.display,
        meta: (typeof META !== "undefined" && META) ? (META.projects || []).map(p => p.name) : null,
        provOpts: [...document.getElementById("wizProv").options].map(o => o.value),
        usable: (typeof usableProviders === "function") ? usableProviders().map(p => p.id) : "none",
        qmap: (typeof QMAP !== "undefined") ? Object.fromEntries(Object.entries(QMAP || {}).map(([k, v]) => [k, [v.available, v.logged_in, v.has_key]])) : "none",
        wauto: (typeof wizardAuto !== "undefined") ? wizardAuto : "none",
        pv: (typeof P !== "undefined" && P) ? P.map(p => [p.id, p.has_key, p.needs_key]) : null})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " [" + JSON.stringify({page: dbg, nodeQ: MOCK.q, nodeKeyed: MOCK.keyed, nodeProj: MOCK.projects.map(p => p.name)}) + "]");
    };
    let navN = 0;
    const nav = async () => {
      await cmd("Page.navigate", {url: BASE + "/?r=" + (++navN) + "#token=testtoken"});  // 每次换新 query，保证真正重新加载
    };

    // ===== A. 全新安装（只有 hq）：自动弹向导；向导只建一个项目+总管 =====
    await nav();
    await waitJs(`document.getElementById("dWizard") && document.getElementById("dWizard").open &&
      (document.getElementById("wizProv").value || document.getElementById("wizProvWrap").style.display === "none")`, "全新安装自动弹向导");
    const a1 = await evalJs(`({
      open: document.getElementById("dWizard").open,
      fields: ["wizName", "wizWorkdir", "wizProv", "wizModelSel"].every(id => !!document.getElementById(id)),
      noTeam: !document.getElementById("teamSel") && !document.getElementById("members") && !document.getElementById("envList"),
      projectTeamKept: !!document.getElementById("pTeam") && !!document.getElementById("pTeam").closest("#dProject"),
      text: document.getElementById("dWizard").innerText,
      provOpts: [...document.getElementById("wizProv").options].map(o => o.value),
      workdirInit: document.getElementById("wizWorkdir").value,
      labels: [...document.querySelectorAll("#dWizard label")].map(l => l.textContent.trim()),
    })`);
    check(a1.open && a1.fields && a1.noTeam && a1.projectTeamKept &&
      a1.text.includes("大总管 = 替你盯所有项目的助理") && !a1.text.includes("团队模板") && !a1.text.includes("环境检查") &&
      a1.provOpts.join(",") === "claude,codex" && a1.workdirInit === "~/hub-projects/" &&
      a1.labels.join("|") === "项目名（英文/拼音，不要空格）|工作目录（项目文件放这里；不存在会自动创建）|总管模型厂商|模型",
      "全新安装（除 hq 外没有项目）自动弹向导；只填项目名/工作目录/厂商/模型，没有团队模板和环境检查；厂商只列能用的（claude/codex，不列没配 Key 的 deepseek 和没登录的 agy）",
      JSON.stringify(a1));

    const a2 = await evalJs(`(async () => {
      const wn = document.getElementById("wizName"), wd = document.getElementById("wizWorkdir");
      const setN = v => { wn.value = v; wn.dispatchEvent(new Event("input")); };
      setN("alpha"); const w1 = wd.value;
      setN("beta"); const w2 = wd.value;
      wd.value = "/Users/me/my dir"; wd.dispatchEvent(new Event("input"));
      setN("gamma"); const w3 = wd.value;
      setN("");
      const before = (await (await fetch("/api/_acts")).json()).length;
      await startWizard();
      const acts = (await (await fetch("/api/_acts")).json()).slice(before);
      const empty = {open: document.getElementById("dWizard").open, err: document.getElementById("wizNameErr").textContent,
        sent: acts.length, wd: wd.value};
      setN("gamma");
      const sel = document.getElementById("wizProv"), ms = document.getElementById("wizModelSel"), mi = document.getElementById("wizModel");
      const os = s => [...s.options].map(o => [o.value, o.textContent]);
      const claudeOpts = os(ms);
      sel.value = "codex"; sel.dispatchEvent(new Event("change"));
      const codexOpts = os(ms).map(o => o[0]); const codexVal = ms.value;
      sel.value = "claude"; sel.dispatchEvent(new Event("change"));
      ms.value = "__manual__"; ms.dispatchEvent(new Event("change"));
      const manVis = mi.style.display; mi.value = "wiz-final";
      return {w1, w2, w3, empty, claudeOpts, codexOpts, codexVal, manVis, finalModel: modelSelectValue("wizModelSel", "wizModel")};
    })()`);
    check(a2.w1 === "~/hub-projects/alpha" && a2.w2 === "~/hub-projects/beta" && a2.w3 === "/Users/me/my dir" &&
      a2.empty.open && a2.empty.err === "请填项目名" && a2.empty.sent === 0 &&
      a2.claudeOpts[0][0] === "" && a2.claudeOpts[0][1] === "默认（opus）" &&
      a2.claudeOpts[a2.claudeOpts.length - 1][0] === "__manual__" && a2.claudeOpts[a2.claudeOpts.length - 1][1] === "手动填写…" &&
      CODEX_IDS.length >= 9 && CODEX_IDS.every(id => a2.codexOpts.includes(id)) && a2.codexVal === "" &&
      a2.manVis !== "none" && a2.finalModel === "wiz-final",
      "向导工作目录默认 ~/hub-projects/<项目名> 跟着项目名变、用户改过不再覆盖；空项目名原处报错不发请求；模型是真下拉（默认/手动/切换厂商清旧值、codex 列全）",
      JSON.stringify({a2, CODEX_IDS}));

    const beforeA3 = MOCK.acts.length;
    await evalJs(`(async () => { await startWizard(); return true; })()`);
    await waitJs(`!document.getElementById("dWizard").open && HOME_VIEW && document.getElementById("chiefTo") && document.getElementById("chiefTo").value === "gamma"`, "向导完成后首页发给新项目总管");
    const a3 = await evalJs(`(async () => {
      const before = (await (await fetch("/api/_acts")).json()).length;
      const inp = document.getElementById("hqInput"); inp.value = "hello gamma";
      await hqSend();
      const sent = (await (await fetch("/api/_acts")).json()).slice(before);
      return {toast: document.getElementById("toast").textContent, send: sent[sent.length - 1],
        pausedBar: document.getElementById("chiefPausedBar").style.display,
        cardHidden: getComputedStyle(document.getElementById("chiefHintCard")).display,
        stored: localStorage.getItem("hubChiefToProject"),
        hasProject: !!document.querySelector('#sbProjects [data-project="gamma"]')};
    })()`);
    const actsA3 = MOCK.acts.slice(beforeA3);
    const pn = actsA3.find(a => a.act === "project_new") || {};
    const upA3 = actsA3.find(a => a.act === "up") || {};
    check(pn.name === "gamma" && pn.workdir === "/Users/me/my dir" && pn.mkdir === true &&
      pn.boss_provider === "claude" && pn.boss_model === "wiz-final" &&
      !("team" in pn) && !("team_members" in pn) && !("title" in pn) && !("goal" in pn) &&
      upA3.project === "gamma" &&
      a3.hasProject && a3.pausedBar !== "none" && a3.stored === "gamma" &&
      a3.send && a3.send.act === "send" && a3.send.project === "gamma" && a3.send.name === "boss" && a3.send.text === "hello gamma" &&
      a3.toast === "已送达",
      "向导只走 project_new 建一个项目+总管（项目名/工作目录/厂商/模型，不带团队模板），再启动总管；完成后回首页“发给”选中新项目总管，可直接发消息",
      JSON.stringify({pn, upA3, a3}));

    // ===== B. 老用户已有项目（哪怕当前项目没会话）不自动弹向导 =====
    MOCK.projects = [hqRow(), projRow("p1", {agents: 0, online: 0, boss: ""})];
    MOCK.chiefHint = {show: false, dismissed: false};
    await nav();
    await waitJs(`META && Array.isArray(META.projects) && META.projects.length === 2 && document.querySelector('#sbProjects [data-project="p1"]')`, "老用户首页");
    const b1 = await evalJs(`(async () => {
      location.hash = "#/p/p1";
      await new Promise(r => setTimeout(r, 50));
      await refresh();
      await refreshHome();
      return {open: document.getElementById("dWizard").open, projects: (META.projects || []).map(p => p.name)};
    })()`);
    check(!b1.open && b1.projects.join(",") === "hq,p1",
      "老用户已有项目时（哪怕这个项目里没有会话）不自动弹向导", JSON.stringify(b1));

    // ===== C. 提示卡：多项目 + 大总管暂停时出现；暂不记后端；打开大总管 =====
    MOCK.projects = [hqRow(), projRow("p1"), projRow("p2")];
    MOCK.chief = {paused: true, boss: "boss", label: "", running: false, default_paused: true, manual_paused: false};
    MOCK.chiefHint = {show: true, dismissed: false};
    MOCK.dismissFail = false;
    await nav();
    await waitJs(`document.getElementById("chiefHintCard") && document.getElementById("chiefHintCard").style.display === "block" &&
      document.querySelector('#sbProjects [data-project="p2"]')`, "提示卡出现");
    const c1 = await evalJs(`(() => {
      const card = document.getElementById("chiefHintCard");
      return {text: card.innerText, btns: [...card.querySelectorAll("button")].map(b => b.textContent.trim()),
        wizardOpen: document.getElementById("dWizard").open};
    })()`);
    check(c1.text.includes("你有多个项目了，可以打开大总管，帮你盯进度、汇总、做发版把关（会多用一些额度）") &&
      c1.btns.join(",") === "打开大总管,暂不" && !c1.wizardOpen,
      "多项目且大总管暂停时首页出现提示卡（指定文案+“打开大总管”“暂不”），不弹向导", JSON.stringify(c1));

    MOCK.chiefHint.show = false;
    const c2 = await evalJs(`(async () => { await refreshHome(); return getComputedStyle(document.getElementById("chiefHintCard")).display; })()`);
    MOCK.chiefHint.show = true;
    const c3 = await evalJs(`(async () => { await refreshHome(); return getComputedStyle(document.getElementById("chiefHintCard")).display; })()`);
    check(c2 === "none" && c3 === "block", "提示卡只在后端 chief_hint.show 为真时显示（只有一个项目时不出现）", JSON.stringify({c2, c3}));

    MOCK.dismissFail = true;
    await evalJs(`(async () => { await dismissChiefHint(); return true; })()`);
    const c4 = await evalJs(`({display: getComputedStyle(document.getElementById("chiefHintCard")).display,
      err: document.getElementById("chiefHintErr").textContent, toast: document.getElementById("toast").textContent})`);
    MOCK.dismissFail = false;
    await evalJs(`(async () => { await dismissChiefHint(); return true; })()`);
    const c5 = await evalJs(`({display: getComputedStyle(document.getElementById("chiefHintCard")).display,
      err: document.getElementById("chiefHintErr").textContent, toast: document.getElementById("toast").textContent})`);
    const lastDismiss = MOCK.acts.filter(a => a.act === "chief_hint_dismiss");
    check(c4.display === "block" && c4.err.includes("模拟保存失败") &&
      c5.display === "none" && c5.err === "" && c5.toast.includes("已暂不提示") &&
      lastDismiss.length === 2 && MOCK.chiefHint.dismissed === true && MOCK.chiefHint.show === false,
      "提示卡“暂不”：失败在原处显示原因且不消失；成功后卡片消失并调 chief_hint_dismiss 记到后端",
      JSON.stringify({c4, c5, hint: MOCK.chiefHint, n: lastDismiss.length}));

    // 换浏览器（清 localStorage 再重新加载）也不再出现：后端 dismissed=true
    await evalJs(`localStorage.clear(); true`);
    await nav();
    await waitJs(`META && Array.isArray(META.projects) && META.projects.length === 3 && document.querySelector('#sbProjects [data-project="p2"]')`, "重新加载首页");
    const c6 = await evalJs(`(async () => { await refreshHome(); return {display: getComputedStyle(document.getElementById("chiefHintCard")).display, open: document.getElementById("dWizard").open}; })()`);
    check(c6.display === "none" && !c6.open, "点过“暂不”后刷新/换浏览器（清掉本地存储）也不再出现提示卡，也不弹向导", JSON.stringify(c6));

    // 打开大总管：点按钮 → chief_resume，卡片消失、恢复首页对话
    MOCK.chief = {paused: true, boss: "boss", label: "", running: false, default_paused: true, manual_paused: false};
    MOCK.chiefHint = {show: true, dismissed: false};
    await nav();
    await waitJs(`document.getElementById("chiefHintCard") && document.getElementById("chiefHintCard").style.display === "block"`, "提示卡再次出现");
    const beforeResume = MOCK.acts.length;
    await evalJs(`document.getElementById("chiefHintCard").querySelector("button.primary").click(); true`);
    await waitJs(`document.getElementById("chiefHintCard").style.display === "none" && document.getElementById("chiefPausedBar").style.display === "none" &&
      document.getElementById("chiefHeadRow").style.display !== "none"`, "打开大总管后卡片消失恢复对话");
    const resumed = MOCK.acts.slice(beforeResume).some(a => a.act === "chief_resume") && MOCK.chief.paused === false;
    check(resumed, "提示卡点“打开大总管”调用 chief_resume，恢复大总管对话", JSON.stringify(MOCK.chief));

    // ===== D. 没有可用厂商：向导引导去快速接入；接好回来已填内容还在；保存失败停下、原处原因、脱敏、不清空 =====
    MOCK.projects = [hqRow()];
    MOCK.chief = {paused: true, boss: "boss", label: "", running: false, default_paused: true, manual_paused: false};
    MOCK.chiefHint = {show: false, dismissed: false};
    MOCK.keyed = {}; MOCK.q = {claude: false, codex: false}; MOCK.lastKey = "";
    await nav();
    await waitJs(`document.getElementById("dWizard") && document.getElementById("dWizard").open &&
      document.getElementById("wizProvWrap").style.display === "none" && document.getElementById("wizNoProv").style.display !== "none"`, "无可用厂商时向导引导快速接入");
    const d1 = await evalJs(`(async () => {
      const wn = document.getElementById("wizName"), wd = document.getElementById("wizWorkdir");
      wn.value = "qproj"; wn.dispatchEvent(new Event("input"));
      wd.value = "~/my/qproj"; wd.dispatchEvent(new Event("input"));
      const before = (await (await fetch("/api/_acts")).json()).length;
      await startWizard();
      const acts = (await (await fetch("/api/_acts")).json()).slice(before);
      return {open: document.getElementById("dWizard").open, err: document.getElementById("wizErr").textContent, sent: acts.length,
        provWrap: document.getElementById("wizProvWrap").style.display,
        modelWrap: document.getElementById("wizModelWrap").style.display,
        noProv: document.getElementById("wizNoProv").textContent,
        quickVis: document.getElementById("wizQuickRow").style.display,
        quickBtn: document.getElementById("wizQuickBtn").textContent.trim()};
    })()`);
    check(d1.open && d1.sent === 0 && d1.err.includes("快速接入") && d1.provWrap === "none" && d1.modelWrap === "none" &&
      d1.noProv.includes("快速接入") && d1.quickVis !== "none" && d1.quickBtn === "去快速接入",
      "一个可用厂商都没有时向导不显示空下拉，改为引导去“快速接入”；直接点创建停下并原处说明", JSON.stringify(d1));

    await evalJs(`document.getElementById("wizQuickBtn").click(); true`);
    await waitJs(`document.getElementById("dQuick").open && !!document.querySelector('[data-keyid="deepseek"]')`, "向导打开快速接入");
    const beforeQ = MOCK.acts.length;
    await evalJs(`(async () => {
      const inp = document.querySelector('[data-keyid="deepseek"]'); inp.value = "sk-bad-xyz";
      document.querySelector('#qList button[data-id="deepseek"]').click();
      return true;
    })()`);
    await waitJs(`document.querySelector('[data-qerr="deepseek"]') && document.querySelector('[data-qerr="deepseek"]').textContent.length > 0`, "保存 Key 失败原处提示");
    const d2 = await evalJs(`(() => {
      const q = document.getElementById("dQuick"), inp = document.querySelector('[data-keyid="deepseek"]'), qe = document.querySelector('[data-qerr="deepseek"]');
      return {open: q.open, err: qe.textContent, raw: q.innerText.includes("sk-bad-xyz"), val: inp ? inp.value : "GONE",
        wizName: document.getElementById("wizName").value, wizWd: document.getElementById("wizWorkdir").value,
        wizOpen: document.getElementById("dWizard").open};
    })()`);
    const badActs = MOCK.acts.slice(beforeQ).map(a => a.act);
    check(d2.open && d2.err.includes("保存失败") && d2.err.includes("***") && !d2.err.includes("sk-bad-xyz") && !d2.raw &&
      d2.val === "sk-bad-xyz" && badActs.join(",") === "setkey" &&
      d2.wizOpen && d2.wizName === "qproj" && d2.wizWd === "~/my/qproj",
      "向导去快速接入后保存 Key 失败：停下不继续测试、原处显示原因并脱敏、输入不清空；向导已填的项目名和目录还在",
      JSON.stringify({d2, badActs}));

    const beforeQ2 = MOCK.acts.length;
    await evalJs(`(async () => {
      const inp = document.querySelector('[data-keyid="deepseek"]'); inp.value = "sk-okkey-2";
      document.querySelector('#qList button[data-id="deepseek"]').click();
      return true;
    })()`);
    await waitJs(`!document.querySelector('[data-keyid="deepseek"]')`, "快速接入保存成功并刷新列表");
    const goodActs = MOCK.acts.slice(beforeQ2).map(a => a.act);
    await evalJs(`document.getElementById("dQuick").close(); true`);
    await waitJs(`document.getElementById("dWizard") && document.getElementById("wizProvWrap").style.display !== "none" &&
      document.getElementById("wizProv").value === "deepseek" && document.getElementById("wizModelSel").options.length > 0`, "接好回来向导继续");
    const d3 = await evalJs(`(() => {
      const ms = document.getElementById("wizModelSel");
      return {open: document.getElementById("dWizard").open, name: document.getElementById("wizName").value,
        wd: document.getElementById("wizWorkdir").value, prov: document.getElementById("wizProv").value,
        provOpts: [...document.getElementById("wizProv").options].map(o => o.value),
        models: [...ms.options].map(o => o.value), modelVal: ms.value,
        noProvVis: document.getElementById("wizNoProv").style.display,
        quickVis: document.getElementById("wizQuickRow").style.display};
    })()`);
    check(goodActs.join(",") === "setkey,ptest" && d3.open && d3.name === "qproj" && d3.wd === "~/my/qproj" &&
      d3.prov === "deepseek" && d3.provOpts.join(",") === "deepseek" &&
      d3.models.includes("deepseek-chat") && d3.models.includes("deepseek-reasoner") && d3.modelVal === "" &&
      d3.noProvVis === "none" && d3.quickVis === "none",
      "快速接入接好后回到向导：厂商下拉出现并选中刚接好的 deepseek，模型列表可用；已填的项目名和工作目录原样保留",
      JSON.stringify({goodActs, d3}));

    const beforeD4 = MOCK.acts.length;
    await evalJs(`(async () => {
      const ms = document.getElementById("wizModelSel"); ms.value = "deepseek-reasoner"; ms.dispatchEvent(new Event("change"));
      await startWizard(); return true;
    })()`);
    await waitJs(`!document.getElementById("dWizard").open && HOME_VIEW && document.getElementById("chiefTo").value === "qproj" &&
      !!document.querySelector('#sbProjects [data-project="qproj"]')`, "向导用快速接入的厂商建项目成功");
    const pnD = MOCK.acts.slice(beforeD4).find(a => a.act === "project_new") || {};
    check(pnD.name === "qproj" && pnD.workdir === "~/my/qproj" && pnD.mkdir === true &&
      pnD.boss_provider === "deepseek" && pnD.boss_model === "deepseek-reasoner",
      "接好后的向导用 project_new 建项目：厂商 deepseek、模型 deepseek-reasoner、目录 ~/my/qproj 都按已填内容提交",
      JSON.stringify(pnD));

    // 关弹窗重开不串旧内容（向导）
    const d5 = await evalJs(`(async () => {
      await openWizard();
      const out = {name: document.getElementById("wizName").value, wd: document.getElementById("wizWorkdir").value,
        prov: document.getElementById("wizProv").value, modelVal: document.getElementById("wizModelSel").value,
        err: document.getElementById("wizNameErr").textContent + document.getElementById("wizErr").textContent};
      document.getElementById("dWizard").close();
      return out;
    })()`);
    check(d5.name === "" && d5.wd === "~/hub-projects/" && d5.prov === "deepseek" && d5.modelVal === "" && d5.err === "",
      "向导关掉重开不串旧内容：项目名清空、工作目录回到默认、模型回到默认、错误清空", JSON.stringify(d5));

    // ===== E. C3：新建会话选到没配 Key 的厂商 → 说明+去快速接入；回来名字/目录/模型都在；关弹窗重开不串旧内容 =====
    MOCK.projects = [hqRow(), projRow("qproj"), projRow("p1")];
    MOCK.keyed = {}; MOCK.q = {claude: true, codex: true}; MOCK.lastKey = "";
    await nav();
    await waitJs(`META && Array.isArray(META.projects) && META.projects.length === 3 && document.querySelector('#sbProjects [data-project="p1"]')`, "回项目列表");
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`document.getElementById("projectView").style.display === "grid" && !!document.querySelector("#tabs .tab")`, "进入 p1");

    const e1 = await evalJs(`(async () => {
      await openAgent();
      const $i = id => document.getElementById(id);
      const fresh = {name: $i("aName").value, cwd: $i("aCwd").value, role: $i("aRole").value, more: $i("aMore").open,
        prov: $i("aProvider").value, modelVal: $i("aModelSel").value, keyRow: getComputedStyle($i("keyRow")).display};
      $i("aName").value = "newc3"; $i("aMore").open = true;
      $i("aRole").value = "写代码"; $i("aCwd").value = "/Users/me/work/space dir";
      const ap = $i("aProvider"), ms = $i("aModelSel"), mi = $i("aModel");
      ap.value = "deepseek"; ap.dispatchEvent(new Event("change"));
      const guide = {keyRow: getComputedStyle($i("keyRow")).display, goBtn: !!$i("aGoQuickBtn"), hasKeyInput: !!$i("aKey"),
        guideText: $i("aKeyGo").textContent, models: [...ms.options].map(o => o.value)};
      ms.value = "__manual__"; ms.dispatchEvent(new Event("change"));
      mi.value = "my-ds-manual";
      $i("aCreateBtn").click();
      return {fresh, guide};
    })()`);
    await waitJs(`document.getElementById("aKeyErr").textContent.length > 0`, "没配 Key 点创建停下");
    const e1b = await evalJs(`(() => ({
      open: document.getElementById("dAgent").open, err: document.getElementById("aKeyErr").textContent,
      name: document.getElementById("aName").value, role: document.getElementById("aRole").value,
      cwd: document.getElementById("aCwd").value, modelSel: document.getElementById("aModelSel").value,
      modelMan: document.getElementById("aModel").value, manVis: document.getElementById("aModel").style.display,
      more: document.getElementById("aMore").open
    }))()`);
    const addBefore = MOCK.acts.filter(a => a.act === "add" && a.name === "newc3").length;
    check(e1.fresh.name === "" && e1.fresh.cwd === "/mock/p1" && e1.fresh.role === "" && e1.fresh.more === false &&
      e1.fresh.prov === "claude" && e1.fresh.modelVal === "" && e1.fresh.keyRow === "none" &&
      e1.guide.keyRow === "block" && e1.guide.goBtn && !e1.guide.hasKeyInput && e1.guide.guideText.includes("快速接入") &&
      e1.guide.models.includes("deepseek-chat") && e1.guide.models.includes("deepseek-reasoner") &&
      e1b.open && e1b.err.includes("API Key") && e1b.err.includes("快速接入") && addBefore === 0 &&
      e1b.name === "newc3" && e1b.role === "写代码" && e1b.cwd === "/Users/me/work/space dir" &&
      e1b.modelSel === "__manual__" && e1b.modelMan === "my-ds-manual" && e1b.manVis !== "none" && e1b.more === true,
      "C3 新建会话：选到没配 Key 的厂商不再就地填 Key（没有输入框，只有说明+“去快速接入”）；点创建停下不发 add，已填名字/目录/模型都在",
      JSON.stringify({fresh: e1.fresh, guide: e1.guide, e1b, addBefore}));

    await evalJs(`document.getElementById("aGoQuickBtn").click(); true`);
    await waitJs(`document.getElementById("dQuick").open && !!document.querySelector('[data-keyid="deepseek"]')`, "新建会话去快速接入");
    const beforeE2 = MOCK.acts.length;
    await evalJs(`(async () => {
      const inp = document.querySelector('[data-keyid="deepseek"]'); inp.value = "sk-okkey-3";
      document.querySelector('#qList button[data-id="deepseek"]').click();
      return true;
    })()`);
    await waitJs(`!document.querySelector('[data-keyid="deepseek"]')`, "新建会话的快速接入保存成功");
    const eQuickActs = MOCK.acts.slice(beforeE2).map(a => a.act);
    await evalJs(`document.getElementById("dQuick").close(); true`);
    await waitJs(`document.getElementById("dAgent") && document.getElementById("dAgent").open &&
      getComputedStyle(document.getElementById("keyRow")).display === "none" &&
      document.getElementById("aProvider").value === "deepseek"`, "快速接入回来新建会话继续");
    const e2 = await evalJs(`(() => ({
      open: document.getElementById("dAgent").open, name: document.getElementById("aName").value,
      role: document.getElementById("aRole").value, cwd: document.getElementById("aCwd").value,
      prov: document.getElementById("aProvider").value,
      modelSel: document.getElementById("aModelSel").value, modelMan: document.getElementById("aModel").value,
      manVis: document.getElementById("aModel").style.display, more: document.getElementById("aMore").open,
      err: document.getElementById("aKeyErr").textContent
    }))()`);
    check(eQuickActs.join(",") === "setkey,ptest" && e2.open && e2.name === "newc3" && e2.role === "写代码" &&
      e2.cwd === "/Users/me/work/space dir" && e2.prov === "deepseek" && e2.modelSel === "__manual__" &&
      e2.modelMan === "my-ds-manual" && e2.manVis !== "none" && e2.more === true && e2.err === "",
      "从快速接入回到新建会话：名字、角色、目录、厂商、手填模型和“更多选项”展开状态都还在，Key 说明/报错收起",
      JSON.stringify(e2));

    const beforeE3 = MOCK.acts.length;
    await evalJs(`(async () => { await addAgent(); return true; })()`);
    await waitJs(`!document.getElementById("dAgent").open`, "新建会话创建成功关闭");
    const addAct = MOCK.acts.slice(beforeE3).find(a => a.act === "add") || {};
    check(addAct.name === "newc3" && addAct.provider === "deepseek" && addAct.model === "my-ds-manual" &&
      addAct.role === "写代码" && addAct.cwd === "/Users/me/work/space dir",
      "配好 Key 回来点创建：按保留的名字/厂商/手填模型/角色/目录提交 add", JSON.stringify(addAct));

    const e4 = await evalJs(`(async () => {
      const $i = id => document.getElementById(id);
      await openAgent();
      const reopen1 = {name: $i("aName").value, role: $i("aRole").value, cwd: $i("aCwd").value, more: $i("aMore").open,
        prov: $i("aProvider").value, modelVal: $i("aModelSel").value, keyRow: getComputedStyle($i("keyRow")).display};
      $i("aName").value = "leftover"; $i("aRole").value = "残留";
      $i("aProvider").value = "deepseek"; $i("aProvider").dispatchEvent(new Event("change"));
      $i("aModelSel").value = "__manual__"; $i("aModelSel").dispatchEvent(new Event("change")); $i("aModel").value = "old-model";
      $i("dAgent").close();
      await openAgent();
      const reopen2 = {name: $i("aName").value, role: $i("aRole").value, cwd: $i("aCwd").value, more: $i("aMore").open,
        prov: $i("aProvider").value, modelVal: $i("aModelSel").value, modelMan: $i("aModel").value,
        keyRow: getComputedStyle($i("keyRow")).display, err: $i("aKeyErr").textContent};
      $i("dAgent").close();
      return {reopen1, reopen2};
    })()`);
    check(e4.reopen1.name === "" && e4.reopen1.role === "" && e4.reopen1.cwd === "/mock/p1" && e4.reopen1.more === false &&
      e4.reopen1.prov === "claude" && e4.reopen1.modelVal === "" && e4.reopen1.keyRow === "none" &&
      e4.reopen2.name === "" && e4.reopen2.role === "" && e4.reopen2.cwd === "/mock/p1" && e4.reopen2.more === false &&
      e4.reopen2.prov === "claude" && e4.reopen2.modelVal === "" && e4.reopen2.modelMan === "" &&
      e4.reopen2.keyRow === "none" && e4.reopen2.err === "",
      "新建会话关弹窗重开不串旧内容：名字/角色/目录/厂商/模型/更多选项/提示都回到干净初始状态", JSON.stringify(e4));

    // 创建中途关掉向导再重开：旧结果不能写进新向导、不能关掉它、不能改收件人；旧项目照样启动并用底部提示报结果
    await evalJs(`(() => { document.querySelectorAll("dialog[open]").forEach(d => d.close()); })()`);
    await evalJs(`(async () => { await openWizard(); })()`);
    await waitJs(`document.getElementById("wizProv").options.length > 0`, "向导厂商就绪");
    await evalJs(`(() => { const n = document.getElementById("wizName"); n.value = "slowproj"; n.dispatchEvent(new Event("input"));
      window.__toBefore = chiefToProject; window.__slow = startWizard(); })()`);
    for (let i = 0; i < 100 && !MOCK.release; i++) await sleep(50);
    await evalJs(`(async () => { document.getElementById("dWizard").close(); await openWizard();
      const n = document.getElementById("wizName"); n.value = "newer"; n.dispatchEvent(new Event("input")); })()`);
    MOCK.release();
    const wz = await evalJs(`(async () => { await window.__slow;
      return {open: document.getElementById("dWizard").open, name: document.getElementById("wizName").value,
        err: document.getElementById("wizErr").textContent, msg: document.getElementById("wizMsg").textContent,
        busy: document.getElementById("wizCreateBtn").disabled, created: WIZ.created,
        sameTo: chiefToProject === window.__toBefore, toast: document.getElementById("toast").textContent}; })()`);
    const slowUp = MOCK.acts.filter(a => a.act === "up" && a.project === "slowproj").length;
    check(wz.open && wz.name === "newer" && wz.err === "" && wz.msg === "" && !wz.busy && !wz.created && wz.sameTo &&
      wz.toast.includes("slowproj") && slowUp === 1,
      "向导创建中途关掉再重开：旧结果不串进新向导，旧项目照常启动并用底部提示说明", JSON.stringify({wz, slowUp}));

    // Key 填错或过期：快速接入里能更换；保存失败写原因、输入不清空
    await evalJs(`(() => { document.querySelectorAll("dialog[open]").forEach(d => d.close()); openQuick(); })()`);
    const chg = `[...document.querySelectorAll('#qList button[data-id="deepseek"]')].find(b => b.textContent === "更换 Key")`;
    await waitJs(`!!${chg}`, "已有 Key 的厂商显示更换 Key");
    const beforeChg = MOCK.acts.length;
    const f1 = await evalJs(`(async () => {
      const q = s => document.querySelector(s), hidden = !q('[data-keyid="deepseek"]');
      ${chg}.click();
      q('[data-keyid="deepseek"]').value = "sk-bad-new"; await saveKeyInline("deepseek");
      return {hidden, val: q('[data-keyid="deepseek"]').value, err: q('[data-qerr="deepseek"]').textContent};
    })()`);
    await evalJs(`(async () => { document.querySelector('[data-keyid="deepseek"]').value = "sk-okkey-new"; await saveKeyInline("deepseek"); })()`);
    await waitJs(`!document.querySelector('[data-keyid="deepseek"]') && !!${chg}`, "更换成功后收起输入框");
    const chgActs = MOCK.acts.slice(beforeChg).map(a => a.act).join(",");
    check(f1.hidden && f1.val === "sk-bad-new" && f1.err.includes("保存失败") && !f1.err.includes("sk-bad-new") &&
      chgActs === "setkey,setkey,ptest" && MOCK.lastKey === "sk-okkey-new",
      "快速接入可以更换已有的 Key：失败写原因、脱敏、不清空，成功后测试连接并收起", JSON.stringify({f1, chgActs}));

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
