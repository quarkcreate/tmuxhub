// 1.1.17 新建会话中文名 真 Chrome 回归：中文显示名 + 自动英文底层名 + 红字错误不关弹窗。
// 用只服务 ui.html 的隔离假 API，不启动任何真实 CLI，不碰正在使用的面板。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-name-"));
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

const agent = (name, label = "") => ({
  name, label, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/tmp/p1",
  session: "1234abcd", st: "idle", status_label: "空闲", ask_text: "", boss: name === "pm",
  pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false,
  images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
});
let AGENTS = [agent("pm")];
const PROJECTS = [{name: "p1", title: "项目一", status: "active", boss: "pm", agents: 1, online: 1,
  tasks: {"进行中": 0, "受阻": 0, "待验收": 0, "完成": 0}, quota: 0, last: "", workdir: "/tmp/p1"}];
const PROVIDERS = [
  {id: "claude", name: "Claude（官方登录）", kind: "claude-shell", needs_key: false,
   has_key: true, default_model: "opus", models: ["opus", "sonnet"], tips: "", base_url: null},
  {id: "keyed", name: "需要 Key 的厂商", kind: "claude-shell", needs_key: true,
   has_key: false, default_model: "m1", models: ["m1"], tips: "", base_url: null},
];
const ACTS = [];
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1");
  const q = u.searchParams;
  const send = obj => {
    res.writeHead(200, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  };
  if (u.pathname === "/") { res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"}); return res.end(HTML); }
  if (u.pathname === "/api/projects") return send({multi: true, project: "p1", projects: PROJECTS,
    backup_ok: true, backup_dir: "", storage_warning: "", config: {}});
  if (u.pathname === "/api/state") return send({project: "p1", agents: AGENTS, tasks: [], log: [],
    running: true, deliverd: true, multi: true, storage_warning: "", usage_thresholds: {ok: 60, warn: 20},
    backup_ok: true, reconcile: {}, watchdog: {enabled: true, stopped: false, fails: 0}});
  if (u.pathname === "/api/sidebar") {
    const sideAgents = AGENTS.map(a => Object.assign({}, a, {st: "idle"}));
    return send({multi: true, project: "p1", deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: ["idle"], agents: []},
      projects: [{name: "p1", title: "项目一", workdir: "/tmp/p1", pending: 0,
                  statuses: ["idle"], agents: sideAgents}], archived: []});
  }
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/screen") return send({text: "raw screen\n────\n❯ \n────", suggest: ""});
  if (u.pathname === "/api/conversation") return send({available: false, reason: "测试无会话记录"});
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({items: []});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/config") return send({config: {}, backup_ok: true, backup_dir: "", projects: []});
  if (u.pathname === "/api/_acts") return send(ACTS);
  if (u.pathname === "/api/act") {
    let body = "";
    req.on("data", d => { body += d.toString(); });
    req.on("end", () => {
      let d = {};
      try { d = JSON.parse(body); } catch (e) {}
      let ok = true, msg = "";
      if (d.act === "add") {
        const name = String(d.name || ""), label = String(d.label || "");
        if (name === "serverfail") {
          ok = false; msg = "出错：模拟后端 add 失败";
        } else if (name === "slow1" || name === "slow2") {
          AGENTS.push(agent(name, label));
          PROJECTS[0].agents = AGENTS.length;
          msg = `已登记 ${name}（claude）。hub up ${name} 启动`;
          ACTS.push({body: d, ok});
          setTimeout(() => send({msg, ok}), 2000);
          return;
        } else if (name === "upfail") {
          AGENTS.push(agent(name, label));
          PROJECTS[0].agents = AGENTS.length;
          msg = `已登记 ${name}（claude）。\n会话已创建，但没启动起来：模拟：需要登录`;
        } else if (!/^[A-Za-z0-9_.-]{1,32}$/.test(name) || name === "." || name === "..") {
          ok = false; msg = "出错：名字只能用字母、数字、下划线、点、横线，1–32 个字符";
        } else if (label && (Array.from(label).length > 20 || /[\p{Cc}\p{Cf}\p{Cs}]/u.test(label))) {
          ok = false; msg = "出错：显示名最多 20 个字符";
        } else if (AGENTS.some(a => a.name === name)) {
          ok = false; msg = `出错：已有同名会话 ${name}`;
        } else {
          AGENTS.push(agent(name, label));
          PROJECTS[0].agents = AGENTS.length;
          msg = `已登记 ${name}（claude）。hub up ${name} 启动`;
        }
      }
      ACTS.push({body: d, ok});
      send({msg, ok});
    });
    return;
  }
  res.writeHead(404); res.end("{}");
});
function chrome() {
  const userDir = fs.mkdtempSync(path.join(TMP, "chrome-"));
  const p = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-background-networking", "--use-mock-keychain", "--password-store=basic",
    "--remote-debugging-port=0", "--user-data-dir=" + userDir, "about:blank"],
    {stdio: ["ignore", "ignore", "pipe"]});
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
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (pending[m.id]) { const r = pending[m.id]; delete pending[m.id]; r(m); }
  };
  const cmd = (method, params = {}) => new Promise(resolve => {
    pending[++id] = resolve; ws.send(JSON.stringify({id, method, params}));
  });
  const evalJs = async expr => {
    const r = await cmd("Runtime.evaluate", {expression: expr, returnByValue: true, awaitPromise: true});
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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1300, height: 900, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url});
    const waitJs = async (expr, desc, ms = 6000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) { if (await evalJs(expr)) return true; await sleep(100); }
      throw new Error("等待超时：" + desc);
    };
    await waitJs(`document.getElementById("sbProjects") && document.querySelectorAll('#sbProjects [data-agent]').length === 1`, "首页侧栏");
    await evalJs(`location.hash = "#/p/p1"`);
    await waitJs(`document.querySelectorAll('#sbProjects [data-agent]').length === 1`, "进入 p1");
    await evalJs(`document.querySelector('button[onclick="openAgent()"]').click()`);
    await waitJs(`document.getElementById("dAgent").open && document.querySelectorAll("#aProvider option").length === 2`, "新建会话弹窗");
    check(await evalJs(`!!document.getElementById("aName") && !!document.getElementById("aNameErr")`),
      "新建会话弹窗有名字框和红字错误位");

    // 1) 超长中文名：红字在名字框下、弹窗不关、内容保留、不调用 add
    const longMsg = await evalJs(`(() => {
      const e = document.getElementById("aName");
      e.value = "一".repeat(21); e.dispatchEvent(new Event("input", {bubbles: true}));
      document.querySelector('#dAgent button.primary').click(); return true; })()`);
    await sleep(150);
    const longState = await evalJs(`(() => { const err = document.getElementById("aNameErr");
      return {open: document.getElementById("dAgent").open, text: err.textContent,
              color: getComputedStyle(err).color, display: getComputedStyle(err).display,
              val: document.getElementById("aName").value}; })()`);
    check(longMsg && longState.open && longState.text.includes("20") && longState.color === "rgb(192, 57, 43)" &&
      longState.display !== "none" && longState.val.length === 21,
      "中文名超长时红字提示且弹窗不关、内容保留", JSON.stringify(longState));
    const addCalls1 = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.body&&x.body.act==="add").length)`);
    check(addCalls1 === 0, "前端校验失败不发送 add", String(addCalls1));

    // 2) 填 pm新：底层名自动生成 pm2（避开已有 pm）；手改后改名不覆盖
    const baseInfo = await evalJs(`(() => {
      const e = document.getElementById("aName");
      e.value = "pm新"; e.dispatchEvent(new Event("input", {bubbles: true}));
      const row = document.getElementById("aBaseRow"), b = document.getElementById("aBase");
      return {display: getComputedStyle(row).display, base: b.value}; })()`);
    check(baseInfo.display !== "none" && baseInfo.base === "pm2",
      "中文名自动生成英文底层名 pm2", JSON.stringify(baseInfo));
    const manual = await evalJs(`(() => {
      const b = document.getElementById("aBase"), n = document.getElementById("aName");
      b.value = "custom_name"; b.dispatchEvent(new Event("input", {bubbles: true}));
      n.value = "pm新二"; n.dispatchEvent(new Event("input", {bubbles: true}));
      return b.value; })()`);
    check(manual === "custom_name", "手改底层名后改名字不覆盖", manual);

    // 3) 底层名重名：对应输入框下红字、弹窗不关
    const dup = await evalJs(`(() => {
      const b = document.getElementById("aBase");
      b.value = "pm"; b.dispatchEvent(new Event("input", {bubbles: true}));
      document.querySelector('#dAgent button.primary').click();
      return true; })()`);
    await sleep(150);
    const dupState = await evalJs(`(() => { const err = document.getElementById("aBaseErr");
      return {open: document.getElementById("dAgent").open, text: err.textContent,
              color: getComputedStyle(err).color}; })()`);
    check(dup && dupState.open && dupState.text.includes("重名") && dupState.color === "rgb(192, 57, 43)",
      "底层名重名红字提示且弹窗不关", JSON.stringify(dupState));
    const addCalls2 = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.body&&x.body.act==="add").length)`);
    check(addCalls2 === 0, "底层名重名不发送 add", String(addCalls2));

    // 3b) 后端 add 失败：弹窗不关，红字显示在后端错误下（不是关了弹窗只弹 toast）
    await evalJs(`(() => {
      const n = document.getElementById("aName");
      n.value = "serverfail"; n.dispatchEvent(new Event("input", {bubbles: true}));
      document.querySelector('#dAgent button.primary').click(); return true; })()`);
    await sleep(200);
    const failState = await evalJs(`(() => { const err = document.getElementById("aNameErr");
      const b = document.getElementById("aCreateBtn");
      return {open: document.getElementById("dAgent").open, text: err.textContent,
              color: getComputedStyle(err).color, val: document.getElementById("aName").value,
              btn: b.textContent.trim(), disabled: b.disabled}; })()`);
    check(failState.open && failState.text.includes("模拟后端 add 失败") && failState.color === "rgb(192, 57, 43)" &&
      failState.val === "serverfail" && failState.btn === "创建并启动" && !failState.disabled,
      "后端 add 失败时红字提示、弹窗不关且按钮恢复", JSON.stringify(failState));

    // 4) 修正底层名为 pm2 创建：侧栏显示 pm新、底层名英文
    await evalJs(`(() => {
      const b = document.getElementById("aBase");
      b.value = "pm2"; b.dispatchEvent(new Event("input", {bubbles: true}));
      const n = document.getElementById("aName");
      n.value = "pm新"; n.dispatchEvent(new Event("input", {bubbles: true}));
      const m = document.getElementById("aModelSel");
      m.value = "sonnet"; m.dispatchEvent(new Event("change", {bubbles: true}));
      document.querySelector('#dAgent button.primary').click(); return true; })()`);
    await waitJs(`!document.getElementById("dAgent").open`, "创建成功关闭弹窗");
    await waitJs(`!!document.querySelector('#sbProjects [data-agent="pm2"]')`, "侧栏出现新会话 pm2");
    const created = await evalJs(`(() => {
      const row = document.querySelector('#sbProjects [data-agent="pm2"]');
      return {agent: row && row.dataset.agent, name: row && row.querySelector(".sbname").textContent.trim()}; })()`);
    const addAct = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>(a.filter(x=>x.body&&x.body.act==="add").pop()||{}).body||{})`);
    check(created.agent === "pm2" && /^[A-Za-z0-9_.-]+$/.test(created.agent) && created.name === "pm新" &&
      addAct.name === "pm2" && addAct.label === "pm新" && addAct.model === "sonnet",
      "创建后侧栏显示 pm新、底层名英文可路由、用的是下拉选的模型", JSON.stringify({created, addAct}));
    // 5) 创建成功后清空名字/底层名/角色，下次打开不残留
    await evalJs(`document.querySelector('button[onclick="openAgent()"]').click()`);
    await waitJs(`document.getElementById("dAgent").open`, "再次打开新建会话弹窗");
    const cleared = await evalJs(`(() => ({
      name: document.getElementById("aName").value,
      base: document.getElementById("aBase").value,
      role: document.getElementById("aRole").value,
      baseRow: getComputedStyle(document.getElementById("aBaseRow")).display,
      btn: document.getElementById("aCreateBtn").textContent.trim(),
    }))()`);
    check(cleared.name === "" && cleared.base === "" && cleared.role === "" &&
      cleared.baseRow === "none" && cleared.btn === "创建并启动",
      "创建成功后清空名字框、底层名和角色", JSON.stringify(cleared));

    // 6) 接口延迟 2 秒：按钮禁用、有提示、连点两次 + 回车只发一次 add
    const busyState = await evalJs(`(() => {
      const n = document.getElementById("aName");
      n.value = "slow1"; n.dispatchEvent(new Event("input", {bubbles: true}));
      const b = document.getElementById("aCreateBtn");
      b.click(); b.click();
      n.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}));
      b.click();
      return {disabled: b.disabled, text: b.textContent.trim()};
    })()`);
    await sleep(180);
    const slowCalls = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.body&&x.body.act==="add"&&x.body.name==="slow1").length)`);
    check(busyState.disabled && busyState.text.includes("正在创建并启动，稍等…") && slowCalls === 1,
      "接口延迟时按钮禁用、显示创建提示、重复提交只发一次 add",
      JSON.stringify({busyState, slowCalls}));
    await waitJs(`!document.getElementById("dAgent").open`, "延迟创建成功后关闭弹窗", 8000);
    await waitJs(`!!document.querySelector('#sbProjects [data-agent="slow1"]')`, "延迟创建后侧栏出现 slow1");
    const slowAfter = await evalJs(`(() => ({
      btnText: document.getElementById("aCreateBtn").textContent.trim(),
    }))()`);
    // 刚关掉就重开并点创建：上一次迟到的 close 事件不能让这次创建作废（弹窗会一直不关）
    await evalJs(`(async () => { await openAgent(); dAgent.close(); openAgent();
      await new Promise(r => { const t = setInterval(() => { if (dAgent.open) { clearInterval(t); r(); } }, 1); });
      const n = document.getElementById("aName");
      n.value = "slow2"; n.dispatchEvent(new Event("input", {bubbles: true}));
      window.__epochAtCreate = agentDialogEpoch; document.getElementById("aCreateBtn").click();
      dAgent.dispatchEvent(new Event("close")); })()`);  // 迟到的关闭事件
    const late = await evalJs(`({open: dAgent.open, busy: document.getElementById("aCreateBtn").disabled, same: agentDialogEpoch === window.__epochAtCreate})`);
    await waitJs(`!dAgent.open`, "关掉重开后的创建成功，弹窗关闭", 8000);
    check(late.open && late.busy && late.same, "迟到的关闭事件不影响重新打开后的创建", JSON.stringify(late));
    await evalJs(`document.querySelector('button[onclick="openAgent()"]').click()`);
    await waitJs(`document.getElementById("dAgent").open`, "查看延迟创建后的名字框");
    const slowCleared = await evalJs(`document.getElementById("aName").value`);
    check(slowCleared === "" && slowAfter.btnText === "创建并启动",
      "延迟创建结束后按钮恢复且名字框已清空", JSON.stringify({slowAfter, slowCleared}));

    // 7) up 失败：弹窗不关、红字显示原因、主按钮变“去看这个会话”、不会再发 add
    await evalJs(`(() => {
      const n = document.getElementById("aName");
      n.value = "upfail"; n.dispatchEvent(new Event("input", {bubbles: true}));
      document.getElementById("aCreateBtn").click();
    })()`);
    await waitJs(`document.getElementById("aLaunchErr").textContent.includes("没启动起来")`, "启动失败红字原因");
    await waitJs(`!!document.querySelector('#sbProjects [data-agent="upfail"]')`, "up 失败后侧栏出现已登记会话");
    const upFailState = await evalJs(`(() => { const e = document.getElementById("aLaunchErr");
      return {open: document.getElementById("dAgent").open, text: e.textContent,
              color: getComputedStyle(e).color, display: getComputedStyle(e).display,
              btn: document.getElementById("aCreateBtn").textContent.trim(),
              disabled: document.getElementById("aCreateBtn").disabled,
              hasAgent: !!document.querySelector('#sbProjects [data-agent="upfail"]')}; })()`);
    const upFailCalls = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.body&&x.body.act==="add"&&x.body.name==="upfail").length)`);
    check(upFailState.open && upFailState.text.includes("会话已创建，但没启动起来：模拟：需要登录") &&
      upFailState.color === "rgb(192, 57, 43)" && upFailState.display !== "none" &&
      upFailState.btn === "去看这个会话" && !upFailState.disabled &&
      upFailState.hasAgent && upFailCalls === 1,
      "up 失败时弹窗仍开、红字显示原因、会话已登记、不再发第二次 add",
      JSON.stringify({upFailState, upFailCalls}));
    await evalJs(`document.getElementById("aCreateBtn").click()`);
    await waitJs(`!document.getElementById("dAgent").open`, "点去看这个会话后关闭弹窗");
    await waitJs(`document.querySelector('#sbProjects [data-agent="upfail"]').classList.contains("sel")`, "选中已创建的会话");
    const upFailAfterCalls = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.body&&x.body.act==="add"&&x.body.name==="upfail").length)`);
    check(upFailAfterCalls === 1, "点去看这个会话不会再发 add", String(upFailAfterCalls));

    // 8) 缺 API Key：不再就地填 Key，只显示一行说明+“去快速接入”；点创建在原处写原因、不发送 add
    await evalJs(`document.querySelector('button[onclick="openAgent()"]').click()`);
    await waitJs(`document.getElementById("dAgent").open`, "打开弹窗测缺 Key");
    await evalJs(`(() => {
      const p = document.getElementById("aProvider");
      p.value = "keyed"; p.dispatchEvent(new Event("change", {bubbles: true}));
      const n = document.getElementById("aName");
      n.value = "needkey"; n.dispatchEvent(new Event("input", {bubbles: true}));
      document.getElementById("aCreateBtn").click();
    })()`);
    await waitJs(`document.getElementById("aKeyErr").textContent.length > 0`, "缺 API Key 原处原因");
    const keyState = await evalJs(`(() => { const e = document.getElementById("aKeyErr");
      return {open: document.getElementById("dAgent").open, text: e.textContent,
              color: getComputedStyle(e).color, display: getComputedStyle(e).display,
              keyRow: getComputedStyle(document.getElementById("keyRow")).display,
              goBtn: !!document.getElementById("aGoQuickBtn"), hasKeyInput: !!document.getElementById("aKey"),
              guide: document.getElementById("aKeyGo").textContent}; })()`);
    const keyCalls = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.body&&x.body.act==="add"&&x.body.name==="needkey").length)`);
    check(keyState.open && keyState.text.includes("API Key") && keyState.text.includes("快速接入") && keyState.color === "rgb(192, 57, 43)" &&
      keyState.display !== "none" && keyState.keyRow !== "none" && keyState.goBtn && !keyState.hasKeyInput &&
      keyState.guide.includes("快速接入") && keyCalls === 0,
      "缺 API Key 时不再就地填 Key：说明+“去快速接入”可见，点创建原处红字且不发送 add", JSON.stringify({keyState, keyCalls}));

    // 9) 没选厂商：红字显示在厂商下拉框下，不发送 add
    await evalJs(`(() => {
      const p = document.getElementById("aProvider");
      p.value = ""; p.dispatchEvent(new Event("change", {bubbles: true}));
      const n = document.getElementById("aName");
      n.value = "noprov"; n.dispatchEvent(new Event("input", {bubbles: true}));
      document.getElementById("aCreateBtn").click();
    })()`);
    await sleep(150);
    const provState = await evalJs(`(() => { const e = document.getElementById("aProviderErr");
      return {open: document.getElementById("dAgent").open, text: e.textContent,
              color: getComputedStyle(e).color, display: getComputedStyle(e).display}; })()`);
    const provCalls = await evalJs(`fetch("/api/_acts").then(r=>r.json()).then(a=>a.filter(x=>x.body&&x.body.act==="add"&&x.body.name==="noprov").length)`);
    check(provState.open && provState.text.includes("模型厂商") && provState.color === "rgb(192, 57, 43)" &&
      provState.display !== "none" && provCalls === 0,
      "没选厂商时下拉框下红字可见且不发送 add", JSON.stringify({provState, provCalls}));

    const errors = await evalJs(`window.__browserErrors || []`);
    check(!errors.length, "浏览器无脚本异常", JSON.stringify(errors));
  } finally {
    ws.close();
    ch.proc.kill("SIGKILL");
    await sleep(200);
    server.close();
  }
}
function cleanup() {
  for (let i = 0; i < 20; i++) {
    try { fs.rmSync(TMP, {recursive: true, force: true}); return; } catch (e) {}
    const end = Date.now() + 100;
    while (Date.now() < end) {}
  }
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
