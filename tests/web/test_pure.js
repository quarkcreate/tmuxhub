// 前端纯函数单测：从 ui.html 抽出 PURE-BEGIN…PURE-END 段落，用 node 直接跑。
const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(path.join(__dirname, "..", "..", "ui.html"), "utf8");
const m = html.match(/\/\/ PURE-BEGIN[\s\S]*?\/\/ PURE-END/);
if (!m) { console.error("找不到 PURE 区块"); process.exit(1); }
const li = html.match(/\/\/ I18N-BEGIN[\s\S]*?\/\/ I18N-END/);
if (!li) { console.error("找不到 I18N 区块"); process.exit(1); }
eval(li[0]);
LANG = "zh";  // 断言写的是中文；英文在 test_i18n.js 里另测
eval(m[0]);

let pass = 0, fail = 0;
function eq(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (ok) pass++; else { fail++; console.log(`FAIL ${name}: got ${JSON.stringify(got)} want ${JSON.stringify(want)}`); }
}

// statusText
eq("busy", statusText("busy", "忙"), "正在干活");
eq("idle", statusText("idle", "空闲"), "空闲，等你派活");
eq("ask", statusText("ask", "等你确认"), "等你确认");
eq("quota", statusText("quota", "额度用完"), "额度用完");
eq("off-未运行", statusText("off", "未运行"), "未启动");
eq("off-已退出", statusText("off", "已退出"), "已退出");

// extractPaths
eq("abs", extractPaths("产出 /Users/q/x.md 完成"), ["/Users/q/x.md"]);
eq("home", extractPaths("见 ~/demo-app/a/b.md。"), ["~/demo-app/a/b.md"]);
eq("relative", extractPaths("写在 project-docs/03-architecture.md 里"), ["project-docs/03-architecture.md"]);
eq("multi+dedupe", extractPaths("a/b.md 和 a/b.md 以及 c/d.txt"), ["a/b.md", "c/d.txt"]);
eq("exclude-http", extractPaths("https://ex.com/a/b 不是文件"), []);
eq("plain-text", extractPaths("没有路径"), []);
eq("spaces-prefix", extractPaths("产出 /Users/q/My Dir/hello.txt 完成", ["/Users/q/My Dir"]), ["/Users/q/My Dir/hello.txt"]);
eq("spaces-quoted", extractPaths('见 "/Users/q/My Dir/a b.md" 里'), ["/Users/q/My Dir/a b.md"]);

// esc（R2：单引号也要转义）
eq("esc-quote", esc("a'b"), "a&#39;b");
eq("esc-html", esc('<x>&"'), "&lt;x&gt;&amp;&quot;");

// parseProjectHash（M3.5）
eq("proj-hash", parseProjectHash("#/p/alpha"), "alpha");
eq("proj-hash-encoded", parseProjectHash("#/p/%E9%A1%B9%E7%9B%AE"), "项目");
eq("proj-hash-none", parseProjectHash("#/"), "");
eq("proj-hash-empty", parseProjectHash(""), "");

// parseToken（R4）
eq("token-hash", parseToken("#token=abc123", ""), "abc123");
eq("token-hash-amp", parseToken("#x&token=deadBEEF", ""), "deadBEEF");
eq("token-stored", parseToken("", "stored1"), "stored1");
eq("token-none", parseToken("", ""), "");

// usage 颜色分档
eq("usage-61", usageClass(61), "ok");
eq("usage-60", usageClass(60), "warn");
eq("usage-20", usageClass(20), "warn");
eq("usage-19", usageClass(19), "danger");
eq("usage-null", usageClass(null), "unknown");
eq("usage-custom", usageClass(50, 40, 10), "ok");
eq("usage-pct", usagePct(5, 20), 25);
eq("usage-pct-none", usagePct(5, 0), null);
const timeNow = new Date(2026, 11, 19, 9, 0).getTime();
eq("quota-time-today", fmtTime(new Date(2026, 11, 19, 10, 5).getTime(), timeNow), "今天 10:05");
eq("quota-time-tomorrow", fmtTime(new Date(2026, 11, 20, 10, 5).getTime(), timeNow), "明天 10:05");
eq("quota-time-other-day", fmtTime(new Date(2026, 11, 21, 10, 5).getTime(), timeNow), "12月21日 10:05");
const exitedPast = {st:"off", quota_reset_at:timeNow / 1000 - 1,
  quota_resume_skipped:{reason:"exited"}, quota_auto_resume:true};
const exitedPastNoSkip = Object.assign({}, exitedPast, {quota_resume_skipped:null});
const exitedFuture = Object.assign({}, exitedPast, {quota_reset_at:timeNow / 1000 + 3600});
eq("quota-exited-after-reset-hides-clock", quotaClockVisible(exitedPast, timeNow), false);
eq("quota-exited-after-reset-banner-state", quotaResumeExited(exitedPast, timeNow), true);
eq("quota-off-after-reset-without-skip-is-exited", quotaResumeExited(exitedPastNoSkip, timeNow), true);
eq("quota-off-after-reset-without-skip-hides-clock", quotaClockVisible(exitedPastNoSkip, timeNow), false);
eq("quota-exited-before-reset-keeps-clock", quotaClockVisible(exitedFuture, timeNow), true);
eq("quota-clock-exited-label", quotaClockText(exitedFuture, timeNow), "◷ 今天 10:00 会话已退出");
eq("quota-clock-exited-title", quotaClockTitle(exitedFuture, timeNow), "会话已退出，到点不会自动启动");
eq("quota-clock-auto-label", quotaClockText({quota_reset_at:timeNow / 1000 + 3600, quota_auto_resume:true}, timeNow), "◴ 今天 10:00 自动继续");
eq("quota-clock-muted-label", quotaClockText({quota_reset_at:timeNow / 1000 + 3600, quota_auto_resume:false}, timeNow), "◷ 今天 10:00 不自动继续");
const inside = {nodeType: 1};
const outside = {nodeType: 1};
const fakeEl = {contains: n => n === inside || n === fakeEl};
function fakeSel(node, collapsed = false, count = 1) {
  return {rangeCount: count, isCollapsed: collapsed,
          getRangeAt: () => ({collapsed, commonAncestorContainer: node})};
}
eq("selection-none", selectionBlocksRedraw(fakeEl, null, false), false);
eq("selection-collapsed", selectionBlocksRedraw(fakeEl, fakeSel(inside, true), false), false);
eq("selection-empty", selectionBlocksRedraw(fakeEl, fakeSel(inside, false, 0), false), false);
eq("selection-inside", selectionBlocksRedraw(fakeEl, fakeSel(inside), false), true);
eq("selection-outside", selectionBlocksRedraw(fakeEl, fakeSel(outside), false), false);
eq("selection-dragging", selectionBlocksRedraw(fakeEl, null, true), true);
const sic = [{cmd:"/compact"},{cmd:"/model"},{cmd:"/context"},{cmd:"/clear"},{cmd:"/usage"}];
eq("slash-prefix-first", slashFilter(sic, "/co").map(x=>x.cmd), ["/compact","/context"]);
eq("slash-substring", slashFilter(sic, "/pac").map(x=>x.cmd), ["/compact"]);
eq("slash-typo-cam", slashFilter(sic, "/cam").map(x=>x.cmd), ["/compact"]);
eq("slash-typo-campact", slashFilter(sic, "/campact").map(x=>x.cmd), ["/compact"]);
eq("slash-fuzzy-no-zzz", slashFilter(sic, "/zzz"), []);
eq("slash-prefix-before-fuzzy", slashFilter(sic, "/co").map(x=>x.cmd).slice(0, 2), ["/compact", "/context"]);
eq("slash-stale-project-response", slashRequestCurrent(
  {seq: 2, text: "/", name: "c1", project: "alpha"},
  {seq: 3, text: "/", name: "a1", project: "alpha", composing: false}), false);
const many = Array.from({length: 70}, (_, i) => ({cmd: "/a" + String(i).padStart(2, "0")}));
eq("slash-max", slashFilter(many, "/a").length, 60);
eq("slash-late-entry-first", slashFilter(many, "/a59")[0].cmd, "/a59");
eq("slash-beyond-eight", slashFilter(many, "/a")[40].cmd, "/a40");
eq("slash-space-closes", slashFilter(sic, "/compact "), []);
eq("slash-case", slashFilter(sic, "/MOD").map(x=>x.cmd), ["/model"]);
eq("image-message-text", imageMessage("  hello  ", ["/tmp/a.png"]), "hello\n[图片] /tmp/a.png");
eq("image-message-multi", imageMessage("", ["/tmp/a.png", "/tmp/b.jpg"]), "[图片] /tmp/a.png\n[图片] /tmp/b.jpg");
eq("image-message-only-text", imageMessage("hello", []), "hello");
eq("shell-quote-plain", shellQuote("/u/报告-1_a.b@2%+,=:x"), "/u/报告-1_a.b@2%+,=:x");
eq("shell-quote-space", shellQuote("/u/a b"), "'/u/a b'");
eq("shell-quote-meta", ["$", "(", "&", ";", "*", "`", "\"", "\\", "!", "#", "~", "（", "\u3000"].map(c => shellQuote("/u/" + c)[0]).join(""), "'".repeat(13));
eq("shell-quote-single", shellQuote("/u/it's"), "'/u/it'\\''s'");
eq("file-url-ok", fileUrlPath("file://LocalHost/u/%E4%B8%AD%20a/"), "/u/中 a");
eq("file-url-bad", ["file://h/u/a", "file:///u/%zz", "file:///u/%00", "file:///u/%0A", "file:///u/%E2%80%A8", "file:///u/a%2Fb",
  "file:///.file/id=1.2", "file:///C:/a", "file:////srv/a", "file:///u/a?x", "file:///u/a#x", "file:/u/a", "http://x/a", "file:///"].map(fileUrlPath).join(""), "");
eq("drop-paths-plain-fallback", dropFilePaths("", "file:///u/a\nfile:///u/b"), ["/u/a", "/u/b"]);
eq("drop-paths-mixed-text", dropFilePaths("", "看\nfile:///u/a"), []);
eq("drop-match-same-name", matchDropPaths(["a", "a"], ["/x/a", "/y/a"]), ["/x/a", "/y/a"]);
eq("drop-match-ambiguous", matchDropPaths(["a", "a"], ["/x/a"]), ["", ""]);
eq("splice", [spliceText("前后", 1, "/p").value, spliceText("", 0, "/p").value, spliceText("a ", 2, "/p").value], ["前 /p 后", "/p ", "a /p "]);
eq("image-cap-yes", imageCapability(true), {send:true, hint:""});
eq("image-cap-no", imageCapability(false), {send:false, hint:"该会话暂不支持图片"});
eq("disp-label", disp({name:"a", label:"甲方造价"}), "甲方造价");
eq("disp-base", disp({name:"a"}), "a");
eq("disp-tip-label", dispTip({name:"a", label:"甲方造价"}), "英文名：a");
eq("disp-tip-base", dispTip({name:"a"}), "");
eq("disp-owner-label", dispOwner("a", [{name:"a", label:"甲方造价"}]), "甲方造价");
eq("disp-owner-missing", dispOwner("x", []), "x");
eq("label-20-cn", labelCheck("一二三四五六七八九十一二三四五六七八九十", [], "a").ok, true);
eq("label-21-cn", labelCheck("一二三四五六七八九十一二三四五六七八九十一", [], "a").ok, false);
eq("label-trim", labelCheck("  甲方  ", [], "a").value, "甲方");
eq("label-empty-clear", labelCheck("   ", [], "a"), {ok:true, value:"", warn:""});
eq("label-ctrl", labelCheck("a\nb", [], "a").ok, false);
eq("label-tab", labelCheck("a\tb", [], "a").ok, false);
eq("label-zwsp", labelCheck("a\u200bb", [], "a").ok, false);
eq("label-dup-name", labelCheck("b", [{name:"a"},{name:"b"}], "a").warn, "和 b 重名");
eq("label-dup-name-with-label", labelCheck("b", [{name:"a"},{name:"b", label:"乙方"}], "a").warn, "和 乙方 重名");
eq("label-own-base-no-warn", labelCheck("a", [{name:"a"},{name:"b"}], "a").warn, "");
eq("label-dup-label", labelCheck("甲方", [{name:"a"},{name:"b", label:"甲方"}], "a").warn, "和 甲方 重名");
eq("label-dup-ok", labelCheck("乙方", [{name:"a"},{name:"b", label:"甲方"}], "a").warn, "");
eq("image-cap-unknown", imageCapability("unknown").send, true);
eq("image-cap-unknown-hint", imageCapability("unknown").hint.includes("未验证"), true);
const st = {visible:true, items:sic, index:0, text:"/compact", shift:false};
eq("slash-key-ime", slashKeyAction(st, "Enter", true), "none");
eq("slash-key-up", slashKeyAction(st, "ArrowUp", false), "up");
eq("slash-key-tab", slashKeyAction(st, "Tab", false), "complete");
eq("slash-key-enter-exact", slashKeyAction(st, "Enter", false), "send");
eq("slash-key-enter-partial", slashKeyAction(Object.assign({}, st, {text:"/comp"}), "Enter", false), "complete");
eq("slash-key-esc", slashKeyAction(st, "Escape", false), "close");
eq("slash-key-hidden", slashKeyAction(Object.assign({}, st, {visible:false}), "Enter", false), "none");
const l1 = linkifyPaths("see /Users/q/a.py.", "/tmp", "w");
eq("link-absolute", l1.includes('class="plink"') && l1.includes("a.py"), true);
const l2 = linkifyPaths("见 `~/My Dir/a b.md`", "/tmp", "w");
eq("link-tilde-space", l2.includes('data-p="~/My Dir/a b.md"'), true);
const l3 = linkifyPaths("修改 src/app.py:12", "/Users/q/proj", "w");
eq("link-relative-line", l3.includes('data-p="src/app.py"') && l3.includes(":12"), true);
eq("link-relative-no-cwd", linkifyPaths("src/app.py", "", "w").includes("plink"), false);
eq("link-url-no", linkifyPaths("http://example.com/a.py", "/tmp", "w").includes("plink"), false);
eq("link-and-or", linkifyPaths("and/or", "/tmp", "w").includes("plink"), false);
eq("link-isolated-api", linkifyPaths("/api/state", "/tmp", "w").includes("plink"), false);
const l4 = linkifyPaths("<img src=x onerror=alert(1)> /Users/q/a.py", "/tmp", "w");
eq("link-escapes-html", l4.includes("<img") === false && l4.includes("&lt;img"), true);
const l5 = linkifyPaths("/Users/q/a.py and /Volumes/x/b.txt", "/tmp", "w");
eq("link-multiple", (l5.match(/class="plink"/g) || []).length, 2);
eq("link-quote", linkifyPaths('"/Users/q/a.py"', "/tmp", "w").includes("plink"), true);
eq("deliverd-on", deliverdText(true), "");
eq("deliverd-off", deliverdText(false), "");
eq("deliverd-btn-on", deliverdButtonText(true), "");
eq("deliverd-btn-off", deliverdButtonText(false), "消息送不出去，点这里恢复");
eq("deliverd-btn-display-on", deliverdButtonDisplay(true), "none");
eq("deliverd-btn-display-off", deliverdButtonDisplay(false), "");
eq("sidebar-width-narrow-auto", sidebarShouldCollapse(800, false, false), true);
eq("sidebar-width-wide-auto", sidebarShouldCollapse(1000, false, true), false);
eq("sidebar-width-899", sidebarShouldCollapse(899, false, false), true);
eq("sidebar-width-900", sidebarShouldCollapse(900, false, true), false);
eq("sidebar-width-narrow-manual-expanded", sidebarShouldCollapse(800, true, false), false);
eq("sidebar-width-wide-manual-collapsed", sidebarShouldCollapse(1000, true, true), true);
eq("sidebar-dot-busy", sidebarDot({statuses:["busy"]}), "green");
eq("sidebar-dot-idle", sidebarDot({statuses:["idle"]}), "gray");
eq("sidebar-dot-ask", sidebarDot({statuses:["ask"]}), "red");
eq("sidebar-dot-quota", sidebarDot({statuses:["quota"]}), "warn");
eq("sidebar-dot-needs-login", sidebarDot({statuses:["needs_login"]}), "warn");
eq("sidebar-dot-pending", sidebarDot({statuses:["idle"], pending:2}), "red");
eq("sidebar-dot-deliverd-off", sidebarDot({statuses:["busy"]}, false), "green");
eq("recover-all-none", needsRecoverAll([{st:"busy"}, {st:"idle"}, {st:"ask"}]), false);
eq("recover-all-off", needsRecoverAll([{st:"busy"}, {st:"off", stopped:false}]), true);
eq("recover-all-stopped-skip", needsRecoverAll([{st:"off", stopped:true}, {st:"busy"}]), false);
eq("recover-all-empty", needsRecoverAll([]), false);
eq("sidebar-pending", sidebarPending({pending:3}), 3);
eq("sidebar-pending-none", sidebarPending({}), 0);
eq("sidebar-arch-closed", sidebarArchived([{name:"a"}], false), []);
eq("sidebar-arch-open", sidebarArchived([{name:"a"}], true), [{name:"a"}]);
eq("sidebar-agent-dot", [agentDot("busy"), agentDot("ask"), agentDot("idle")], ["green","red","gray"]);
eq("sidebar-agent-dot-err", agentDot({st:"idle", model_error:"模型不可用"}), "warn");
eq("sidebar-agent-dot-switch", agentDot({st:"busy", switch_suspect:"签名"}), "warn");
eq("sidebar-agent-dot-quota", [agentDot("quota"), agentDot("needs_login"), agentDot("ask")], ["warn","warn","red"]);
// 1.1.17 侧栏额度用完小标签：会话名 + 恢复时间；多个会话写数量，title 明细
const qt1 = quotaTagInfo({quota: 1, quota_sessions: [{name: "reviewer", reset_at: timeNow / 1000 + 3600}]}, timeNow);
eq("quota-tag-single", qt1.text, "reviewer 额度用完 · 今天 10:00 恢复");
eq("quota-tag-single-detail", qt1.detail, qt1.text);
eq("quota-tag-single-label", quotaTagInfo({quota_sessions: [{name: "q1", label: "甲方造价", reset_at: timeNow / 1000 + 3600}]}, timeNow).text,
  "甲方造价 额度用完 · 今天 10:00 恢复");
const qt2 = quotaTagInfo({quota: 2, quota_sessions: [{name: "a", reset_at: timeNow / 1000 + 3600}, {name: "b", reset_at: timeNow / 1000 + 7200}]}, timeNow);
eq("quota-tag-multi", qt2.text, "2 个会话额度用完");
eq("quota-tag-multi-detail", qt2.detail.split("\n"), ["a 额度用完 · 今天 10:00 恢复", "b 额度用完 · 今天 11:00 恢复"]);
eq("quota-tag-no-reset", quotaTagInfo({quota_sessions: [{name: "a", reset_at: null}]}, timeNow).text, "a 额度用完");
eq("quota-tag-legacy-count", quotaTagInfo({quota: 2}, timeNow).text, "2 个会话额度用完");
eq("quota-tag-legacy-one", quotaTagInfo({quota: 1}, timeNow).text, "额度用完");
eq("quota-tag-none", quotaTagInfo({quota: 0}, timeNow), null);
const qp1 = quotaTagParts(qt1);
eq("quota-tag-parts-single", qp1.short === "reviewer 额度用完" && qp1.time === " · 今天 10:00 恢复" &&
  qp1.short + qp1.time === qt1.text, true);
const qpNo = quotaTagParts(quotaTagInfo({quota_sessions: [{name: "a", reset_at: null}]}, timeNow));
eq("quota-tag-parts-no-time", qpNo.short === "a 额度用完" && qpNo.time === "", true);
eq("signup-https", safeSignupUrl("https://platform.deepseek.com/x"), "https://platform.deepseek.com/x");
eq("signup-http", safeSignupUrl("http://example.com/a"), "http://example.com/a");
eq("signup-javascript", safeSignupUrl("javascript:alert(1)"), "");
eq("signup-data", safeSignupUrl("data:text/html,x"), "");
eq("sidebar-agent-short", [agentShort({st:"busy"}), agentShort({st:"idle"}),
  agentShort({st:"quota"}), agentShort({model_error:"x"}), agentShort({switch_unconfirmed:true})],
  ["干活中","空闲","额度用完","模型不可用","切换未确认"]);
const hoverText = projectHover({title:"项目一", boss:"pm", online:1, agents_count:2,
  tasks:{"进行中":3,"受阻":1,"待验收":2,"完成":4}, quota:1, last:"最近消息",
  backup_fail:{reason:"push 失败"}});
eq("project-hover-stats", ["总管：pm","在线 1/2","进行中 3","受阻 1","额度用完 1","最近消息","push 失败"].every(x => hoverText.includes(x)), true);
eq("sidebar-short-home", shortPath("/Users/q/Projects/x"), "~/Projects/x");
eq("agents-boss-first", sortAgents([{name:"w"},{name:"boss",boss:true},{name:"x"}]).map(a=>a.name), ["boss","w","x"]);
eq("agents-order-keep", sortAgents([{name:"w"},{name:"x"}]).map(a=>a.name), ["w","x"]);
eq("risk-low", riskLabel("low"), "低风险");
eq("risk-high", riskLabel("high"), "高风险");
eq("agy-helper-blocked", helperBlockReason("agy").includes("暂不支持"), true);
eq("claude-helper-ok", helperBlockReason("claude"), "");

// provider readiness / workdir / trust labels
eq("ready-api-no-key", providerReady({id:"deepseek",needs_key:true,has_key:false}, {}), false);
eq("ready-api-key", providerReady({id:"deepseek",needs_key:true,has_key:true}, {}), true);
eq("ready-account-avail", providerReady({id:"claude",needs_key:false}, {available:true}), true);
eq("ready-account-no", providerReady({id:"claude",needs_key:false}, {available:false}), false);
eq("default-keep", defaultProvider("deepseek", ["claude","ollama"], "claude"), "claude");
eq("default-prefer", defaultProvider("ollama", ["claude","ollama"], "claude"), "ollama");
eq("default-recommend", defaultProvider("deepseek", ["claude"], "claude"), "claude");
eq("trust-labels", askLabels("Do you trust the files in this folder?"), ["信任此文件夹", "不信任"]);
eq("normal-labels", askLabels("Do you want to proceed?"), ["允许", "拒绝"]);
// 1.1.17 键盘转发：空输入框/页面空白/按钮/链接都转发；只有非空文字编辑时不抢键
eq("key-up", keyToAgentKey("ArrowUp"), "up");
eq("key-enter", keyToAgentKey("Enter"), "enter");
eq("key-other", keyToAgentKey("a"), "");
eq("forward-ok", canForwardAskKey("BODY", false, false, true, false, false), true);
eq("forward-input-empty", canForwardAskKey("INPUT", false, false, true, false, false, ""), true);
eq("forward-input-text", canForwardAskKey("INPUT", false, false, true, false, false, "草稿"), false);
eq("forward-textarea-empty", canForwardAskKey("TEXTAREA", false, false, true, false, false, ""), true);
eq("forward-textarea-text", canForwardAskKey("TEXTAREA", false, false, true, false, false, "x"), false);
eq("forward-editable-text", canForwardAskKey("DIV", true, false, true, false, false, "abc"), false);
eq("forward-button", canForwardAskKey("BUTTON", false, false, true, false, false), true);
eq("forward-link", canForwardAskKey("A", false, false, true, false, false), true);
eq("forward-dialog", canForwardAskKey("BODY", false, true, true, false, false), false);
eq("forward-not-ask", canForwardAskKey("BODY", false, false, false, false, false), false);
eq("forward-repeat", canForwardAskKey("BODY", false, false, true, true, false), false);
eq("forward-modifier", canForwardAskKey("BODY", false, false, true, false, true), false);

// 状态条：GLM limits / 直连余额 / 非 Claude 不显示 5h/7d
const si = (a) => statusItems(a, {ok: 60, warn: 20}).join(" · ");
const glm = si({name: "g", provider: "glm", kind: "claude", model: "glm-4",
  usage: {status: {available: false, reason: "还没数据"}, balance: {available: true,
    buckets: [{group: "", window: "5 小时", remaining: 78, reset: null}]}}});
eq("status-glm-quiet", glm.includes("剩余 78%") && !glm.includes("pill") &&
  !/u-(ok|warn|danger)/.test(glm) && !glm.includes("undefined"), true);
const glmWarn = si({name: "g", provider: "glm", kind: "claude",
  usage: {status: {available: false}, balance: {available: true,
    buckets: [{group: "", window: "5h", remaining: 10, reset: null}]}}});
eq("status-glm-pill-warn", glmWarn.includes('class="pill warn"') && glmWarn.includes("快用完") &&
  glmWarn.includes("5 小时"), true);
const glmQuota = si({name: "g", provider: "glm", kind: "claude",
  usage: {status: {available: false}, balance: {available: true,
    buckets: [{group: "", window: "weekly", remaining: 0, reset: null}]}}});
eq("status-glm-pill-danger", glmQuota.includes('class="pill danger"') && glmQuota.includes("已用完") &&
  glmQuota.includes("7 天"), true);
eq("quota-alert-boundary", quotaAlert(20) && quotaAlert(20).tone === "warn" && quotaAlert(20.1) === null &&
  quotaAlert(0).tone === "danger", true);
const glmRaw = si({name: "g", provider: "glm", kind: "claude",
  usage: {status: {available: false}, balance: {available: true,
    limits: [{type: "TOKENS_LIMIT", unit: 3, number: 5, percentage: 22, nextResetTime: 1}]}}});
eq("status-glm-raw-limits", glmRaw.includes("剩余 78%") && !glmRaw.includes("undefined"), true);
eq("status-glm-no-5h7d", glm.includes("5 小时 查不到") || glm.includes("7 天 查不到"), false);
const ds = si({name: "d", provider: "deepseek", kind: "claude", model: "ds",
  usage: {status: {available: false, reason: "no status"}, balance: {available: true, remaining: 12.5, currency: "CNY"}}});
eq("status-amount-no-color", ds.includes("余额 12.5 CNY") && !/u-(ok|warn|danger)/.test(ds), true);
const missing = si({name: "d", provider: "deepseek", kind: "claude", usage: {balance: {available: true, currency: "CNY"}}});
eq("status-no-guess-zero", missing.includes("余额"), false);
const agyRunning = si({name: "a", provider: "agy", kind: "agy", running: true, usage: {}});
const agyStopped = si({name: "a", provider: "agy", kind: "agy", running: false, usage: {}});
eq("status-agy-running-has-refresh", agyRunning.includes("刷新额度"), true);
eq("status-agy-stopped-hides-refresh", agyStopped.includes("刷新额度"), false);
const providerSwitch = [
  {name:"a", provider:"agy", kind:"agy", running:true, st:"idle"},
  {name:"c1", provider:"codex", kind:"codex", running:true, st:"idle"}
];
eq("status-selection-refresh-agy", showAgyRefresh(selectedStatusAgent(providerSwitch, "a")), true);
eq("status-selection-refresh-codex-after-agy", showAgyRefresh(selectedStatusAgent(providerSwitch, "c1")), false);
for (const [label, agent] of [
  ["non-agy", {provider: "claude", kind: "claude", running: true, st: "idle"}],
  ["quota", {provider: "agy", kind: "agy", running: true, st: "quota"}],
  ["login", {provider: "agy", kind: "agy", running: true, st: "needs_login"}],
  ["manual-stop", {provider: "agy", kind: "agy", running: true, st: "idle", stopped: true}],
]) eq(`status-agy-refresh-hidden-${label}`, showAgyRefresh(agent), false);
eq("agy-switch-confirm-needed", shouldConfirmAgySwitch("agy", "agy", "claude-opus", "gemini-pro"), true);
eq("agy-switch-confirm-provider-change", shouldConfirmAgySwitch("agy", "claude", "", "opus"), true);
eq("agy-switch-confirm-not-needed-for-claude", shouldConfirmAgySwitch("claude", "claude", "opus", "sonnet"), false);
const claudeNo = si({name: "c", provider: "claude", kind: "claude", model: "opus", cwd: "/Users/alice/demo-app",
  usage: {status: {available: false, reason: "首次回复后才有"}}});
eq("status-claude-missing-hidden", !claudeNo.includes("首次回复后才有") && !claudeNo.includes("查不到") &&
  !claudeNo.includes("statusLine") && claudeNo.includes("目录 ~/demo-app"), true);
eq("status-claude-no-5h7d", claudeNo.includes("5 小时") || claudeNo.includes("7 天"), false);
const third = si({name: "x", provider: "deepseek", kind: "claude", model: "ds",
  usage: {status: {available: true, context_used: 40}, balance: {available: false}}});
eq("status-third-context-note", third.includes("上下文 40% 已用（估算/可能不准）") && !third.includes("5 小时"), true);
const agy = si({name: "a", provider: "agy", kind: "agy", model: "gemini",
  usage: {status: {available: false, reason: "n/a"}, subscription: {available: true,
    buckets: [{group: "Gemini", window: "5h", remaining: 85, reset: null}]}, balance: {available: false}}});
eq("status-agy-no-dup", (agy.match(/5 小时/g) || []).length === 1 && agy.includes("Gemini 5 小时 剩余 85%"), true);

// 原始屏幕：带 ❯ 前缀也识别，并按发件人分色
eq("raw-prefix", rawHtml("❯ [来自 我] hi").includes("hl-me"), true);
eq("raw-other", rawHtml("[来自 deepseek] hi").includes("hl-in"), true);
eq("raw-sys", rawHtml("[来自 hub] hi").includes("hl-sys"), true);
eq("workdir-suggest", suggestWorkdir("alpha", ""), "~/Projects/alpha");
eq("workdir-keep", suggestWorkdir("alpha", "/Users/q/my dir"), "/Users/q/my dir");
eq("workdir-auto-default", projectWorkdirAutoMkdir("alpha", "~/Projects/alpha", false), true);
eq("workdir-auto-custom", projectWorkdirAutoMkdir("alpha", "/Users/q/my dir", false), false);
eq("workdir-auto-touched", projectWorkdirAutoMkdir("alpha", "~/Projects/alpha", true), false);
eq("workdir-auto-empty", projectWorkdirAutoMkdir("", "~/Projects/", false), false);
const sideChoices = {projects: [{name: "p2", workdir: "/w/p2"}, {name: "hq", workdir: "/w/hq"},
  {name: "old", status: "archived", workdir: "/w/old"}, {name: "p1", workdir: "/w/p1"}]};
eq("agent-projects-sidebar", agentProjectChoices(sideChoices, null).map(p => p.name), ["p2", "p1"]);
eq("agent-projects-meta-fallback", agentProjectChoices(null, {projects: [{name: "hq"},
  {name: "p1", status: "active"}, {name: "old", status: "archived"}]}).map(p => p.name), ["p1"]);
eq("agent-projects-empty", agentProjectChoices({projects: []}, {projects: [{name: "hq"}]}), []);
eq("ui-text-no-mkdir", uiText("工作目录不存在：/x（加 --mkdir 可创建）"), "工作目录不存在：/x");

// validName
eq("name-ok", validName("a.b-c_1"), true);
eq("name-space", validName("a b"), false);
eq("name-semi", validName("x;y"), false);
eq("name-dot", validName("."), false);
eq("name-dotdot", validName(".."), false);
eq("name-long", validName("a".repeat(33)), false);
// 新建会话中文名 -> 底层名生成
eq("agent-name-as-is", suggestAgentName("writer", []), "writer");
eq("agent-name-pm-new", suggestAgentName("pm新", [{name:"pm"}]), "pm2");
eq("agent-name-pm-new-free", suggestAgentName("pm新", []), "pm1");
eq("agent-name-cn-only", suggestAgentName("文案助手", []), "agent1");
eq("agent-name-cn-clash-name", suggestAgentName("文案助手", [{name:"agent1"}]), "agent2");
eq("agent-name-cn-clash-label", suggestAgentName("文案助手", [{name:"x", label:"agent1"}]), "agent2");
eq("agent-name-long-valid", validName(suggestAgentName("a".repeat(40) + "新", [])), true);
eq("agent-name-long-len", suggestAgentName("a".repeat(40) + "新", []).length <= 32, true);
eq("agent-needs-label-ascii", agentNeedsLabel("writer"), false);
eq("agent-needs-label-cn", agentNeedsLabel("pm新"), true);

// diffTotals
eq("totals", diffTotals([{added: 2, deleted: 1}, {added: 3}]), {added: 5, deleted: 1, count: 2});
eq("empty", diffTotals([]), {added: 0, deleted: 0, count: 0});

// 厂商额度纯函数
eq("vendor-tone-ok", vendorTone("ok"), "ok");
eq("vendor-tone-warn", vendorTone("warn"), "warn");
eq("vendor-tone-quota", vendorTone("quota"), "danger");
eq("vendor-tone-offline", vendorTone("offline"), "unknown");
eq("vendor-text-quota", vendorStateText("quota"), "已用完");
eq("vendor-text-offline", vendorStateText("offline"), "没连上");
eq("vendor-pct-missing", vendorPct(null), null);
eq("vendor-pct-high", vendorPct(120), 100);
eq("vendor-remaining-94", vendorRemaining(94), 6);
eq("vendor-remaining-round", vendorRemaining(66.7), 33);
eq("vendor-remaining-missing", vendorRemaining(null), null);
const resetPM = new Date(2026, 11, 20, 23, 0).getTime();
eq("vendor-reset-pm-next", vendorResetText("10:30 PM", resetPM), "明天 22:30");
eq("vendor-reset-pm-today", vendorResetText("10:30 PM", new Date(2026, 11, 20, 10, 0).getTime()), "今天 22:30");
eq("vendor-reset-num-today", vendorResetText(Math.floor(new Date(2026, 11, 20, 1, 58).getTime() / 1000), new Date(2026, 11, 20, 0, 0).getTime()), "今天 01:58");
eq("vendor-reset-num-tomorrow", vendorResetText(Math.floor(new Date(2026, 11, 21, 1, 58).getTime() / 1000), new Date(2026, 11, 20, 0, 0).getTime()), "明天 01:58");
eq("vendor-reset-num-date", vendorResetText(Math.floor(new Date(2026, 11, 28, 15, 27).getTime() / 1000), new Date(2026, 11, 20, 0, 0).getTime()), "12月28日 15:27");
eq("vendor-reset-md", vendorResetText("Dec 25", new Date(2026, 11, 22, 1, 0).getTime()), "12月25日");
eq("vendor-reset-md-tomorrow", vendorResetText("Dec 25", new Date(2026, 11, 24, 1, 0).getTime()), "明天");
eq("vendor-reset-md-today", vendorResetText("Dec 25", new Date(2026, 11, 25, 1, 0).getTime()), "今天");
eq("vendor-reset-iso", vendorResetText("2026-12-28T15:27:54Z", new Date(2026, 11, 22, 1, 0).getTime()), fmtTime("2026-12-28T15:27:54Z", new Date(2026, 11, 22, 1, 0).getTime()));
eq("vendor-reset-missing", vendorResetText(null), "查不到");
eq("vendor-bar-remaining", vendorBar(20, {ok: 60, warn: 20}), {remaining: 80, width: 80, tone: "ok"});
eq("vendor-bar-warn", vendorBar(50, {ok: 60, warn: 20}), {remaining: 50, width: 50, tone: "warn"});
eq("vendor-bar-danger", vendorBar(90, {ok: 60, warn: 20}), {remaining: 10, width: 10, tone: "danger"});
eq("vendor-bar-missing", vendorBar(null), {remaining: null, width: 0, tone: "unknown"});
eq("vendor-window-5h", vendorWindowName("5h"), "5 小时");
eq("vendor-window-weekly", vendorWindowName("weekly"), "7 天");
eq("vendor-window-7d", vendorWindowName("7d"), "7 天");
eq("vendor-display-family-quota", vendorDisplayState({state: "quota", tone: "danger", windows: [
  {family_label: "Gemini", used_pct: 30}, {family_label: "Claude", used_pct: 100}]}),
  {text: "Claude 已用完", tone: "warn"});
eq("vendor-display-partial", vendorDisplayState({state: "quota", tone: "danger", windows: [
  {family_label: "A", used_pct: 100}, {family_label: "B", used_pct: 100}, {family_label: "C", used_pct: 10}]}),
  {text: "部分用完", tone: "warn"});
eq("vendor-display-all-quota", vendorDisplayState({state: "quota", tone: "danger", windows: [
  {family_label: "Gemini", used_pct: 100}, {family_label: "Claude", used_pct: 100}]}).text, "已用完");
eq("vendor-age-now", vendorAgeText(1000, 1000 * 1000), "刚刚");
eq("vendor-age-min", vendorAgeText(1000, (1000 + 180) * 1000), "3 分钟前");
eq("vendor-age-hour", vendorAgeText(1000, (1000 + 7200) * 1000), "2 小时前");
eq("vendor-age-missing", vendorAgeText(null, 1000), "时间未知");
// 界面清爽度纯函数
eq("project-tone-stable", projectTone("alpha") === projectTone("alpha") && projectTone("alpha") >= 0 && projectTone("alpha") < 6, true);
eq("project-initial", projectInitial("alpha", "项目甲"), "项");
const pf = [
  {name: "a", pending: 1, quota: 0, online: 2, statuses: ["busy", "idle"]},
  {name: "b", pending: 0, quota: 1, online: 0, statuses: ["quota"]},
  {name: "c", pending: 0, quota: 0, online: 0, statuses: ["off"]},
];
eq("project-counts", projectCounts(pf), {all: 3, waiting: 1, quota: 1, running: 2});
eq("project-filter-waiting", pf.filter(p => projectMatchesFilter(p, "waiting")).map(p => p.name), ["a"]);
eq("project-filter-quota", pf.filter(p => projectMatchesFilter(p, "quota")).map(p => p.name), ["b"]);
eq("project-filter-running", pf.filter(p => projectMatchesFilter(p, "running")).map(p => p.name), ["a", "b"]);
eq("project-filter-all", pf.filter(p => projectMatchesFilter(p, "all")).length, 3);
const pm = projectMeta({boss: "pm", tasks: {"进行中": 2, "待验收": 1}, online: 1, agents_count: 3});
eq("project-meta", pm.includes("总管 pm") && pm.includes("在线 1/3") && pm.includes("进行中 2") && pm.includes("待验收 1"), true);
eq("limit-html-quiet", limitHtml("5 小时", 50, null).includes("quiet") && !limitHtml("5 小时", 50, null).includes("pill"), true);
eq("limit-html-pill-warn", limitHtml("5 小时", 20, null).includes("pill warn") && limitHtml("5 小时", 20, null).includes("快用完"), true);
eq("limit-html-pill-danger", limitHtml("5 小时", 0, null).includes("pill danger") && limitHtml("5 小时", 0, null).includes("已用完"), true);
eq("limit-html-missing", limitHtml("5 小时", null, null), "5 小时 查不到");
// providers.json 模型条目可带显示名（{id,name}，与 agy 候选同形；字符串照旧）
const claudeProv = {models: [
  {id: "opus", name: "opus · 自动（跟随 Claude Code 默认）"},
  {id: "claude-opus-5-6", name: "Opus 5.6"},
  "claude-sonnet-5-5",
]};
eq("model-options-rows", modelOptions(claudeProv), [
  {id: "opus", name: "opus · 自动（跟随 Claude Code 默认）"},
  {id: "claude-opus-5-6", name: "Opus 5.6"},
  {id: "claude-sonnet-5-5", name: "claude-sonnet-5-5"},
]);
eq("model-options-empty", modelOptions(null), []);
eq("model-options-skips-bad", modelOptions({models: ["", null, {name: "x"}, {id: " "}]}), []);
eq("model-label-5-6", modelLabel(claudeProv, "claude-opus-5-6"), "Opus 5.6");
eq("model-label-alias-auto", modelLabel(claudeProv, "opus").includes("自动（跟随 Claude Code 默认）"), true);
eq("model-label-plain-fallback", modelLabel(claudeProv, "claude-sonnet-5-5"), "claude-sonnet-5-5");
eq("model-label-unknown", modelLabel(claudeProv, "nope"), "nope");

// 模型下拉：默认项 / 保持当前模型 / 手动填写 / agy 家族分组 / codex 列全
const realProv = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "providers.json"), "utf8"));
const realProvAll = Object.values(realProv).filter(p => p && typeof p === "object" && p.kind);
eq("model-default-text", modelDefaultText(realProv.claude), "默认（opus）");
eq("model-default-text-none", modelDefaultText({}), "默认（厂商默认）");
eq("model-chosen-default", modelChosenValue("", "ignored", false), "");
eq("model-chosen-id", modelChosenValue("claude-opus-5-6", "", false), "claude-opus-5-6");
eq("model-chosen-manual", modelChosenValue(MANUAL_MODEL, "  claude-custom ", false), "claude-custom");
eq("model-chosen-hidden-input", modelChosenValue("", " llama3 ", true), "llama3");
const claudeHtml = modelSelectHtml(realProv.claude, undefined, "");
eq("model-select-default-first", claudeHtml.startsWith('<option value="" selected>默认（opus）</option>'), true);
eq("model-select-manual-last", claudeHtml.endsWith(`<option value="${MANUAL_MODEL}">手动填写…</option>`), true);
eq("model-select-claude-56", claudeHtml.includes('<option value="claude-opus-5-6">Opus 5.6</option>') &&
  claudeHtml.includes('<option value="claude-sonnet-5-6">Sonnet 5.6</option>') &&
  claudeHtml.includes('value="opus">opus · 自动（跟随 Claude Code 默认）</option>'), true);
eq("model-select-current-selected", modelSelectHtml(realProv.claude, undefined, "sonnet").includes('<option value="sonnet" selected>'), true);
const customHtml = modelSelectHtml(realProv.claude, undefined, "claude-legacy-x");
eq("model-select-keep-unknown-current", customHtml.includes('<option value="claude-legacy-x" selected>claude-legacy-x（当前）</option>'), true);
const codexHtml = modelSelectHtml(realProv.codex, undefined, "");
eq("model-select-codex-all", realProv.codex.models.filter(id => codexHtml.includes(`value="${id}">`)).length, realProv.codex.models.length);
eq("model-select-codex-ge9", realProv.codex.models.length >= 9, true);
const agyP = realProv.agy;
const agyHtml = modelSelectHtml(agyP, [{id: "gemini-pro-orchestrator", name: "Gemini Pro Orchestrator"},
  {id: "claude-opus-5-5-thinking", name: "Claude Opus 5.5 Thinking"}], "");
eq("model-select-agy-groups", agyHtml.includes('<optgroup label="gemini"><option value="gemini-pro-orchestrator">Gemini Pro Orchestrator</option></optgroup>') &&
  agyHtml.includes('<optgroup label="claude"><option value="claude-opus-5-5-thinking">Claude Opus 5.5 Thinking</option></optgroup>') &&
  agyHtml.startsWith('<option value="" selected>默认（厂商默认）</option>'), true);
eq("model-select-empty-list", modelSelectHtml({}, [], ""), '<option value="" selected>默认（厂商默认）</option><option value="__manual__">手动填写…</option>');

// 新任务弹窗：产出目录排序去重 / 最近 5 个 / 建议模型分组 / 是否提交 / 跨厂商判断
eq("shorten-short", shortenPathLabel("/tmp/a", 42), "/tmp/a");
eq("shorten-long", (() => { const s = "/Volumes/demo-disk/project-temp/" + "x".repeat(80) + "/out";
  const d = shortenPathLabel(s, 42); return d.length <= 42 && d.includes("…") && d.startsWith("/Volumes/") && d.endsWith("/out"); })(), true);
eq("recent-output-order-limit", recentOutputDirs([
  {id: 1, output_dirs: ["/o/1", "/o/2"], notes: []},
  {id: 2, output_dirs: ["/o/3", "/o/4", "/o/5", "/o/6"], notes: []},
  {id: 3, output_dirs: ["/o/7"], notes: [], created: "2026-12-21 10:00:00"},
]), ["/o/7", "/o/6", "/o/5", "/o/4", "/o/3"]);
eq("recent-output-by-note-time", recentOutputDirs([
  {id: 1, output_dirs: ["/old"], notes: ["2026-12-20 09:00:00 a: 登记产出目录 /old"]},
  {id: 2, output_dirs: ["/new"], notes: ["2026-12-22 09:00:00 a: 登记产出目录 /new"]},
  {id: 3, output_dirs: ["/older"], notes: ["2026-12-19 09:00:00 a: 登记产出目录 /older"]},
]), ["/new", "/old", "/older"]);
eq("recent-output-dedupe", recentOutputDirs([
  {id: 1, output_dirs: ["/x", "/x"], notes: []},
  {id: 2, output_dirs: ["/x", "/y"], notes: []},
]), ["/y", "/x"]);
eq("output-choices-order-dedupe", outputDirChoices("/proj",
  [{cwd: "/proj"}, {cwd: "/a"}, {cwd: "/a"}, {cwd: "/b"}],
  [{id: 1, output_dirs: ["/b", "/o1", "/proj"], notes: []}]),
  ["/proj", "/a", "/b", "/o1"]);
const taskProvs = [realProv.claude, realProv.deepseek, realProv.codex, realProv.agy];
const tmHtml = taskModelHtml(taskProvs, [], "");
eq("task-model-first-unspecified", tmHtml.startsWith('<option value="" selected>不指定</option>'), true);
eq("task-model-manual-last", tmHtml.endsWith('<option value="__manual__">手动填写…</option>'), true);
eq("task-model-groups", tmHtml.includes('<optgroup label="Claude（官方登录）">') &&
  tmHtml.includes('<optgroup label="DeepSeek（官方 Anthropic 端点）">') &&
  tmHtml.includes('<optgroup label="OpenAI GPT（Codex 登录）">') &&
  !tmHtml.includes('<optgroup label="Google Antigravity（agy / Gemini）">'), true);
eq("task-model-claude-friendly", tmHtml.includes('<option value="claude-opus-5-6">Opus 5.6</option>') &&
  tmHtml.includes('value="opus">opus · 自动（跟随 Claude Code 默认）</option>'), true);
eq("task-model-codex-all", realProv.codex.models.every(id => tmHtml.includes(`value="${id}"`)), true);
eq("task-model-agy-with-cache", taskModelHtml(taskProvs, [{id: "gemini-pro-orchestrator", name: "Gemini Pro Orchestrator"}], "")
  .includes('<optgroup label="Google Antigravity（agy / Gemini）"><option value="gemini-pro-orchestrator">Gemini Pro Orchestrator</option></optgroup>'), true);
eq("task-model-keep-current", taskModelHtml(taskProvs, [], "custom-model-x")
  .includes('<option value="custom-model-x" selected>custom-model-x（当前）</option>'), true);
eq("task-model-select-current", taskModelHtml(taskProvs, [], "claude-sonnet-5-6")
  .includes('<option value="claude-sonnet-5-6" selected>Sonnet 5.6</option>'), true);
eq("task-suggest-untouched", taskSuggestModel("opus", "", false), "");
eq("task-suggest-untouched-manual", taskSuggestModel(MANUAL_MODEL, "x", false), "");
eq("task-suggest-touched-select", taskSuggestModel("claude-opus-5-6", "", true), "claude-opus-5-6");
eq("task-suggest-touched-manual", taskSuggestModel(MANUAL_MODEL, "  my-model ", true), "my-model");
eq("task-suggest-touched-default", taskSuggestModel("", "", true), "");
const decP = [realProv.claude, realProv.codex, realProv.agy];
eq("suggest-cross-claude-to-codex", suggestModelDecision(decP, [], "claude-opus-5-6", {provider: "codex", model: "gpt-6.3-astra"}),
  {action: "skip", suggestProvider: "claude", agentProvider: "codex"});
eq("suggest-cross-codex-to-claude", suggestModelDecision(decP, [], "gpt-6.3-astra", {provider: "claude", model: "opus"}),
  {action: "skip", suggestProvider: "codex", agentProvider: "claude"});
eq("suggest-same-provider-confirm", suggestModelDecision(decP, [], "claude-opus-5-6", {provider: "claude", model: "opus"}),
  {action: "confirm", suggestProvider: "claude", agentProvider: "claude"});
eq("suggest-shared-model-own-provider-first", suggestModelDecision(decP, [{id: "claude-opus-5-6", name: "Opus"}],
  "claude-opus-5-6", {provider: "agy", model: "gemini-pro"}),
  {action: "confirm", suggestProvider: "agy", agentProvider: "agy"});
eq("suggest-manual-confirm", suggestModelDecision(decP, [], "my-custom", {provider: "claude", model: "opus"}),
  {action: "confirm", suggestProvider: "", agentProvider: "claude"});
eq("suggest-same-model-assign", suggestModelDecision(decP, [], "opus", {provider: "claude", model: "opus"}),
  {action: "assign", suggestProvider: "", agentProvider: "claude"});
eq("suggest-default-model-assign", suggestModelDecision(decP, [], "opus", {provider: "claude", model: "默认"}),
  {action: "assign", suggestProvider: "", agentProvider: "claude"});
eq("suggest-agy-to-claude-skip", suggestModelDecision(decP, [{id: "gemini-pro-orchestrator", name: "Gemini"}],
  "gemini-pro-orchestrator", {provider: "claude", model: "opus"}),
  {action: "skip", suggestProvider: "agy", agentProvider: "claude"});

// 1.1.18 第二批：定稿 a 状态条（友好模型名 / ~ 缩写 / 缺项不显示）
eq("tilde-home", tildePath("/Users/alice/demo-app/x"), "~/demo-app/x");
eq("tilde-home-root", tildePath("/Users/alice"), "~");
eq("tilde-linux", tildePath("/home/me/proj"), "~/proj");
eq("tilde-other", tildePath("/Volumes/demo-disk/a"), "/Volumes/demo-disk/a");
eq("status-model-claude-56", statusModelName("claude", "claude-opus-5-6", realProvAll), "Opus 5.6");
eq("status-model-claude-alias", statusModelName("claude", "opus", realProvAll).includes("自动（跟随 Claude Code 默认）"), true);
eq("status-model-codex", statusModelName("codex", "gpt-6.3-astra", realProvAll), "gpt-6.3-astra");
eq("status-model-unknown", statusModelName("claude", "my-custom", realProvAll), "my-custom");
eq("status-model-empty", statusModelName("claude", "", realProvAll), "");
P = realProvAll;
const siFriendly = si({name: "c", provider: "claude", kind: "claude", model: "claude-opus-5-6",
  cwd: "/Users/alice/demo-app", usage: {status: {available: true, context_used: 40,
    five_hour: {used: 25, resets_at: null}, seven_day: {used: null}}}});
P = null;
eq("status-friendly-tilde", siFriendly.includes("模型 Opus 5.6") && siFriendly.includes("目录 ~/demo-app") &&
  siFriendly.includes("上下文 40% 已用") && siFriendly.includes("5 小时 剩余 75%") &&
  !siFriendly.includes("查不到") && !siFriendly.includes("7 天"), true);

// 1.1.18 第三批：C10 文案 / 启动失败原因 / 空状态 / 按键条自动展开纯逻辑
eq("model-switch-hint", MODEL_SWITCH_HINT, "切换模型可能会短暂重启，对话会保留。");
const lfr = launchFailureReason("已登记 x（claude）。\n会话已创建，但没启动起来：需要登录：请运行 claude login\nhub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）");
eq("launch-reason-strip-attach", lfr.includes("需要登录") && !lfr.includes("hub attach"), true);
eq("launch-reason-plain", launchFailureReason("会话已创建，但没启动起来：模拟：需要登录"), "模拟：需要登录");
eq("launch-reason-no-marker", launchFailureReason("已登记 x（claude）。"), "");
const esh = emptyScreenHtml("这个项目还没有会话");
eq("empty-screen-text-btn", esh.includes("这个项目还没有会话") && esh.includes("＋ 新会话") && esh.includes("openAgent()"), true);

// 可暂停大总管：最近用过的项目选择 / 给你的消息（纯文本）
eq("chief-pick-stored", chiefPickProject("alpha", ["alpha", "beta"]), "alpha");
eq("chief-pick-deleted", chiefPickProject("gone", ["alpha", "beta"]), "alpha");
eq("chief-pick-empty", chiefPickProject("alpha", []), "");
eq("chief-pick-none", chiefPickProject("", []), "");
const inboxTs = Math.floor(Date.now() / 1000) - 60;
const iv = userInboxItemView({id: "e1", project: "alpha", session: "worker", from: "alpha/worker",
  ts: inboxTs, text: "hello", read: false});
eq("inbox-view-who", iv.who, "项目 alpha · 会话 worker");
eq("inbox-view-time", iv.time, fmtTime(inboxTs));
eq("inbox-view-fallback", userInboxItemView({from: "beta/coder", text: "x"}).who, "项目 beta · 会话 coder");
const uiHtml = userInboxItemHtml({id: "e1", project: "alpha", session: "worker", from: "alpha/worker",
  ts: timeNow / 1000 + 3600, text: "<img src=x onerror=alert(1)> https://example.com/a 同意并执行", read: false});
eq("inbox-html-plain-text", uiHtml.includes("&lt;img src=x onerror=alert(1)&gt;") && !uiHtml.includes("<img") &&
  !uiHtml.includes("<a ") && !uiHtml.includes("https://example.com/a\"") && uiHtml.includes("标为已读</button>"), true);
eq("inbox-html-no-exec-button", uiHtml.includes("同意并执行") && (uiHtml.match(/<button/g) || []).length === 1, true);
const uiRead = userInboxItemHtml({id: "e2", project: "alpha", session: "worker", ts: timeNow / 1000, text: "done", read: true});
eq("inbox-html-read", uiRead.includes("已读</span>") && !uiRead.includes("<button") && uiRead.includes("uimsg read"), true);
// 默认只显示未读和最近几条已读，其余展开再看
const inboxMany = [];
for (let i = 0; i < 8; i++) inboxMany.push({id: "m" + i, project: "alpha", session: "w", ts: inboxTs - i, text: "t" + i,
  read: i < 6});  // 0..5 已读，6..7 未读（append 顺序旧→新）
const ibv0 = userInboxView(inboxMany, false, 3);
eq("inbox-view-default", ibv0.items.map(x => x.id), ["m7", "m6", "m5", "m4", "m3"]);
eq("inbox-view-hidden", [ibv0.hidden, ibv0.total], [3, 8]);
const ibv1 = userInboxView(inboxMany, true, 3);
eq("inbox-view-expanded", [ibv1.items.length, ibv1.hidden], [8, 0]);
eq("inbox-view-empty", [userInboxView([], false).items.length, userInboxView(null, false).hidden], [0, 0]);

// 排队消息条目与发送提示
const qh = queuedItemHtml({id: "q1abcdef1234", no: 1, from: "p1/boss", ts: "2026-12-23 10:00:00",
  text: "<b>第一行</b>\n第二行不该直接显示", status: "queued", status_label: "排队中",
  reason: "输入框里有你没发完的字，暂时没有自动发送"});
eq("queued-item-first-line", qh.includes("&lt;b&gt;第一行&lt;/b&gt;") && !qh.includes("第二行不该直接显示</span>") &&
  qh.includes("title=\"&lt;b&gt;第一行&lt;/b&gt;\n第二行不该直接显示"), true);
eq("queued-item-cancel", qh.includes(">取消</button>") && qh.includes("data-id=\"q1abcdef1234\"") &&
  qh.includes("输入框里有你没发完的字，暂时没有自动发送"), true);
eq("queued-item-no-id-text", !qh.replace(/data-id="[^"]*"/g, "").replace(/onclick="[^"]*"/g, "").includes("q1abcdef1234"), true);
const qbusy = queuedItemHtml({id: "q2", text: "x", status_label: "排队中"}, {canceling: true});
eq("queued-item-canceling", qbusy.includes("disabled") && qbusy.includes("取消中…"), true);
const qfail = queuedItemHtml({id: "q3", text: "x", status_label: "正在发送"}, {error: "消息正在发送，取消不了"});
eq("queued-item-error-inline", qfail.includes('class="qreason qerr"') && qfail.includes("消息正在发送，取消不了"), true);
eq("quota-short-html", quotaShortHtml("a<b 额度用完"), '<span class="st-who">a&lt;b</span><span class="st-state"> 额度用完</span>');
eq("quota-short-html-many", quotaShortHtml("2 个会话额度用完"), '<span class="st-who">2 个会话</span><span class="st-state">额度用完</span>');
eq("ask-guide-ok", [askGuide("ok").allow, askGuide(undefined).allow], [true, true]);
eq("ask-guide-unreadable", [askGuide("unreadable").allow, askGuide("unreadable").tip.includes("请在 ⌨ 按键里用上下键加回车")], [false, true]);
eq("ask-guide-partial", [askGuide("partial").allow, askGuide("partial").tip.includes("看不到开头")], [false, true]);
eq("ask-guide-unknown-top", [askGuide("unknown_top").allow, askGuide("unknown_top").tip.includes("到终端看完整内容")], [false, true]);
eq("ask-guide-no-yes", [askGuide("no_yes").allow, askGuide("no_yes").tip.includes("⌨ 按键")], [false, true]);
eq("toast-idle-no-queue", sendToastText("agent1: 已排队（25c4f510b2cb），对方空闲时送达", false), "已送达");
// 文案/草稿 key/切模型提示
eq("draft-key-project-session", [draftKey("p", "p1", "w1"), draftKey("p", "p2", "w1"), draftKey("h", "hq", "boss")],
  ["p:p1|w1", "p:p2|w1", "h:hq|boss"]);
eq("agent-created-display-name", agentCreatedText("writer", "写手"), "已创建 写手，已启动");
eq("agent-created-raw-name", agentCreatedText("writer", ""), "已创建 writer，已启动");
eq("key-toast-not-ok", [keyToastText("esc"), keyToastText("enter")], ["已按 Esc", "已按回车"]);
eq("model-switch-restart-plain", (() => {
  const s = modelSwitchText("worker: 正在重启以切换到 claude/sonnet…\nworker: 已重启，发送探测消息验证上下文兼容性（超时 120s）");
  return s.includes("claude/sonnet") && s.includes("正在重启") && !s.includes("超时 120s") && !s.includes("探测消息"); })(), true);
eq("model-switch-pending-plain", modelSwitchText("worker: 正忙/等确认，已排队，空闲后重启切换"), "等会话空闲后自动切换到 新模型");
eq("model-switch-noop", modelSwitchText("worker: 已经是 sonnet，不切换"), "已经是这个模型了，不用切换");
eq("model-switch-error-kept", (() => {
  const s = modelSwitchText("worker: 缺少 deepseek 的 key：先运行 hub provider set-key deepseek");
  return s.includes("缺少") && !s.includes("hub provider") && !s.startsWith("worker:");
})(), true);
eq("toast-busy-plain", (() => { const s = sendToastText("agent1: 已排队（25c4f510b2cb），对方空闲时送达");
  return s.includes("排队") && !s.includes("25c4f510") && !s.includes("agent1"); })(), true);
eq("toast-not-started", sendToastText("w: 对方还没启动，消息已排队；在面板点[启动]或 hub -p p1 up w。", "off"),
  "对方还没启动，消息已排队，启动后会送达");
eq("toast-paused", sendToastText("大总管已暂停，消息已转给用户", "idle"), "大总管已暂停，消息转到“给你的消息”了");
const okRes = msg => ({httpOk: true, ok: true, msg});
eq("send-accepted", ["w: 已排队（25c4），对方空闲时送达", "w: 对方还没启动，消息已排队；在面板点[启动]或运行 hub up w。", "大总管已暂停，消息已转给用户"].map(m => sendAccepted(okRes(m))), [true, true, true]);
eq("send-not-accepted", ["没有会话 w", "Traceback ...", "", "没有项目 x"].map(m => sendAccepted(okRes(m))), [false, false, false, false]);

// 新手向导 / 提示卡 / project_new 与 up 的真实输出解析
eq("wiz-workdir-follow", [wizardWorkdir("alpha", false, ""), wizardWorkdir("", false, "x"), wizardWorkdir("beta", false, "/old")],
  ["~/hub-projects/alpha", "~/hub-projects/", "~/hub-projects/beta"]);
eq("wiz-workdir-touched", wizardWorkdir("gamma", true, "/Users/me/my dir"), "/Users/me/my dir");
eq("auto-wizard-only-hq", wizardAutoWanted({multi: true, chief: {default_paused: true}, projects: [{name: "hq"}]}), true);
eq("auto-wizard-old-user-only-hq", [wizardAutoWanted({multi: true, projects: [{name: "hq"}]}), wizardAutoWanted({multi: true, chief: {default_paused: false, paused: true}, projects: [{name: "hq"}]})], [false, false]);
eq("auto-wizard-has-project", wizardAutoWanted({multi: true, chief: {default_paused: true}, projects: [{name: "hq"}, {name: "p1", agents: 0}]}), false);
eq("auto-wizard-all-empty", wizardAutoWanted({multi: true, projects: []}), false);
eq("auto-wizard-not-multi", wizardAutoWanted({multi: false, projects: [{name: "hq"}]}), false);
eq("chief-hint-visible", [chiefHintVisible({show: true}, true), chiefHintVisible({show: true}, false),
  chiefHintVisible({show: false}, true), chiefHintVisible(null, true)], [true, false, false, false]);
const pnOk = projectNewResult("已登记 boss（claude / opus）。hub up boss 启动\n项目 alpha 已创建：/r/projects/alpha（工作目录 /w）");
eq("project-new-ok", [pnOk.ok, pnOk.created, pnOk.bossFailed, pnOk.reason], [true, true, "", ""]);
const pnPart = projectNewResult("boss: 没有 provider bad\n项目 alpha 已创建：/r/projects/alpha");
eq("project-new-partial", [pnPart.ok, pnPart.created, pnPart.bossFailed, pnPart.failedName], [false, true, "没有 provider bad", "boss"]);
const pnDup = projectNewResult("项目 alpha 已存在");
eq("project-new-dup", [pnDup.ok, pnDup.created, pnDup.reason], [false, false, "项目 alpha 已存在"]);
const pnDir = projectNewResult("出错：项目工作目录不能是家目录根、AgentHub 数据目录或系统根（含其子目录），请另选/新建一个文件夹");
eq("project-new-dir", [pnDir.ok, pnDir.created, pnDir.reason],
  [false, false, "项目工作目录不能是家目录根、AgentHub 数据目录或系统根（含其子目录），请另选/新建一个文件夹"]);
eq("project-new-empty", projectNewResult("").reason, "创建项目失败");
eq("up-ok", [upLaunchResult("boss: 新建会话", "boss").ok, upLaunchResult("boss: 恢复会话").ok, upLaunchResult("boss: 已在运行").ok], [true, true, true]);
const upFail = upLaunchResult("boss: 启动失败——找不到 claude 命令", "boss");
eq("up-fail-reason", [upFail.ok, upFail.reason], [false, "找不到 claude 命令"]);
const upLogin = upLaunchResult("boss: 需要登录；跳过启动", "boss");
eq("up-login", [upLogin.ok, upLogin.reason.includes("需要登录")], [false, true]);
eq("up-trust-warning-then-ok", upLaunchResult("boss: 工作目录还没有被信任——请到会话/面板里选 Yes（否则它可能直接退出）\nboss: 新建会话").ok, true);
const upEmpty = upLaunchResult("", "boss");
eq("up-empty-fail", [upEmpty.ok, upEmpty.reason], [false, "没有返回启动结果"]);
// 排队原因：对方停在确认框 / 没启动 / 要登录 / 没额度时，直接写出来
for (const [st, word] of [["ask", "确认框"], ["off", "还没启动"], ["login", "登录"], ["quota", "额度"]])
  eq("queued-wait-" + st, queuedItemHtml({id: "1", text: "x", status: "queued", status_label: "排队中"}, {targetStatus: st}).includes(word), true);
eq("queued-wait-idle", queuedItemHtml({id: "1", text: "x", status: "queued", status_label: "排队中"}, {targetStatus: "busy"}).includes("qreason"), false);
eq("queued-wait-backend-kept", queuedItemHtml({id: "1", text: "x", status: "sent_pending", reason: "自动按回车没成功"}, {targetStatus: "ask"}).includes("自动按回车没成功"), true);
// 面板提示去命令行；终端屏幕必须原样
const up195 = uiText("a: 启动失败——缺少 claude 的 API Key：先运行 hub provider set-key claude\nhub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）");
eq("uitext-reason-kept", up195.startsWith("a: 启动失败——缺少 claude 的 API Key") && up195.includes("快速接入") && !/hub (attach|provider)/.test(up195), true);
eq("uitext-queued", uiText("w: 对方还没启动，消息已排队；在面板点[启动]或运行 hub up w。"), "w: 对方还没启动，消息已排队；在面板点[启动]。");
eq("uitext-traceback", uiText("Traceback (most recent call last):\n  File \"x\", line 1\nPermissionError: 不让写"), "PermissionError: 不让写");
eq("uitext-unknown", uiText("未知错误 E_XYZ：原样"), "未知错误 E_XYZ：原样");
const deep195 = uiTextDeep({ok: false, failed: [{name: "a", reason: "启动失败——先运行 hub provider set-key claude"}]});
eq("uitext-deep", deep195.ok === false && deep195.failed[0].reason.includes("快速接入"), true);
for (const cmd of ["Bash(hub up w1 --force)", "$ hub attach --tabs", "请运行 hub provider set-key kimi", "[hub] a 已退出，hub up b 可重开", "x [hub] a 已退出，hub up a 可重开"])
  eq("screen-verbatim " + cmd, rawHtml(cmd, "a", "/tmp").includes(cmd), true);
eq("screen-exited-line", rawHtml("[hub] a 已退出，hub up a 可重开", "a", "/tmp"), "[hub] a 已退出，可在面板点“恢复”重开");

// 查看全 / 向导退出原因 / 停用空态
const ax = {ask_text: "cut", ask_choice: "partial", ask_sig: "s1"};
const av0 = askViewState(ax, null);
eq("askview-partial", [av0.full, av0.allow, av0.choice, av0.text], [false, undefined, "partial", "cut"]);
const av1 = askViewState(ax, {sig: "s1", ok: true, text: "full text", choice: "ok"});
eq("askview-full", [av1.full, av1.choice, av1.text, av1.err], [true, "ok", "full text", ""]);
eq("askview-stale-sig", askViewState(ax, {sig: "old", ok: true, text: "full text", choice: "ok"}).full, false);
eq("askview-loading", [askViewState(ax, {sig: "s1", loading: true}).loading, askViewState(ax, {sig: "s1", loading: true}).full], [true, false]);
eq("askview-err", askViewState(ax, {sig: "s1", ok: false, err: "看不到"}).err, "看不到");
eq("ask-guide-partial-says-full", askGuide("partial").tip.includes("点一下看全"), true);
const werr = wizardExitReason("[hub] 启动标记 boss\nError: 找不到运行环境\n[hub] boss 已退出，hub up boss 可重开\nuser@host dir %", "boss");
eq("wizard-exit-reason", werr, "Error: 找不到运行环境");
eq("wizard-exit-english", wizardExitReason("old\n[hub] start marker boss\nError: no runtime\n[hub] boss has exited; run hub up boss to reopen it\nuser@host dir %", "boss"), "Error: no runtime");
eq("wizard-exit-empty", wizardExitReason("[hub] 启动标记 boss\n[hub] boss 已退出，hub up boss 可重开\nuser@host dir %", "boss"), "");
eq("wizard-exit-sh-prompt", wizardExitReason("[hub] 启动标记 boss\nclaude: 无法启动\n[hub] boss 已退出，hub up boss 可重开\nsh-3.2$", "boss"), "claude: 无法启动");
const stopA = {stopped: true, running: false, st: "off", started: false};
// 启动过但没聊过、再停用（started=true、没有对话记录）也要提示已停用并给启动按钮
eq("stopped-unused", [sessionStoppedUnused(stopA, {started: false}), sessionStoppedUnused(stopA, null),
  sessionStoppedUnused(Object.assign({}, stopA, {started: true}), {started: true}),
  sessionStoppedUnused(Object.assign({}, stopA, {started: true}), {ok: true, started: true}),
  sessionStoppedUnused(Object.assign({}, stopA, {stopped: false}), {started: false}),
  sessionStoppedUnused(Object.assign({}, stopA, {running: true}), {started: false})], [true, true, true, false, false, false]);
// 看全缓存和当前屏幕核对：同一个框（末尾只跟页脚）算还在；换成另一个框（旧内容后面还有多行新内容）就作废
const fullTxt = " Bash command\n Create out\n ╌╌╌╌\n │ mkdir -p out && \\\n ╌╌╌╌\n Do you want to proceed?\n ❯ 1. Yes\n   2. No";
const scrSame = "旧历史前缀\n" + "─".repeat(80) + "\n" + fullTxt + "\n ↑ 14 more lines\n tab to amend";
eq("ask-full-still-same", askFullStillOnScreen(fullTxt, scrSame), true);
eq("ask-full-still-replaced", askFullStillOnScreen(fullTxt, scrSame + "\n" + Array.from({length: 8}, (_, i) => ` new dialog line ${i}`).join("\n")), false);
eq("ask-full-still-empty", [askFullStillOnScreen("", scrSame), askFullStillOnScreen(fullTxt, "")], [false, false]);
// 真 claude 屏幕：全文从最后一条顶线取到选项末尾，和后端 dialog_history 一致
const realScr = fs.readFileSync(path.join(__dirname, "../sample_ask_claude_hist_full.txt"), "utf8");
const realLines = realScr.split("\n");
const topAt = realLines.map((l, i) => /^─{20,}/.test(l) ? i : -1).filter(i => i >= 0).pop();
const moreAt = realLines.findIndex((l, i) => i > topAt && /^\s*↑ \d+ more lines/.test(l));
const realFull = realLines.slice(topAt + 1, moreAt).filter(l => l.trim()).join("\n");
const movedScr = realScr.replace(" ❯ 1.", "   1.").replace("   2. Yes", " ❯ 2. Yes");
const swapped = realLines.map((l, i) => i > topAt && l.includes("│ touch out/step-1.txt") ? l.replace("step-1.", "step-77.") : l).join("\n");
eq("ask-full-real-screen", [realFull.split("\n").length > 30, movedScr !== realScr, swapped !== realScr,
  askFullStillOnScreen(realFull, realScr), askFullStillOnScreen(realFull, movedScr), askFullStillOnScreen(realFull, swapped)],
  [true, true, true, true, true, false]);

// 项目页 iTerm 窗口没打开提示：显示条件与失败判断
eq("iterm-hint-show", [itermHintVisible({available: true, session: true, attached: false, show: true}, false),
  itermHintVisible({show: true}, false), itermHintVisible({available: true, session: true, attached: false, show: true}, true),
  itermHintVisible({available: true, session: true, attached: true, show: false}, false),
  itermHintVisible({available: true, session: true, attached: null, show: false}, false),
  itermHintVisible({available: false, session: true, attached: false, show: true}, false),
  itermHintVisible({available: true, session: false, attached: false, show: true}, false),
  itermHintVisible({available: true, session: true, attached: true, show: true}, false),
  itermHintVisible({available: true, session: true, attached: null, show: true}, false),
  itermHintVisible(null, false)], [true, true, false, false, false, false, false, false, false, false]);
eq("iterm-open-failed", ["调度台没在运行，先 hub up", "出错：打不开", "open failed", ""].map(itermOpenFailed), [true, true, true, true]);
eq("iterm-open-failed-plain", itermOpenFailed("iTerm 打开失败：Unable to find application named 'iTerm'"), true);
eq("iterm-open-ok", ["已在 iTerm2 中打开（每个会话一个标签页；关掉窗口会话仍在后台）", "ok"].map(itermOpenFailed), [false, false]);

// codex/agy 没认出标题的确认框：看原始屏幕后手动允许（只对 codex/agy unknown_top）
eq("ask-raw-eligible", [
  askRawEligible({kind: "codex"}, {choice: "unknown_top"}),
  askRawEligible({kind: "agy"}, {choice: "unknown_top"}),
  askRawEligible({kind: "claude"}, {choice: "unknown_top"}),
  askRawEligible({kind: "ollama"}, {choice: "unknown_top"}),
  askRawEligible({kind: "codex"}, {choice: "ok"}),
  askRawEligible({kind: "codex"}, {choice: "no_yes"}),
  askRawEligible({kind: "codex"}, {choice: "partial"}),
  askRawEligible({}, {choice: "unknown_top"}),
  askRawEligible({kind: "claude"}, {choice: "partial"}),
], [true, true, false, false, false, false, true, false, false]);
eq("ask-raw-note", [askRawNoteText(47), askRawNoteText(300)], ["已显示 47 行", "已显示 300 行"]);
eq("ask-raw-allow-visible", [
  askRawAllowVisible({ok: true, can_allow: true}),
  askRawAllowVisible({ok: true, can_allow: false}),
  askRawAllowVisible({ok: false, can_allow: true}),
  askRawAllowVisible(null),
], [true, false, false, false]);
const rawA = {ask_sig: "d1", ask_raw_sig: "r1"};
eq("ask-raw-sig-state", [askRawStateSigOf(rawA), askRawStateSigOf({ask_sig: "d1"}),
  askRawStillValid({stateSig: askRawStateSigOf(rawA)}, rawA),
  askRawStillValid({stateSig: askRawStateSigOf(rawA)}, {ask_sig: "d1", ask_raw_sig: "r2"}),
  askRawStillValid({stateSig: askRawStateSigOf(rawA)}, {ask_sig: "d2", ask_raw_sig: "r1"})],
  ["d1|r1", "d1|", true, false, false]);

// 1 新建会话显示名重复：当场提示和谁重名（只提示，不拦；英文名重名仍由提交校验拦）
eq("agent-name-warn", [
  agentNameWarn("乙方", [{name: "a"}, {name: "b", label: "乙方"}]),
  agentNameWarn("甲方", [{name: "a", label: "甲方"}, {name: "b"}]),
  agentNameWarn("丙方", [{name: "a", label: "甲方"}, {name: "b", label: "乙方"}]),
  agentNameWarn("writer", [{name: "writer"}]),
  agentNameWarn("writer", [{name: "w1", label: "writer"}]),
  agentNameWarn("", [{name: "a", label: "甲方"}]),
  agentNameWarn("一二三四五六七八九十一二三四五六七八九十一", [{name: "a", label: "x"}]),
], ["和 乙方 重名", "和 甲方 重名", "", "", "和 writer 重名", "", ""]);
eq("label-dup-still-ok", labelCheck("乙方", [{name: "a"}, {name: "b", label: "甲方"}], null).ok, true);

// 2 看原始屏幕不能允许：后端给了 reason 就用 reason，没有才用默认句
const RAW_NO_ALLOW_DEFAULT = "这个确认框没有“只允许这一次”的选项，不能从这里允许。";
eq("ask-raw-no-allow-default", [
  askRawNoAllowText(null), askRawNoAllowText({}), askRawNoAllowText({reason: ""}), askRawNoAllowText({reason: "   "}),
], [RAW_NO_ALLOW_DEFAULT, RAW_NO_ALLOW_DEFAULT, RAW_NO_ALLOW_DEFAULT, RAW_NO_ALLOW_DEFAULT]);
eq("ask-raw-no-allow-reason", [
  askRawNoAllowText({ok: true, can_allow: false, reason: "只能手动在终端确认"}),
  askRawNoAllowText({reason: "  只能手动确认  "}),
], ["只能手动在终端确认", "只能手动确认"]);

// 3 首页待确认命令框滚动保持：同一个确认框 key 稳定，换确认框/session key 变化
const pendA = {project: "p1", name: "askcut", ask_sig: "sig-1"};
eq("pend-scroll-key-stable", pendAskScrollKey(pendA, {text: "short"}), pendAskScrollKey(pendA, {text: "longer text"}));
eq("pend-scroll-key-changed", [
  pendAskScrollKey(pendA, {}) === pendAskScrollKey({project: "p1", name: "askcut", ask_sig: "sig-2"}, {}),
  pendAskScrollKey(pendA, {}) === pendAskScrollKey({project: "p1", name: "other", ask_sig: "sig-1"}, {}),
  pendAskScrollKey({project: "p1", name: "askcut", ask_text: "box A"}, {}) === pendAskScrollKey({project: "p1", name: "askcut", ask_text: "box B"}, {}),
], [false, false, false]);
eq("pend-scroll-key-fallback", pendAskScrollKey({project: "p1", name: "askcut", ask_text: "box A"}, {}), "p1|askcut|box A");

// 4 新建项目启动团队：按 hub up 输出如实说已启动/没启动起来
eq("project-team-up-result", [
  projectTeamUpResult("boss: 新建会话"),
  projectTeamUpResult("boss: 恢复会话\nwriter: 新建会话\nhub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）"),
  projectTeamUpResult("boss: 已在运行"),
  projectTeamUpResult("boss: 启动失败——找不到 claude 命令"),
  projectTeamUpResult("boss: 需要登录；跳过启动"),
  projectTeamUpResult(""),
  projectTeamUpResult("", false),
  projectTeamUpResult("出错：服务没响应", false),
], [
  {ok: true, reason: ""}, {ok: true, reason: ""}, {ok: true, reason: ""},
  {ok: false, reason: "找不到 claude 命令"}, {ok: false, reason: "需要登录；跳过启动"},
  {ok: false, reason: "没有返回启动结果"}, {ok: false, reason: "启动请求失败"},
  {ok: false, reason: "出错：服务没响应"},
]);
eq("project-created-up-text", [
  projectCreatedUpText("alpha", projectTeamUpResult("boss: 新建会话")),
  projectCreatedUpText("alpha", projectTeamUpResult("boss: 恢复会话\nwriter: 已在运行")),
  projectCreatedUpText("alpha", projectTeamUpResult("boss: 启动失败——找不到 claude 命令")),
], [
  "项目 alpha 已创建，团队已启动",
  "项目 alpha 已创建，团队已启动",
  "项目 alpha 已创建，但团队没启动起来：找不到 claude 命令",
]);

// 平台文案与 iTerm/tmux 提示（缺省按 Mac，只有明确 linux 才换说法）
eq("platform-is-mac", [
  platformIsMac("mac"), platformIsMac("darwin"), platformIsMac("linux"), platformIsMac(""),
  platformIsMac(null), platformIsMac("LINUX"), platformKind("mac"), platformKind("linux"),
], [true, true, false, true, true, false, "mac", "linux"]);
eq("platform-words", [
  platformKeychain("mac"), platformKeychain("linux"), platformFinder("mac"), platformFinder("linux"),
  platformVisit("mac"), platformVisit("linux"),
  platformText("linux", "Finder", "文件管理器"), platformText("mac", "Finder", "文件管理器"),
], ["钥匙串", "系统密钥库", "Finder", "文件管理器", "访达", "文件管理器", "文件管理器", "Finder"]);
eq("tmux-attach-text", [
  tmuxAttachSession("p1"), tmuxAttachSession("p1", "custom"), tmuxAttachSession("", "s"),
  tmuxAttachHint("hub-p1"), tmuxAttachHint(""),
], ["hub-p1", "custom", "s", "tmux attach -t hub-p1", "tmux attach -t 会话名"]);
const ATTACH_LINE = "hub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）";
eq("uitext-mac-attach-line", uiText("a: 新建会话\n" + ATTACH_LINE), "a: 新建会话");
eq("uitext-mac-inline-attach", uiText("提示：hub attach --tabs 查看", "mac", "hub-p1"), "提示：点顶部的“在 iTerm 打开” 查看");
eq("uitext-linux-attach-line", uiText("a: 新建会话\n" + ATTACH_LINE, "linux", "hub-p1"), "a: 新建会话\ntmux attach -t hub-p1");
eq("uitext-linux-attach-no-session", uiText(ATTACH_LINE, "linux"), "tmux attach -t 会话名");
eq("uitext-linux-attach-inline", uiText("提示：hub attach --tabs 查看", "linux", "hub-p1"), "提示：tmux attach -t hub-p1");
eq("uitext-linux-no-iterm", uiText("失败\n" + ATTACH_LINE, "linux", "hub-p1").includes("iTerm"), false);
eq("iterm-hint-visible-platform", [
  itermHintVisible({available: false, session: true, attached: false, show: true}, false, "mac"),
  itermHintVisible({available: false, session: true, attached: false, show: true}, false, "linux"),
  itermHintVisible({available: false, session: true, attached: false, show: true}, true, "linux"),
  itermHintVisible({available: false, session: true, attached: true, show: true}, false, "linux"),
  itermHintVisible({available: true, session: true, attached: false, show: true}, false),
  itermHintVisible({available: true, session: true, attached: true, show: true}, false),
], [false, false, false, false, true, false]);
eq("needs-login-text-platform", [
  needsLoginText("mac", "hub-p1"), needsLoginText("linux", "hub-p1"),
], ["需要重新登录：点“在 iTerm 打开”完成登录，登录前不会自动启动。",
  "需要重新登录：请在终端运行 tmux attach -t hub-p1 完成登录，登录前不会自动启动。"]);

// 重画后下一帧再贴一次底：没人动就贴到新底部；这一帧里用户往上翻了就别拉回来
{
  const page = require("fs").readFileSync(require("path").join(__dirname, "..", "..", "ui.html"), "utf8");
  const src = page.match(/function scrollToBottom\(el\) \{[\s\S]*?\n\}/)[0];
  const run = (between) => {
    let next = null;
    const el = {scrollTop: 0, scrollHeight: 1000};
    new Function("requestAnimationFrame", src + "\nreturn scrollToBottom;")(f => { next = f; })(el);
    between(el); next();
    return el.scrollTop;
  };
  eq("scroll-bottom-next-frame", [run(() => {}), run(el => { el.scrollHeight = 1400; }), run(el => { el.scrollTop = 0; })], [1000, 1400, 0]);
}

// 1.4.0：批没批成功只认代号，不看文字；代号缺了、类型不对都当没成功
{
  const page = require("fs").readFileSync(require("path").join(__dirname, "..", "..", "ui.html"), "utf8");
  const src = page.match(/function actApproved\(r\) \{[\s\S]*?\n\}/)[0];
  const f = new Function(src + "\nreturn actApproved;")();
  const base = {ok: true, httpOk: true, status: 200, msg: "Approved w", code: "approved"};
  eq("approved-by-code", f(base), true);
  eq("approved-needs-code", [
    f({...base, msg: "已代为确认 w", code: ""}), f({...base, code: undefined}), f({...base, code: "denied"}),
    f({...base, ok: false}), f({...base, httpOk: false}), f({...base, code: ["approved"]}), f(null), f(undefined),
  ], [false, false, false, false, false, false, false, false]);
}

console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
