// 英文界面的纯函数测试：判断结果和中文一模一样；显示出来没有中文；判断函数误收英文就报错。
const fs = require("fs"), path = require("path");
const root = path.join(__dirname, "..", "..");
const html = fs.readFileSync(path.join(root, "ui.html"), "utf8");
const CATALOG = JSON.parse(fs.readFileSync(path.join(root, "lang", "en.json"), "utf8"));
eval(html.match(/\/\/ I18N-BEGIN[\s\S]*?\/\/ I18N-END/)[0]);
eval(html.match(/\/\/ PURE-BEGIN[\s\S]*?\/\/ PURE-END/)[0]);
EN = CATALOG;
let pass = 0, fail = 0;
function ok(name, cond, more = "") { if (cond) pass++; else { fail++; console.log("FAIL " + name + " " + more); } }
const CJK = /[\u4e00-\u9fff，。；：（）「」、！？]/;

// 1. 后台说的每一句话：两种语言下判断结果相同
const slots = k => (k.match(/\{[^{}]*\}/g) || []).length;
const put = (t, n) => { let i = 0; return t.replace(/\{\{|\}\}|\{(\d*)[^{}]*\}/g, (m, d) => m === "{{" ? "{" : m === "}}" ? "}" : "x" + (d ? Number(d) + 1 : ++i)); };
const samples = Object.keys(CATALOG).filter(k => /[\u4e00-\u9fff]/.test(k)).map(k => [put(k, slots(k)), put(CATALOG[k], slots(k))]);
const more = [];
for (const [z, e] of samples) more.push(["出错：" + z, "Error: " + e], ["boss: " + z, "boss: " + e], ["第一行 x\n" + z, "First line x\n" + e]);
const all = samples.concat(more);
const res = m => ({httpOk: true, ok: true, msg: m});
const judges = {
  sendAccepted: m => sendAccepted(res(m)),
  startActionFailed: m => startActionFailed(res(m), m, "boss"),
  projectNewResult: m => { const r = projectNewResult(m); return [r.ok, r.created, !!r.bossFailed]; },
  upLaunchResult: m => upLaunchResult(m).ok,
  projectTeamUpResult: m => projectTeamUpResult(m).ok,
  itermOpenFailed: m => itermOpenFailed(m),
};
const run = lang => { LANG = lang; return all.map(([z]) => JSON.stringify(Object.entries(judges).map(([n, f]) => f(z)))); };
const inZh = run("zh"), inEn = run("en");
inZh.forEach((v, i) => ok("判断相同", v === inEn[i], JSON.stringify(all[i][0]).slice(0, 80) + " " + v + " " + inEn[i]));

// 2. 误把英文传进判断函数：测试里必须报错，平时还原成中文
LANG = "en"; JUDGE_STRICT = true;
const shown = tr("没有会话 {}", "a");
ok("显示英文", shown === "No session a", shown);
for (const [n, f] of Object.entries(judges)) {
  let threw = false; try { f(shown); } catch (e) { threw = true; }
  ok("误传英文要报错 " + n, threw);
}
JUDGE_STRICT = false;
ok("平时还原成中文", startActionFailed(res(shown), shown, "") === true && J(shown) === "没有会话 a");

// 3. 后台的话经过面板改写后仍显示英文
for (const [z, e] of samples) {
  FROM_HUB.clear();
  learnAll({msg: z, msg_en: e});
  for (const plat of ["mac", "linux"]) {
    const out = L(uiText(z, plat, "hub-a"));
    ok("改写后显示英文", !CJK.test(out.replace(/验收通过|返工：/g, "")), JSON.stringify(z).slice(0, 80) + " => " + out.slice(0, 120));
    ok("英文里不留命令行说法", !/hub up |hub attach|--mkdir|kill-window/.test(out) || /^Usage: /.test(e), out.slice(0, 160));
  }
}
FROM_HUB.clear();
learnAll({msg: "boss: 启动失败——没有会话 a", msg_en: "boss: start failed: No session a"});
ok("去掉前缀的原因", L(upLaunchResult("boss: 启动失败——没有会话 a").reason) === "No session a", L(upLaunchResult("boss: 启动失败——没有会话 a").reason));

// 4. 用户写的字不翻
ok("用户的字原样", escRaw("完成") === "完成" && linkifyPaths("已拒绝") === "已拒绝");
ok("程序的字会换", esc("已拒绝") === "Declined" && esc("已拒绝<b>") === "已拒绝&lt;b&gt;");
ok("变量不参与格式", tr("没有会话 {}", "{}<b>") === "No session {}<b>");

// 5. 源码里每个 tr 都有英文，占位符对得上；不许再有没包的中文
const js = html.slice(html.indexOf("<script>") + 8, html.lastIndexOf("</script>"));
// 局部变量或参数不许和取字函数重名（重名会盖住它，一点就报错）
const names = "tr|L|J|learn|learnAll|esc|escRaw";
const inner = js.slice(js.indexOf("// I18N-END")).split("\n").filter(l => !/^var esc(Raw)? = /.test(l) && !/^\s*\/\//.test(l));
const shadow = inner.filter(l => new RegExp(`\\b(const|let|var) (${names})\\b|\\b(const|let|var) [\\[{][^=]*\\b(${names})\\b[^=]*[\\]}] =|\\((?:[\\w, ]*, )?(${names})(?:, [\\w, ]*)?\\) =>|(^|[ (,])(${names}) =>`).test(l));
ok("没有同名变量", shadow.length === 0, shadow.join(" || "));
const keys = new Set();
for (const m of js.matchAll(/\btr\(("(?:[^"\\]|\\.)*")/g)) keys.add(JSON.parse(m[1]));
ok("数得到句子", keys.size > 400, String(keys.size));
for (const k of keys) {
  const e = Object.prototype.hasOwnProperty.call(CATALOG, k) ? CATALOG[k] : null;
  ok("缺英文", !CJK.test(k) || (e && !CJK.test(e)), k);
  if (e) {
    ok("占位符", slots(k) === slots(e), k);
    ok("英文不含会破坏页面的字符", !/["<>&]/.test(e) || /[<>&"]/.test(k), k);
  }
}
const body = html.slice(html.indexOf("<body"), html.indexOf("<script>")).replace(/<!--[\s\S]*?-->/g, "");
const un = s => s.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
for (const m of body.matchAll(/>([^<]*[\u4e00-\u9fff][^<]*)</g)) if (!/中文 \(Chinese\)/.test(m[1])) ok("静态文字缺英文", !!CATALOG[un(m[1].trim())], m[1].trim());
for (const m of body.matchAll(/ (?:title|placeholder|aria-label)="([^"]*[\u4e00-\u9fff][^"]*)"/g)) ok("静态提示缺英文", !!CATALOG[un(m[1])], m[1]);
for (const f of ["providers.json", "templates/teams.json"]) (function walk(o) {
  if (typeof o === "string") { if (/[\u4e00-\u9fff]/.test(o)) ok("数据文件缺英文 " + f, !!CATALOG[o], o); }
  else if (o && typeof o === "object") for (const k of Object.keys(o)) if (k !== "verified") walk(o[k]);
})(JSON.parse(fs.readFileSync(path.join(root, f), "utf8")));
console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
