// 1.1.21 真 Chrome 走查：首页新建会话选项目（不含 hq）/项目页不变/无项目提示；
// 新建项目默认建议目录自动创建，用户自填不存在目录给白话提示和“创建这个目录并继续”按钮。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-1121-first-"));
const SHOT_DIR = process.env.SHOT_DIR || path.join(SAFE_BASE, "qa-240-shots");
fs.mkdirSync(SHOT_DIR, {recursive: true});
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
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/work/p1", session: "1234abcd",
  st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", boss: false,
  pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0, switch_unconfirmed: false,
  switch_suspect: "", stopped: false, quota_recovering: false, running: true, started: true, images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const MOCK = {
  acts: [],
  projects: [
    {name: "p2", title: "项目二", status: "active", boss: "boss2", workdir: "/work/p2", quota: 0},
    {name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/work/p1", quota: 0},
  ],
  archived: [{name: "old", title: "旧项目", status: "archived", workdir: "/work/old"}],
  agents: {hq: [baseAgent("boss", {boss: true, cwd: "/work"})],
    p2: [baseAgent("boss2", {boss: true, cwd: "/work/p2"})],
    p1: [baseAgent("worker", {boss: true, cwd: "/work/p1"})]},
  addMode: "", projectNewMode: "", projectNewFail: "",
};
function agentsFor(pr) { return MOCK.agents[pr] || []; }
function stateFor(pr) {
  return {project: pr, agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    version: "9.9.9", storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "boss", running: false}};
}
function sidebarRow(p, cur) {
  const ags = p.name === cur ? agentsFor(p.name) : [];
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0,
    statuses: ags.map(a => a.st), agents: ags, names: agentsFor(p.name).map(a => ({name: a.name, label: a.label || ""})), boss: p.boss || "", boss_label: "", boss_stopped: false,
    boss_running: true, boss_status: "idle", boss_status_label: "空闲"};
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
    const rows = [{name: "hq", title: "大总管", status: "active", workdir: ""}].concat(MOCK.projects);
    return send({multi: true, project: "hq", projects: rows, version: "9.9.9", backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: {paused: true, boss: "boss", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: agentsFor("hq"),
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: false, boss_status: "stopped", boss_status_label: "已暂停"},
      projects: MOCK.projects.map(p => sidebarRow(p, cur)), archived: MOCK.archived,
      chief: {paused: true, boss: "boss", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") return send(stateFor(q.get("project") || "p1"));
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
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, version: "9.9.9", backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/_acts") return send(MOCK.acts);
  if (u.pathname === "/api/act") {
    body().then(d => {
      MOCK.acts.push(d);
      if (d.act === "add") {
        if (d.project === "hq") return send({ok: false, msg: "出错：大总管项目不能新建普通会话；请先选择或新建一个项目"});
        if (MOCK.addMode === "missing") return send({ok: false, msg: "出错：工作目录不存在：" + d.cwd});
        const row = baseAgent(d.name, {cwd: d.cwd});
        MOCK.agents[d.project] = (MOCK.agents[d.project] || []).concat([row]);
        return send({ok: true, msg: "已登记 " + d.name + "（claude）。hub up " + d.name + " 启动\n" + d.name + ": 新建会话"});
      }
      if (d.act === "project_new") {
        if (MOCK.projectNewFail && MOCK.projectNewFail !== d.name) return send({ok: false, msg: "出错：" + MOCK.projectNewFail});
        if (d.mkdir && d.workdir.includes("Projects")) {
          MOCK.projects.push({name: d.name, title: d.title || d.name, status: "active", workdir: "/work/" + d.name, quota: 0});
          return send({ok: true, msg: "项目 " + d.name + " 已创建：/work/" + d.name});
        }
        if (!d.mkdir && d.workdir === "~/Projects/" + d.name) {
          return send({ok: false, msg: "工作目录不存在：/Users/new/Projects/" + d.name});
        }
        if (!d.mkdir && d.workdir.startsWith("/work/missing")) {
          return send({ok: false, msg: "工作目录不存在：" + d.workdir});
        }
        MOCK.projects.push({name: d.name, title: d.title || d.name, status: "active", workdir: d.workdir, quota: 0});
        return send({ok: true, msg: "项目 " + d.name + " 已创建：/work/" + d.name});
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
  return {ws, cmd, evalJs};
}
async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  const {ws, cmd, evalJs} = await cdp(ch.port);
  const shot = async name => {
    const r = await cmd("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(SHOT_DIR, name), Buffer.from(r.result.data, "base64"));
  };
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
        await sleep(100);
      }
      let dbg = null;
      try { dbg = await evalJs(`({hash: location.hash, errs: window.__browserErrors || [], body: document.body ? document.body.innerText.slice(0, 200) : ""})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " [" + JSON.stringify(dbg) + "]");
    };
    await waitJs(`document.getElementById("dAgent") && SIDEBAR && SIDEBAR.projects && SIDEBAR.projects.length === 2`, "首页和侧栏加载");

    // S1-1 首页新建会话：先选项目，默认侧栏第一个未归档，排除 hq/archived，工作目录跟着项目
    const s1 = await evalJs(`(async () => {
      await openAgent();
      const sel = document.getElementById("aProject");
      const out = {row: getComputedStyle(document.getElementById("aProjectRow")).display,
        opts: [...sel.options].map(o => o.value), val: sel.value,
        cwd: document.getElementById("aCwd").value,
        hqText: document.body.innerText.includes("大总管")};
      sel.value = "p1"; sel.dispatchEvent(new Event("change", {bubbles: true}));
      out.cwdP1 = document.getElementById("aCwd").value;
      sel.value = "p2"; sel.dispatchEvent(new Event("change", {bubbles: true}));
      return out;
    })()`);
    await shot("S1-select-project.png");
    check(s1.row === "block" && JSON.stringify(s1.opts) === JSON.stringify(["p2", "p1"]) &&
      s1.val === "p2" && s1.cwd === "/work/p2" && s1.cwdP1 === "/work/p1",
      "S1 首页新建会话先选项目：默认侧栏第一个未归档项目 p2，选项排除 hq 和已归档项目，工作目录跟着所选项目变",
      JSON.stringify(s1));

    // S1-2 从首页建到 p2：请求带 project=p2 和工作目录，建完跳到项目页并选中新会话
    MOCK.acts.length = 0;
    await evalJs(`(async () => {
      document.getElementById("aName").value = "writer";
      document.getElementById("aName").dispatchEvent(new Event("input", {bubbles: true}));
      await addAgent();
      return true;
    })()`);
    await waitJs(`location.hash === "#/p/p2" && S.project === "p2"`, "建完后跳到 p2 项目页");
    await waitJs(`S.agents.some(a => a.name === "writer") && document.getElementById("tabs").innerText.includes("writer")`, "项目页出现新会话 writer");
    const add1 = MOCK.acts.find(a => a.act === "add") || {};
    await shot("S1-created-in-p2.png");
    check(add1.project === "p2" && add1.cwd === "/work/p2" && add1.name === "writer" &&
      await evalJs(`!document.getElementById("dAgent").open`),
      "S1 首页点创建发到选中的 p2 项目，建完直接进入 p2 项目页并选中 writer（不再建进暂停的 hq）",
      JSON.stringify({add1}));

    // S1-3 项目页保持现状：不出现项目选择框
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 1`, "切到 p1");
    const p1open = await evalJs(`(async () => { await openAgent(); return {row: getComputedStyle(document.getElementById("aProjectRow")).display,
      cwd: document.getElementById("aCwd").value}; })()`);
    await evalJs(`dAgent.close(); true`);
    check(p1open.row === "none" && p1open.cwd === "/work/p1",
      "S1 项目页点“＋ 新会话”保持现状：不出现项目选择框，仍用当前项目 p1 的工作目录", JSON.stringify(p1open));

    // S1-3b 刚看过 p1，再从首页往 p2 建一个和 p1 会话同名的：不能拿 p1 的名单说重名
    const p1name = await evalJs(`S.agents[0].name`);
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true && document.getElementById("home").style.display === "grid"`, "回首页建同名");
    await evalJs(`(async () => { await openAgent(); document.getElementById("aProject").value = "p2"; aProjectChanged();
      document.getElementById("aName").value = ${JSON.stringify(p1name)}; await addAgent(); return true; })()`);
    const sameName = MOCK.acts.filter(a => a.act === "add" && a.project === "p2" && a.name === p1name).length;
    check(sameName === 1, "S1 别的项目里有同名会话不影响：请求照常发到选中的项目", JSON.stringify({p1name, sameName,
      err: await evalJs(`document.getElementById("aNameErr").textContent`)}));

    // S1-3c 目标项目里已有 agent1（中文名会话）：再建一个中文名会话，英文名要自动换成别的
    MOCK.agents.p2 = (MOCK.agents.p2 || []).concat([baseAgent("agent1", {label: "测试甲", cwd: "/work/p2"})]);
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true && document.getElementById("home").style.display === "grid"`, "回首页建中文名");
    const cn = await evalJs(`(async () => { await loadSidebar(); await openAgent(); document.getElementById("aProject").value = "p2"; aProjectChanged();
      document.getElementById("aName").value = "writer"; await addAgent();
      const dup = document.getElementById("aNameErr").textContent;
      document.getElementById("aName").value = "测试乙"; await addAgent(); return {dup}; })()`);
    const cnAdd = MOCK.acts.filter(a => a.act === "add" && a.label === "测试乙");
    check(cn.dup.includes("已有同名会话") && cnAdd.length === 1 && cnAdd[0].project === "p2" && cnAdd[0].name !== "agent1",
      "S1 首页建中文名会话：英文名避开目标项目已有的；和目标项目重名当场提示", JSON.stringify({cn, cnAdd}));

    // S1-4 一个项目都没有：提示先新建项目并给按钮
    MOCK.projects = []; MOCK.archived = [];
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`document.getElementById("home").style.display === "grid"`, "回首页");
    // 弹窗用侧栏现成的名单；上一轮刷新可能还带着旧项目，等名单真的空了再看
    for (let i = 0; i < 40 && await evalJs(`(async () => { await loadSidebar(); return SIDEBAR.projects.length; })()`); i++) await sleep(100);
    await evalJs(`(async () => { await openAgent(); return true; })()`);
    const none = await evalJs(`({empty: getComputedStyle(document.getElementById("aProjectEmpty")).display,
      btn: getComputedStyle(document.getElementById("aProjectNewBtn")).display,
      btnText: document.getElementById("aProjectNewBtn").textContent.trim(),
      sel: getComputedStyle(document.getElementById("aProject")).display,
      createDisabled: document.getElementById("aCreateBtn").disabled,
      emptyText: document.getElementById("aProjectEmpty").textContent})`);
    await shot("S1-no-projects.png");
    await evalJs(`document.getElementById("aProjectNewBtn").click(); true`);
    await waitJs(`document.getElementById("dProject").open && !document.getElementById("dAgent").open`, "无项目按钮打开新建项目");
    const openedProject = await evalJs(`document.getElementById("dProject").open`);
    await evalJs(`dProject.close(); true`);
    MOCK.projects = [
      {name: "p2", title: "项目二", status: "active", boss: "boss2", workdir: "/work/p2", quota: 0},
      {name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/work/p1", quota: 0},
    ];
    check(none.empty === "block" && none.btn === "inline-block" && none.btnText.includes("新建项目") &&
      none.sel === "none" && none.createDisabled && openedProject,
      "S1 一个项目都没有时：明确提示先新建项目，给出“＋ 新建项目”按钮，点开新建项目弹窗，不能创建会话",
      JSON.stringify({none, openedProject}));

    // S2-1 默认建议目录、用户没改过：第一次点创建自动 mkdir=true 成功
    MOCK.acts.length = 0;
    await evalJs(`openProject(); true`);
    await waitJs(`!document.getElementById("pCreateBtn").disabled && document.getElementById("pLoadBar").style.display === "none"`, "新建项目加载完");
    const s2a = await evalJs(`(() => {
      const n = document.getElementById("pName"); n.value = "beta"; n.dispatchEvent(new Event("input", {bubbles: true}));
      return {wd: document.getElementById("pWorkdir").value};
    })()`);
    await shot("S2-default-dir.png");
    await evalJs(`(async () => { await createProject(); return true; })()`);
    await waitJs(`!document.getElementById("dProject").open`, "默认建议目录创建成功");
    const pnew1 = MOCK.acts.filter(a => a.act === "project_new").slice(-1)[0] || {};
    await shot("S2-default-created.png");
    check(s2a.wd === "~/Projects/beta" && pnew1.name === "beta" && pnew1.workdir === "~/Projects/beta" && pnew1.mkdir === true,
      "S2 新建项目用默认建议目录且用户没改过：第一次点创建就带 mkdir=true 自动建目录并成功", JSON.stringify({s2a, pnew1}));

    // S2-2 用户自己填的目录不存在：白话提示、没有 --mkdir、给“创建这个目录并继续”按钮
    MOCK.acts.length = 0;
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`document.getElementById("home").style.display === "grid"`, "回首页准备新建项目");
    await evalJs(`openProject(); true`);
    await waitJs(`!document.getElementById("pCreateBtn").disabled && document.getElementById("pLoadBar").style.display === "none"`, "新建项目再加载");
    await evalJs(`(() => {
      const n = document.getElementById("pName"); n.value = "gamma"; n.dispatchEvent(new Event("input", {bubbles: true}));
      const w = document.getElementById("pWorkdir"); w.value = "/work/missing/gamma"; w.dispatchEvent(new Event("input", {bubbles: true}));
      createProject();
      return true;
    })()`);
    await waitJs(`document.getElementById("pErr").textContent.includes("工作目录不存在")`, "自填目录不存在提示");
    const s2b = await evalJs(`({err: document.getElementById("pErr").textContent,
      btnShow: getComputedStyle(document.getElementById("pMkdirBtn")).display,
      btnText: document.getElementById("pMkdirBtn").textContent.trim(),
      open: document.getElementById("dProject").open})`);
    await shot("S2-custom-missing-dir.png");
    const firstNew = MOCK.acts.filter(a => a.act === "project_new").slice(-1)[0] || {};
    await evalJs(`document.getElementById("pMkdirBtn").click(); true`);
    await waitJs(`!document.getElementById("dProject").open`, "点创建目录并继续后成功");
    const pnew2 = MOCK.acts.filter(a => a.act === "project_new").slice(-1)[0] || {};
    check(s2b.open && s2b.err.includes("工作目录不存在") && !s2b.err.includes("--mkdir") &&
      s2b.btnShow !== "none" && s2b.btnText === "创建这个目录并继续" &&
      firstNew.mkdir === false && pnew2.mkdir === true && pnew2.workdir === "/work/missing/gamma",
      "S2 用户自填目录不存在：原处白话提示且没有 --mkdir 字样，出现“创建这个目录并继续”按钮，点了带 mkdir=true 重试成功",
      JSON.stringify({s2b, firstNew, pnew2}));

    const errs = await evalJs(`window.__browserErrors || []`);
    check(errs.length === 0, "页面无 JS 报错", JSON.stringify(errs));
    console.log(`${checks.filter(c => c.ok).length}/${checks.length} 项通过`);
  } finally {
    try { ws.close(); } catch (e) {}
    try { ch.proc.kill(); } catch (e) {}
    try { server.close(); } catch (e) {}
    try { fs.rmSync(TMP, {recursive: true, force: true}); } catch (e) {}
  }
}
main().then(() => process.exit(process.exitCode || 0), e => { console.error(e && e.stack || e); process.exit(1); });
