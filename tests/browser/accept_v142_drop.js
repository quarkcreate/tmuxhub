// 拖文件的前端。拖放是脚本造的（CDP 送真实磁盘文件，或页面里造 DataTransfer），不等于人从访达拖。
// 会话状态、发送是假接口；设了 DROP_BACKEND 时，查找和复制三个接口转给真的 ui.py（mdfind 由调用方换成替身）。
const fs = require("fs");
const http = require("http");
const path = require("path");
const {spawn} = require("child_process");
const {testBase, chromePath} = require("./_test_env");

const ROOT = path.resolve(__dirname, "../..");
const RAW = fs.readFileSync(path.join(ROOT, "ui.html"), "utf8");
const EN = JSON.stringify(JSON.parse(fs.readFileSync(path.join(ROOT, "lang", "en.json"), "utf8"))).replace(/</g, "\\u003c");
const SAFE_BASE = testBase();
const TMP = fs.mkdtempSync(path.join(SAFE_BASE, "ui-317-tmp-"));
const SHOTS = process.env.SHOT_DIR || path.join(SAFE_BASE, "ui-317");
fs.mkdirSync(SHOTS, {recursive: true});
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = [];
function check(ok, name, detail) {
  checks.push({ok, name});
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail !== undefined ? "  [" + detail + "]" : ""}`);
  if (!ok) process.exitCode = 1;
}

const BACKEND = process.env.DROP_BACKEND || "";
const agent = (name, extra = {}) => Object.assign({
  name, kind: "claude", provider: "claude", model: "opus", role: "", cwd: "/mock/p1", session: "1234abcd",
  st: "idle", status_label: "空闲", ask_text: "", ask_choice: "", ask_sig: "", ask_raw_sig: "",
  boss: false, pending: "", summary_resumed: false, helper: false, model_error: "", queued: 0,
  switch_unconfirmed: false, switch_suspect: "", stopped: false, quota_recovering: false, running: true,
  started: true, images: true, usage: {status: {}, balance: {available: false, reason: "测试"}}
}, extra);
const MOCK = {lang: "zh", platform: "mac", images: true, log: [], acts: [], flying: 0, maxFlying: 0, delay: 0,
  find: {}, reason: "found", upload: null, hang: [], uploadDelay: 0, actFail: false};
const agents = () => [agent("worker", {boss: true, images: MOCK.images}), agent("other", {images: MOCK.images})];
const chief = {paused: false, boss: "worker", running: true};
const state = pr => ({project: pr, platform: MOCK.platform, tmux_session: "hub-" + pr, agents: agents(), tasks: [], log: [],
  running: true, deliverd: true, multi: true, version: "1.4.2", iterm_hint: {available: false}, storage_warning: "",
  usage_thresholds: {ok: 60, warn: 20}, backup_ok: true, reconcile: {}, watchdog: {enabled: true, stopped: false, fails: 0}, chief});
const row = {name: "p1", title: "项目一", status: "active", boss: "worker", workdir: "/mock/p1", quota: 0, pending: 0,
  boss_label: "", boss_stopped: false, boss_running: true, boss_status: "idle", boss_status_label: "空闲"};

function proxy(req, res, u, buf) {
  const t = new URL(BACKEND);
  const headers = {"X-UI-Token": process.env.DROP_TOKEN, "Origin": BACKEND, "Content-Length": buf.length};
  if (req.headers["content-type"]) headers["Content-Type"] = req.headers["content-type"];
  u.searchParams.delete("project");   // 隔离后台没有登记这个假项目
  const p = http.request({host: t.hostname, port: t.port, method: req.method, path: u.pathname + u.search, headers}, r => {
    const cs = [];
    r.on("data", d => cs.push(d));
    r.on("end", () => {
      MOCK.log.push({path: u.pathname, reply: Buffer.concat(cs).toString(), status: r.statusCode});
      res.writeHead(r.statusCode, {"Content-Type": "application/json"});
      res.end(Buffer.concat(cs));
    });
  });
  p.on("error", () => res.destroy());
  p.end(buf);
}

const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://127.0.0.1"), q = u.searchParams;
  const send = (obj, code = 200) => {
    res.writeHead(code, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    res.end(JSON.stringify(obj));
  };
  const chunks = [];
  req.on("data", d => chunks.push(d));
  req.on("end", () => {
    const buf = Buffer.concat(chunks);
    if (u.pathname === "/") {
      res.writeHead(200, {"Content-Type": "text/html; charset=utf-8"});
      return res.end(RAW.replace("/*EN*/{}/*EN*/", EN).replace('/*LANG*/""/*LANG*/', JSON.stringify(MOCK.lang)));
    }
    if (["/api/find_file", "/api/upload_file", "/api/upload"].includes(u.pathname)) {
      if (BACKEND) return proxy(req, res, u, buf);
      const name = q.get("name") || "";
      MOCK.log.push({path: u.pathname, name, size: q.get("size"), mtime: q.get("mtime"), project: q.get("project"),
        dir: q.get("dir"), bytes: buf.length, type: req.headers["content-type"] || ""});
      MOCK.maxFlying = Math.max(MOCK.maxFlying, u.pathname === "/api/find_file" ? ++MOCK.flying : MOCK.flying);
      if (MOCK.hang.includes(u.pathname)) return;   // 一直不回
      return setTimeout(() => {
        if (u.pathname === "/api/find_file") {
          MOCK.flying--;
          const reason = MOCK.find[name] || MOCK.reason;
          if (reason === "http500") return send({}, 500);
          if (reason === "http403") return send({}, 403);
          if (reason === "cut") return res.destroy();
          return send({ok: reason !== "bad_request", found: reason === "found", reason, message: "说明",
            path: reason === "found" ? "/real/" + name : ""});
        }
        if (MOCK.upload) return send(MOCK.upload.body, MOCK.upload.code);
        const n = u.pathname === "/api/upload" ? "img.png" : "f-" + name;
        send({ok: true, path: "/copies/" + n, name: n, size: buf.length, copy: true});
      }, u.pathname !== "/api/find_file" && MOCK.uploadDelay ? MOCK.uploadDelay : MOCK.delay);
    }
    if (u.pathname === "/api/projects") {
      return send({multi: true, project: "hq", projects: [row], version: "1.4.2", backup_ok: true, backup_dir: "",
        platform: MOCK.platform, tmux_session: "hub-hq", storage_warning: "", config: {}, chief,
        chief_hint: {show: false, dismissed: false}, user_unread: 0});
    }
    if (u.pathname === "/api/sidebar") {
      const cur = q.get("project") || "hq", ags = agents();
      const one = Object.assign({}, row, {agents: ags, statuses: ags.map(a => a.st), names: ags.map(a => ({name: a.name, label: ""}))});
      return send({multi: true, project: cur, deliverd: true, platform: MOCK.platform, tmux_session: "hub-" + cur,
        hq: Object.assign({}, one, {name: "hq", title: "大总管", workdir: ""}), projects: [one], archived: [], chief,
        chief_hint: {show: false, dismissed: false}, user_unread: 0});
    }
    if (u.pathname === "/api/state") return send(state(q.get("project") === "p1" ? "p1" : "hq"));
    if (u.pathname === "/api/screen") return send({text: "屏幕上的一段文字", suggest: ""});
    if (u.pathname === "/api/act") {
      const d = JSON.parse(buf.toString() || "{}");
      MOCK.acts.push(d);
      return send(MOCK.actFail ? {ok: false, msg: "没发出去"} : {ok: true, msg: "消息已排队"});
    }
    if (u.pathname === "/api/conversation") return send({available: false, reason: "没有", started: false});
    if (u.pathname === "/api/pending" || u.pathname === "/api/user_inbox") return send({items: [], unread: 0});
    if (u.pathname === "/api/queued") return send({project: q.get("project") || "", name: q.get("name") || "", count: 0, items: []});
    if (u.pathname === "/api/providers" || u.pathname === "/api/teams") return send([]);
    if (u.pathname === "/api/config") return send({config: {}, version: "1.4.2", backup_ok: true, backup_dir: ""});
    if (u.pathname === "/api/env") return send({items: []});
    if (u.pathname === "/api/key_request") return send({});
    send({error: "not found"}, 404);
  });
});

function chrome() {
  const userDir = fs.mkdtempSync(path.join(TMP, "chrome-"));
  const p = spawn(chromePath(), [
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-background-networking", "--use-mock-keychain", "--password-store=basic",
    "--remote-debugging-port=0", "--user-data-dir=" + userDir, "about:blank"
  ], {stdio: ["ignore", "ignore", "pipe"]});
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

// 磁盘上的样本文件（CDP 拖进去的是真文件，名字、大小、修改时间都是真的）
const FILES = process.env.DROP_DIR || path.join(TMP, "files");
fs.mkdirSync(FILES, {recursive: true});
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==", "base64");
function make(name, data = "x") { const f = path.join(FILES, name); fs.mkdirSync(path.dirname(f), {recursive: true}); fs.writeFileSync(f, data); return f; }
function bigFile(name, size, head) { const f = make(name, head || "x"); fs.truncateSync(f, size); return f; }

async function main() {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}/#token=testtoken`;
  const ch = await chrome();
  let ws;
  try {
    const c = await cdp(ch.port);
    ws = c.ws;
    const {cmd, evalJs, shot} = c;
    const waitJs = async (expr, desc, ms = 8000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        try { if (await evalJs(expr)) return true; } catch (e) {}
        await sleep(50);
      }
      let dbg = null;
      try { dbg = await evalJs(`({errs: window.__errs, value: document.getElementById("input").value, up: ATTACH.input.uploading})`); } catch (e) {}
      throw new Error("等待超时：" + desc + " " + JSON.stringify(dbg) + " " + JSON.stringify(MOCK.log.slice(-4)));
    };
    const load = async (lang = "zh") => {
      MOCK.lang = lang;
      await cmd("Page.navigate", {url: "about:blank"});
      await cmd("Page.navigate", {url});
      await waitJs(`typeof S !== "undefined" && S.projects !== null`, "页面");
      await evalJs(`location.hash = "#/p/p1"; true`);
      await waitJs(`HOME_VIEW === false && S.project === "p1" && S.agents && S.agents.length === 2`, "项目页");
      await evalJs(`pick("worker"); true`);
      await waitJs(`sel === "worker" && DRAFT_KEYS.input.includes("worker")`, "选中 worker");
      await evalJs(`window.__toasts = []; const real = toast; toast = (m, ms) => { window.__toasts.push(m); real(m, ms); }; true`);
    };
    const reset = async (more = {}) => {
      await waitJs(`ATTACH.input.uploading === 0 && ATTACH.hqInput.uploading === 0`, "上一步做完");
      Object.assign(MOCK, {platform: "mac", images: true, delay: 0, find: {}, reason: "found", upload: null, maxFlying: 0, flying: 0, hang: [], uploadDelay: 0, actFail: false}, more);
      MOCK.log.length = 0; MOCK.acts.length = 0;
      await evalJs(`for (const k in DRAFTS) DRAFTS[k] = ""; $("input").value = ""; $("hqInput").value = ""; for (const k in ATTACH_BUCKETS) ATTACH_BUCKETS[k].note = null; clearAttachments("input"); clearAttachments("hqInput"); window.__toasts = []; true`);
    };
    const value = (id = "input") => evalJs(`$("${id}").value`);
    const toasts = () => evalJs(`window.__toasts.join(" | ")`);
    const note = (id = "inputImgHint") => evalJs(`$("${id}").textContent`);
    // 提示分两层：没加进来的（醒目）和灰字
    const layers = (id = "inputImgHint") => evalJs(`(() => { const h = $("${id}"), bad = h.querySelector(".attachfail"),
      soft = Array.from(h.children).find(x => x !== bad), css = e => e ? getComputedStyle(e) : {};
      return {bad: bad ? bad.textContent : "", soft: soft ? soft.textContent : "", size: css(bad).fontSize, color: css(bad).color,
        body: getComputedStyle(document.body).fontSize, muted: css(soft).color, hint: getComputedStyle(h).color,
        live: h.getAttribute("aria-live")}; })()`);
    const idle = () => waitJs(`ATTACH.input.uploading === 0 && ATTACH.hqInput.uploading === 0`, "处理完");
    const calls = p => MOCK.log.filter(x => x.path === p);
    const center = id => evalJs(`(() => { const e = $("${id}"); e.scrollIntoView({block: "center"}); const r = e.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()`);
    // CDP 送一次带真实文件的拖放（浏览器给的 File 和目录项都是真的）
    const dragFiles = async (files, {id = "input", uri = ""} = {}) => {
      const at = await center(id);
      const data = {items: uri ? [{mimeType: "text/uri-list", data: uri}] : [], files, dragOperationsMask: 1};
      for (const type of ["dragEnter", "dragOver", "drop"]) {
        const r = await cmd("Input.dispatchDragEvent", {type, x: at.x, y: at.y, data});
        if (r.error) throw new Error(r.error.message);
      }
    };
    // 页面里造 DataTransfer：用来带 text/uri-list、text/plain（可以没有文件）
    const synth = (files, data = {}, id = "input") => evalJs(`(() => {
      const dt = new DataTransfer();
      for (const f of ${JSON.stringify(files)}) dt.items.add(new File([f.data || "x"], f.name, {type: f.type || "", lastModified: 1700000000000}));
      for (const [k, v] of Object.entries(${JSON.stringify(data)})) dt.setData(k, v);
      const e = new DragEvent("drop", {bubbles: true, cancelable: true, dataTransfer: dt});
      $("${id}").dispatchEvent(e);
      return e.defaultPrevented; })()`);
    const uriOf = (...ps) => ps.map(p => "file://" + p.split("/").map(encodeURIComponent).join("/")).join("\r\n");

    await cmd("Page.enable");
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await cmd("Page.addScriptToEvaluateOnNewDocument", {source:
      "window.__errs=[];addEventListener('error',e=>window.__errs.push(String(e.message)));" +
      "addEventListener('unhandledrejection',e=>window.__errs.push(String(e.reason)));"});
    await load();

    const plain = make("a.txt"), zh = make("我的 报告.pdf"), odd = make("it's $HOME.md"), cn = make("报告.docx");
    const png = make("截图 1.png", PNG), dir = path.join(FILES, "资料 夹");
    fs.mkdirSync(dir, {recursive: true}); make("资料 夹/in.txt");

    if (BACKEND) {
      // ---- 真后台 + 替身 mdfind ----
      await reset();
      await dragFiles([plain, zh, odd]);
      await idle();
      const got = await value();
      check(got === `${plain} '${zh}' '${odd.replace(/'/g, "'\\''")}' `, "真后台：按名字、大小、时间查到原文件，路径按顺序插入", got);
      check(calls("/api/find_file").length === 3 && calls("/api/upload_file").length === 0, "真后台：查三次，不复制",
        JSON.stringify(MOCK.log.map(x => x.path)));
      await reset();
      const lost = make("lost/unindexed.txt", "not in the index");
      await dragFiles([lost, png.replace("截图 1", "截图 1")]);
      await idle();
      const v = await value();
      check(/^\S+-f\.txt $/.test(v) && fs.readFileSync(v.trim(), "utf8") === "not in the index", "真后台：查不到就复制，副本内容一致", v);
      const att = await evalJs(`ATTACH.input.items.map(x => [x.path, x.tip])`);
      check(att.length === 1 && att[0][0] === png && att[0][1] === png, "真后台：图片带的是原路径", JSON.stringify(att));
      // 文件夹：唯一、多个、没有
      const HOW_B = "。在访达里选中它，按 Option+Command+C，再到这里粘贴";
      const app = path.join(FILES, "示例 工具.app");
      fs.mkdirSync(app, {recursive: true});
      await reset();
      await dragFiles([dir, app]);
      await idle();
      check(await value() === `'${dir}' '${app}' ` && calls("/api/upload_file").length === 0 && await note() === "",
        "真后台：文件夹（含 .app 这类）唯一就填路径", (await value()) + (await note()));
      await shot("real-folder-found.png");
      const twins = ["t1", "t2"].map(d => { const p = path.join(FILES, d, "同名夹"); fs.mkdirSync(p, {recursive: true}); return p; });
      for (const p of twins) fs.utimesSync(p, 1700000000.5, 1700000000.5);
      await reset();
      await dragFiles([twins[0]]);
      await idle();
      check(await value() === "" && await note() === "文件夹“同名夹”没加进来：有几个一样的，分不清" + HOW_B
        && calls("/api/upload_file").length === 0, "真后台：同名同时间的两个文件夹不猜", await note());
      await shot("real-folder-multiple.png");
      const gone = path.join(FILES, "lost", "没索引的夹");
      fs.mkdirSync(gone, {recursive: true});
      await reset();
      await dragFiles([gone]);
      await idle();
      check(await value() === "" && await note() === "文件夹“没索引的夹”没加进来：没找到它的位置" + HOW_B
        && calls("/api/upload_file").length === 0, "真后台：查不到的文件夹不复制", await note());
      await shot("real-folder-none.png");
      // Safari 内核给文件夹的是整秒时间、大小 0：页面里照这样造一个
      const secs = Math.floor(fs.statSync(dir).mtimeMs / 1000) * 1000;
      await reset();
      await evalJs(`(() => { const real = DataTransferItem.prototype.webkitGetAsEntry;
        DataTransferItem.prototype.webkitGetAsEntry = () => ({isDirectory: true});
        const dt = new DataTransfer(); dt.items.add(new File([], ${JSON.stringify(path.basename(dir))}, {lastModified: ${secs}}));
        $("input").dispatchEvent(new DragEvent("drop", {bubbles: true, cancelable: true, dataTransfer: dt}));
        DataTransferItem.prototype.webkitGetAsEntry = real; return true; })()`);
      await idle();
      check(await value() === `'${dir}' ` && calls("/api/upload_file").length === 0, "真后台：整秒时间、大小 0 的文件夹也找得到",
        (await value()) + (await note()) + secs);
      await reset();
      const script = make("lost/run.sh", "#!/bin/sh\n");
      await dragFiles([script]);
      await idle();
      check(await value() === "" && (await note()).startsWith("“run.sh”没加进来：可执行文件和脚本不复制。"), "真后台：脚本不复制，原因写在提示行", await note());
      await shot("real-backend-runnable.png");
      const errs = await evalJs(`window.__errs`);
      check(errs.length === 0, "页面没有报错", JSON.stringify(errs));
      return;
    }

    // ---- 没有 file://：查找 ----
    await reset();
    await dragFiles([plain, zh, odd, cn]);
    await idle();
    let v = await value();
    check(v === `/real/a.txt '/real/我的 报告.pdf' '/real/it'\\''s $HOME.md' /real/报告.docx `, "普通、空格中文、单引号和 $、纯中文：按顺序插入并按 shell 规则加引号", v);
    check(calls("/api/find_file").length === 4 && MOCK.maxFlying === 1 && calls("/api/upload_file").length === 0, "一次多个：逐个查，同时只有一个", MOCK.maxFlying);
    const sent = calls("/api/find_file")[1];
    check(sent.size === "1" && Math.abs(Number(sent.mtime) - fs.statSync(zh).mtimeMs) < 2 && sent.project === "p1", "只发名字、大小、修改时间", JSON.stringify(sent));
    check(await toasts() === "" && await note() === "", "查到原文件时什么提示都没有", await note());

    // ---- 有 file://：直接用 ----
    await reset();
    await dragFiles([plain, zh, odd], {uri: uriOf(plain, zh, odd)});
    await idle();
    v = await value();
    check(v === `${plain} '${zh}' '${odd.replace(/'/g, "'\\''")}' ` && MOCK.log.length === 0, "真文件带 file://：直接用，不问后台", v + " " + JSON.stringify(MOCK.log));
    await reset();
    await synth([{name: "a.txt"}, {name: "我的 报告.pdf"}], {"text/plain": uriOf("/u/a.txt", "/u/我的 报告.pdf")});
    await idle();
    check(await value() === "/u/a.txt '/u/我的 报告.pdf' " && MOCK.log.length === 0, "uri-list 没有时看 text/plain", await value());
    await reset();
    await synth([{name: "caf\u00e9.txt"}], {"text/uri-list": uriOf("/u/cafe\u0301.txt")});
    await idle();
    check(await value() === "/u/cafe\u0301.txt " && MOCK.log.length === 0, "名字按 NFC 比较", await value());

    // ---- 坏的、对不上的 file:// 走查找 ----
    for (const [what, uri] of [["名字对不上", "file:///u/b.txt"], ["百分号解不开", "file:///u/%E4%a.txt"], ["控制字符", "file:///u/x%0A/a.txt"],
      [".file/id=", "file:///.file/id=6571367.2/a.txt"], ["远程主机", "file://evil.example/u/a.txt"], ["Windows 盘符", "file:///C:/u/a.txt"],
      ["网页地址", "https://example.com/a.txt"]]) {
      await reset();
      await synth([{name: "a.txt"}], {"text/uri-list": uri});
      await idle();
      check(await value() === "/real/a.txt " && calls("/api/find_file").length === 1, what + "：不用它，去查", await value());
    }
    await reset();
    await synth([{name: "a.txt"}], {"text/uri-list": "file://localhost/u/a.txt"});
    await idle();
    check(await value() === "/u/a.txt " && MOCK.log.length === 0, "localhost 算本机", await value());
    await reset();
    await synth([{name: "a.txt"}, {name: "b.txt"}], {"text/uri-list": uriOf("/u/a.txt")});
    await idle();
    check(await value() === "/u/a.txt /real/b.txt " && calls("/api/find_file").length === 1, "只对上一部分：剩下的去查", await value());
    await reset();
    await synth([{name: "a.txt"}, {name: "a.txt"}], {"text/uri-list": uriOf("/u/a.txt")});
    await idle();
    check(calls("/api/find_file").length === 2 && !(await value()).includes("/u/"), "两个同名只有一个地址：都不认", await value());

    // ---- 只有 file://、没有文件 ----
    await reset();
    let prevented = await synth([], {"text/uri-list": "# c\r\n" + uriOf("/u/一 个.txt", "/u/夹/")});
    await idle();
    check(prevented && await value() === "'/u/一 个.txt' /u/夹 " && MOCK.log.length === 0, "只有 file:// 也能用", await value());
    await reset();
    for (const data of [{"text/uri-list": "https://example.com/", "text/plain": "https://example.com/"},
      {"text/plain": "选中的一段话\nfile:///etc/hosts 在这里"}, {"text/plain": "12"}]) {
      prevented = await synth([], data);
      check(!prevented && await value() === "" && MOCK.log.length === 0, "链接、选中文字、任务卡片：照浏览器原样", JSON.stringify(data));
    }
    prevented = await evalJs(`(() => { document.body.dispatchEvent(new DragEvent("dragstart", {bubbles: true}));
      const dt = new DataTransfer(); dt.setData("text/plain", "file:///u/in-page.txt");
      const e = new DragEvent("drop", {bubbles: true, cancelable: true, dataTransfer: dt}); $("input").dispatchEvent(e);
      document.body.dispatchEvent(new DragEvent("dragend", {bubbles: true})); return e.defaultPrevented; })()`);
    check(!prevented && await value() === "", "页面里拖选中的文字不当文件", await value());

    // ---- 文件夹 ----
    await reset();
    // CDP 带文件夹时 Chrome 会把 file:// 换掉，这一项改为页面里造：同名占位文件，让它自称是目录
    await evalJs(`window.__entry = DataTransferItem.prototype.webkitGetAsEntry;
      DataTransferItem.prototype.webkitGetAsEntry = () => ({isDirectory: true}); true`);
    await synth([{name: "资料 夹"}], {"text/uri-list": uriOf(dir + "/")});
    await idle();
    check(await value() === `'${dir}' ` && MOCK.log.length === 0, "文件夹有 file://：填路径", await value());
    await evalJs(`DataTransferItem.prototype.webkitGetAsEntry = window.__entry; true`);
    const HOW = "。在访达里选中它，按 Option+Command+C，再到这里粘贴";
    await reset();
    await dragFiles([dir, plain]);
    await idle();
    let asked = calls("/api/find_file")[0];
    check(await value() === "'/real/资料 夹' /real/a.txt " && asked.dir === "1" && asked.size === null
      && Math.abs(Number(asked.mtime) - fs.statSync(dir).mtimeMs) < 2 && calls("/api/find_file")[1].dir === null
      && calls("/api/upload_file").length === 0 && await note() === "", "文件夹唯一：带 dir=1 查到后填路径", JSON.stringify(MOCK.log) + await value());
    for (const [reason, why] of [["none", "没找到它的位置"], ["multiple", "有几个一样的，分不清"], ["too_many", "有几个一样的，分不清"],
      ["not_allowed", "它的位置不能填进来"], ["timeout", "这次没查成"], ["paused", "这次没查成"], ["busy", "这次没查成"],
      ["unavailable", "这次没查成"], ["not_mac", "这个系统查不到文件夹的位置"], ["bad_name", "没找到它的位置"],
      ["http500", "这次没查成"]]) {
      await reset({find: {"资料 夹": reason}});
      await dragFiles([dir, plain]);
      await idle();
      const l = await layers();
      check(await value() === "/real/a.txt " && calls("/api/upload_file").length === 0 && calls("/api/upload").length === 0
        && l.bad === "文件夹“资料 夹”没加进来：" + why + HOW && l.soft === "" && await toasts() === "",
        "文件夹 " + reason + "：不复制，醒目地写原因和办法", (await value()) + JSON.stringify(l));
    }
    let look = await layers();
    check(look.size === "14px" && look.body === "14px" && look.color !== look.hint && look.live === "polite", "没加进来的用正文字号和醒目颜色", JSON.stringify(look));
    await reset({find: {"资料 夹": "none", "a.txt": "none"}});
    await dragFiles([dir, plain]);
    await idle();
    look = await layers();
    check(look.bad.startsWith("文件夹“资料 夹”没加进来") && look.soft === "a.txt：用的是副本，7 天后清理" && look.muted === look.hint && look.color !== look.muted,
      "两层：没加进来的醒目，用了副本的灰字", JSON.stringify(look));
    await reset({hang: ["/api/find_file"]});
    await dragFiles([dir, plain]);
    await waitJs(`ATTACH.input.uploading === 0`, "放弃", 20000);
    check(await value() === "" && calls("/api/upload_file").length === 0 && calls("/api/upload").length === 0 && calls("/api/find_file").length === 1
      && (await layers()).bad === "文件夹“资料 夹”没加进来：服务器无响应；“a.txt”没加进来：服务器无响应" + HOW,
      "文件夹查找没回应：放弃整批，不走上传", JSON.stringify(MOCK.log) + await note());

    // ---- 每种 reason 都退回复制 ----
    for (const reason of ["bad_request", "bad_name", "not_mac", "none", "multiple", "paused", "busy", "too_many", "timeout", "unavailable",
      "not_allowed", "http500", "cut"]) {
      await reset({reason});
      await dragFiles([plain]);
      await idle();
      check(await value() === "/copies/f-a.txt " && calls("/api/find_file").length >= 1 && calls("/api/upload_file").length === 1   // 连接被掐时 Chrome 会自己重发一次 GET
        && (await note()) === "a.txt：用的是副本，7 天后清理" && await toasts() === "", reason + "：复制并说明是副本", (await value()) + (await note()));
    }
    await reset({reason: "http403"});
    await dragFiles([dir, plain, zh]);
    await idle();
    check(await value() === "" && calls("/api/upload_file").length === 0 && calls("/api/find_file").length === 1
      && (await toasts()).includes("面板口令已失效"), "403：按口令失效提示，不复制", await toasts());
    await evalJs(`$("authWarn").style.display = "none"; true`);

    // ---- 大小、可执行、失败不连累别的 ----
    await reset({reason: "none"});
    const huge = bigFile("大.bin", 21 * 1024 * 1024);
    await dragFiles([huge, plain]);
    await idle();
    check(await value() === "/copies/f-a.txt " && calls("/api/upload_file").length === 1, "21MB 不上传，别的照常", await value());
    check((await note()).includes("“大.bin”没加进来：超过 20MB，没有复制"), "超大提示", await note());
    await reset({find: {"大.bin": "found"}, reason: "none"});
    await dragFiles([huge]);
    await idle();
    check(await value() === "/real/大.bin " && calls("/api/upload_file").length === 0, "超大但查到原文件：直接用", await value());
    await reset({reason: "none", upload: {code: 415, body: {ok: false, error: "可执行文件和脚本不复制。在访达里选中它按 Option+Command+C 拷贝路径，再粘贴", reason: "runnable"}}});
    await dragFiles([make("x.sh"), make("y.sh")]);
    await idle();
    check(await value() === "" && await note() === "“x.sh”、“y.sh”没加进来：可执行文件和脚本不复制" + HOW && await toasts() === "", "后台拒绝：多个合成一条", await note());
    await reset({reason: "none", upload: {code: 500, body: {ok: false, error: "上传内容不完整", reason: "failed"}}});
    await dragFiles([plain, zh]);
    await idle();
    check(await note() === "“a.txt”、“我的 报告.pdf”没加进来：上传内容不完整" + HOW, "别的后台原因照实写", await note());

    // ---- 图片 ----
    await reset({delay: 300});
    await dragFiles([png]);
    await waitJs(`ATTACH.input.items.length === 1`, "缩略图");
    const during = await evalJs(`({blob: ATTACH.input.items[0].url.startsWith("blob:"), off: $("inputSendBtn").disabled, hint: $("inputImgHint").textContent})`);
    check(during.blob && during.off && during.hint.includes("正在查找或复制 1 个文件"), "查的时候：缩略图、提示、发送按钮不能点", JSON.stringify(during));
    await evalJs(`send(); true`);
    check(MOCK.acts.length === 0 && (await toasts()).includes("文件处理中"), "处理中按回车不发", await toasts());
    await idle();
    const tip = await evalJs(`document.querySelector("#inputAttach .attachitem").title`);
    check(tip === "/real/截图 1.png" && !(await evalJs(`$("inputSendBtn").disabled`)) && await value() === "", "图片：悬停看全路径，不写进输入框", tip);
    await evalJs(`$("input").value = "看图"; send(); true`);
    await waitJs(`window.__toasts.length > 1`, "发送");
    await sleep(100);
    check(MOCK.acts.length === 1 && MOCK.acts[0].text === "看图\n[图片] '/real/截图 1.png'", "发出去的带引号的真实路径", JSON.stringify(MOCK.acts));
    await reset({reason: "none"});
    await dragFiles([png, bigFile("中.png", 11 * 1024 * 1024, PNG)]);
    await idle();
    check(calls("/api/upload").length === 1 && calls("/api/upload")[0].type === "image/png" && calls("/api/upload_file").length === 1
      && calls("/api/upload_file")[0].name === "中.png", "图片复制：10MB 内走 /api/upload，更大走 upload_file", JSON.stringify(MOCK.log.map(x => x.path)));
    check((await evalJs(`ATTACH.input.items.map(x => x.tip).join()`)).includes("这是副本，7 天后清理"), "副本图片的悬停提示说明", "");
    await reset();
    await dragFiles([png], {uri: uriOf(png)});
    await idle();
    check(MOCK.log.length === 0 && await evalJs(`ATTACH.input.items[0].path === ${JSON.stringify(png)}`), "图片带 file://：不问后台", "");
    await reset();
    await dragFiles([1, 2, 3, 4, 5, 6].map(i => make(`p${i}.png`, PNG)));
    await idle();
    check(await evalJs(`ATTACH.input.items.length === 5`) && calls("/api/find_file").length === 5 && (await note()).includes("单条最多 5 张图片"), "最多 5 张图", await note());
    await reset({images: false});
    await waitJs(`S.agents.every(a => a.images === false)`, "状态刷新", 15000);
    await dragFiles([png]);
    await idle();
    check(await value() === "'/real/截图 1.png' " && await evalJs(`ATTACH.input.items.length === 0`), "会话不支持图片：当普通文件填路径", await value());
    await reset();
    await waitJs(`S.agents.every(a => a.images === true)`, "状态刷新", 15000);

    // ---- 最多 20 个 ----
    await reset();
    await dragFiles(Array.from({length: 22}, (_, i) => make(`n${i}.txt`)));
    await idle();
    check(calls("/api/find_file").length === 20 && (await value()).trim().split(" ").length === 20 && (await note()).includes("多出的 2 个"), "一次最多 20 个", await note());

    // ---- 等待中打字、切会话、连拖、两个输入框 ----
    await reset({delay: 400});
    await evalJs(`$("input").value = "先看"; $("input").setSelectionRange(2, 2); true`);
    await dragFiles([plain]);
    await evalJs(`$("input").value += "再改"; $("input").setSelectionRange(4, 4); $("input").dispatchEvent(new Event("input")); true`);
    await idle();
    check(await value() === "先看再改 /real/a.txt ", "等待时打的字不丢，路径插在光标处", await value());
    await reset({delay: 300});
    await evalJs(`$("input").value = "前后"; $("input").setSelectionRange(1, 1); true`);
    await dragFiles([plain]);
    await idle();
    check(await value() === "前 /real/a.txt 后", "插在中间，前后各一个空格", await value());
    await reset({delay: 500});
    await evalJs(`$("input").value = "整段"; $("input").setSelectionRange(0, 2); true`);
    await dragFiles([plain]);
    await idle();
    check(await value() === "整段 /real/a.txt ", "有选中的字也不替换掉", await value());

    await reset({delay: 300});
    await evalJs(`$("input").focus(); $("input").dispatchEvent(new CompositionEvent("compositionstart")); $("input").value = "zhong"; true`);
    await dragFiles([plain]);
    await sleep(700);
    check(await value() === "zhong" && await evalJs(`$("inputSendBtn").disabled`), "输入法选字时先不写", await value());
    await evalJs(`$("input").value = "中"; $("input").dispatchEvent(new CompositionEvent("compositionend")); true`);
    await idle();
    check(await value() === "中 /real/a.txt ", "选完字再写进去", await value());

    await reset({delay: 500});
    await evalJs(`$("input").value = "给甲"; $("input").dispatchEvent(new Event("input")); true`);
    await dragFiles([plain, png]);
    await evalJs(`pick("other"); true`);
    await waitJs(`sel === "other" && DRAFT_KEYS.input.includes("other")`, "切到 other");
    await evalJs(`$("input").value = "给乙"; $("input").dispatchEvent(new Event("input")); true`);
    await waitJs(`window.__toasts.length > 0`, "做完");
    check(await value() === "给乙" && await evalJs(`ATTACH.input.items.length === 0`), "切走后：当前会话不受影响", await value());
    check((await toasts()).includes("原来那个输入框"), "告诉用户结果放在原会话", await toasts());
    await evalJs(`pick("worker"); true`);
    await waitJs(`sel === "worker" && ATTACH.input.items.length === 1`, "切回");
    check(await value() === "给甲 /real/a.txt " && await evalJs(`ATTACH.input.items[0].status === "done" && ATTACH.input.uploading === 0 && !$("inputSendBtn").disabled`),
      "切回原会话：路径和图片都在，能发送", await value());

    await reset({delay: 250});
    await dragFiles([plain, zh]);
    await dragFiles([odd]);
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true`, "首页");
    await evalJs(`syncDrafts(); true`);
    await synth([{name: "hq.txt"}], {}, "hqInput");
    await waitJs(`$("hqInput").value.includes("hq.txt") && ATTACH.hqInput.uploading === 0`, "大总管框");
    check(MOCK.maxFlying === 1 && calls("/api/find_file").length === 4, "连拖两次加另一个输入框：排一个队", MOCK.maxFlying);
    check(await value("hqInput") === "/real/hq.txt ", "大总管输入框只拿到自己的", await value("hqInput"));
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`HOME_VIEW === false && DRAFT_KEYS.input.includes("worker")`, "回项目页");
    check(await value() === `/real/a.txt '/real/我的 报告.pdf' '/real/it'\\''s $HOME.md' `, "两次拖的顺序不乱", await value());

    // ---- 结果写在提示行 ----
    const five = [1, 2, 3, 4, 5].map(i => make(`c${i}.txt`));
    await reset({reason: "none"});
    await dragFiles(five);
    await idle();
    check(await note() === "c1.txt、c2.txt 等 5 个：用的是副本，7 天后清理", "同一原因只列两个名字", await note());
    await reset({reason: "none", upload: {code: 415, body: {ok: false, error: "x", reason: "runnable"}}});
    await dragFiles([dir, huge, make("z.sh")]);
    await idle();
    const all = await note();
    check(all === "文件夹“资料 夹”没加进来：没找到它的位置；“大.bin”没加进来：超过 20MB，没有复制；“z.sh”没加进来：可执行文件和脚本不复制" + HOW
      && all.split("Option+Command+C").length === 2, "拷路径的办法一批只写一遍", all);
    await evalJs(`toast("消息已送达"); syncDrafts(); true`);
    await sleep(100);
    check(await note() === all, "别的提示条和刷新盖不掉它", await note());
    await evalJs(`$("input").value = "发一条"; $("input").dispatchEvent(new Event("input")); true`);
    MOCK.actFail = true;
    await evalJs(`send()`);
    check(await note() === all && MOCK.acts.length === 1, "没发出去：原因留着", await note());
    MOCK.actFail = false;
    await evalJs(`send()`);
    check(await note() === "" && MOCK.acts.length === 2, "发送成功后清掉", await note());
    await reset({reason: "none"});
    await dragFiles([dir]);
    await idle();
    check(await note() !== "", "有原因", "");
    await dragFiles([plain], {uri: uriOf(plain, zh)});
    await idle();
    check(await note() === "", "下次拖清掉", await note());
    await dragFiles([dir]);
    await idle();
    await evalJs(`(() => { const dt = new DataTransfer(); dt.items.add(new File(["x"], "c.png", {type: "image/png"}));
      $("input").dispatchEvent(new ClipboardEvent("paste", {bubbles: true, cancelable: true, clipboardData: dt})); return true; })()`);
    await idle();
    check(await note() === "", "粘贴图片清掉", await note());
    // 连拖两批：后一批的结果不盖掉前一批
    await reset({reason: "none", delay: 300});
    await dragFiles([plain]);
    await dragFiles([zh]);
    await idle();
    check((await note()).includes("a.txt：用的是副本") && (await note()).includes("我的 报告.pdf：用的是副本"), "排队的两批结果都在", await note());

    // ---- 切到别处 ----
    await reset({reason: "none", delay: 400});
    await dragFiles([dir, plain]);
    await evalJs(`pick("other"); true`);
    await waitJs(`sel === "other" && DRAFT_KEYS.input.includes("other")`, "切到 other");
    await waitJs(`window.__toasts.length > 0`, "做完");
    check(await toasts() === "你已切到别处，结果放在原来那个输入框的草稿里" && await note() === "", "切走：只弹短提示，当前输入框不写原因", (await toasts()) + (await note()));
    await evalJs(`pick("worker"); true`);
    await waitJs(`sel === "worker" && DRAFT_KEYS.input.includes("worker")`, "切回");
    check((await note()).includes("文件夹“资料 夹”没加进来"), "切回去能看到原因", await note());
    await reset({reason: "none", delay: 400, upload: {code: 415, body: {ok: false, error: "x", reason: "runnable"}}});
    await dragFiles([plain]);
    await evalJs(`pick("other"); true`);
    await waitJs(`window.__toasts.length > 0`, "做完");
    check(await toasts() === "你已切到别处，没加进来的原因写在原来那个输入框下面", "切走且什么都没放进草稿", await toasts());
    await evalJs(`pick("worker"); true`);
    await waitJs(`sel === "worker" && DRAFT_KEYS.input.includes("worker")`, "切回");

    // ---- 大总管输入框：同样写在提示行，发送成功清掉 ----
    await reset({reason: "none"});
    await evalJs(`location.hash = "#/"; true`);
    await waitJs(`HOME_VIEW === true`, "首页");
    await evalJs(`syncDrafts(); true`);
    await synth([{name: "hq.txt"}], {}, "hqInput");
    await idle();
    check(await note("hqImgHint") === "hq.txt：用的是副本，7 天后清理" && await toasts() === "", "大总管框：提示行", await note("hqImgHint"));
    await evalJs(`hqSend()`);
    check(await note("hqImgHint") === "" && MOCK.acts.length === 1, "大总管发送成功后清掉", await note("hqImgHint"));
    await evalJs(`location.hash = "#/p/p1"; true`);
    await waitJs(`HOME_VIEW === false && DRAFT_KEYS.input.includes("worker")`, "回项目页");

    // ---- 后台不回应 ----
    await evalJs(`window.__waits = []; const t0 = AbortSignal.timeout.bind(AbortSignal);
      AbortSignal.timeout = ms => { window.__waits.push(ms); return t0(ms); }; true`);
    const waits = () => evalJs(`window.__waits.splice(0).join()`);
    const long = () => waitJs(`ATTACH.input.uploading === 0 && ATTACH.hqInput.uploading === 0`, "放弃", 40000);
    await reset({hang: ["/api/find_file", "/api/upload_file", "/api/upload"]});
    await waits();
    await evalJs(`$("input").value = "先打的"; $("input").dispatchEvent(new Event("input")); true`);
    let start = Date.now();
    await dragFiles([plain, zh, png]);
    await dragFiles([odd]);
    await synth([{name: "hq.txt"}], {}, "hqInput");
    await synth([{name: "u.txt"}], {"text/uri-list": uriOf("/u/u.txt")});
    await evalJs(`$("input").value += "后打的"; $("input").dispatchEvent(new Event("input")); true`);
    await long();
    let took = (Date.now() - start) / 1000;
    check(took > 21 && took < 30 && calls("/api/find_file").length === 1 && calls("/api/upload_file").length === 1 && calls("/api/upload").length === 0,
      "查找和复制都没回应：8+15 秒后整批和排队的全放弃", took + " " + JSON.stringify(MOCK.log.map(x => x.path)));
    check(await waits() === "8000,15000", "复制只等 15 秒", "");
    let text = await note();
    check(text.includes("“a.txt”、“我的 报告.pdf” 等 3 个没加进来：服务器无响应") && text.includes(`“it's $HOME.md”没加进来：服务器无响应`), "各批提示服务器无响应", text);
    check(await note("hqImgHint") === "“hq.txt”没加进来：服务器无响应" + HOW, "另一个输入框排队的也放弃并提示", await note("hqImgHint"));
    check(await value() === "先打的后打的 /u/u.txt " && !(await evalJs(`$("inputSendBtn").disabled || $("hqSendBtn").disabled`))
      && await evalJs(`ATTACH.input.items.length === 0`), "打的字还在，不用后台的照常，发送按钮解锁", await value());
    await reset();
    await dragFiles([plain]);
    await idle();
    check(await value() === "/real/a.txt " && calls("/api/find_file").length === 1, "之后新拖的照常重新试", await value());

    await reset({hang: ["/api/find_file", "/api/upload_file"]});
    start = Date.now();
    await dragFiles([huge, plain]);
    await long();
    took = (Date.now() - start) / 1000;
    check(took < 12 && calls("/api/upload_file").length === 0 && (await note()).includes("“大.bin”、“a.txt”没加进来：服务器无响应"), "超大文件查找就没回应：同样放弃", took + (await note()));

    await reset({hang: ["/api/find_file"]});
    await waits();
    await dragFiles([plain, zh]);
    await long();
    check(await waits() === "8000,15000,8000,15000" && await value() === "/copies/f-a.txt '/copies/f-我的 报告.pdf' ",
      "只是查找没回应、复制有回应：不放弃", await value());

    await reset({reason: "none", uploadDelay: 17000});
    await waits();
    await dragFiles([plain]);
    await long();
    check(await waits() === "8000,60000" && await value() === "/copies/f-a.txt ", "后台回过话、复制慢：仍等 60 秒，17 秒的照样成功", await value());

    // ---- 粘贴照旧 ----
    const paste = files => evalJs(`(() => { const dt = new DataTransfer();
      for (const f of ${JSON.stringify(files)}) dt.items.add(new File(["x"], f.name, {type: f.type}));
      const e = new ClipboardEvent("paste", {bubbles: true, cancelable: true, clipboardData: dt}); $("input").dispatchEvent(e); return e.defaultPrevented; })()`);
    await reset();
    check(await paste([{name: "c.png", type: "image/png"}]), "粘贴图片照旧接管", "");
    await idle();
    check(calls("/api/find_file").length === 0 && calls("/api/upload").length === 1
      && await evalJs(`ATTACH.input.items[0].path === "/copies/img.png" && !ATTACH.input.items[0].tip && !ATTACH.input.items[0].sendPath`), "粘贴直接上传，不查、没有新提示", JSON.stringify(MOCK.log));
    await reset();
    check(!(await paste([{name: "c.txt", type: "text/plain"}])) && (await toasts()) === "只支持图片文件" && MOCK.log.length === 0, "粘贴非图片照旧提示", await toasts());

    // ---- 截图：中英文、深浅色、窄屏 ----
    const scene = async (tag, width, height) => {
      await cmd("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: false});
      await reset({find: {"a.txt": "none", "截图 1.png": "none"}, delay: 600});
      await dragFiles([plain, zh, png, dir]);
      await sleep(250);
      await shot(tag + "-waiting.png");
      await idle();
      await sleep(350);
      const fit = await evalJs(`(() => { const box = id => $(id).getBoundingClientRect(), i = box("input"), b = box("inputSendBtn"), h = box("inputImgHint");
        return {ok: i.height >= 40 && i.top >= 0 && i.bottom <= h.top + 1 && b.bottom <= innerHeight && h.right <= innerWidth && h.bottom <= innerHeight && h.height <= 133,
          i: i.height, h: [h.top, h.height]}; })()`);
      check(fit.ok && await toasts() === "", tag + "：提示行在输入框下面，输入框和发送按钮都在", JSON.stringify(fit));
      await shot(tag + "-done.png");
      // 文件夹三种结果
      for (const [kind, reason] of [["found", "found"], ["none", "none"], ["multiple", "multiple"]]) {
        await reset({find: {"资料 夹": reason}});
        await evalJs(`$("input").value = ""; true`);
        await dragFiles([dir]);
        await idle();
        await sleep(350);
        const box = await evalJs(`(() => { const i = $("input").getBoundingClientRect(), h = $("inputImgHint"), r = h.getBoundingClientRect();
          return {input: i.height, over: h.scrollHeight - h.clientHeight, ok: i.height >= 40 && i.bottom <= r.top + 1 && r.bottom <= innerHeight && r.right <= innerWidth}; })()`);
        const v = await value(), l = await layers();
        check(box.ok && box.over <= 1 && (kind === "found" ? v.includes("/real/") && l.bad === "" : v === "" && l.bad !== "" && l.size === "14px"),
          tag + " 文件夹" + kind + "：输入框和提示", v + JSON.stringify(l) + JSON.stringify(box));
        await shot(tag + "-folder-" + kind + ".png");
      }
      // 几种原因叠在一起，再加一个用了副本的
      await reset({reason: "none"});
      await dragFiles([dir, huge, plain]);
      await idle();
      await sleep(350);
      const mix = await evalJs(`(() => { const i = $("input").getBoundingClientRect(), h = $("inputImgHint"), r = h.getBoundingClientRect(),
        bad = h.querySelector(".attachfail").getBoundingClientRect(), b = $("inputSendBtn").getBoundingClientRect();
        return {input: i.height, hint: r.height, badSeen: bad.bottom <= r.bottom + 1, send: b.bottom <= innerHeight}; })()`);
      check(mix.input >= 40 && mix.send && mix.hint <= 133 && mix.badSeen, tag + "：多种原因时红字整段看得到，输入框不挤", JSON.stringify(mix));
      await shot(tag + "-mixed.png");
    };
    await scene("zh-light", 1280, 800);
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await scene("zh-dark", 1280, 800);
    await scene("zh-narrow", 390, 760);
    await cmd("Emulation.setEmulatedMedia", {features: []});
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    let errs = await evalJs(`window.__errs`);
    check(errs.length === 0, "中文页面没有报错", JSON.stringify(errs));
    await load("en");
    await scene("en-light", 1280, 800);
    await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: "dark"}]});
    await scene("en-dark", 1280, 800);
    await cmd("Emulation.setEmulatedMedia", {features: []});
    await scene("en-narrow", 390, 760);
    await cmd("Emulation.setDeviceMetricsOverride", {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await reset({find: {"资料 夹": "multiple", "a.txt": "none"}});
    await dragFiles([dir, plain]);
    await idle();
    const enText = await layers();
    check(enText.bad === "Not added, folder “资料 夹”: several look the same, so it is unclear which one you meant. Select it in Finder, press Option+Command+C, then paste it here"
      && enText.soft === "a.txt: used a copy, removed after 7 days" && !/danger|\//i.test(enText.bad.replace("资料 夹", "")), "英文提示", JSON.stringify(enText));
    await reset({platform: "linux", reason: "none"});
    await waitJs(`PLATFORM === "linux"`, "linux", 15000);
    await dragFiles([dir]);
    await idle();
    check(!(await note()).includes("Option") && (await note()).includes("Copy its path, then paste it here"), "非 Mac 不提快捷键", await note());
    // 英文界面：几个文件同一个原因也全是英文
    for (const [error, why] of [["上传内容不完整", "failed"], ["可执行文件和脚本不复制。请拷贝它的路径再粘贴", "runnable"], ["超过 20MB，没有复制。请拷贝它的路径再粘贴", "too_big"], ["只支持 png/jpg/gif/webp 图片（SVG 不收）", ""]]) {
      await reset({platform: "linux", reason: "none", upload: {code: 400, body: {ok: false, error, reason: why}}});
      await dragFiles([plain, make("b.txt")]);
      await idle();
      const text = await note();
      check(text.startsWith("Not added, “a.txt”, “b.txt”: ") && !/[\u3000-\u9fff\uff00-\uffef]/.test(text), "英文两个文件同一原因：" + (why || error), text);
    }
    errs = await evalJs(`window.__errs`);
    check(errs.length === 0, "英文页面没有报错", JSON.stringify(errs));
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
