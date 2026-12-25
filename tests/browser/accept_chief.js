// 可暂停大总管界面（第一批：首页与设置）真浏览器验收。
// 运行：node tests/browser/accept_chief.js（无头 Chrome + CDP，本地假 API）
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");

const ROOT = path.resolve(__dirname, "../..");
const HTML = require("./_test_env").panelHtml();
const PROVIDERS = (() => {
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, "providers.json"), "utf8"));
  return Object.entries(cfg).filter(([, p]) => p && typeof p === "object" && p.kind)
    .map(([, p]) => Object.assign({}, p, {has_key: !p.needs_key}));
})();
const {testBase, chromePath} = require("./_test_env");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-chief-"));
const CHROME = chromePath();
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name, detail});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

// ---------- 假 API ----------
let CHIEF = {project: "hq", boss: "boss", label: "", paused: true, running: false, default_paused: true, manual_paused: false};
const PROJECTS = [
  {name: "alpha", title: "项目甲", workdir: "/tmp/alpha", pending: 0, quota: 0, statuses: ["busy"],
   boss: "boss", boss_label: "甲总管", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"},
  {name: "beta", title: "项目乙", workdir: "/tmp/beta", pending: 0, quota: 0, statuses: ["off"],
   boss: "boss", boss_label: "乙总管", boss_stopped: false, boss_running: false, boss_status: "off", boss_status_label: "已退出"}
];
let INBOX = [
  {id: "u1", project: "alpha", from: "alpha/worker", session: "worker", to: "boss", ts: "2026-12-23 09:00:00", text: "旧的已读消息", read: true},
  {id: "u2", project: "beta", from: "beta/coder", session: "coder", to: "boss", ts: "2026-12-23 09:10:00",
   text: "<b>请批准</b> https://example.com 同意并执行", read: false}
];
const ACTS = [];
let FAIL_SEND = false;
let SEND_DELAY = 0;
let HQ_BUSY = false;
function unread() { return INBOX.filter(x => !x.read).length; }
function projectRows() {
  return PROJECTS.map(p => ({
    name: p.name, title: p.title, status: "active", workdir: p.workdir, boss: p.boss,
    boss_label: p.boss_label, boss_stopped: p.boss_stopped, boss_running: p.boss_running,
    boss_status: p.boss_status, boss_status_label: p.boss_status_label,
    agents: 1, online: p.boss_running ? 1 : 0, tasks: {}, quota: 0, last: ""
  }));
}
function hqState() {
  const a = {name: "boss", kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/tmp/hq", session: "abcd1234",
    st: CHIEF.paused ? "off" : (HQ_BUSY ? "busy" : "idle"),
    status_label: CHIEF.paused ? "已退出" : (HQ_BUSY ? "正在干活" : "空闲，等你派活"), ask_text: "", boss: true, pending: "",
    summary_resumed: false, helper: false, model_error: "", queued: 0, switch_unconfirmed: false, switch_suspect: "",
    stopped: CHIEF.paused, running: CHIEF.running, quota_recovering: false, images: true,
    usage: {status: {}, balance: {available: false, reason: "测试"}}};
  return {project: "hq", agents: [a], tasks: [], log: [], running: CHIEF.running, deliverd: true, multi: true,
    storage_warning: "", usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {},
    chief: CHIEF, chief_hint: {show: false, dismissed: false}, user_unread: unread(),
    watchdog: {enabled: true, stopped: false, fails: 0}};
}
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1");
  const q = u.searchParams;
  const send = (obj, delay = 0) => setTimeout(() => {
    res.writeHead(200, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  }, delay);
  const body = () => new Promise(resolve => {
    const cs = []; req.on("data", d => cs.push(d));
    req.on("end", () => { try { resolve(JSON.parse(Buffer.concat(cs).toString())); } catch (e) { resolve({}); } });
  });
  if (u.pathname === "/") { res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"}); return res.end(HTML); }
  if (u.pathname === "/api/projects") {
    return send({multi: true, project: "hq", projects: projectRows(), backup_ok: true, backup_dir: "",
      storage_warning: "", config: {}, chief: CHIEF, chief_hint: {show: false, dismissed: false}, user_unread: unread()});
  }
  if (u.pathname === "/api/sidebar") {
    return send({multi: true, project: q.get("project") || "hq", deliverd: true,
      hq: {name: "hq", title: "大总管", workdir: "", pending: 0, statuses: [CHIEF.paused ? "off" : "idle"], agents: [],
        boss: "boss", boss_label: "", boss_stopped: CHIEF.paused, boss_running: CHIEF.running,
        boss_status: CHIEF.paused ? "off" : "idle", boss_status_label: CHIEF.paused ? "已退出" : "空闲"},
      projects: PROJECTS, archived: [], chief: CHIEF, chief_hint: {show: false, dismissed: false}, user_unread: unread()});
  }
  if (u.pathname === "/api/state") {
    const pr = q.get("project") || "hq";
    if (pr === "hq") return send(hqState());
    const imgs = pr === "alpha";   // alpha 总管支持图片；beta 总管不支持
    return send({project: pr, agents: [{name: "boss", kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/tmp/" + pr,
      session: "1111", st: "idle", status_label: "空闲", ask_text: "", boss: true, pending: "", summary_resumed: false,
      helper: false, model_error: "", queued: 0, switch_unconfirmed: false, switch_suspect: "", stopped: false,
      running: true, quota_recovering: false, images: imgs, usage: {status: {}, balance: {available: false}}}],
      tasks: [], log: [], running: true, deliverd: true, multi: true, storage_warning: "", usage_thresholds: {ok: 60, warn: 20},
      backup_ok: true, reconcile: {}, watchdog: {enabled: true, stopped: false, fails: 0}});
  }
  if (u.pathname === "/api/screen") {
    const name = q.get("name") || "";
    return send({text: name === "boss" ? "HQ-RAW-MARKER" : "RAW-" + name, suggest: ""});
  }
  if (u.pathname === "/api/conversation") {
    const name = q.get("name") || "";
    if (name === "boss") return send({available: true, messages: [{kind: "ai", text: "CONV-MARKER-hq-boss"}]});
    return send({available: false, reason: "没有会话记录"});
  }
  if (u.pathname === "/api/user_inbox") return send({items: INBOX, unread: unread()});
  if (u.pathname === "/api/pending") return send({items: []});
  if (u.pathname === "/api/providers") return send(PROVIDERS);
  if (u.pathname === "/api/agy-models") return send({ok: true, cached: true, models: []});
  if (u.pathname === "/api/teams") return send([]);
  if (u.pathname === "/api/quickconnect") return send({items: [], recommend: ""});
  if (u.pathname === "/api/env") return send({items: []});
  if (u.pathname === "/api/key_request") return send({});
  if (u.pathname === "/api/task_diff") return send({id: "", files: [], untracked: [], diff: ""});
  if (u.pathname === "/api/config") return send({config: {tmp_dir: "/tmp/hub-tmp", backup_dir: "/tmp/backup", backup_interval_min: 5,
    notify: true, notify_muted_projects: [], quota_auto_resume: true, watchdog: true, watchdog_interval_min: 10,
    watchdog_task_stale_min: 30, report_silence_min: 60, watchdog_recover_boss: true, approve_on_behalf: true,
    auto_approve_low_risk: false, auto_accept_workdir: true, approve_rules: {}}, backup_ok: true, backup_dir: ""});
  if (u.pathname === "/api/_acts") return send(ACTS);
  if (u.pathname === "/api/_inbox") return send({items: INBOX, unread: unread()});
  if (u.pathname === "/api/act") {
    body().then(async d => {
      if (d.act === "send" && FAIL_SEND && /FAILSEND/.test(String(d.text || ""))) return send({ok: false, msg: "出错：模拟发送失败"});
      ACTS.push(d);
      if (d.act === "send" && SEND_DELAY) await sleep(SEND_DELAY);
      if (d.act === "user_inbox_read") {
        let hit = 0;
        for (const e of INBOX) if ((d.all || e.id === d.id) && !e.read) { e.read = true; e.read_ts = "2026-12-23 09:30:00"; hit++; }
        return send({ok: true, msg: hit ? "已标记已读" : "没有这条未读消息"});
      }
      if (d.act === "chief_pause") {
        CHIEF = Object.assign({}, CHIEF, {paused: true, running: false, manual_paused: true});
        return send({ok: true, msg: "大总管已暂停（boss）"});
      }
      if (d.act === "chief_resume") {
        CHIEF = Object.assign({}, CHIEF, {paused: false, running: true});
        return send({ok: true, msg: "大总管已开启（boss）"});
      }
      if (d.act === "up" && d.project === "beta") {
        const p = PROJECTS.find(x => x.name === "beta");
        if (p) { p.boss_running = true; p.boss_stopped = false; p.boss_status = "idle"; p.boss_status_label = "空闲"; p.statuses = ["busy"]; }
        return send({ok: true, msg: "beta 的总管已启动"});
      }
      if (d.act === "send") {
        const pn = d.project || "hq";
        return send({ok: true, msg: `${pn}: 已排队（x），对方空闲时送达`});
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
    pending[++id] = resolve;
    ws.send(JSON.stringify({id, method, params}));
  });
  const evalJs = async expr => {
    const r = await cmd("Runtime.evaluate", {expression: expr, returnByValue: true, awaitPromise: true});
    if (r.error) throw new Error(r.error.message);
    if (r.result && r.result.exceptionDetails) {
      throw new Error(r.result.exceptionDetails.exception?.description || "JS 异常");
    }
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
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__browserErrors=[];" +
      "addEventListener('error',e=>window.__browserErrors.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__browserErrors.push(String(e.reason)));"});
    await cmd("Page.navigate", {url});
    const waitJs = async (expr, desc, ms = 8000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(100);
      }
      throw new Error("等待超时：" + desc);
    };
    await waitJs(`document.getElementById("chiefPausedBar") && document.getElementById("chiefPausedBar").style.display !== "none"` +
      ` && document.getElementById("sbHqInbox") && document.getElementById("sbHqInbox").textContent === "1" && document.querySelectorAll("#userInboxList .uimsg").length === 2`,
      "首页暂停态与消息列表");
    await sleep(300);

    // 1) 暂停时首页：顶部小字、对话区收起、发给下拉、给你的消息（纯文本、未读数）
    const p1 = await evalJs(`(() => {
      const vis = id => { const e = document.getElementById(id); return e ? getComputedStyle(e).display !== "none" : false; };
      const sel = document.getElementById("chiefTo");
      const items = [...document.querySelectorAll("#userInboxList .uimsg")];
      const html = document.getElementById("userInboxList").innerHTML;
      const text = document.getElementById("userInboxList").innerText;
      return {
        bar: vis("chiefPausedBar"), barText: document.getElementById("chiefPausedBar").textContent.trim(),
        headRow: vis("chiefHeadRow"), hqScreen: vis("hqScreen"), hqViewKeys: vis("hqViewKeys"), hqStatusbar: vis("hqStatusbar"),
        toWrap: vis("chiefToWrap"), opts: [...sel.options].map(o => [o.value, o.textContent]), selVal: sel.value,
        placeholder: document.getElementById("hqInput").placeholder,
        inboxVis: vis("userInboxBox"), n: items.length, firstWho: items[0] && items[0].querySelector(".uimeta b").textContent,
        firstText: items[0] && items[0].querySelector(".uimsgtext").textContent,
        hasBtn: items[0] && !!items[0].querySelector("button"), btnText: items[0] && items[0].querySelector("button").textContent,
        readTag: items[1] && items[1].innerText.includes("已读"),
        htmlHasImg: html.includes("<img"), htmlHasLink: html.includes("<a "), btnCount: document.querySelectorAll("#userInboxList button").length,
        sbBadge: document.getElementById("sbHqInbox").textContent, sbVis: getComputedStyle(document.getElementById("sbHqInbox")).display
      };
    })()`);
    check(p1.bar && p1.barText.includes("大总管已暂停") && p1.barText.includes("开启") &&
      !p1.headRow && !p1.hqScreen && !p1.hqViewKeys && !p1.hqStatusbar && p1.toWrap &&
      p1.opts.map(o => o[0]).join(",") === "alpha,beta" && p1.selVal === "alpha" &&
      p1.opts[0][1].includes("项目甲") && p1.opts[0][1].includes("甲总管") && p1.placeholder.includes("给项目总管发消息") &&
      p1.inboxVis && p1.n === 2 && p1.firstWho === "项目 beta · 会话 coder" &&
      p1.firstText === "<b>请批准</b> https://example.com 同意并执行" &&
      p1.hasBtn && p1.btnText === "标为已读" && p1.readTag && !p1.htmlHasImg && !p1.htmlHasLink && p1.btnCount === 1 &&
      p1.sbBadge === "1" && p1.sbVis !== "none",
      "暂停时：顶部“大总管已暂停 · 开启”，对话区收起，输入框前“发给：[项目总管下拉]”默认第一个；给你的消息纯文本（不解析 HTML/链接、未读按钮“标为已读”、已读标签“已读”）；侧栏数字只算未读",
      JSON.stringify(p1));

    // 2) 标记已读：侧栏与列表未读数归零；刷新后仍是已读
    const p2 = await evalJs(`(async () => {
      document.querySelector("#userInboxList .uimsg button").click();
      await new Promise(r => setTimeout(r, 500));
      const acts = await (await fetch("/api/_acts")).json();
      const readAct = acts.filter(a => a.act === "user_inbox_read").slice(-1)[0] || {};
      const items = [...document.querySelectorAll("#userInboxList .uimsg")];
      return {readAct, btnCount: document.querySelectorAll("#userInboxList button").length,
        tags: items.map(x => x.innerText.includes("已读")), sb: document.getElementById("sbHqInbox").textContent,
        sbVis: getComputedStyle(document.getElementById("sbHqInbox")).display,
        unreadTag: document.getElementById("userInboxUnread").textContent};
    })()`);
    await cmd("Page.reload", {});
    await waitJs(`document.getElementById("chiefPausedBar") && document.getElementById("chiefPausedBar").style.display !== "none"` +
      ` && document.querySelectorAll("#userInboxList .uimsg").length === 2`, "刷新后暂停态与列表");
    await sleep(500);
    const p2b = await evalJs(`({btnCount: document.querySelectorAll("#userInboxList button").length,
      sb: document.getElementById("sbHqInbox").textContent, sbVis: getComputedStyle(document.getElementById("sbHqInbox")).display,
      unreadTag: document.getElementById("userInboxUnread").style.display,
      sel: document.getElementById("chiefTo").value, pausedBar: getComputedStyle(document.getElementById("chiefPausedBar")).display})`);
    check(p2.readAct.act === "user_inbox_read" && p2.readAct.id === "u2" && p2.btnCount === 0 &&
      p2.tags.every(Boolean) && p2.sb === "" && p2.sbVis === "none" && p2.unreadTag.includes("未读") === false &&
      p2b.btnCount === 0 && p2b.sb === "" && p2b.sbVis === "none" && p2b.sel === "alpha" && p2b.pausedBar !== "none",
      "点“已读”调 user_inbox_read，列表变已读、侧栏未读数消失；刷新后状态保持、暂停态不跳",
      JSON.stringify({p2, p2b}));

    // 3) 记忆最近用过的项目；记的项目被删就换第一个；轮询不清输入、不收起下拉
    await evalJs(`localStorage.setItem("hubChiefToProject", "beta")`);
    await cmd("Page.reload", {});
    await waitJs(`document.getElementById("chiefTo") && document.getElementById("chiefTo").value === "beta"`, "刷新后记住 beta");
    await sleep(300);
    const p3 = await evalJs(`(async () => {
      const sel = document.getElementById("chiefTo"), inp = document.getElementById("hqInput");
      window.__selNode = sel;
      inp.value = "正在输入的字";
      const before = {val: sel.value, opts: sel.innerHTML};
      await new Promise(r => setTimeout(r, 3200));
      const afterPoll = {sameNode: document.getElementById("chiefTo") === window.__selNode, val: sel.value, input: inp.value,
        optsSame: sel.innerHTML === before.opts};
      // 直接改页面下拉为 alpha 并触发 change，写入浏览器记忆
      sel.value = "alpha"; sel.dispatchEvent(new Event("change"));
      const stored = localStorage.getItem("hubChiefToProject");
      return {before, afterPoll, stored};
    })()`);
    PROJECTS.shift();  // 删掉 alpha（记忆里的项目）
    await evalJs(`refreshHome(); loadSidebar(); true`);
    await sleep(400);
    const p3b = await evalJs(`({val: document.getElementById("chiefTo").value, opts: [...document.getElementById("chiefTo").options].map(o => o.value),
      stored: localStorage.getItem("hubChiefToProject")})`);
    PROJECTS.unshift({name: "alpha", title: "项目甲", workdir: "/tmp/alpha", pending: 0, quota: 0, statuses: ["busy"],
      boss: "boss", boss_label: "甲总管", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"});
    await evalJs(`refreshHome(); loadSidebar(); true`);
    await sleep(300);
    check(p3.before.val === "beta" && p3.afterPoll.sameNode && p3.afterPoll.val === "beta" &&
      p3.afterPoll.input === "正在输入的字" && p3.afterPoll.optsSame && p3.stored === "alpha" &&
      p3b.val === "beta" && p3b.opts.join(",") === "beta" && p3b.stored === "beta",
      "下拉记住最近用过的项目（刷新还在）；记的项目已删则换第一个；轮询刷新不清输入字也不重建下拉",
      JSON.stringify({p3, p3b}));

    // 4) 选中的总管没启动：原处说明 + 启动按钮；没启动时发送不丢字并说明原因；启动后可发送
    const p4 = await evalJs(`(async () => {
      const sel = document.getElementById("chiefTo"), inp = document.getElementById("hqInput");
      inp.value = ""; document.getElementById("hqSendErr").textContent = "";
      sel.value = "beta"; sel.dispatchEvent(new Event("change"));
      const notice = document.getElementById("chiefNotice");
      const n0 = {vis: getComputedStyle(notice).display !== "none", text: notice.innerText,
        hasBtn: !!notice.querySelector("button")};
      inp.value = "先别发出去";
      const beforeSend = (await (await fetch("/api/_acts")).json()).length;
      await hqSend();
      const acts1 = await (await fetch("/api/_acts")).json();
      const blocked = {sent: acts1.slice(beforeSend).some(a => a.act === "send"), input: inp.value,
        err: document.getElementById("hqSendErr").textContent};
      notice.querySelector("button").click();
      await new Promise(r => setTimeout(r, 600));
      const acts2 = await (await fetch("/api/_acts")).json();
      const up = acts2.filter(a => a.act === "up").slice(-1)[0] || {};
      const n1 = {vis: getComputedStyle(document.getElementById("chiefNotice")).display !== "none"};
      await hqSend();
      await new Promise(r => setTimeout(r, 400));
      const acts3 = await (await fetch("/api/_acts")).json();
      const sent = acts3.filter(a => a.act === "send").slice(-1)[0] || {};
      return {n0, blocked, up, n1, sent, inputAfter: inp.value, errAfter: document.getElementById("hqSendErr").textContent};
    })()`);
    check(p4.n0.vis && p4.n0.text.includes("项目乙") && p4.n0.text.includes("乙总管") && p4.n0.text.includes("没启动") && p4.n0.hasBtn &&
      !p4.blocked.sent && p4.blocked.input === "先别发出去" && p4.blocked.err.includes("没启动") &&
      p4.up.act === "up" && p4.up.project === "beta" && p4.up.name === "boss" && !p4.n1.vis &&
      p4.sent.act === "send" && p4.sent.project === "beta" && p4.sent.name === "boss" && p4.sent.text === "先别发出去" &&
      p4.inputAfter === "" && p4.errAfter === "",
      "选中的总管没启动：原处说明并给“启动”；此时发送不发出去、输入字保留并说明原因；点启动后可正常发送到该项目总管",
      JSON.stringify(p4));

    // 5) 发送失败保留文字与原因；成功才清空（发给项目总管 / 发给大总管）
    FAIL_SEND = true;
    const p5 = await evalJs(`(async () => {
      const sel = document.getElementById("chiefTo"), inp = document.getElementById("hqInput");
      sel.value = "alpha"; sel.dispatchEvent(new Event("change"));
      inp.value = "FAILSEND 留着"; document.getElementById("hqSendErr").textContent = "";
      await hqSend();
      const fail1 = {input: inp.value, err: document.getElementById("hqSendErr").textContent};
      inp.value = "正常发给项目"; await hqSend(); await new Promise(r => setTimeout(r, 200));
      const ok1 = {input: inp.value, err: document.getElementById("hqSendErr").textContent,
        last: (await (await fetch("/api/_acts")).json()).filter(a => a.act === "send").slice(-1)[0] || {}};
      return {fail1, ok1};
    })()`);
    FAIL_SEND = false;
    await evalJs(`(async () => { document.querySelector("#chiefPausedBar a").click(); await new Promise(r => setTimeout(r, 700)); return true; })()`);
    await waitJs(`getComputedStyle(document.getElementById("chiefPausedBar")).display === "none" &&
      getComputedStyle(document.getElementById("chiefHeadRow")).display !== "none"`, "开启大总管后恢复对话区");
    FAIL_SEND = true;
    const p5b = await evalJs(`(async () => {
      const inp = document.getElementById("hqInput");
      inp.value = "FAILSEND 给大总管"; document.getElementById("hqSendErr").textContent = "";
      await hqSend();
      const fail2 = {input: inp.value, err: document.getElementById("hqSendErr").textContent};
      await new Promise(r => setTimeout(r, 300));
      return {fail2};
    })()`);
    FAIL_SEND = false;
    const p5c = await evalJs(`(async () => {
      const inp = document.getElementById("hqInput");
      inp.value = "正常发给大总管"; await hqSend(); await new Promise(r => setTimeout(r, 300));
      const acts = await (await fetch("/api/_acts")).json();
      return {input: inp.value, err: document.getElementById("hqSendErr").textContent,
        last: acts.filter(a => a.act === "send").slice(-1)[0] || {}};
    })()`);
    check(p5.fail1.input === "FAILSEND 留着" && p5.fail1.err.includes("模拟发送失败") &&
      p5.ok1.input === "" && p5.ok1.err === "" && p5.ok1.last.project === "alpha" && p5.ok1.last.name === "boss" &&
      p5.ok1.last.text === "正常发给项目" &&
      p5b.fail2.input === "FAILSEND 给大总管" && p5b.fail2.err.includes("模拟发送失败") &&
      p5c.input === "" && p5c.err === "" && p5c.last.project === "hq" && p5c.last.name === "boss" && p5c.last.text === "正常发给大总管",
      "发送失败时输入框的字保留、原因显示在原处；成功才清空（项目总管与大总管都如此）",
      JSON.stringify({p5, p5b, p5c}));

    // 6) 没暂停时只多“暂停大总管”；只是开着没干活时暂停不弹确认，忙碌/等确认才提示“会中断当前工作”
    const p6 = await evalJs(`(async () => {
      const vis = id => { const e = document.getElementById(id); return e ? getComputedStyle(e).display !== "none" : false; };
      const normal = {bar: vis("chiefPausedBar"), head: vis("chiefHeadRow"), title: document.getElementById("chiefTitle").textContent,
        pauseBtn: document.getElementById("chiefPauseBtn").textContent, toWrap: vis("chiefToWrap"),
        keys: vis("hqViewKeys"), placeholder: document.getElementById("hqInput").placeholder};
      const origConfirm = window.confirm; const confirms = [];
      window.confirm = m => { confirms.push(String(m)); return false; };
      const c0 = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "chief_pause").length;
      document.getElementById("chiefPauseBtn").click();
      await new Promise(r => setTimeout(r, 700));
      const c1 = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "chief_pause").length;
      const idlePause = {confirms: confirms.slice(), delta: c1 - c0, bar: vis("chiefPausedBar"), head: vis("chiefHeadRow")};
      document.querySelector("#chiefPausedBar a").click();
      await new Promise(r => setTimeout(r, 700));
      const resumed = {bar: vis("chiefPausedBar"), head: vis("chiefHeadRow")};
      window.confirm = origConfirm;
      return {normal, idlePause, resumed};
    })()`);
    HQ_BUSY = true;
    const p6b = await evalJs(`(async () => {
      await refreshHqState(); await new Promise(r => setTimeout(r, 300));
      const vis = id => { const e = document.getElementById(id); return e ? getComputedStyle(e).display !== "none" : false; };
      const origConfirm = window.confirm; const confirms = [];
      window.confirm = m => { confirms.push(String(m)); return false; };
      const c0 = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "chief_pause").length;
      document.getElementById("chiefPauseBtn").click();
      await new Promise(r => setTimeout(r, 400));
      const cancel = {confirms: confirms.slice(), barHidden: getComputedStyle(document.getElementById("chiefPausedBar")).display === "none"};
      const c1 = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "chief_pause").length;
      window.confirm = m => { confirms.push(String(m)); return true; };
      document.getElementById("chiefPauseBtn").click();
      await new Promise(r => setTimeout(r, 700));
      const c2 = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "chief_pause").length;
      const paused = {bar: vis("chiefPausedBar"), head: vis("chiefHeadRow"), toWrap: vis("chiefToWrap"),
        hqScreen: vis("hqScreen"), sel: document.getElementById("chiefTo").value};
      window.confirm = origConfirm;
      return {cancel, cancelDelta: c1 - c0, pauseDelta: c2 - c1, paused};
    })()`);
    HQ_BUSY = false;
    check(p6.normal.bar === false && p6.normal.head && p6.normal.title.includes("与大总管对话") &&
      p6.normal.pauseBtn === "暂停大总管" && !p6.normal.toWrap && p6.normal.keys && p6.normal.placeholder.includes("给大总管发消息") &&
      p6.idlePause.confirms.length === 0 && p6.idlePause.delta === 1 && p6.idlePause.bar && !p6.idlePause.head &&
      p6.resumed.bar === false && p6.resumed.head &&
      p6b.cancel.confirms.length === 1 && p6b.cancel.confirms[0].includes("会中断当前工作") &&
      p6b.cancel.barHidden && p6b.cancelDelta === 0 && p6b.pauseDelta === 1 &&
      p6b.paused.bar && !p6b.paused.head && p6b.paused.toWrap && !p6b.paused.hqScreen && p6b.paused.sel === "alpha",
      "没暂停时首页和原来一样只多“暂停大总管”；只是开着没干活时暂停不提示，忙碌/等确认时才先提示“会中断当前工作”（取消不暂停，确认才暂停）",
      JSON.stringify({p6, p6b}));

    // 7) 设置里勾选框文字“开启大总管”，和首页按钮同一动作；状态同步
    const p7 = await evalJs(`(async () => {
      const acts0 = await (await fetch("/api/_acts")).json();
      const r0 = acts0.filter(a => a.act === "chief_resume").length, p0 = acts0.filter(a => a.act === "chief_pause").length;
      await openSettings(); await new Promise(r => setTimeout(r, 120));
      const cb = document.getElementById("cfgChief");
      const s0 = {checked: cb.checked, state: document.getElementById("cfgChiefState").textContent,
        label: cb.parentElement.textContent.trim(), dlgText: document.getElementById("dSettings").innerText};
      const origConfirm = window.confirm; const confirms = [];
      window.confirm = m => { confirms.push(String(m)); return true; };
      cb.checked = true; cb.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 800));
      const s1 = {checked: cb.checked, state: document.getElementById("cfgChiefState").textContent,
        open: document.getElementById("dSettings").open};
      document.getElementById("dSettings").close();
      const home1 = {barHidden: getComputedStyle(document.getElementById("chiefPausedBar")).display === "none",
        head: getComputedStyle(document.getElementById("chiefHeadRow")).display !== "none"};
      await openSettings(); await new Promise(r => setTimeout(r, 120));
      const cb2 = document.getElementById("cfgChief");
      const s2 = {checked: cb2.checked, state: document.getElementById("cfgChiefState").textContent};
      cb2.checked = false; cb2.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 800));
      const s3 = {checked: cb2.checked, state: document.getElementById("cfgChiefState").textContent,
        confirms: confirms.slice()};
      document.getElementById("dSettings").close();
      window.confirm = origConfirm;
      const home2 = {bar: getComputedStyle(document.getElementById("chiefPausedBar")).display !== "none",
        toWrap: getComputedStyle(document.getElementById("chiefToWrap")).display !== "none"};
      const acts = await (await fetch("/api/_acts")).json();
      return {s0, s1, home1, s2, s3, home2,
        resumes: acts.filter(a => a.act === "chief_resume").length - r0,
        pauses: acts.filter(a => a.act === "chief_pause").length - p0};
    })()`);
    check(!p7.s0.checked && p7.s0.state.includes("已暂停") && p7.s0.label.includes("开启大总管") &&
      !p7.s0.label.includes("开 / 关") && p7.s0.dlgText.includes("替你盯所有项目的助理") &&
      p7.s1.checked && p7.s1.state.includes("开") && p7.s1.open && p7.home1.barHidden && p7.home1.head &&
      p7.s2.checked && p7.s3.checked === false && p7.s3.state.includes("已暂停") &&
      p7.s3.confirms.length === 0 &&
      p7.home2.bar && p7.home2.toWrap && p7.resumes === 1 && p7.pauses === 1,
      "设置里“开启大总管”勾选框与首页按钮同一动作（勾上开→chief_resume，取消关→chief_pause；闲时不用确认），状态和首页同步",
      JSON.stringify(p7));

    // 8) 切项目、切回首页：暂停状态和下拉选择不乱跳；没暂停时旧用户看不出别的变化
    const p8 = await evalJs(`(async () => {
      document.getElementById("hqInput").value = "草稿别丢";
      location.hash = "#/p/alpha"; await new Promise(r => setTimeout(r, 600));
      const inProj = {home: getComputedStyle(document.getElementById("home")).display, view: getComputedStyle(document.getElementById("projectView")).display};
      location.hash = "#/"; await new Promise(r => setTimeout(r, 700));
      const back = {pausedBar: getComputedStyle(document.getElementById("chiefPausedBar")).display !== "none",
        head: getComputedStyle(document.getElementById("chiefHeadRow")).display !== "none",
        toWrap: getComputedStyle(document.getElementById("chiefToWrap")).display !== "none",
        sel: document.getElementById("chiefTo").value,
        opts: [...document.getElementById("chiefTo").options].map(o => o.value)};
      return {inProj, back};
    })()`);
    check(p8.inProj.home === "none" && p8.inProj.view !== "none" &&
      p8.back.pausedBar && !p8.back.head && p8.back.toWrap && p8.back.sel === "alpha" &&
      p8.back.opts.join(",") === "alpha,beta",
      "切到项目再回到首页：暂停状态和下拉选择不乱跳", JSON.stringify(p8));

    // 9) 重复发送保护（连按两次回车只发一份，按钮禁用变灰/发送中）；等待期间新打的字/新加附件不被清掉
    SEND_DELAY = 600;
    const s1 = await evalJs(`(async () => {
      const inp = document.getElementById("hqInput"), btn = document.getElementById("hqSendBtn");
      const acts = async () => (await (await fetch("/api/_acts")).json()).filter(a => a.act === "send");
      const before = (await acts()).length;
      inp.focus(); inp.value = "第一句";
      const ev = () => new KeyboardEvent("keydown", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true});
      inp.dispatchEvent(ev()); inp.dispatchEvent(ev());
      await new Promise(r => setTimeout(r, 60));
      const during = {disabled: btn.disabled, text: btn.textContent, opacity: getComputedStyle(btn).opacity};
      await new Promise(r => setTimeout(r, 720));
      const sends = (await acts()).slice(before);
      const after = {input: inp.value, disabled: btn.disabled, text: btn.textContent, count: sends.length, last: sends[0] || {}};
      return {during, after};
    })()`);
    const s2 = await evalJs(`(async () => {
      const inp = document.getElementById("hqInput"), st = ATTACH.hqInput;
      const acts = async () => (await (await fetch("/api/_acts")).json()).filter(a => a.act === "send");
      const before = (await acts()).length;
      inp.value = "旧内容";
      st.items = [{id: "a1", status: "done", path: "/tmp/a1.png", url: "blob:a1", owner: "boss"}];
      updateAttachUI("hqInput");
      const p = hqSend();
      await new Promise(r => setTimeout(r, 100));
      inp.value = "等待时新打的字";
      st.items.push({id: "a2", status: "done", path: "/tmp/a2.png", url: "blob:a2", owner: "boss"});
      updateAttachUI("hqInput");
      await p;
      const sends = (await acts()).slice(before);
      return {input: inp.value, attIds: st.items.map(x => x.id), count: sends.length, last: sends[0] || {}};
    })()`);
    const s3 = await evalJs(`(async () => {
      const inp = document.getElementById("hqInput"), st = ATTACH.hqInput;
      st.items = [{id: "a3", status: "done", path: "/tmp/a3.png", url: "blob:a3", owner: "boss"}];
      inp.value = "带图";
      updateAttachUI("hqInput");
      const before = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "send").length;
      await hqSend();
      const after = (await (await fetch("/api/_acts")).json()).filter(a => a.act === "send").length;
      return {input: inp.value, items: st.items.length, count: after - before};
    })()`);
    const s4 = await evalJs(`(async () => {
      document.querySelector("#chiefPausedBar a").click();
      await new Promise(r => setTimeout(r, 700));
      const inp = document.getElementById("hqInput"), btn = document.getElementById("hqSendBtn");
      const acts = async () => (await (await fetch("/api/_acts")).json()).filter(a => a.act === "send");
      const before = (await acts()).length;
      inp.focus(); inp.value = "给大总管旧字";
      const ev = () => new KeyboardEvent("keydown", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true});
      inp.dispatchEvent(ev()); inp.dispatchEvent(ev());
      await new Promise(r => setTimeout(r, 60));
      const during = {disabled: btn.disabled, text: btn.textContent};
      inp.value = "给大总管旧字\\n等待时新打的给大总管";  // 接着原文往后打：只留新打的
      await new Promise(r => setTimeout(r, 740));
      const sends = (await acts()).slice(before);
      return {during, input: inp.value, disabled: btn.disabled, text: btn.textContent, count: sends.length, last: sends[0] || {}};
    })()`);
    SEND_DELAY = 0;
    check(s1.during.disabled && s1.during.text === "发送中…" && parseFloat(s1.during.opacity) < 1 &&
      s1.after.count === 1 && s1.after.input === "" && !s1.after.disabled && s1.after.text === "发送" &&
      s1.after.last.text === "第一句" &&
      s2.input === "等待时新打的字" && s2.attIds.join(",") === "a2" && s2.count === 1 &&  // 发过的 a1 清掉，新加的 a2 留着
      s2.last.text.includes("旧内容") && s2.last.text.includes("/tmp/a1.png") &&
      s3.input === "" && s3.items === 0 && s3.count === 1 &&
      s4.during.disabled && s4.during.text === "发送中…" && s4.count === 1 &&
      s4.last.project === "hq" && s4.last.text === "给大总管旧字" &&
      s4.input === "等待时新打的给大总管" && !s4.disabled && s4.text === "发送",
      "发送中保护：连按两次回车只发一份、按钮变灰“发送中…”；等待期间新打的字/新加附件不清空（暂停与未暂停都如此），内容没变才清空",
      JSON.stringify({s1, s2, s3, s4}));

    // 10) 暂停时按选中的项目总管判断能否发图；换收件人提示跟着变
    const cap1 = await evalJs(`(async () => {
      const oc = window.confirm; window.confirm = () => true;
      document.getElementById("chiefPauseBtn").click();
      await new Promise(r => setTimeout(r, 700));
      window.confirm = oc;
      const inp = document.getElementById("hqInput"), hint = document.getElementById("hqImgHint");
      const sel = document.getElementById("chiefTo");
      // 草稿/附件按收件人分开：先清掉前面测试留下的首页草稿
      Object.keys(DRAFTS).forEach(k => { if (/^(h|to):/.test(k)) DRAFTS[k] = ""; });
      Object.keys(ATTACH_BUCKETS).forEach(k => { if (/^(h|to):/.test(k)) ATTACH_BUCKETS[k].items = []; });
      sel.value = "alpha"; sel.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 400));
      const alpha = {hint: hint.textContent, send: attachCap("hqInput").send, images: attachAgent("hqInput").images};
      sel.value = "beta"; sel.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 500));
      const beta = {hint: hint.textContent, send: attachCap("hqInput").send, images: attachAgent("hqInput").images};
      inp.value = "发图";
      const bst = ATTACH.hqInput;
      bst.items = [{id: "img1", status: "done", path: "/tmp/b.png", url: "blob:b", owner: "boss"}];
      updateAttachUI("hqInput");
      const acts = async () => (await (await fetch("/api/_acts")).json()).filter(a => a.act === "send");
      const b0 = (await acts()).length;
      await hqSend();
      const blocked = {count: (await acts()).length - b0, input: inp.value, toast: document.getElementById("toast").textContent, items: bst.items.length};
      sel.value = "alpha"; sel.dispatchEvent(new Event("change"));
      await new Promise(r => setTimeout(r, 400));
      const back = {hint: hint.textContent, send: attachCap("hqInput").send, images: attachAgent("hqInput").images};
      inp.value = "发图";
      const ast = ATTACH.hqInput;
      ast.items = [{id: "img2", status: "done", path: "/tmp/b.png", url: "blob:b", owner: "boss"}];
      updateAttachUI("hqInput");
      const b1 = (await acts()).length;
      await hqSend();
      const sent = (await acts()).slice(b1);
      const betaDraft = DRAFTS[draftKey("to", "beta", "")];
      return {alpha, beta, blocked, back, sent, inputAfter: inp.value, itemsAfter: ast.items.length, betaDraft};
    })()`);
    check(cap1.alpha.send && cap1.alpha.images === true && cap1.alpha.hint === "" &&
      cap1.beta.send === false && cap1.beta.images === false && cap1.beta.hint === "该会话暂不支持图片" &&
      cap1.blocked.count === 0 && cap1.blocked.input === "发图" && cap1.blocked.items === 1 && cap1.blocked.toast.includes("不支持图片") &&
      cap1.back.send && cap1.back.images === true && cap1.back.hint === "" &&
      cap1.sent.length === 1 && cap1.sent[0].project === "alpha" && cap1.sent[0].text.includes("发图") &&
      cap1.sent[0].text.includes("/tmp/b.png") && cap1.inputAfter === "" && cap1.itemsAfter === 0 &&
      cap1.betaDraft === "发图",
      "暂停时能否发图按选中的项目总管判断（alpha 支持/beta 不支持），换收件人提示跟着变；不支持时带图发送被拦、文字保留；另一个收件人的草稿/附件分开留着",
      JSON.stringify(cap1));

    // 11) 给你的消息很多（60 条）@900px：列表限高自己滚动、输入框始终可见；默认只显示未读+最近 3 条已读，其余展开
    const OLD_INBOX = INBOX.slice();
    INBOX = Array.from({length: 60}, (_, i) => ({
      id: "n" + i, project: i % 2 ? "beta" : "alpha", from: "alpha/w" + i, session: "w" + i, to: "boss",
      ts: "2026-12-23 09:" + String(10 + Math.floor(i / 10)).padStart(2, "0") + ":00",
      text: "第 " + (i + 1) + " 条消息", read: i < 58
    }));
    await cmd("Emulation.setDeviceMetricsOverride", {width: 900, height: 760, deviceScaleFactor: 1, mobile: false});
    await sleep(200);
    const ib60 = await evalJs(`(async () => {
      inboxExpanded = false; LAST_INBOX_JSON = "";
      await loadUserInbox(); await new Promise(r => setTimeout(r, 150));
      const list = document.getElementById("userInboxList"), inp = document.getElementById("hqInput"), btn = document.getElementById("hqSendBtn");
      const count = () => list.querySelectorAll(".uimsg").length;
      const vis = () => {
        const ir = inp.getBoundingClientRect(), br = btn.getBoundingClientRect();
        return {inTop: ir.top >= 0 && ir.bottom <= innerHeight && ir.height > 0,
          btnIn: br.top >= 0 && br.bottom <= innerHeight && br.width > 0,
          listH: list.clientHeight, listSH: list.scrollHeight, scrollable: list.scrollHeight > list.clientHeight,
          maxH: getComputedStyle(list).maxHeight};
      };
      const d0 = Object.assign({n: count(), more: (document.getElementById("userInboxMore") || {}).textContent || "",
        unread: document.getElementById("userInboxUnread").textContent}, vis());
      document.getElementById("userInboxMore").click(); await new Promise(r => setTimeout(r, 100));
      const d1 = Object.assign({n: count(), more: (document.getElementById("userInboxMore") || {}).textContent || ""}, vis());
      document.getElementById("userInboxMore").click(); await new Promise(r => setTimeout(r, 100));
      const d2 = {n: count()};
      return {win: innerWidth, d0, d1, d2};
    })()`);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
    await sleep(150);
    INBOX = OLD_INBOX;
    check(ib60.win === 900 && ib60.d0.n === 5 && ib60.d0.more.includes("展开其余 55 条") &&
      ib60.d0.unread === "未读 2" && parseFloat(ib60.d0.maxH) <= 760 - 420 && !ib60.d0.scrollable &&  // 暂停时用满空处，默认几条不用滚
      ib60.d0.inTop && ib60.d0.btnIn &&
      ib60.d1.n === 60 && ib60.d1.more === "收起" && ib60.d1.scrollable && ib60.d1.inTop && ib60.d1.btnIn &&
      ib60.d2.n === 5,
      "给你的消息很多（60 条）时 @900px：默认只显示 2 条未读+最近 3 条已读（其余“展开其余 55 条”），展开显示 60 条可收起；列表限高自己滚动，输入框始终可见",
      JSON.stringify(ib60));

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
