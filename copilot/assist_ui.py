"""悬浮助手页面（pywebview 内嵌）· 方向C「虎瞳脉冲」视觉。

页面只负责：选渠道 → 采集会话 → 按需生成话术 → 逐条复制 / 换一版 / 驳回。
不自动发送，也不提供「复制全部」。

窗口造型与交互由原生桥（copilot/assist_window.py 的 AssistBridge）配合：
- 按住除按钮和话术文本以外的任意位置拖动（easy_drag 在高 DPI 下失效，改由原生拖动线程接管）
- 默认紧凑态（卡片宽 320）= 标题条 + 工具条（企微/个微、采集会话、生成话术）+ 状态行；
  展开态（卡片宽 420，最高 760）= 完整速览条、客户卡与话术区；生成话术时自动展开
- 页面透明铺满整个窗口，圆角由 .app 的 CSS border-radius 自绘，原生桥在宿主窗体表面
  画「白底 + 四角品红颜色键」圆角蒙版再启用分层颜色键，既抠掉圆角外侧露桌面、又让
  卡片区域保持可点击/可拖动，不再预留透明投影边距，也不用 1-bit 窗口区域硬裁切
视觉与《design-demos/悬浮窗-AI销售副驾.html》设计稿 1:1 对齐，并跟随主界面深浅色主题。

与设计稿的两处实现差异（已与产品确认）：
- 三条话术共用整批风险门控结论（guard 是按生成批次判定的），
  徽章统一显示该结论；block 时显示 Guard 警示条；
- 「换一版」调用 /api/assist/regenerate 按条重新生成并避开已展示文本。
"""

from __future__ import annotations


_ASSIST_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>黑虎AI签单王</title>
<script>
(function(){
  var t=null;
  try{t=localStorage.getItem('hh-theme');}catch(e){}
  if(t!=='light'&&t!=='dark')t='light';
  document.documentElement.setAttribute('data-theme',t);
})();
</script>
<style>
/* ============ AI 悬浮助手 · 方向C 虎瞳脉冲语言 ============
   与主界面（黑虎AI 签单王）同源的设计令牌；跟随主界面深浅色主题 */
*{margin:0;padding:0;box-sizing:border-box}
:root{
  --ease-spring:cubic-bezier(.34,1.56,.5,1);
  --ease-out:cubic-bezier(.2,.8,.2,1);
}
html[data-theme="dark"]{
  --bg:#07070b;
  --ink:#f4f5f9;--ink-2:#a8acbe;--ink-3:#6c7086;
  --red:#ff2d55;--red-soft:rgba(255,45,85,.15);
  --amber:#ffb340;--green:#30e085;
  --glass:rgba(255,255,255,.05);--glass-2:rgba(255,255,255,.09);
  --stroke:rgba(255,255,255,.10);--stroke-hi:rgba(255,255,255,.2);
  --card-in:rgba(10,10,16,.55);
  --glow-red:0 0 20px rgba(255,45,85,.45);
  --ambient-warm:rgba(255,45,85,.07); --ambient-cool:rgba(110,140,255,.06);
  --win-shadow:0 18px 46px -12px rgba(0,0,0,.72),0 4px 14px rgba(0,0,0,.4);
}
html[data-theme="light"]{
  --bg:#eef0f6;
  --ink:#1a1c25;--ink-2:#565a6c;--ink-3:#989caa;
  --red:#e0193c;--red-soft:rgba(224,25,60,.10);
  --amber:#c77800;--green:#0b9d5c;
  --glass:rgba(255,255,255,.6);--glass-2:rgba(255,255,255,.8);
  --stroke:rgba(255,255,255,.9);--stroke-hi:rgba(26,28,37,.12);
  --card-in:rgba(255,255,255,.72);
  --glow-red:0 6px 16px -6px rgba(224,25,60,.5);
  --ambient-warm:rgba(224,25,60,.05); --ambient-cool:rgba(110,140,255,.05);
  --win-shadow:0 14px 36px -12px rgba(15,18,34,.34),0 3px 10px rgba(15,18,34,.14);
}
html,body{height:100%;background:transparent}
body{
  font-family:"MiSans","HarmonyOS Sans SC","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
  /* 页面透明：圆角外露出透明像素，由 assist_window 的窗体颜色键抠掉默认灰底，桌面透出 */
  background:transparent;color:var(--ink);overflow:hidden;font-size:13px;line-height:1.55;
  transition:color .6s var(--ease-out);
  -webkit-font-smoothing:antialiased;
  -webkit-user-select:none;user-select:none;
}

/* ── 卡片内极光底：旋转极光 + 呼吸同心环（与主界面同源） ── */
.ambient{position:absolute;inset:0;z-index:0;overflow:hidden;pointer-events:none;border-radius:inherit}
.aurora{position:absolute;inset:-30%;background:
  conic-gradient(from 210deg at 35% 40%,rgba(255,45,85,.20),transparent 25%),
  conic-gradient(from 40deg at 70% 75%,rgba(255,140,60,.13),transparent 30%),
  conic-gradient(from 300deg at 60% 20%,rgba(120,80,255,.12),transparent 28%);
  filter:blur(70px);animation:aur 18s linear infinite}
@keyframes aur{0%{transform:rotate(0deg) scale(1)}100%{transform:rotate(360deg) scale(1.08)}}
html[data-theme="light"] .aurora{opacity:.5}
.rings{position:absolute;inset:0;display:flex;align-items:center;justify-content:center}
.rings i{position:absolute;border:1px solid rgba(255,255,255,.04);border-radius:50%}
html[data-theme="light"] .rings i{border-color:rgba(26,28,37,.05)}
.rings i:nth-child(1){width:380px;height:380px;animation:breath 6s var(--ease-out) infinite}
.rings i:nth-child(2){width:620px;height:620px;animation:breath 6s var(--ease-out) infinite .8s}
.rings i:nth-child(3){width:880px;height:880px;animation:breath 6s var(--ease-out) infinite 1.6s}
@keyframes breath{0%,100%{transform:scale(.96);opacity:.7}50%{transform:scale(1.04);opacity:1}}
@keyframes pulse{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.35;transform:scale(.85)}}

/* ── 顶部流光条 ── */
.strip{height:3px;flex:none;background:linear-gradient(90deg,var(--red),#ff9a4d,#8f5cff);
  background-size:200% 100%;animation:stripFlow 4s linear infinite}
@keyframes stripFlow{0%{background-position:0 0}100%{background-position:200% 0}}

/* ── 悬浮窗卡片（窗口本身即卡片，页面 100% 铺满） ──
   html/body 透明，圆角由 .app 用 CSS border-radius 自绘（WebView2 抗锯齿输出），
   assist_window 再以颜色键把窗体默认灰底抠透明，圆角外直接露出桌面，
   不再用 SetWindowRgn 硬裁切（1-bit 锯齿）。
   border-radius 必须与 config.py 的 ASSIST_CORNER_RADIUS 保持一致。 */
.app{position:absolute;inset:0;display:flex;flex-direction:column;
  overflow:hidden;cursor:grab;background:var(--bg);border-radius:16px}
.app button{cursor:pointer;font-family:inherit}
.app:active{cursor:grabbing}

/* 头部：可拖动区 + 折叠按钮（精简标题栏，不放 logo） */
.w-head{display:flex;align-items:center;gap:8px;padding:5px 12px 5px 14px;cursor:grab;flex:none}
.w-head:active{cursor:grabbing}
.w-t{line-height:1.15;min-width:0}
.w-t b{display:block;font-size:12.5px;font-weight:740}
.w-t small{display:block;font-size:9.5px;color:var(--ink-3)}
.w-fold{margin-left:auto;width:24px;height:20px;border:0;border-radius:7px;background:transparent;color:var(--ink-3);cursor:pointer;display:grid;place-items:center;transition:all .2s;flex:none;font-family:inherit}
.w-fold:hover{background:var(--red-soft);color:var(--red)}
.w-fold svg{width:14px;height:14px;stroke:currentColor;fill:none;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round;transition:transform .45s var(--ease-spring)}
.app:not(.compact) .w-fold svg{transform:rotate(180deg)}

/* 展开态顶部横条：待确认速览（紧凑态不显示，整块主体随 .compact 隐藏） */
.w-quick{display:flex;align-items:center;gap:8px;margin:0 0 10px;padding:7px 11px;border-radius:11px;white-space:nowrap;overflow:hidden;
  background:var(--glass-2);border:1px solid var(--stroke);font-size:11.5px;color:var(--ink-2);flex:none}
.w-quick .qd{width:7px;height:7px;border-radius:50%;background:var(--red);box-shadow:0 0 8px var(--red);animation:pulse 1.4s infinite;flex:none}
.w-quick b{color:var(--red);font-weight:740}
.w-quick .qt{margin-left:auto;font-size:10px;color:var(--ink-3)}

/* 主体：仅展开态显示；紧凑态隐藏，窗口缩成只露标题条+工具条+状态行 */
.w-body{flex:1;min-height:0;overflow:hidden}
.compact .w-body{display:none}
.w-in{height:100%;overflow-y:auto;padding:0 12px 12px}
#content{display:flow-root}
.w-in::-webkit-scrollbar{width:7px}
.w-in::-webkit-scrollbar-track{background:transparent}
.w-in::-webkit-scrollbar-thumb{background:rgba(120,132,158,.34);border-radius:7px;border:2px solid transparent;background-clip:padding-box}
html.web .w-in{max-height:640px}

/* 工具行：紧凑态默认显示（企微/个微 + 采集会话 + 生成话术），固定不随主体滚动 */
.w-tools{flex:none;padding:0 12px 6px}
.toolbar{display:flex;align-items:center;gap:6px}
.seg{display:flex;flex:none;background:var(--glass-2);border:1px solid var(--stroke);border-radius:10px;padding:2px}
.seg button{border:0;background:transparent;color:var(--ink-3);font-size:11px;font-weight:640;padding:4.5px 11px;border-radius:8px;cursor:pointer;transition:all .2s var(--ease-spring);font-family:inherit}
.seg button:hover{color:var(--ink)}
.seg button.act{background:linear-gradient(135deg,var(--red),#8f0e2e);color:#fff;box-shadow:var(--glow-red)}
.tbtn{border:1px solid var(--stroke);background:transparent;color:var(--ink-2);font-size:11.5px;font-weight:620;padding:5.5px 12px;border-radius:999px;cursor:pointer;transition:all .25s var(--ease-spring);font-family:inherit;white-space:nowrap}
.tbtn:hover{color:var(--ink);background:var(--glass-2);transform:translateY(-2px);border-color:var(--stroke-hi)}
.tbtn.primary{background:linear-gradient(135deg,var(--red),#8f0e2e);border-color:transparent;color:#fff;box-shadow:var(--glow-red)}
.tbtn.primary:hover{transform:translateY(-2px) scale(1.03);box-shadow:0 0 26px rgba(255,45,85,.6)}
.tbtn:disabled{opacity:.55;cursor:default;transform:none;box-shadow:none;filter:none}

/* 状态行（两种状态都可见，紧凑态也能看到采集/生成结果与报错） + 客户行 */
.w-status{display:flex;align-items:center;gap:7px;font-size:10.5px;color:var(--ink-3);margin:0;padding:0 14px 8px;min-height:16px;line-height:1.45;word-break:break-all}
.w-status .sd{width:6px;height:6px;border-radius:50%;background:var(--green);box-shadow:0 0 7px var(--green);animation:pulse 2.2s infinite;flex:none}
.w-status b{color:var(--ink-2);font-weight:640}
.w-status.err .sd{background:var(--red)}
.w-status.err{color:var(--red)}
.w-status.ok .sd{background:var(--green)}
.w-cust{display:flex;align-items:center;gap:8px;padding:8px 11px;margin-bottom:9px;border-radius:12px;background:var(--glass-2);border:1px solid var(--stroke)}
.w-ava{width:26px;height:26px;border-radius:50%;flex:none;display:grid;place-items:center;font-size:10.5px;font-weight:740;color:#fff;background:linear-gradient(135deg,#ff2d55,#8f0e2e);position:relative}
.w-ava::after{content:"";position:absolute;inset:-3px;border-radius:50%;border:1.5px solid rgba(255,255,255,.25);animation:breath 3s infinite}
.w-cn{line-height:1.25;min-width:0}
.w-cn b{display:block;font-size:12px;font-weight:680;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.w-cn small{display:block;font-size:9.5px;color:var(--ink-3)}
.w-temp{margin-left:auto;text-align:right;flex:none;display:none}
.w-temp.on{display:block}
.w-temp b{display:block;font-size:15px;font-weight:800;color:var(--red);letter-spacing:-.02em}
.w-temp small{display:block;font-size:9px;color:var(--ink-3)}

/* 话术卡 */
.s-head{display:flex;align-items:center;gap:8px;margin:0 2px 8px}
.s-head b{font-size:11.5px;font-weight:720}
.s-head span{font-size:10px;color:var(--ink-3)}
.s-head i{margin-left:auto;width:16px;height:2px;border-radius:2px;background:linear-gradient(90deg,var(--red),transparent)}
.scard{border-radius:13px;background:var(--card-in);border:1px solid var(--stroke);padding:10px 12px;margin-bottom:8px;position:relative;overflow:hidden;transition:all .3s var(--ease-spring);animation:rise .3s var(--ease-out) both}
.scard:hover{transform:translateX(4px);border-color:var(--stroke-hi)}
@keyframes rise{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.scard .energy{position:absolute;top:0;left:0;right:0;height:2px}
.scard.pass .energy{background:linear-gradient(90deg,var(--green),transparent);box-shadow:0 0 10px var(--green)}
.scard.low .energy{background:linear-gradient(90deg,var(--amber),transparent);box-shadow:0 0 10px var(--amber)}
.scard.block .energy{background:linear-gradient(90deg,var(--red),transparent);box-shadow:0 0 10px var(--red)}
.s-top{display:flex;align-items:center;gap:7px;margin-bottom:6px}
.badge{font-size:9.5px;padding:2px 8px;border-radius:999px;font-weight:740;letter-spacing:.04em;flex:none}
.badge.pass{background:rgba(48,224,133,.14);color:var(--green);border:1px solid rgba(48,224,133,.35)}
.badge.low{background:rgba(255,179,64,.14);color:var(--amber);border:1px solid rgba(255,179,64,.35)}
.badge.block{background:rgba(255,45,85,.15);color:var(--red);border:1px solid rgba(255,45,85,.4)}
.s-ch{font-size:9.5px;color:var(--ink-3);background:var(--glass-2);border:1px solid var(--stroke);padding:1.5px 7px;border-radius:999px;flex:none}
.s-label{font-size:9.5px;color:var(--ink-3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.s-time{margin-left:auto;font-size:9.5px;color:var(--ink-3);flex:none}
.s-text{font-size:11.8px;line-height:1.62;white-space:pre-wrap;word-break:break-word;color:var(--ink);
  -webkit-user-select:text;user-select:text}
.scard.block .s-text{opacity:.55}
.s-act{display:flex;gap:6px;margin-top:8px}
.sbtn{border:1px solid var(--stroke);background:transparent;color:var(--ink-2);font-size:10.8px;font-weight:620;padding:4.5px 11px;border-radius:999px;cursor:pointer;transition:all .22s var(--ease-spring);font-family:inherit;white-space:nowrap}
.sbtn:hover{color:var(--ink);background:var(--glass-2);transform:translateY(-1.5px)}
.sbtn:active{transform:translateY(1px)}
.sbtn:disabled{opacity:.45;cursor:default;transform:none}
.sbtn.cp{background:linear-gradient(135deg,var(--red),#8f0e2e);border-color:transparent;color:#fff;box-shadow:var(--glow-red)}
.sbtn.cp:hover{transform:translateY(-1.5px) scale(1.02)}
.sbtn.cp:disabled{opacity:.75}
.scard.done .sbtn.cp{background:var(--red-soft);color:var(--red);border-color:rgba(255,45,85,.35)}
.warn{display:flex;gap:7px;align-items:flex-start;margin:0 2px 8px;padding:7px 10px;border-radius:10px;font-size:10.5px;line-height:1.5;color:var(--red);background:var(--red-soft);border:1px solid rgba(255,45,85,.3)}
.warn svg{width:13px;height:13px;flex:none;stroke:currentColor;fill:none;stroke-width:1.9;stroke-linecap:round;margin-top:1px}
.notice{font-size:10.5px;line-height:1.6;margin:0 2px 8px;padding:6px 10px;border-radius:10px;background:var(--glass-2);border:1px solid var(--stroke);color:var(--ink-3)}
.empty{text-align:center;color:var(--ink-3);font-size:11px;margin-top:14px;line-height:1.75}
.empty .dot{
  width:26px;height:26px;margin:0 auto 8px;border-radius:10px;
  background:var(--red-soft);border:1px solid var(--stroke);
  display:flex;align-items:center;justify-content:center;
  color:var(--red);font-size:13px;font-weight:700;
}
.empty .note{display:block;margin-top:8px;font-size:10px;color:var(--ink-3);line-height:1.6}
</style>
</head>
<body>
<div class="app compact" id="app">
  <div class="ambient">
    <div class="aurora"></div>
    <div class="rings"><i></i><i></i><i></i></div>
  </div>
  <div class="strip"></div>
  <div class="w-head" id="head">
    <span class="w-t"><b>黑虎AI签单王</b></span>
    <button class="w-fold" id="fold" title="展开话术">
      <svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg>
    </button>
  </div>
  <div class="w-tools" id="tools">
    <div class="toolbar">
      <div class="seg">
        <button id="ch-wecom" class="act">企微</button>
        <button id="ch-wechat">个微</button>
      </div>
      <button id="capture" class="tbtn" style="margin-left:auto">采集会话</button>
      <button id="suggest" class="tbtn primary">生成话术</button>
    </div>
  </div>
  <div class="w-status" id="status"><span class="sd"></span><span id="statusText">打开客户聊天 → 采集 → 生成话术</span></div>
  <div class="w-body" id="bodyWrap">
    <div class="w-in" id="body">
      <div id="content">
        <div class="w-quick" id="quick">
          <span class="qd"></span><span id="quickText">待确认 <b>0</b> 条</span>
          <span class="qt">副驾值守中</span>
        </div>
        <div class="w-cust" id="cust" style="display:none">
          <span class="w-ava" id="custAva">?</span>
          <span class="w-cn"><b id="custName">—</b><small id="custSub"></small></span>
          <span class="w-temp" id="custTemp"><b id="tempVal">—</b><small id="tempLabel"></small></span>
        </div>
        <div id="list"></div>
      </div>
    </div>
  </div>
</div>

<script>
  // 紧凑态 320 / 展开态 420（与 config.py 的 ASSIST_FOLDED_WIDTH / ASSIST_MAX_WIDTH 同源），
  // 窗口即卡片，不预留投影透明边距；高度均按实际内容量出。
  var EXPANDED_W = 420, COMPACT_W = 320, EXPANDED_H_CAP = 760;

  var channel = "wecom";
  var customerId = 0;
  var expanded = false; // 默认紧凑小尺寸：只露标题条 + 渠道/采集/生成按钮 + 状态行
  var busy = false;
  var pendingId = 0;
  var variants = []; // [{label, style, text}]

  var appEl = document.getElementById("app");
  var quickTextEl = document.getElementById("quickText");
  var statusEl = document.getElementById("status");
  var statusTextEl = document.getElementById("statusText");
  var listEl = document.getElementById("list");
  var captureEl = document.getElementById("capture");
  var suggestEl = document.getElementById("suggest");
  var foldEl = document.getElementById("fold");
  var custEl = document.getElementById("cust");
  var toolsEl = document.getElementById("tools");
  var contentEl = document.getElementById("content");

  function setStatus(text, kind) {
    statusTextEl.textContent = text || "";
    statusEl.className = "w-status" + (kind ? " " + kind : "");
    applySize();
  }

  function api() {
    var bridge = window.pywebview && window.pywebview.api;
    return bridge || null;
  }

  function escapeHtml(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // ---------------- 原生窗口：拖动 / 折叠伸缩 ----------------
  function nativeDrag() {
    var a = api();
    if (a && a.startDrag) {
      try { a.startDrag(); return true; } catch (e) {}
    }
    return false;
  }

  var curW = 0, curH = 0, animId = 0;

  function setSize(w, h) {
    w = Math.round(w); h = Math.round(h);
    if (w === curW && h === curH) return;
    var a = api();
    if (!a) { document.documentElement.classList.add("web"); return; }
    curW = w; curH = h;
    var fail = function () { if (curW === w && curH === h) { curW = 0; curH = 0; } };
    if (a.setSize) {
      try {
        var p = a.setSize(w, h);
        if (p && p.then) p.then(function (ok) { if (ok === false) fail(); }).catch(fail);
        return;
      } catch (e) {}
    }
    if (a.setWidth) { try { a.setWidth(w); } catch (e) {} }
    try { a.setHeight(h); } catch (e) {}
  }

  // 计算当前状态应有的窗口尺寸（窗口即卡片，按内容量高）
  var STRIP_H = 3; // 顶部流光条
  function topHeight() {
    // 紧凑/展开共用的固定顶部：流光条 + 标题栏 + 工具条 + 状态行
    return STRIP_H
      + document.getElementById("head").offsetHeight
      + toolsEl.offsetHeight
      + statusEl.offsetHeight;
  }
  function targetSize() {
    var topH = Math.round(topHeight());
    if (expanded) {
      // 展开态：放大窗口展示速览条/客户卡/建议话术，按内容延展，最高 760
      var h = Math.min(EXPANDED_H_CAP, Math.max(170, topH + contentEl.offsetHeight + 12 + 2));
      return [EXPANDED_W, h];
    }
    // 紧凑态：只显示顶部固定条，窗口保持小尺寸
    return [COMPACT_W, Math.max(80, topH)];
  }

  // 内容尺寸变化（状态行/话术卡增删）后同步一次窗口高度
  function applySize() {
    var s = targetSize();
    setSize(s[0], s[1]);
  }

  // 折叠/展开：rAF 逐帧驱动原生 setSize，窗口高度与内容同步变化，不再“窗口先到、内容慢追”
  function easeOut(t) { return 1 - Math.pow(1 - t, 3); }

  function animateTo(w, h, ms) {
    if (animId) cancelAnimationFrame(animId);
    if (!curW || !curH) { curW = 0; curH = 0; setSize(w, h); return; }
    var fromW = curW, fromH = curH, t0 = performance.now();
    var step = function (now) {
      var t = Math.min(1, (now - t0) / ms);
      var k = easeOut(t);
      setSize(fromW + (w - fromW) * k, fromH + (h - fromH) * k);
      if (t < 1) animId = requestAnimationFrame(step);
      else { animId = 0; applySize(); resync(true); } // 收尾精确复量一次并纠正漂移
    };
    animId = requestAnimationFrame(step);
  }

  function setExpanded(value) {
    expanded = Boolean(value);
    appEl.classList.toggle("compact", !expanded);
    foldEl.title = expanded ? "收起话术" : "展开话术";
    if (expanded) updateQuick();
    var s = targetSize();
    animateTo(s[0], s[1], 220);
  }

  function bindNative() {
    var a = api();
    if (!a) return false;
    if (a.prepare) {
      try {
        var p = a.prepare();
        if (p && p.then) p.then(function () {}).catch(function () {});
      } catch (e) {}
    }
    resync(true); // 回读窗口实际尺寸，纠正展开/折叠的尺寸记账漂移
    applySize();
    setTimeout(applySize, 180);
    setTimeout(function () { applySize(); resync(true); }, 420);
    return true;
  }

  // 回读原生窗口实际尺寸（CSS 像素），与页面记账不一致时按需重设
  function resync(reapply) {
    var a = api();
    if (!a || !a.windowSize) return;
    try {
      var p = a.windowSize();
      var done = function (s) {
        var w = Math.round(Number(s && s[0]) || 0), h = Math.round(Number(s && s[1]) || 0);
        if (w <= 0 || h <= 0) return;
        var drift = (w !== curW || h !== curH);
        curW = w; curH = h;
        if (reapply && drift) applySize();
      };
      if (p && p.then) p.then(done).catch(function () {});
      else done(p);
    } catch (e) {}
  }

  // 内容变化（生成/换一版）后：先量一次，布局稳定后再复量并纠正漂移
  function settleSize() {
    applySize(); resync(true);
    setTimeout(function () { applySize(); resync(true); }, 260);
  }

  (function waitNative() {
    setExpanded(false); // 默认启动为紧凑小尺寸，只露工具条；展开后才显示建议话术等更多信息
    if (bindNative()) return;
    window.addEventListener("pywebviewready", bindNative);
    var tries = 0;
    var timer = setInterval(function () {
      if (bindNative() || ++tries > 20) clearInterval(timer);
    }, 200);
  })();

  // 除按钮、话术文本、列表滚动区外，按住任意位置都交给原生拖动循环
  function draggable(el) {
    if (!el || !el.closest) return false;
    if (el.closest("button")) return false;
    if (el.closest("#list")) return false;
    if (el.closest(".s-text")) return false;
    if (el.closest(".w-in")) return false;
    return true;
  }

  document.addEventListener("mousedown", function (ev) {
    if (ev.button !== 0) return;
    if (!draggable(ev.target)) return;
    ev.preventDefault();
    nativeDrag();
  });

  // ---------------- 主题跟随主界面 ----------------
  function storedTheme() {
    try { return localStorage.getItem("hh-theme"); } catch (e) { return null; }
  }

  // 服务端中转的主题（主界面 applyTheme(persist) 时上报）；独立于 localStorage
  var serverTheme = "";

  function fetchServerTheme() {
    fetch("/api/assist/theme", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var t = d && d.theme;
        if ((t === "dark" || t === "light") && t !== serverTheme) {
          serverTheme = t;
          syncTheme();
        }
      })
      .catch(function () {});
  }

  function syncTheme() {
    // 调试 hash（#dark/#light）> 服务端中转 > localStorage > 默认浅色
    var h = location.hash || "";
    var forced = (h.indexOf("light") >= 0 && h.indexOf("dark") < 0) ? "light"
      : (h.indexOf("dark") >= 0 && h.indexOf("light") < 0) ? "dark" : null;
    var t = forced || serverTheme || storedTheme();
    if (t !== "light" && t !== "dark") t = "light";
    document.documentElement.setAttribute("data-theme", t);
  }

  window.addEventListener("storage", function (e) {
    if (!e || !e.key || e.key === "hh-theme") syncTheme();
  });
  window.addEventListener("focus", function () { fetchServerTheme(); syncTheme(); });
  // 主界面切换主题时 storage 事件在跨窗口场景下不一定送达，改为服务端中转 + 轮询兜底
  fetchServerTheme();
  setInterval(fetchServerTheme, 3000);

  // ---------------- 折叠态速览条（来自主程序待确认队列） ----------------
  function renderQuick(list) {
    if (!list.length) {
      quickTextEl.innerHTML = "暂无待确认话术";
      return;
    }
    var names = [];
    for (var i = 0; i < list.length; i++) {
      var n = String((list[i] && (list[i].customer_name || list[i].name)) || "").trim();
      if (n && names.indexOf(n) < 0) names.push(n);
    }
    var head = names.length ? escapeHtml(names[0]) + (names.length > 1 ? " 等 " + names.length + " 位客户" : "") : "";
    quickTextEl.innerHTML = "待确认 <b>" + list.length + "</b> 条" + (head ? " · " + head : "");
  }

  function updateQuick() {
    fetch("/api/assist/quick").then(function (r) { return r.json(); }).then(function (s) {
      var list = (s && s.pending) || [];
      renderQuick(list);
    }).catch(function () {});
  }
  setInterval(updateQuick, 10000);

  // ---------------- 渠道 ----------------
  function syncChannel(value) {
    channel = value === "wechat" ? "wechat" : "wecom";
    document.getElementById("ch-wecom").classList.toggle("act", channel === "wecom");
    document.getElementById("ch-wechat").classList.toggle("act", channel === "wechat");
  }

  function setChannel(value) {
    if (value === channel) return;
    syncChannel(value);
    // 换渠道等于换一个客户会话：清空已有话术，保持当前紧凑/展开状态
    customerId = 0;
    pendingId = 0;
    variants = [];
    listEl.innerHTML = "";
    custEl.style.display = "none";
    applySize();
    setStatus("已切换到" + (channel === "wechat" ? "个微" : "企微") + "，点击「采集会话」");
    fetch("/api/assist/settings", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({channel: channel})
    }).catch(function () {});
  }

  // ---------------- 客户卡 ----------------
  function tempLabel(t) {
    if (t >= 70) return "高温度";
    if (t >= 40) return "中温度";
    return "低温度";
  }

  function renderCustomer(info) {
    var name = String(info.name || "").trim();
    if (!name) {
      custEl.style.display = "none";
      applySize();
      return;
    }
    document.getElementById("custAva").textContent = name.charAt(0).toUpperCase() || "?";
    document.getElementById("custName").textContent = name;
    var sub = info.channelLabel || "";
    if (info.account) sub += (sub ? " · 账号 " : "账号 ") + info.account;
    if (info.stage) sub += (sub ? " · " : "") + info.stage;
    document.getElementById("custSub").textContent = sub;
    var t = Number(info.temperature) || 0;
    var tempEl = document.getElementById("custTemp");
    if (t > 0) {
      tempEl.classList.add("on");
      document.getElementById("tempVal").textContent = Math.round(t) + "°";
      document.getElementById("tempLabel").textContent = tempLabel(t);
    } else {
      tempEl.classList.remove("on");
    }
    custEl.style.display = "flex";
    applySize();
  }

  // ---------------- 话术渲染 ----------------
  function guardLevel(decision) {
    if (decision === "block") return "block";
    if (decision === "low_risk") return "low";
    return "pass";
  }

  function guardLabel(level) {
    return level === "block" ? "BLOCK" : (level === "low" ? "LOW RISK" : "PASS");
  }

  function renderGuardNote(guard) {
    var reasons = (guard && guard.reasons) || [];
    if (!reasons.length) return;
    var el = document.createElement("div");
    if (guard.decision === "block") {
      el.className = "warn";
      el.innerHTML = "<svg viewBox=\"0 0 24 24\"><path d=\"M12 3l9 17H3z\"/><path d=\"M12 10v4M12 17h.01\"/></svg>" +
        "<span>Guard 硬拦截：" + escapeHtml(reasons.join("；")) + "，已转人工接管</span>";
    } else {
      el.className = "notice";
      el.textContent = reasons.join("；");
    }
    listEl.appendChild(el);
  }

  function cardTime() { return "刚刚"; }

  function renderVariants(data) {
    variants = ((data && data.variants) || []).slice(0, 3).map(function (item, index) {
      return {
        label: String(item.style || item.label || ("话术 " + (index + 1))),
        style: String(item.style || item.label || ("话术 " + (index + 1))),
        text: String(item.text || item.content || "")
      };
    });
    var guard = (data && data.guard) || {};
    var level = guardLevel(guard.decision);
    listEl.innerHTML = "";
    var llm = (data && data.llm) || {};
    if (llm.fake) {
      var fakeEl = document.createElement("div");
      fakeEl.className = "warn";
      fakeEl.innerHTML = "<svg viewBox=\"0 0 24 24\"><path d=\"M12 3l9 17H3z\"/><path d=\"M12 10v4M12 17h.01\"/></svg>" +
        "<span>当前未接通真实模型（" + escapeHtml(llm.fallback_reason || "演示模式") +
        "），以下为演示模板话术，不是基于真实会话生成。请到主界面配置模型 API 后重启软件。</span>";
      listEl.appendChild(fakeEl);
    }
    renderGuardNote(guard);
    if (!variants.length) {
      var box = document.createElement("div");
      box.className = "empty";
      var errs = ((data && data.errors) || []).filter(Boolean);
      var note = errs.length ? escapeHtml(errs.join("；")) : "可先在主界面完善业务资料";
      box.innerHTML = "<div class='dot'>!</div>没有生成可用话术<span class='note'>" + note + "</span>";
      listEl.appendChild(box);
      applySize();
      return;
    }
    variants.forEach(function (item, index) {
      listEl.appendChild(buildCard(item, index, level));
    });
    applySize();
  }

  function buildCard(item, index, level) {
    var card = document.createElement("div");
    card.className = "scard " + level;
    card.style.animationDelay = (index * 60) + "ms";
    card.dataset.index = index;
    card.innerHTML =
      "<div class='energy'></div>" +
      "<div class='s-top'>" +
        "<span class='badge " + level + "'>" + guardLabel(level) + "</span>" +
        "<span class='s-ch'>" + escapeHtml(channel === "wechat" ? "个微" : "企微") + "</span>" +
        "<span class='s-label'>" + escapeHtml(item.label) + "</span>" +
        "<span class='s-time'>" + cardTime() + "</span>" +
      "</div>" +
      "<div class='s-text'>" + escapeHtml(item.text) + "</div>" +
      "<div class='s-act'>" +
        "<button class='sbtn cp'>复制并标记已发送</button>" +
        "<button class='sbtn copy'>复制</button>" +
        "<button class='sbtn regen'>换一版</button>" +
        "<button class='sbtn reject'>驳回</button>" +
      "</div>";
    card.querySelector(".copy").addEventListener("click", function () {
      copyText(item.text, this);
    });
    card.querySelector(".cp").addEventListener("click", function () {
      copyAndSend(item.text, this);
    });
    card.querySelector(".regen").addEventListener("click", function () {
      regenerate(index, this);
    });
    card.querySelector(".reject").addEventListener("click", function () {
      rejectPending(this);
    });
    return card;
  }

  function refreshRejectButtons() {
    var buttons = listEl.querySelectorAll(".sbtn.reject");
    for (var i = 0; i < buttons.length; i++) buttons[i].disabled = !pendingId;
  }

  // ---------------- 复制 / 标记已发送 / 驳回 / 换一版 ----------------
  function copyText(text, btn) {
    var done = function () {
      var old = btn.textContent;
      btn.textContent = "已复制";
      setStatus("已复制，请粘贴到聊天窗口发送", "ok");
      setTimeout(function () { btn.textContent = old; }, 1200);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(function () { fallbackCopy(text, done); });
    } else {
      fallbackCopy(text, done);
    }
  }

  function fallbackCopy(text, done) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); done(); } catch (e) {}
    document.body.removeChild(ta);
  }

  // 最近一次生成话术对应的待确认项；首次「标记已发送」走 approve，之后走 /api/send 单独记账
  async function copyAndSend(text, btn) {
    copyText(text, btn);
    btn.disabled = true;
    var url = pendingId ? "/api/pending/" + pendingId + "/approve" : "/api/send";
    var payload = pendingId
      ? {text: text}
      : {customer_id: customerId, text: text};
    try {
      var res = await fetch(url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload)
      });
      var data = await res.json();
      if (data && data.status === "sent") {
        pendingId = 0;
        btn.textContent = "已记录发送";
        var card = btn.closest(".scard");
        if (card) card.classList.add("done");
        refreshRejectButtons();
        setStatus("已复制并记录为已发送", "ok");
        updateQuick();
        return;
      }
      btn.disabled = false;
      setStatus((data && (data.message || data.error)) || "记录失败", "err");
    } catch (err) {
      btn.disabled = false;
      setStatus("记录失败：" + err, "err");
    }
  }

  async function rejectPending(btn) {
    if (!pendingId) {
      setStatus("本次话术未进入待确认队列，无需驳回", "err");
      return;
    }
    btn.disabled = true;
    try {
      var res = await fetch("/api/pending/" + pendingId + "/reject", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({note: "悬浮窗驳回"})
      });
      var data = await res.json();
      if (data && (data.status === "decided" || data.status === "sent")) {
        pendingId = 0;
        refreshRejectButtons();
        setStatus("已驳回，本次话术不再进入待确认", "ok");
        updateQuick();
        return;
      }
      btn.disabled = false;
      setStatus((data && (data.message || data.error)) || "驳回失败", "err");
    } catch (err) {
      btn.disabled = false;
      setStatus("驳回失败：" + err, "err");
    }
  }

  // 换一版：按条重新生成，避开当前已展示的全部文本（整批 guard 徽章不变）
  async function regenerate(index, btn) {
    if (busy) return;
    busy = true;
    btn.disabled = true;
    try {
      var avoid = variants.map(function (v) { return v.text; }).filter(Boolean);
      var res = await fetch("/api/assist/regenerate", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({customer_id: customerId, avoid: avoid})
      });
      var data = await res.json();
      if (!data || !data.ok) {
        setStatus((data && data.error) || "换一版失败", "err");
        btn.disabled = false;
        return;
      }
      var v = data.variant || {};
      variants[index] = {
        label: String(v.label || v.style || "换一版"),
        style: String(v.style || v.label || "换一版"),
        text: String(v.text || "")
      };
      var card = listEl.querySelector(".scard[data-index='" + index + "']");
      if (card) {
        var g = data.guard || {};
        var level = guardLevel(g.decision);
        card.className = "scard " + level;
        card.querySelector(".badge").className = "badge " + level;
        card.querySelector(".badge").textContent = guardLabel(level);
        card.querySelector(".s-label").textContent = variants[index].label;
        card.querySelector(".s-text").textContent = variants[index].text;
        var cp = card.querySelector(".cp");
        cp.disabled = false;
        cp.textContent = "复制并标记已发送";
        card.classList.remove("done");
      }
      // block 时补充警示条
      var reasons = ((data.guard || {}).reasons) || [];
      if (data.guard && data.guard.decision === "block" && reasons.length) {
        var el = document.createElement("div");
        el.className = "warn";
        el.innerHTML = "<svg viewBox=\"0 0 24 24\"><path d=\"M12 3l9 17H3z\"/><path d=\"M12 10v4M12 17h.01\"/></svg>" +
          "<span>Guard 硬拦截：" + escapeHtml(reasons.join("；")) + "，已转人工接管</span>";
        listEl.insertBefore(el, listEl.firstChild);
      }
      setStatus("已换一版 · 发送后请点「复制并标记已发送」单独记账", "ok");
      settleSize();
    } catch (err) {
      setStatus("换一版失败：" + err, "err");
      btn.disabled = false;
    } finally {
      busy = false;
    }
  }

  // ---------------- 采集 / 生成 ----------------
  async function capture(silent) {
    if (!silent) setStatus("正在采集会话…");
    var res = await fetch("/api/assist/capture", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({channel: channel})
    });
    var data = await res.json();
    if (!data.ok) {
      setStatus(data.error || "采集失败", "err");
      return false;
    }
    customerId = Number(data.customer_id) || 0;
    var customer = data.customer || {};
    renderCustomer({
      name: String(customer.display_name || ""),
      account: String(customer.account || ""),
      stage: String(customer.stage || ""),
      channelLabel: channel === "wechat" ? "个微" : "企微",
      temperature: Number(customer.temperature) || 0
    });
    var addedIn = Number(data.inbound) || 0;
    var addedOut = Number(data.outbound) || 0;
    var updated = Number(data.updated) || 0;
    var captured = Number(data.captured) || 0;
    var synced = Number(data.synced) || 0;
    var parts = [];
    if (synced) {
      parts.push("新增 " + synced + "（客户 " + addedIn + " / 我方 " + addedOut + "）");
    }
    if (updated) {
      parts.push("纠正 " + updated + " 条识别错误");
    }
    if (!parts.length) {
      setStatusHtml("已采集 <b>" + captured + "</b> 条 · 与已有记录一致，点击「生成话术」", "ok");
    } else {
      setStatusHtml("已采集 <b>" + captured + "</b> 条 · " + parts.join(" · ") +
        "，点击「生成话术」", "ok");
    }
    return true;
  }

  // 状态行允许少量加粗片段，仅在受控文案里使用
  function setStatusHtml(html, kind) {
    statusTextEl.innerHTML = html || "";
    statusEl.className = "w-status" + (kind ? " " + kind : "");
    applySize();
  }

  async function onCapture() {
    if (busy) return;
    busy = true;
    captureEl.disabled = true;
    try {
      await capture(false);
    } catch (err) {
      setStatus("请求失败：" + err, "err");
    } finally {
      captureEl.disabled = false;
      busy = false;
    }
  }

  async function onGenerate() {
    if (busy) return;
    busy = true;
    suggestEl.disabled = true;
    try {
      // 话术必须对应当前打开的客户：每次先生动采集当前前台聊天窗口，
      // 再按最新识别出的客户生成（避免切换客户后仍给上一个客户生成）。
      setStatus("正在采集当前聊天窗口…");
      if (!await capture(true)) {
        // 失败不自动收起/展开：状态行在紧凑态也可见，保留工具条方便重试
        return;
      }
      setStatus("正在生成话术…");
      setExpanded(true); // 生成阶段放大窗口，展示建议话术与客户信息
      var res = await fetch("/api/assist/suggest", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({customer_id: customerId, channel: channel})
      });
      var data = await res.json();
      if (!data.ok) {
        setStatus(data.error || "话术生成失败", "err");
        return;
      }
      var list = data.variants || [];
      var customer = data.customer || {};
      pendingId = Number(data.pending_id) || 0;
      renderCustomer({
        name: String(customer.display_name || ""),
        account: String(customer.account || ""),
        stage: String(customer.stage || ""),
        channelLabel: channel === "wechat" ? "个微" : "企微",
        temperature: Number(customer.temperature) || 0
      });
      var errs = (data.errors || []).filter(Boolean);
      if (errs.length) {
        setStatusHtml("已生成 " + list.length + " 条话术（部分降级：" + escapeHtml(errs.join("；")) + "）", list.length ? "ok" : "err");
      } else {
        setStatusHtml("已生成 <b>" + list.length + "</b> 条话术 · 逐条确认，不自动发送", "ok");
      }
      renderVariants(data);
      refreshRejectButtons();
      updateQuick();
      settleSize();
    } catch (err) {
      setStatus("请求失败：" + err, "err");
    } finally {
      suggestEl.disabled = false;
      busy = false;
    }
  }

  document.getElementById("ch-wecom").addEventListener("click", function () { setChannel("wecom"); });
  document.getElementById("ch-wechat").addEventListener("click", function () { setChannel("wechat"); });
  captureEl.addEventListener("click", onCapture);
  suggestEl.addEventListener("click", onGenerate);
  foldEl.addEventListener("click", function () { setExpanded(!expanded); });

  // 调试/截图钩子：/assist#dark / #light / #expanded / #demo（可组合 #dark-expanded-demo）
  (function handleHash() {
    var h = location.hash || "";
    if (h.indexOf("expanded") >= 0) setTimeout(function () {
      setExpanded(true);
      if (h.indexOf("demo") >= 0) renderDemo();
    }, 100);
    else if (h.indexOf("demo") >= 0) setTimeout(renderDemo, 100);
  })();

  function renderDemo() {
    // 仅用于无后端数据时的视觉自查；正式使用不会进入该分支
    customerId = 9001;
    renderCustomer({name: "张工 · 华辰电镀厂", stage: "工艺评估期", channelLabel: "个微", temperature: 78});
    renderVariants({
      guard: {decision: "low_risk", reasons: ["涉及交付周期表述，建议发送前与生产排期确认"]},
      variants: [
        {label: "老友直说", style: "老友直说", text: "张工，加急那批镀锌件我让厂里排进周四的线了，环保检测报告要一起带过去吗？"},
        {label: "专业顾问", style: "专业顾问", text: "您提到这条线镀层厚度不太稳，我们最近给三家同类厂做过镀液浓度校准，合格率稳定在 98% 以上。周四带检测报告上门，顺便帮您看看挂具方案？"},
        {label: "干脆收口", style: "干脆收口", text: "周四上午我把样品和检测报告一起送过去，您验收合格就直接锁排产，不耽误月底交货。您看行吗？"}
      ]
    });
    refreshRejectButtons();
    updateQuick();
  }

  fetch("/api/assist/settings").then(function (r) { return r.json(); }).then(function (s) {
    syncChannel(s.channel || "wecom");
    if (s.enabled === false) setStatus("悬浮助手已关闭，请在主界面开启", "err");
    updateQuick();
  }).catch(function () { updateQuick(); });
</script>
</body>
</html>
"""

ASSIST_HTML = _ASSIST_HTML
