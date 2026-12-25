// 1.1.21 主流程界面验收（假 API 按真实返回格式）：
// 1 新建会话默认用项目工作目录；无工作目录留空提示；目录不存在原处说明并能一点创建；成功用显示名说已启动
// 2 输入框草稿按项目+会话分开，首页大总管输入框也分开；附件跟着各自会话
// 3 设置显示版本号
// 4 文案：英文名/切模型白话/Esc 不显示 ok/队列已发出等待送达及已送达
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-1122-"));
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
  st: "idle", status_label: "空闲，等你派活", ask_text: "", ask_choice: "", ask_sig: "", boss: false,
  pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0, switch_unconfirmed: false,
  switch_suspect: "", stopped: false, quota_recovering: false, running: true, started: true, images: true,
  usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const MOCK = {acts: [], queuedItems: [], addMode: "", project: "p1"};
function projectRows() {
  return [{name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/tmp/p1", quota: 0},
    {name: "p2", title: "项目二", status: "active", boss: "worker", workdir: "", quota: 0}];
}
function agentsFor(pr) {
  if (pr === "hq") return [baseAgent("boss", {boss: true, cwd: "/tmp/p1"})];
  if (pr === "p2") return [baseAgent("worker", {boss: true, cwd: "/tmp/p2"})];
  return [baseAgent("worker", {boss: true, cwd: "/tmp/p1"}), baseAgent("other", {cwd: "/tmp/p1"})];
}
function stateFor(pr) {
  return {project: pr, agents: agentsFor(pr), tasks: [], log: [], running: true, deliverd: true, multi: true,
    version: "9.9.9", storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    watchdog: {enabled: true, stopped: false, fails: 0}, chief: {paused: false, boss: "boss", running: false}};
}
function sidebarRow(p, cur) {
  const ags = p.name === cur ? agentsFor(p.name) : [];
  return {name: p.name, title: p.title, workdir: p.workdir, pending: 0, quota: 0,
    statuses: ags.map(a => a.st), agents: ags, boss: p.boss || "", boss_label: "", boss_stopped: false,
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
    return send({multi: true, project: "hq", projects: projectRows(), version: "9.9.9", backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: {paused: false, boss: "boss", running: false},
      chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/sidebar") {
    const cur = q.get("project") || "hq";
    return send({multi: true, project: cur, deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: agentsFor("hq"),
        boss: "boss", boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"},
      projects: projectRows().map(p => sidebarRow(p, cur)), archived: [],
      chief: {paused: false, boss: "boss", running: false}, chief_hint: {show: false, dismissed: false}, user_unread: 0});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || "p1";
    MOCK.project = pr;
    return send(stateFor(pr));
  }
  if (u.pathname === "/api/screen") return send({text: "", suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "没有找到该会话的 transcript", started: false});
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: MOCK.queuedItems.length, items: MOCK.queuedItems});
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
        if (MOCK.addMode === "missing") { MOCK.addMode = ""; return send({ok: false, msg: "出错：工作目录不存在：" + d.cwd}); }
        if (MOCK.addMode === "fail") return send({ok: false, msg: "出错：模拟失败"});
        return send({ok: true, msg: "已登记 " + d.name + "（claude）。hub up " + d.name + " 启动\n" + d.name + ": 新建会话"});
      }
      if (d.act === "model_switch") return send({ok: true, msg: "worker: 正在重启以切换到 " + d.provider + "/" + d.model + "…\nworker: 已重启，发送探测消息验证上下文兼容性（超时 120s）"});
      if (d.act === "key") return send({ok: true, msg: "ok"});
      if (d.act === "send") return send({ok: true, msg: (d.name || "boss") + ": 已排队（abc12345），对方空闲时送达"});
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
    await waitJs(`TOKEN === "testtoken" && HOME_VIEW === true && !!document.getElementById("home")`, "页面加载");  // 脚本读走口令之后才能改网址
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 2`, "p1 项目加载");
    await sleep(250);

    // 1) 新会话默认用当前项目工作目录
    const d1 = await evalJs(`(async () => {
      await openAgent();
      window.__open1 = {cwd: document.getElementById("aCwd").value,
        placeholder: document.getElementById("aCwd").placeholder,
        hint: getComputedStyle(document.getElementById("aCwdNeedHint")).display,
        moreOpen: document.getElementById("aMore").open};
      return window.__open1;
    })()`);
    check(d1.cwd === "/tmp/p1" && d1.cwd !== "~/hub-projects" && d1.hint === "none" && !d1.moreOpen,
      "新建会话默认工作目录用当前项目的工作目录（不再是写死的 ~/hub-projects）", JSON.stringify(d1));
    MOCK.acts.length = 0;
    await evalJs(`(async () => {
      document.getElementById("aName").value = "写手";
      document.getElementById("aName").dispatchEvent(new Event("input", {bubbles: true}));
      await addAgent();
      return true;
    })()`);
    await waitJs(`!document.getElementById("dAgent").open`, "默认值创建并启动成功");
    const add1 = MOCK.acts.filter(a => a.act === "add")[0] || {};
    const c1b = await evalJs(`document.getElementById("toast").textContent`);
    check(add1.cwd === "/tmp/p1" && add1.mkdir === false && c1b.includes("已创建") && c1b.includes("写手") &&
      c1b.includes("已启动") && !c1b.includes(add1.name) && !c1b.includes("点“启动”"),
      "新装环境照默认值直接点创建并启动成功；提示说已启动并用显示名（不露英文名）", JSON.stringify({add1, toast: c1b}));

    // 2) 项目没有工作目录：留空并提示要填
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`S.project === "p2" && document.querySelectorAll("#tabs .tab").length >= 1`, "切到 p2");
    await evalJs(`(async () => { await openAgent(); return true; })()`);
    const d2 = await evalJs(`({cwd: document.getElementById("aCwd").value,
      hint: getComputedStyle(document.getElementById("aCwdNeedHint")).display,
      hintText: document.getElementById("aCwdNeedHint").textContent, more: document.getElementById("aMore").open})`);
    MOCK.acts.length = 0;
    await evalJs(`(async () => {
      document.getElementById("aName").value = "w2";
      document.getElementById("aName").dispatchEvent(new Event("input", {bubbles: true}));
      await addAgent();
      return true;
    })()`);
    const e2 = await evalJs(`({err: document.getElementById("aCwdErr").textContent, open: document.getElementById("dAgent").open})`);
    const adds2 = (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json()).filter(a => a.act === "add").length;
    check(d2.cwd === "" && d2.hint !== "none" && d2.hintText.includes("工作目录") && d2.more &&
      e2.open && e2.err.includes("工作目录") && adds2 === 0,
      "项目没有工作目录时留空并提示要填，不发送创建请求", JSON.stringify({d2, e2, adds2}));
    await evalJs(`dAgent.close(); true`);

    // 3) 目录不存在：原处说明 + 一点就创建
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 2`, "回 p1");
    await evalJs(`(async () => { await openAgent(); return true; })()`);
    MOCK.acts.length = 0; MOCK.addMode = "missing";
    await evalJs(`(async () => {
      document.getElementById("aName").value = "w3";
      document.getElementById("aName").dispatchEvent(new Event("input", {bubbles: true}));
      document.getElementById("aCwd").value = "/tmp/not-there";
      await addAgent();
      return true;
    })()`);
    const e3 = await evalJs(`({err: document.getElementById("aCwdErr").textContent,
      btnShow: getComputedStyle(document.getElementById("aCwdMkdirBtn")).display,
      btnText: document.getElementById("aCwdMkdirBtn").textContent,
      more: document.getElementById("aMore").open, open: document.getElementById("dAgent").open})`);
    await evalJs(`document.getElementById("aCwdMkdirBtn").click(); true`);
    await waitJs(`!document.getElementById("dAgent").open`, "点创建目录后创建并启动成功");
    const acts3 = (await (await fetch(`http://127.0.0.1:${server.address().port}/api/_acts`)).json()).filter(a => a.act === "add");
    const t3 = await evalJs(`document.getElementById("toast").textContent`);
    check(e3.err.includes("工作目录不存在") && e3.err.includes("/tmp/not-there") && e3.btnShow !== "none" &&
      e3.more && e3.open && acts3.length === 2 && acts3[1].mkdir === true &&
      acts3[1].cwd === "/tmp/not-there" && t3.includes("已启动"),
      "目录不存在时在原处说清楚，并能一点就创建该目录再继续", JSON.stringify({e3, acts3, t3}));

    // 4) 草稿和附件按项目+会话分开
    const dr = await evalJs(`(() => {
      pick("worker");
      document.getElementById("input").value = "给 worker 的草稿";
      ATTACH.input.items = [{id: "a1", status: "done", path: "/tmp/a.png", url: "blob:a", owner: "worker"}];
      updateAttachUI("input");
      pick("other");
      const o1 = {val: document.getElementById("input").value, items: ATTACH.input.items.length,
        dom: document.querySelectorAll("#inputAttach .attachitem").length};
      document.getElementById("input").value = "给 other 的草稿";
      pick("worker");
      const w1 = {val: document.getElementById("input").value, items: ATTACH.input.items.length,
        dom: document.querySelectorAll("#inputAttach .attachitem").length};
      pick("other");
      const o2 = document.getElementById("input").value;
      return {o1, w1, o2};
    })()`);
    check(dr.o1.val === "" && dr.o1.items === 0 && dr.o1.dom === 0 &&
      dr.w1.val === "给 worker 的草稿" && dr.w1.items === 1 && dr.w1.dom === 1 &&
      dr.o2 === "给 other 的草稿",
      "输入框没发的字和附件按会话分开存：切走不带走，切回来还在", JSON.stringify(dr));
    await evalJs(`location.hash = "#/p/p2"; true`);
    await waitJs(`S.project === "p2"`, "切项目 p2");
    await sleep(150);
    await evalJs(`pick("worker"); document.getElementById("input").value = "p2 的草稿"; true`);
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 2`, "切回 p1");
    await sleep(150);
    const dr2 = await evalJs(`(() => { pick("worker"); const w = document.getElementById("input").value;
      pick("other"); const o = document.getElementById("input").value; return {w, o}; })()`);
    check(dr2.w === "给 worker 的草稿" && dr2.o === "给 other 的草稿",
      "按项目+会话分开：切到别的项目再回来，各会话草稿还在且不串", JSON.stringify(dr2));
    // 首页大总管输入框也分开保存
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true && document.getElementById("home").style.display !== "none"`, "回首页");
    await evalJs(`document.getElementById("hqInput").value = "给大总管的草稿"; true`);
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && HOME_VIEW === false`, "再去项目页");
    const projVal = await evalJs(`document.getElementById("input").value`);
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true && document.getElementById("home").style.display !== "none"`, "再回首页");
    const hqVal = await evalJs(`document.getElementById("hqInput").value`);
    // 大总管不叫 boss：状态回来前后名字会变，打的字和图不能因此丢
    const late = await evalJs(`(() => {
      const keep = [HQ_STATE, HOME_VIEW], inp = document.getElementById("hqInput");
      const old = inp.value;
      HQ_STATE = null; HOME_VIEW = true; syncDrafts();
      inp.value = "打了一半"; ATTACH.hqInput.items.push({id: "late", status: "done", path: "/x.png", url: ""});
      HQ_STATE = {agents: [{name: "opus", boss: true}]};
      HOME_VIEW = false; syncDrafts(); HOME_VIEW = true; syncDrafts();
      const r = {text: inp.value, items: ATTACH.hqInput.items.length};
      ATTACH.hqInput.items = []; inp.value = old; [HQ_STATE, HOME_VIEW] = keep; syncDrafts();
      return r;
    })()`);
    check(late.text === "打了一半" && late.items === 1, "大总管不叫 boss 时，首页打到一半的字和图也不丢", JSON.stringify(late));
    check(hqVal === "给大总管的草稿" && projVal !== "给大总管的草稿",
      "首页大总管的输入框也按会话保存，不带到项目会话输入框", JSON.stringify({hqVal, projVal}));

    // 5) 设置显示版本号
    await evalJs(`(async () => { await openSettings(); return true; })()`);
    await waitJs(`document.getElementById("setVersion").textContent.includes("9.9.9")`, "设置显示版本号");
    const ver = await evalJs(`document.getElementById("setVersion").textContent`);
    await evalJs(`dSettings.close(); true`);
    check(ver.includes("9.9.9"), "设置里显示版本号", ver);

    // 6) 切模型/Esc 提示白话；队列已发出等待送达 + 已送达
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`S.project === "p1" && document.querySelectorAll("#tabs .tab").length >= 2`, "回 p1 测文案");
    await evalJs(`pick("worker"); true`);
    await evalJs(`(async () => {
      await openModel("worker");
      const mp = document.getElementById("mProv"); mp.value = "claude"; mp.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 100));
      const ms = document.getElementById("mModelSel");
      if ([...ms.options].some(o => o.value === "sonnet")) { ms.value = "sonnet"; ms.dispatchEvent(new Event("change")); }
      else { document.getElementById("mModel").value = "sonnet"; }
      await applyModel();
      return true;
    })()`);
    const swToast = await evalJs(`document.getElementById("toast").textContent`);
    await evalJs(`key("esc")`);
    await sleep(200);
    const escToast = await evalJs(`document.getElementById("toast").textContent`);
    check(swToast.includes("正在重启") && swToast.includes("sonnet") && !swToast.includes("超时 120s") && !swToast.includes("探测消息") &&
      escToast === "已按 Esc" && escToast !== "ok",
      "切模型提示不甩命令原文（不出现超时/探测消息），按 Esc 不显示 ok", JSON.stringify({swToast, escToast}));
    MOCK.queuedItems = [{id: "q1", text: "排队消息", status: "sent_pending", status_label: "已发出，等待送达"}];
    await evalJs(`loadQueued()`);
    await waitJs(`document.getElementById("queuedBox").textContent.includes("已发出，等待送达")`, "排队区显示已发出等待送达");
    const q1 = await evalJs(`document.getElementById("queuedBox").textContent`);
    MOCK.queuedItems = [];
    await evalJs(`loadQueued()`);
    await waitJs(`document.getElementById("toast").textContent.includes("已送达")`, "送达后提示已送达");
    const q2 = await evalJs(`document.getElementById("toast").textContent`);
    check(q1.includes("已发出，等待送达") && !q1.includes("待确认") && q2.includes("已送达"),
      "队列状态不再说“已发出待确认”，送达后明确提示“已送达”", JSON.stringify({q1, q2}));

    // 7) 静态文案：去掉看不懂的底层名/base_url
    check(!HTML.includes("底层名") && !HTML.includes("base_url") && HTML.includes("英文名"),
      "界面文案不再出现“底层名”“base_url”，改用白话“英文名”", "ui.html 仍含旧词");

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
