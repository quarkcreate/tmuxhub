// 建议回复的灰字。会话状态、屏幕、发送都是假接口；鼠标点击和按键用 CDP 送真事件。
// SUG_ROOT 指到旧代码时应当失败（用来确认这些检查不是摆设）。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");
const {testBase, chromePath} = require("./_test_env");

const ROOT = process.env.SUG_ROOT || path.resolve(__dirname, "../..");
const RAW = fs.readFileSync(path.join(ROOT, "ui.html"), "utf8");
const EN = JSON.stringify(JSON.parse(fs.readFileSync(path.join(ROOT, "lang", "en.json"), "utf8"))).replace(/</g, "\\u003c");
const TMP = fs.mkdtempSync(path.join(testBase(), "ui-321-tmp-"));
const SHOTS = process.env.SHOT_DIR || path.join(testBase(), "ui-321");
fs.mkdirSync(SHOTS, {recursive: true});
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail !== undefined ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

const SG = {};       // "项目/会话" → 屏幕上的灰字
const asked = {};    // 同上 → 问过几次
const MOCK = {lang: "zh", paused: false, acts: [], actFail: false, actDelay: 0, onlyCalls: 0, fullHq: 0, find: "found"};
const agent = (name, extra = {}) => Object.assign({
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/mock", session: "1234abcd",
  st: "idle", status_label: "空闲", ask_text: "", ask_choice: "", ask_sig: "", ask_raw_sig: "",
  boss: false, pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false, running: true,
  started: true, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const agents = () => [agent("worker", {boss: true}), agent("other")];
const chief = () => ({paused: MOCK.paused, boss: "worker", running: true});
const row = name => ({name, title: "项目 " + name, status: "active", boss: "worker", workdir: "/mock/" + name, quota: 0, pending: 0,
  boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"});

const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1"), q = u.searchParams, pr = q.get("project") || "hq";
  const send = (obj, code = 200) => {
    res.writeHead(code, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  };
  const chunks = [];
  req.on("data", d => chunks.push(d));
  req.on("end", () => {
    if (u.pathname === "/") {
      res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"});
      return res.end(RAW.replace("/*EN*/{}/*EN*/", EN).replace('/*LANG*/""/*LANG*/', JSON.stringify(MOCK.lang)));
    }
    if (u.pathname === "/api/find_file") {
      return send({ok: true, found: MOCK.find === "found", reason: MOCK.find, message: "说明",
        path: MOCK.find === "found" ? "/real/" + q.get("name") : ""});
    }
    if (u.pathname === "/api/upload") return send({ok: true, path: "/copies/img.png", name: "img.png", size: 1, copy: true});
    if (u.pathname === "/api/projects") {
      return send({multi: true, project: "hq", projects: [row("p1"), row("p2")], version: "1.4.3", backup_ok: true, backup_dir: "",
        platform: "mac", tmux_session: "hub-hq", storage_warning: "", config: {}, chief: chief(),
        chief_hint: {show: false, dismissed: false}, user_unread: 0});
    }
    if (u.pathname === "/api/sidebar") {
      const ags = agents();
      const full = n => Object.assign(row(n), {agents: ags, statuses: ags.map(a => a.st), names: ags.map(a => ({name: a.name, label: ""}))});
      return send({multi: true, project: pr, deliverd: true, platform: "mac", tmux_session: "hub-" + pr,
        hq: Object.assign(full("hq"), {title: "大总管", workdir: ""}), projects: [full("p1"), full("p2")], archived: [], chief: chief(),
        chief_hint: {show: false, dismissed: false}, user_unread: 0});
    }
    if (u.pathname === "/api/state") {
      return send({project: pr, platform: "mac", tmux_session: "hub-" + pr, agents: agents(), tasks: [], log: [],
        running: true, deliverd: true, multi: true, version: "1.4.3", iterm_hint: {available: false}, storage_warning: "",
        usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {}, watchdog: {enabled: true, stopped: false, fails: 0}, chief: chief()});
    }
    if (u.pathname === "/api/screen") {
      const key = pr + "/" + q.get("name");
      asked[key] = (asked[key] || 0) + 1;
      if (q.get("only") === "suggest") { MOCK.onlyCalls++; return send({suggest: SG[key] || ""}); }
      return send({text: "屏幕", suggest: SG[key] || ""});
    }
    if (u.pathname === "/api/act") {
      const d = JSON.parse(Buffer.concat(chunks).toString() || "{}");
      if (d.act === "send") MOCK.acts.push(d);
      const reply = MOCK.actFail ? {ok: false, msg: "没发出去"} : {ok: true, msg: "消息已排队"};
      return setTimeout(() => send(reply), MOCK.actDelay);
    }
    if (u.pathname === "/api/conversation") return send({available: false, reason: "没有", started: false});
    if (u.pathname === "/api/pending" || u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
    if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
    if (u.pathname === "/api/providers" || u.pathname === "/api/teams") return send([]);
    if (u.pathname === "/api/config") return send({config: {}, version: "1.4.3", backup_ok: true, backup_dir: ""});
    if (u.pathname === "/api/env") return send({items: []});
    if (u.pathname === "/api/key_request") return send({});
    send({error: "not found"}, 404);
  });
});

function chrome() {
  const userDir = fs.mkdtempSync(path.join(TMP, "chrome-"));
  const p = spawn(chromePath(), ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-background-networking", "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding", "--use-mock-keychain", "--password-store=basic",
    "--remote-debugging-port=0", "--user-data-dir=" + userDir, "about:blank"], {stdio: ["ignore", "ignore", "pipe"]});
  let err = "";
  p.stderr.on("data", d => { err += d.toString(); });
  const portFile = path.join(userDir, "DevToolsActivePort");
  return (async () => {
    for (let i = 0; i < 150; i++) {
      if (fs.existsSync(portFile)) {
        const port = fs.readFileSync(portFile, "utf8").split("\n")[0].trim();
        if (port) return {proc: p, port};
      }
      if (p.exitCode !== null) break;
      await sleep(100);
    }
    p.kill();
    throw new Error("Chrome 没起来：" + err.slice(-800));
  })();
}
async function cdp(port) {
  const t = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method: "PUT"})).json();
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let id = 0; const pending = {};
  ws.onmessage = e => { const m = JSON.parse(e.data); if (pending[m.id]) { const r = pending[m.id]; delete pending[m.id]; r(m); } };
  const cmd = (method, params = {}) => new Promise(resolve => { pending[++id] = resolve; ws.send(JSON.stringify({id, method, params})); });
  const evalJs = async expr => {
    const r = await cmd("Runtime.evaluate", {expression: expr, returnByValue: true, awaitPromise: true});
    if (r.error) throw new Error(r.error.message);
    if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || "JS 异常");
    return r.result.result ? r.result.result.value : undefined;
  };
  const shot = async name => {
    const r = await cmd("Page.captureScreenshot", {format: "png"});
    fs.writeFileSync(path.join(SHOTS, name), Buffer.from(r.result.data, "base64"));
  };
  return {ws, cmd, evalJs, shot};
}

const FILES = path.join(TMP, "files");
fs.mkdirSync(path.join(FILES, "夹"), {recursive: true});
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==", "base64");
const make = (name, data = "x") => { const f = path.join(FILES, name); fs.writeFileSync(f, data); return f; };

async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  let ws;
  try {
    const c = await cdp(ch.port);
    ws = c.ws;
    const {cmd, evalJs, shot} = c;
    const state = () => evalJs(`({hash: location.hash, input: $("input").value, hq: $("hqInput").value, ph: $("hqInput").placeholder,
      focus: document.activeElement && document.activeElement.id, errs: window.__errs})`);
    const waitJs = async (expr, desc, ms = 9000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(50);
      }
      return false;
    };
    const must = async (expr, desc, ms) => { check(await waitJs(expr, desc, ms), desc, JSON.stringify(await state())); };
    // 等这个框的灰字再被问两次（页面上该变的都变完了）
    const polls = async (key, n = 2) => {
      const from = asked[key] || 0, end = Date.now() + 15000;
      while ((asked[key] || 0) < from + n && Date.now() < end) await sleep(50);
      await sleep(250);
    };
    const val = (id = "input") => evalJs(`$("${id}").value`);
    const ph = () => evalJs(`$("hqInput").placeholder`);
    const J = JSON.stringify;
    const load = async (lang = "zh", hash = "#/p/p1") => {
      MOCK.lang = lang;
      await cmd("Page.navigate", {url: "about:blank"});
      await cmd("Page.navigate", {url});
      await waitJs(`typeof S !== "undefined" && S.projects !== null`, "页面");
      await go(hash);
    };
    const go = async hash => {
      await evalJs(`location.hash = ${J(hash)}; true`);
      if (hash === "#/") {
        await waitJs(`HOME_VIEW === true && HQ_STATE && hqBossName() === "worker"`, "首页");
      } else {
        const p = hash.slice(4);
        await waitJs(`HOME_VIEW === false && S.project === "${p}" && sel === "worker" && DRAFT_KEYS.input.includes("${p}")`, "项目页 " + p);
      }
    };
    const rect = id => evalJs(`(() => { const e = $("${id}"); e.scrollIntoView({block: "center"}); const r = e.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()`);
    const click = async (id, button = "left") => {
      const at = await rect(id);
      for (const type of ["mousePressed", "mouseReleased"]) await cmd("Input.dispatchMouseEvent", {type, x: at.x, y: at.y, button, clickCount: 1});
      await sleep(60);
    };
    const enter = async () => {
      await cmd("Input.dispatchKeyEvent", {type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r"});
      await cmd("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
      await sleep(300);
    };
    const type = async text => { await cmd("Input.insertText", {text}); await sleep(60); };
    const blur = () => evalJs(`document.activeElement && document.activeElement.blur(); true`);
    const clearInput = id => evalJs(`$("${id}").value = ""; $("${id}").dispatchEvent(new Event("input")); true`);
    const sent = () => MOCK.acts.map(a => a.text);
    const drag = async (files, id) => {
      const at = await rect(id);
      for (const t of ["dragEnter", "dragOver", "drop"]) await cmd("Input.dispatchDragEvent", {type: t, x: at.x, y: at.y, data: {items: [], files, dragOperationsMask: 1}});
      await sleep(100);
      await waitJs(`ATTACH.input.uploading === 0 && ATTACH.hqInput.uploading === 0`, "拖完");
    };
    const W = "p1/worker", H = "hq/worker";

    await cmd("Page.enable");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__errs=[];addEventListener('error',e=>window.__errs.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__errs.push(String(e.reason)));"});

    // ---- 会话页：切项目、回首页、忙完换新建议 ----
    SG[W] = "现在全量测试";
    await load();
    await must(`$("input").value === "现在全量测试" && document.activeElement === $("input") && $("input").selectionStart === 0 && $("input").selectionEnd === 6`, "会话页：没有别的焦点时照旧填进去并选中");
    await shot("session-gray.png");
    await go("#/p/p2");
    await polls("p2/worker");
    check(await val() === "", "切到没有建议的项目：框是空的", await val());
    await go("#/p/p1");
    await must(`$("input").value === "现在全量测试"`, "切回来：重新填上");
    SG[W] = "";
    await must(`$("input").value === ""`, "来回切过之后，会话忙起来旧灰字照样消失");
    SG[W] = "提交改动";
    await must(`$("input").value === "提交改动"`, "忙完换新建议");
    await go("#/p/p2");
    SG[W] = "跑一遍测试";
    await go("#/p/p1");
    await must(`$("input").value === "跑一遍测试"`, "离开期间建议换了：回来是新的，不是旧草稿");
    await go("#/");
    await go("#/p/p1");
    SG[W] = "回首页之后的新建议";
    await must(`$("input").value === "回首页之后的新建议"`, "回首页再回来照样跟着换");
    await evalJs(`pick("other"); true`);
    await polls("p1/other");
    check(await val() === "", "同一项目切会话：灰字不跟过去", await val());
    await evalJs(`pick("worker"); true`);
    await must(`$("input").value === "回首页之后的新建议"`, "切回会话重新填");
    await load();
    await must(`$("input").value === "回首页之后的新建议"`, "刷新页面后照样填");

    // ---- 改过一个字就不动 ----
    await evalJs(`$("input").focus(); $("input").setSelectionRange($("input").value.length, $("input").value.length); true`);
    await type("！");
    SG[W] = "又换了";
    await polls(W);
    check(await val() === "回首页之后的新建议！", "改过一个字：不再动它", await val());
    await go("#/p/p2");
    await go("#/p/p1");
    await polls(W);
    check(await val() === "回首页之后的新建议！", "改过的切走切回还在", await val());

    // ---- 发送没成功放回来的，算用户的话 ----
    await clearInput("input");
    SG[W] = "发不出去的一句";
    await must(`$("input").value === "发不出去的一句"`, "清空后新建议照常填");
    MOCK.actFail = true;
    await evalJs(`send()`);
    MOCK.actFail = false;
    await go("#/p/p2");
    await go("#/p/p1");
    check(await val() === "发不出去的一句", "发送失败放回来的，切走切回不丢", await val());
    await clearInput("input");
    // 发送还没回来就切走、后来失败：不能把当前会话的灰字当成用户写的
    SG[W] = "发到一半切走";
    await must(`$("input").value === "发到一半切走"`, "有灰字");
    SG["p2/worker"] = "项目二的灰字";
    MOCK.actFail = true; MOCK.actDelay = 1500;
    await evalJs(`send(); true`);
    await go("#/p/p2");
    await must(`$("input").value === "项目二的灰字"`, "另一个项目照常填");
    await sleep(1800);
    MOCK.actFail = false; MOCK.actDelay = 0;
    SG["p2/worker"] = "项目二换了一句";
    await must(`$("input").value === "项目二换了一句"`, "别处发送失败不影响这里的灰字更新");
    SG["p2/worker"] = "";
    await must(`$("input").value === ""`, "项目二没建议了");
    await go("#/p/p1");
    check(await val() === "发到一半切走", "失败的那句还在原会话的草稿里", await val());
    await clearInput("input");
    await blur();

    // ---- 不抢焦点 ----
    await evalJs(`const x = document.createElement("input"); x.id = "elsewhere"; document.body.appendChild(x); x.focus(); true`);
    SG[W] = "别抢焦点";
    await must(`$("input").value === "别抢焦点"`, "别处在打字：灰字照样填");
    check(await evalJs(`document.activeElement.id`) === "elsewhere", "别处在打字：不抢焦点", await evalJs(`document.activeElement.id`));
    await evalJs(`$("elsewhere").remove(); $("dTask").showModal(); $("tTitle").focus(); true`);
    SG[W] = "弹窗开着";
    await must(`$("input").value === "弹窗开着"`, "弹窗开着：灰字照样填");
    check(await evalJs(`document.activeElement.id`) === "tTitle", "弹窗开着：不抢焦点", await evalJs(`document.activeElement.id`));
    await evalJs(`$("dTask").close(); document.activeElement.blur(); true`);

    // ---- 拖文件进有灰字的会话框 ----
    const a = make("a.txt"), png = make("p.png", PNG);
    SG[W] = "拖之前的建议";
    await must(`$("input").value === "拖之前的建议"`, "有灰字");
    await drag([a], "input");
    check(await val() === "/real/a.txt ", "拖文件：路径替掉灰字", await val());
    await polls(W);
    check(await val() === "/real/a.txt ", "路径没发之前不填建议", await val());
    await clearInput("input");
    await must(`$("input").value === "拖之前的建议"`, "路径删掉后建议回来");
    MOCK.find = "none";
    await drag([path.join(FILES, "夹")], "input");
    MOCK.find = "found";
    check(await val() === "拖之前的建议", "什么都没加进来：灰字原样", await val());
    await drag([png], "input");
    await polls(W);
    check(await val() === "" && await evalJs(`ATTACH.input.items.length === 1`), "拖图片：灰字让开，不会重新填", await val());
    MOCK.acts.length = 0;
    await evalJs(`send()`);
    check(J(sent()) === J(["[图片] /real/p.png"]), "发出去只有图片", J(sent()));

    // ---- 总管页 ----
    MOCK.acts.length = 0;
    SG[W] = "会话里的建议";
    SG[H] = "按方案一做";
    MOCK.onlyCalls = 0;
    await go("#/");
    await must(`$("hqInput").placeholder === "建议：按方案一做"`, "总管页：用占位文字显示");
    check(await val("hqInput") === "" && await evalJs(`document.activeElement !== $("hqInput")`), "不写进 value、不抢焦点", J(await state()));
    check(MOCK.onlyCalls > 0, "灰字单独取（only=suggest）", MOCK.onlyCalls);
    await shot("hq-zh-light.png");
    await evalJs(`$("hqInput").focus(); true`);
    await enter();
    check(MOCK.acts.length === 0, "没点过框：回车不发", J(sent()));
    await evalJs(`$("hqInput").click(); $("hqInput").dispatchEvent(new MouseEvent("mousedown", {bubbles: true, button: 0})); true`);
    await enter();
    check(MOCK.acts.length === 0, "脚本造的点击不算", J(sent()));
    await click("hqInput", "right");
    await enter();
    check(MOCK.acts.length === 0, "右键不算", J(sent()));
    await blur();
    SG[H] = "";
    await must(`!$("hqInput").placeholder.startsWith("建议")`, "建议没了恢复原占位文字");
    check((await ph()).startsWith("给大总管发消息"), "原占位文字", await ph());
    await click("hqInput");
    SG[H] = "后到的建议";
    await must(`$("hqInput").placeholder === "建议：后到的建议"`, "灰字后到");
    await enter();
    check(MOCK.acts.length === 0, "灰字后到、光标已在框里：回车不发", J(sent()));
    await evalJs(`$("hqSendBtn").focus(); true`);
    await enter();
    await cmd("Input.dispatchKeyEvent", {type: "keyDown", key: " ", code: "Space", windowsVirtualKeyCode: 32, text: " "});
    await cmd("Input.dispatchKeyEvent", {type: "keyUp", key: " ", code: "Space", windowsVirtualKeyCode: 32});
    await sleep(300);
    await evalJs(`$("hqSendBtn").click(); true`);
    await sleep(300);
    check(MOCK.acts.length === 0, "焦点在发送按钮上按回车、空格，或脚本点击：不发灰字", J(sent()));
    await click("hqInput");
    await blur();
    await evalJs(`$("hqInput").focus(); true`);
    await enter();
    check(MOCK.acts.length === 0, "点过又离开，用键盘回到框里：回车不发", J(sent()));
    await click("hqInput");
    await enter();
    check(J(sent()) === J(["后到的建议"]) && MOCK.acts[0].project === "hq" && MOCK.acts[0].name === "worker", "点过再回车：发的就是那句，不带“建议：”", J(MOCK.acts));
    await polls(H);
    check((await ph()).startsWith("给大总管发消息"), "发过之后同一句不再显示", await ph());
    await click("hqInput");
    await enter();
    check(MOCK.acts.length === 1, "再回车不会重发", J(sent()));

    MOCK.acts.length = 0;
    await blur();
    SG[H] = "删掉旧分支";
    await must(`$("hqInput").placeholder === "建议：删掉旧分支"`, "新建议");
    await click("hqInput");
    SG[H] = "强推到主分支";
    await polls(H, 3);
    check((await ph()).startsWith("给大总管发消息"), "点过后建议变了：清掉，不当场换成另一句", await ph());
    await enter();
    check(MOCK.acts.length === 0, "点过后建议变了：回车什么都不发", J(sent()));
    await blur();
    await must(`$("hqInput").placeholder === "建议：强推到主分支"`, "光标离开后才显示新的");
    await evalJs(`$("hqInput").focus(); true`);
    await enter();
    check(MOCK.acts.length === 0, "新的那句要重新点过", J(sent()));
    await click("hqInput");
    await enter();
    check(J(sent()) === J(["强推到主分支"]), "重新点过能发新的", J(sent()));

    MOCK.acts.length = 0;
    await blur();
    SG[H] = "清空缓存";
    await must(`$("hqInput").placeholder === "建议：清空缓存"`, "新建议");
    await click("hqInput");
    await type("不要");
    await evalJs(`$("hqInput").select(); true`);
    await cmd("Input.dispatchKeyEvent", {type: "keyDown", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8});
    await cmd("Input.dispatchKeyEvent", {type: "keyUp", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8});
    await sleep(100);
    await enter();
    check(await val("hqInput") === "" && MOCK.acts.length === 0, "打过字又删空：回车不发", J(sent()));
    await click("hqInput");
    await type("我自己写的");
    await enter();
    check(J(sent()) === J(["我自己写的"]), "框里有字时发的是自己的字", J(sent()));

    MOCK.acts.length = 0;
    await blur();
    SG[H] = "用按钮发";
    await must(`$("hqInput").placeholder === "建议：用按钮发"`, "新建议");
    await click("hqSendBtn");
    await sleep(300);
    check(J(sent()) === J(["用按钮发"]) && (await ph()).startsWith("给大总管发消息"), "发送按钮：框空有灰字就发显示的那句", J(sent()) + await ph());
    MOCK.acts.length = 0;
    await blur();
    SG[H] = "这次发不出去";
    await must(`$("hqInput").placeholder === "建议：这次发不出去"`, "新建议");
    MOCK.actFail = true;
    await click("hqSendBtn");
    await sleep(300);
    MOCK.actFail = false;
    await must(`$("hqInput").placeholder === "建议：这次发不出去" && $("hqSendErr").textContent !== ""`, "发送失败：灰字回来，并写明原因");

    // ---- 切页面解除“点过” ----
    MOCK.acts.length = 0;
    await click("hqInput");
    await go("#/p/p1");
    await go("#/");
    await must(`$("hqInput").placeholder === "建议：这次发不出去"`, "回首页重新取");
    await evalJs(`$("hqInput").focus(); true`);
    await enter();
    check(MOCK.acts.length === 0, "切走再回来要重新点", J(sent()));

    // ---- 两个框互不影响 ----
    await blur();
    await click("hqInput");
    await type("给大总管的话");
    await go("#/p/p1");
    await must(`$("input").value === "会话里的建议"`, "会话框是它自己的灰字");
    await clearInput("input");
    await evalJs(`$("input").focus(); true`);
    await type("给会话的话");
    await go("#/");
    check(await val("hqInput") === "给大总管的话", "总管框里用户写的不丢", await val("hqInput"));
    await go("#/p/p1");
    check(await val() === "给会话的话", "会话框里用户写的不丢", await val());
    await clearInput("input");
    await blur();
    await go("#/p/p2");
    await polls("p2/worker");
    check(await val() === "", "灰字不串项目", await val());
    await go("#/");
    await clearInput("hqInput");

    // ---- 拖文件进总管框 ----
    MOCK.acts.length = 0;
    SG[H] = "拖文件前的建议";
    await must(`$("hqInput").placeholder === "建议：拖文件前的建议"`, "新建议");
    await click("hqInput");
    await drag([a], "hqInput");
    check(await val("hqInput") === "/real/a.txt ", "总管框：只有路径，没有灰字", await val("hqInput"));
    await click("hqInput");
    await enter();
    check(J(sent()) === J(["/real/a.txt"]), "发出去只有路径", J(sent()));
    MOCK.acts.length = 0;
    await blur();
    SG[H] = "拖图片前的建议";
    await must(`$("hqInput").placeholder === "建议：拖图片前的建议"`, "新建议");
    await click("hqInput");
    await drag([png], "hqInput");
    check(!(await ph()).startsWith("建议"), "挂着图片时不显示灰字", await ph());
    await click("hqInput");
    await enter();
    check(J(sent()) === J(["[图片] /real/p.png"]), "发出去只有图片", J(sent()));

    // ---- 大总管暂停 ----
    MOCK.acts.length = 0;
    SG[H] = "暂停时不该出现";
    await must(`$("hqInput").placeholder === "建议：暂停时不该出现"`, "新建议");
    await click("hqInput");
    MOCK.paused = true;
    await must(`chiefPaused() && $("hqInput").placeholder.startsWith("给项目总管发消息")`, "暂停后不显示灰字");
    await click("hqInput");
    await enter();
    await click("hqSendBtn");
    await sleep(300);
    check(MOCK.acts.length === 0, "暂停时回车、按钮都不发灰字", J(MOCK.acts));
    MOCK.paused = false;
    await must(`!chiefPaused()`, "恢复");

    // ---- 长句、窄屏、深色 ----
    await blur();
    const long = "先把刚才那三处改动分开提交，每个提交都跑一遍相关测试，确认没有问题再写报告给总管，最后把临时目录清掉";
    SG[H] = long;
    await cmd("Emulation.setDeviceMetricsOverride", {width: 390, height: 760, deviceScaleFactor: 1, mobile: false});
    await must(`$("hqInput").placeholder === ${J("建议：" + long)}`, "长句");
    await polls(H);
    const fits = () => evalJs(`(() => { const e = $("hqInput"), t = e.value; e.value = e.placeholder; const ok = e.scrollHeight <= e.clientHeight + 1; e.value = t; return {ok, h: e.offsetHeight}; })()`);
    let fit = await fits();
    check(fit.ok && fit.h > 56, "窄屏长句：框长高，整句看得见", J(fit));
    await shot("hq-zh-narrow-long.png");
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await sleep(200);
    await shot("hq-zh-narrow-dark.png");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await polls(H);
    await shot("hq-zh-dark.png");
    await cmd("Emulation.setEmulatedMedia", {features: []});
    SG[H] = "很长".repeat(1500);
    await polls(H, 3);
    check((await ph()).startsWith("给大总管发消息"), "长到放不下：干脆不显示", (await ph()).slice(0, 20));
    MOCK.acts.length = 0;
    await click("hqInput");
    await enter();
    check(MOCK.acts.length === 0, "没显示的不发", J(sent()).slice(0, 40));
    // 框里有字时来了放不下的长建议：删空那一刻就要藏掉，不等下一次轮询
    SG[H] = "";
    await polls(H);
    await click("hqInput");
    await type("字");
    SG[H] = "超长".repeat(1500);
    await polls(H);
    await cmd("Input.dispatchKeyEvent", {type: "keyDown", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8});
    await cmd("Input.dispatchKeyEvent", {type: "keyUp", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8});
    check(await val("hqInput") === "" && (await ph()).startsWith("给大总管发消息"), "删空那一刻：放不下的不显示", (await ph()).slice(0, 20));
    await click("hqInput");
    await enter();
    check(MOCK.acts.length === 0, "没显示全的不发", J(sent()).slice(0, 40));

    // 没加进来的原因在首页也要看得全
    await evalJs(`ATTACH.hqInput.note = {bad: "没加进来的原因很长".repeat(12), soft: "用的是副本"}; updateAttachHints(); true`);
    const hint = await evalJs(`(() => { const e = $("hqImgHint"), b = $("hqInput").getBoundingClientRect(), r = e.getBoundingClientRect(); return {full: e.scrollHeight <= e.clientHeight + 1, below: r.top >= b.bottom - 1, seen: r.bottom <= innerHeight, h: r.height}; })()`);
    check(hint.full && hint.below && hint.seen && hint.h > 40, "首页提示没被压扁", J(hint));
    await shot("hq-hint.png");
    await evalJs(`ATTACH.hqInput.note = null; updateAttachHints(); true`);

    // 会话页粘贴截图：灰字不跟着图发；大总管自己的会话页不自动填
    SG["p1/worker"] = "贴图前的灰字";
    await go("#/p/p1");
    await must(`$("input").value === "贴图前的灰字"`, "会话页先有灰字");
    await evalJs(`addImageFiles("input", [new File([new Uint8Array(10)], "a.png", {type: "image/png"})]); true`);
    check(await val() === "", "粘贴截图时灰字拿掉", await val());
    await must(`ATTACH.input.items.length === 1 && ATTACH.input.uploading === 0`, "图片传完");
    await evalJs(`clearAttachments("input"); true`);
    SG[H] = "大总管会话页的灰字";
    await go("#/p/hq");
    await polls(H);
    await evalJs(`$("input").focus(); true`);
    await enter();
    check(await val() === "" && MOCK.acts.length === 0, "大总管自己的会话页：不自动填，回车不发", J([await val(), sent()]));
    await go("#/");
    await blur();
    SG[H] = "短的";
    await must(`$("hqInput").placeholder === "建议：短的" && $("hqInput").offsetHeight <= 58`, "短句：框回到原高");

    // ---- 别处打字时总管页也不抢焦点 ----
    await evalJs(`const y = document.createElement("input"); y.id = "elsewhere"; document.body.appendChild(y); y.focus(); true`);
    SG[H] = "不抢焦点";
    await must(`$("hqInput").placeholder === "建议：不抢焦点"`, "新建议");
    check(await evalJs(`document.activeElement.id`) === "elsewhere", "总管页不抢焦点", "");
    let errs = await evalJs(`window.__errs`);
    check(errs.length === 0, "中文页面没有报错", J(errs));

    // ---- 英文 ----
    SG[H] = "发送";   // 和界面上的词一样也不能被翻译
    MOCK.acts.length = 0;
    await load("en", "#/");
    await must(`$("hqInput").placeholder === "Suggestion: 发送"`, "英文前缀，建议原文不翻译");
    await shot("hq-en-light.png");
    await click("hqInput");
    await enter();
    check(J(sent()) === J(["发送"]), "英文界面发的也是原句", J(sent()));
    errs = await evalJs(`window.__errs`);
    check(errs.length === 0, "英文页面没有报错", J(errs));
  } finally {
    if (ws) ws.close();
    ch.proc.kill();
    server.close();
    server.closeAllConnections();
    await sleep(300);
    try { fs.rmSync(TMP, {recursive: true, force: true}); } catch (e) {}
    console.log(`${checks.filter(c => c.ok).length}/${checks.length} 项通过`);
  }
}
// 跑完就退：Chrome 带起的自动更新程序会占着输出管道，等它要好几分钟
main().then(() => process.exit(process.exitCode || 0), e => { console.error(e); process.exit(1); });
