"""工作台前端页面（内嵌单页应用）。

独立成模块，避免 workbench.py 过长，也方便 PyInstaller 打包（无外部静态资源）。
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

_FALLBACK_LOGO = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">'
    '<path d="M4 13l4 4L20 5"/></svg>'
)


def _logo_data_uri() -> str:
    """把 assets/logo.png 转成 data URI，源码与打包环境都能找到。"""
    candidates = [Path(__file__).resolve().parent / "assets" / "logo.png"]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "copilot" / "assets" / "logo.png")
    for path in candidates:
        try:
            if path.is_file():
                data = base64.b64encode(path.read_bytes()).decode("ascii")
                return "data:image/png;base64," + data
        except OSError:
            continue
    return ""


def _brand_markup() -> str:
    uri = _logo_data_uri()
    if uri:
        return '<img src="' + uri + '" alt="黑虎AI 签单王">'
    return _FALLBACK_LOGO


def _favicon_markup() -> str:
    """网页图标沿用 logo，缺失时回退红色底内联 SVG。"""
    uri = _logo_data_uri()
    if uri:
        return uri
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'>"
        "<rect width='24' height='24' rx='6' fill='%23e11d3a'/>"
        "<path d='M6 13l4 4L18 7' stroke='%23fff' stroke-width='2.4' fill='none'/>"
        "</svg>"
    )
    return "data:image/svg+xml," + svg


_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>黑虎AI 签单王 · 成交工作台</title>
<link rel="icon" type="image/png" href="__FAVICON__">
<script>
(function(){
  var t=null;
  try{t=localStorage.getItem('hh-theme');}catch(e){}
  if(t!=='light'&&t!=='dark')t='light';
  document.documentElement.setAttribute('data-theme',t);
})();
</script>
<style>
/* ============ 方向C · 虎瞳脉冲（落地皮肤） ============
   保留旧 class/ID 名，整体替换原 <style> 块。
   暗色令牌定义在 :root 作为基底，默认浅色走 html[data-theme="light"] 覆盖。 */
:root{
  color-scheme:dark;
  --bg:#07070b;
  --ink:#f4f5f9; --muted:#a8acbe; --muted-2:#6c7086;
  --line:rgba(255,255,255,.10); --line-2:rgba(255,255,255,.06);
  --red:#ff2d55; --brand:#ff2d55; --brand-2:#ff5a3c; --brand-3:#ffb03d;
  --brand-soft:rgba(255,45,85,.15); --brand-ink:#ff8fa3;
  --ok:#30e085; --ok-soft:rgba(48,224,133,.14);
  --warn:#ffb340; --warn-soft:rgba(255,179,64,.15);
  --danger:#ff5f6f; --danger-soft:rgba(255,95,111,.16);
  --info:#6ea8ff; --info-soft:rgba(110,168,255,.14);
  --glass:rgba(255,255,255,.045); --glass-2:rgba(255,255,255,.08);
  --glass-strong:rgba(20,22,32,.90);
  --glass-line:rgba(255,255,255,.10); --glass-border:rgba(255,255,255,.08);
  --glass-shadow:0 20px 50px -20px rgba(0,0,0,.7);
  --glass-shadow-sm:0 12px 30px -18px rgba(0,0,0,.65);
  --card-in:rgba(0,0,0,.24);
  --sheen:rgba(255,255,255,.10);
  --stroke:rgba(255,255,255,.10); --stroke-hi:rgba(255,255,255,.2);
  --soft:rgba(255,255,255,.08);
  --side-ink:#f2f5fb; --side-muted:#a8acbe; --side-hover:rgba(255,255,255,.065);
  --side-line:rgba(255,255,255,.09);
  --field-bg:rgba(255,255,255,.05);
  --modal-bg:rgba(14,15,22,.92);
  --shadow:0 20px 50px -20px rgba(0,0,0,.7);
  --glow-red:0 0 22px rgba(255,45,85,.45);
  --radius:20px; --radius-sm:13px;
  --ring:0 0 0 3px rgba(255,45,85,.24);
  --ease:cubic-bezier(.16,1,.3,1);
  --ease-spring:cubic-bezier(.34,1.56,.5,1);
  --railw:76px;
}
html[data-theme="light"]{
  color-scheme:light;
  --bg:#f0f1f7;
  --ink:#1a1c25; --muted:#565a6c; --muted-2:#989caa;
  --line:rgba(26,28,37,.09); --line-2:rgba(26,28,37,.05);
  --red:#e0193c; --brand:#e0193c; --brand-2:#ff5a3c; --brand-3:#ff8a3d;
  --brand-soft:rgba(224,25,60,.10); --brand-ink:#be1130;
  --ok:#0b9d5c; --ok-soft:rgba(11,157,92,.12);
  --warn:#c77800; --warn-soft:rgba(199,120,0,.13);
  --danger:#d92b3f; --danger-soft:rgba(217,43,63,.12);
  --info:#1a7fdb; --info-soft:rgba(26,127,219,.12);
  --glass:rgba(255,255,255,.55); --glass-2:rgba(255,255,255,.78);
  --glass-strong:rgba(255,255,255,.94);
  --glass-line:rgba(255,255,255,.9); --glass-border:rgba(26,28,37,.07);
  --glass-shadow:0 20px 46px -20px rgba(40,20,60,.18);
  --glass-shadow-sm:0 12px 28px -18px rgba(40,20,60,.16);
  --card-in:rgba(255,255,255,.6);
  --sheen:rgba(255,255,255,.4);
  --stroke:rgba(255,255,255,.9); --stroke-hi:rgba(26,28,37,.1);
  --soft:rgba(26,28,37,.05);
  --side-ink:#1a1c25; --side-muted:#565a6c; --side-hover:rgba(26,28,37,.055);
  --side-line:rgba(26,28,37,.08);
  --field-bg:rgba(255,255,255,.72);
  --modal-bg:rgba(250,250,253,.94);
  --shadow:0 20px 46px -20px rgba(40,20,60,.18);
  --glow-red:0 6px 18px -6px rgba(224,25,60,.5);
  --ring:0 0 0 3px rgba(224,25,60,.18);
}
*{box-sizing:border-box}
html,body{height:100%}
body{
  margin:0;color:var(--ink);overflow:hidden;background:var(--bg);
  font:14px/1.6 "MiSans","HarmonyOS Sans SC","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;
  transition:background .6s var(--ease),color .45s var(--ease);
}
body{--railw:76px}
body.nav-open{--railw:206px}
button,input,textarea,select{font:inherit;color:inherit}
button{cursor:pointer}
::selection{background:rgba(255,45,85,.25)}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
::-webkit-scrollbar{width:8px;height:8px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:rgba(140,146,168,.32);border-radius:99px;border:2px solid transparent;background-clip:padding-box}
::-webkit-scrollbar-thumb:hover{background:rgba(255,45,85,.4);background-clip:padding-box}

/* ---------- 极光底 ---------- */
.ambient{position:fixed;inset:0;z-index:0;overflow:hidden;pointer-events:none}
.aurora{position:absolute;inset:-30%;
  background:
    conic-gradient(from 210deg at 30% 35%,rgba(255,45,85,.20),transparent 25%),
    conic-gradient(from 40deg at 75% 70%,rgba(255,140,60,.13),transparent 30%),
    conic-gradient(from 300deg at 60% 20%,rgba(120,80,255,.12),transparent 28%);
  filter:blur(70px);animation:aur 18s linear infinite}
@keyframes aur{0%{transform:rotate(0deg) scale(1)}100%{transform:rotate(360deg) scale(1.08)}}
html[data-theme="light"] .aurora{opacity:.5}
.scan{position:absolute;inset:0;background:repeating-linear-gradient(0deg,transparent 0 3px,rgba(255,255,255,.012) 3px 4px)}
html[data-theme="light"] .scan{background:repeating-linear-gradient(0deg,transparent 0 3px,rgba(26,28,37,.02) 3px 4px)}
.rings{position:absolute;inset:0;display:flex;align-items:center;justify-content:center}
.rings i{position:absolute;border:1px solid rgba(255,255,255,.035);border-radius:50%}
html[data-theme="light"] .rings i{border-color:rgba(26,28,37,.04)}
.rings i:nth-child(1){width:420px;height:420px;animation:breath 6s var(--ease) infinite}
.rings i:nth-child(2){width:640px;height:640px;animation:breath 6s var(--ease) infinite .8s}
.rings i:nth-child(3){width:880px;height:880px;animation:breath 6s var(--ease) infinite 1.6s}
@keyframes breath{0%,100%{transform:scale(.96);opacity:.7}50%{transform:scale(1.04);opacity:1}}
#spotlight{position:fixed;inset:0;z-index:0;pointer-events:none;
  background:radial-gradient(560px circle at var(--mx,50%) var(--my,10%),rgba(255,45,85,.13),transparent 62%);
  transition:background .12s linear}
html[data-theme="light"] #spotlight{background:radial-gradient(520px circle at var(--mx,50%) var(--my,10%),rgba(255,45,85,.09),transparent 62%)}

/* ---------- 骨架 ---------- */
.app{position:relative;z-index:1;display:grid;grid-template-columns:var(--railw) 1fr;
  grid-template-rows:minmax(0,1fr);gap:14px;height:100vh;padding:14px;
  transition:grid-template-columns .38s var(--ease-spring)}
.main{display:flex;flex-direction:column;gap:12px;min-width:0;min-height:0}
.content{flex:1;min-height:0;min-width:0;display:flex}
.view{display:none;flex-direction:column;gap:12px;min-height:0;flex:1;min-width:0}
.view.active{display:flex}
.view > .card{flex:1;min-height:0}

/* ---------- 玻璃卡片 ---------- */
.card{display:flex;flex-direction:column;min-height:0;position:relative;
  background:var(--glass);backdrop-filter:blur(24px) saturate(1.4);-webkit-backdrop-filter:blur(24px) saturate(1.4);
  border:1px solid var(--stroke);border-radius:20px;box-shadow:var(--shadow);
  transition:background .6s var(--ease),border-color .6s var(--ease)}
.card::before{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;
  background:linear-gradient(180deg,rgba(255,255,255,.12),transparent 16%);opacity:.5}
html[data-theme="light"] .card::before{opacity:.9}
.card-h{display:flex;align-items:center;gap:10px;padding:14px 17px 9px;flex:none}
.card-h h3{font-size:14px;font-weight:720;margin:0}
.card-h .sub{font-size:11px;color:var(--muted-2)}
.card-b{padding:4px 13px 13px;overflow-y:auto;flex:1;min-height:0;position:relative}

/* ---------- 侧边栏（76 ↔ 206 折叠） ---------- */
.sidebar{display:flex;flex-direction:column;align-items:center;padding:16px 12px 14px;gap:8px;
  overflow:visible;min-width:0;
  background:var(--glass);backdrop-filter:blur(24px) saturate(1.4);-webkit-backdrop-filter:blur(24px) saturate(1.4);
  border:1px solid var(--stroke);border-radius:20px;box-shadow:var(--shadow);
  color:var(--side-muted);transition:background .6s var(--ease),border-color .6s var(--ease);z-index:30}
body.nav-open .sidebar{align-items:stretch}
.sidebar::before{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;
  background:radial-gradient(300px 190px at 50% -8%,rgba(255,45,85,.18),transparent 70%)}
.sidebar > *{position:relative;z-index:1}
.brand{height:52px;border-radius:14px;display:flex;align-items:center;justify-content:center;gap:11px;flex:none;margin-bottom:4px;min-width:0}
body.nav-open .brand{justify-content:flex-start}
.logo{width:46px;height:46px;border-radius:14px;flex:none;display:grid;place-items:center;overflow:hidden;
  background:radial-gradient(circle at 50% 32%,#ffffff,#ffe9ec 50%,#f3b3c0 100%);
  box-shadow:0 0 0 1px rgba(255,255,255,.4),0 6px 20px -6px rgba(255,45,85,.55);
  animation:discGlow 3.4s ease-in-out infinite}
@keyframes discGlow{0%,100%{box-shadow:0 0 0 1px rgba(255,255,255,.4),0 6px 20px -6px rgba(255,45,85,.45),0 0 10px rgba(255,45,85,.2)}
  50%{box-shadow:0 0 0 1px rgba(255,255,255,.5),0 6px 26px -4px rgba(255,45,85,.8),0 0 24px rgba(255,45,85,.45)}}
html[data-theme="light"] .logo{animation:none;box-shadow:0 8px 18px -8px rgba(224,25,60,.4),0 0 0 1px rgba(255,255,255,.85)}
.logo img{width:44px;height:44px;display:block;border-radius:12px}
.logo svg{width:24px;height:24px;stroke:#e0193c;stroke-width:2.2;fill:none}
.brand-text{display:none;line-height:1.2;min-width:0;animation:lblIn .4s var(--ease) .12s both}
body.nav-open .brand-text{display:block}
.brand-text b{display:block;font-size:12.5px;font-weight:760;color:var(--side-ink)}
.brand-text small{display:block;font-size:9px;color:var(--muted-2);letter-spacing:.08em;white-space:nowrap}
@keyframes lblIn{from{opacity:0;transform:translateX(-8px)}to{opacity:1;transform:none}}
.nav-fold{height:32px;border-radius:11px;display:flex;align-items:center;justify-content:center;gap:9px;
  width:46px;flex:none;color:var(--muted-2);border:1px dashed var(--stroke-hi);background:transparent;
  transition:all .3s var(--ease-spring);margin-bottom:2px;padding:0}
body.nav-open .nav-fold{width:100%;justify-content:flex-start;padding:0 14px}
.nav-fold svg{width:15px;height:15px;flex:none;stroke:currentColor;fill:none;stroke-width:2.2;
  stroke-linecap:round;stroke-linejoin:round;transition:transform .45s var(--ease-spring)}
body.nav-open .nav-fold svg{transform:rotate(180deg)}
.nav-fold #fold-lb{display:none;font-size:12px;font-weight:600}
body.nav-open .nav-fold #fold-lb{display:inline;animation:lblIn .4s var(--ease) .12s both}
.nav-fold:hover{color:var(--brand);border-color:var(--brand);background:var(--brand-soft)}
.nav-btn{position:relative;height:46px;border-radius:14px;display:flex;align-items:center;justify-content:center;
  gap:11px;padding:0;width:46px;flex:none;border:0;background:transparent;color:var(--side-muted);
  font-size:12.5px;font-weight:620;text-align:left;white-space:nowrap;
  transition:all .35s var(--ease-spring)}
body.nav-open .nav-btn{width:100%;padding:0 14px;justify-content:flex-start}
.nav-btn svg{width:20px;height:20px;flex:none;stroke:currentColor;fill:none;stroke-width:1.7;
  stroke-linecap:round;stroke-linejoin:round}
.nav-text{display:none;min-width:0;overflow:hidden;text-overflow:ellipsis}
body.nav-open .nav-text{display:inline;animation:lblIn .4s var(--ease) .12s both}
.nav-btn:hover{color:var(--ink);background:var(--glass-2);transform:translateY(-3px)}
/* 折叠态悬停显示名称 */
.nav-btn[data-tip]::after{content:attr(data-tip);position:absolute;left:calc(100% + 12px);top:50%;
  transform:translateY(-50%) translateX(-4px);padding:5px 11px;border-radius:10px;white-space:nowrap;
  background:var(--glass-strong);color:var(--ink);border:1px solid var(--stroke);box-shadow:var(--glass-shadow);
  font-size:12px;font-weight:600;letter-spacing:0;opacity:0;pointer-events:none;z-index:80;
  transition:opacity .16s ease,transform .16s ease}
.nav-btn[data-tip]:hover::after{opacity:1;transform:translateY(-50%) translateX(0)}
body.nav-open .nav-btn[data-tip]::after{display:none}
body.nav-open .nav-btn:hover{transform:translateX(3px)}
.nav-btn.active{color:#fff;background:linear-gradient(135deg,var(--red),#8f0e2e);
  box-shadow:var(--glow-red);transform:none}
body.nav-open .nav-btn.active{transform:translateX(0) scale(1.02)}
.nav-btn .count{position:absolute;top:8px;right:8px;min-width:16px;height:16px;padding:0 4px;
  border-radius:99px;background:linear-gradient(180deg,#ff5a6e,#e11d3a);color:#fff;
  font-size:9.5px;font-weight:700;line-height:16px;text-align:center;
  box-shadow:0 0 10px rgba(255,45,85,.6);z-index:2}
body.nav-open .nav-btn .count{top:12px;right:13px}
.nav-sp{flex:1}
.side-foot{flex:none;display:flex;flex-direction:column;align-items:center;gap:9px;width:46px}
body.nav-open .side-foot{width:100%;align-items:stretch}
.side-note{display:none;text-align:center;font-size:10px;line-height:1.55;color:var(--muted-2)}
body.nav-open .side-note{display:block;text-align:left;animation:lblIn .4s var(--ease) .12s both}

/* ---------- 顶栏 ---------- */
.topbar{display:flex;align-items:center;gap:12px;padding:9px 16px;flex:none;
  background:var(--glass);backdrop-filter:blur(24px) saturate(1.4);-webkit-backdrop-filter:blur(24px) saturate(1.4);
  border:1px solid var(--stroke);border-radius:20px;box-shadow:var(--shadow-sm,var(--glass-shadow-sm));
  transition:background .6s var(--ease),border-color .6s var(--ease)}
.topbar > div:first-child{min-width:0}
#view-title{margin:0;font-size:16px;font-weight:760;letter-spacing:.01em}
#view-sub{margin:0;font-size:11px;color:var(--muted-2);font-weight:500}
.view-tabs{display:flex;gap:7px;margin-top:6px}
.view-tabs:empty{display:none}
.vtab{border:1px solid var(--stroke);background:var(--glass-2);color:var(--muted);border-radius:999px;
  padding:4px 14px;font-size:12px;font-weight:600;transition:all .2s}
.vtab.active{color:#fff;background:linear-gradient(135deg,var(--red),#8f0e2e);border-color:transparent}
.top-actions{margin-left:auto;display:flex;align-items:center;gap:8px;flex:none}
.status-chip{display:inline-flex;align-items:center;gap:7px;font-size:12px;color:var(--muted);
  background:var(--glass-2);border:1px solid var(--stroke);padding:6px 13px;border-radius:999px;font-weight:560}
.status-chip.ok{color:var(--ok);border-color:var(--ok)}
.status-chip.warn{color:var(--warn);border-color:var(--warn)}
.status-chip.bad{color:var(--danger);border-color:var(--danger)}
.dot{width:7px;height:7px;border-radius:50%;background:var(--ok);box-shadow:0 0 8px var(--ok);animation:pulse 2.2s infinite;flex:none}
.dot.off{background:var(--muted-2);box-shadow:none;animation:none}
@keyframes pulse{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.35;transform:scale(.85)}}
.icon-btn{width:40px;height:40px;border-radius:12px;display:inline-flex;align-items:center;justify-content:center;
  background:var(--glass-2);border:1px solid var(--stroke);color:var(--muted);flex:none;transition:all .25s}
.icon-btn:hover{color:var(--ink);border-color:var(--stroke-hi);transform:translateY(-2px)}
.icon-btn svg{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:1.8;stroke-linecap:round}
html[data-theme="dark"] .icon-btn .moon{display:none}
html[data-theme="dark"] .icon-btn .sun{display:block}
html[data-theme="light"] .icon-btn .sun{display:none}
html[data-theme="light"] .icon-btn .moon{display:block}

/* ---------- KPI ---------- */
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;flex:none}
.kpi{position:relative;padding:12px 14px;border-radius:16px;
  background:var(--glass);backdrop-filter:blur(20px) saturate(1.4);-webkit-backdrop-filter:blur(20px) saturate(1.4);
  border:1px solid var(--stroke);box-shadow:var(--glass-shadow-sm);overflow:hidden;
  transform:perspective(700px) rotateX(var(--rx,0deg)) rotateY(var(--ry,0deg));
  transition:transform .3s var(--ease),border-color .25s,box-shadow .25s;will-change:transform}
.kpi:hover{border-color:var(--stroke-hi);box-shadow:var(--glass-shadow-sm),var(--glow-red)}
.kpi::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;
  background:radial-gradient(140px circle at var(--px,50%) var(--py,0%),rgba(255,255,255,.10),transparent 60%);
  opacity:0;transition:opacity .25s}
.kpi:hover::after{opacity:1}
.kpi .lab{font-size:11px;color:var(--muted-2);font-weight:560;letter-spacing:.02em}
.kpi .val{font-size:22px;font-weight:740;margin-top:3px;letter-spacing:-.01em;font-variant-numeric:tabular-nums}
.kpi .val small{font-size:11px;color:var(--muted-2);font-weight:560;margin-left:3px}
.kpi.good .val{color:var(--ok)}
.kpi.warn .val{color:var(--warn)}
.kpi.bad .val{color:var(--danger)}

/* ---------- 布局栅格 ---------- */
.cols{display:grid;grid-template-columns:1.45fr 1fr;grid-template-rows:minmax(0,1fr);gap:14px;flex:1;min-height:0}
.two{display:grid;grid-template-columns:300px 1fr;grid-template-rows:minmax(0,1fr);gap:14px;flex:1;min-height:0}
.two.eq{grid-template-columns:1fr 1fr}
.two.lg{grid-template-columns:380px 1fr}

/* ---------- 按钮 / 徽标 / 标签 ---------- */
.btn{position:relative;overflow:hidden;display:inline-flex;align-items:center;justify-content:center;gap:7px;
  padding:9px 18px;border-radius:12px;border:1px solid var(--stroke);background:var(--glass-2);
  color:var(--ink);font-size:13px;font-weight:620;transition:all .22s var(--ease);
  box-shadow:var(--glass-shadow-sm)}
.btn:hover{border-color:var(--stroke-hi);transform:translateY(-2px)}
.btn:active{transform:translateY(0) scale(.98)}
.btn:disabled{opacity:.55;cursor:not-allowed;transform:none}
.btn.sm{padding:5px 12px;border-radius:10px;font-size:12px}
.btn.primary{border-color:transparent;color:#fff;background:linear-gradient(135deg,var(--red),#8f0e2e);box-shadow:var(--glow-red)}
.btn.ok{border-color:transparent;color:#08120c;background:linear-gradient(135deg,var(--ok),#12b96b);box-shadow:0 0 16px rgba(48,224,133,.35)}
.btn.danger{color:var(--danger);border-color:var(--danger);background:var(--danger-soft)}
.btn.primary:hover,.btn.ok:hover{filter:brightness(1.08)}
.ripple{position:absolute;border-radius:50%;pointer-events:none;background:rgba(255,255,255,.4);
  transform:scale(0);animation:rip .6s ease-out forwards}
@keyframes rip{to{transform:scale(2.6);opacity:0}}
.pill{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:600;color:var(--muted);
  background:var(--glass-2);border:1px solid var(--line);padding:2px 9px;border-radius:999px;white-space:nowrap}
.badge{display:inline-flex;align-items:center;gap:4px;font-size:10.5px;font-weight:700;padding:2px 8px;border-radius:7px;white-space:nowrap}
.b-wecom{color:var(--info);background:var(--info-soft)}
.b-wechat{color:var(--ok);background:var(--ok-soft)}
.b-gray{color:var(--muted);background:var(--soft)}
.b-danger{color:var(--danger);background:var(--danger-soft)}
.b-brand{color:var(--brand-ink);background:var(--brand-soft)}
.b-account{color:var(--warn);background:var(--warn-soft);max-width:168px;overflow:hidden;text-overflow:ellipsis;vertical-align:middle}
.extract-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.extract-ch{border:1px solid var(--line);border-radius:14px;padding:12px;background:var(--card-in);display:flex;flex-direction:column;gap:9px;min-width:0}
.extract-ch-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.extract-ch-head b{font-size:13px}
.extract-accounts{display:flex;flex-direction:column;gap:6px}
.extract-account{display:flex;align-items:center;gap:8px;padding:6px 9px;border:1px solid var(--stroke);border-radius:10px;background:var(--field-bg);cursor:pointer;font-size:12px}
.extract-account input{accent-color:var(--brand);flex:none}
.extract-account b{font-weight:640;word-break:break-all}
.extract-account small{display:block;color:var(--muted);font-size:11px;line-height:1.5}
.extract-mode{display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
.extract-mode label{display:flex;align-items:center;gap:4px;cursor:pointer}
.extract-mode input{accent-color:var(--brand)}
.extract-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.extract-note{font-size:11.5px;color:var(--muted);line-height:1.6}
@media(max-width:980px){.extract-grid{grid-template-columns:1fr}}
.temp{display:inline-flex;align-items:center;gap:5px;font-size:11px;font-weight:600}
.temp::before{content:"";width:7px;height:7px;border-radius:50%;flex:none}
.temp.hot{color:var(--danger)}.temp.hot::before{background:var(--danger);box-shadow:0 0 8px var(--danger)}
.temp.warm{color:var(--warn)}.temp.warm::before{background:var(--warn);box-shadow:0 0 8px var(--warn)}
.temp.cold{color:var(--info)}.temp.cold::before{background:var(--info)}

/* ---------- 行条目 ---------- */
.row-item{display:flex;align-items:flex-start;gap:10px;padding:10px 11px;border-radius:14px;
  border:1px solid var(--line-2);background:var(--card-in);margin-bottom:7px;
  transition:border-color .2s,transform .2s var(--ease)}
.row-item:hover{border-color:var(--stroke-hi);transform:translateY(-1px)}
.row-main{flex:1;min-width:0}
.row-main .t{font-size:13px;font-weight:640;color:var(--ink);display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.row-main .d{font-size:12px;color:var(--muted);line-height:1.65;margin-top:4px;overflow:hidden;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;word-break:break-word}
.row-main .d.msg-lines{display:block;-webkit-line-clamp:unset;max-height:7.6em;overflow:hidden}
.msg-line{padding:3px 9px;background:var(--soft);border:1px solid var(--line-2);border-radius:9px;margin:3px 0;
  font-size:12px;color:var(--muted);width:fit-content;max-width:100%;word-break:break-word;line-height:1.55}
.msg-line.more{background:transparent;border:none;padding:0;margin:2px 0 0;font-size:11px;color:var(--muted-2)}
.row-main .suggest{margin-top:7px;padding:7px 10px;border-radius:10px;background:var(--brand-soft);
  border:1px solid rgba(255,45,85,.18);font-size:12px;line-height:1.6;color:var(--ink);
  overflow:hidden;display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;word-break:break-word}
.row-main .suggest b{font-weight:700;color:var(--brand-ink);margin-right:5px}
.row-main .dim{font-size:12px;color:var(--muted);margin-top:2px;overflow:hidden;text-overflow:ellipsis;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.row-actions{display:flex;gap:6px;flex-wrap:wrap;flex:none;align-items:flex-start}
/* 待确认条目：标题+操作按钮在一行，消息与 AI 建议独占整卡宽度 */
.row-item.pending-row{display:block}
.pending-head{display:flex;align-items:center;gap:10px}
.pending-head .row-actions{margin-left:auto}
.pending-body{margin-top:8px;padding-left:46px}
.avatar{width:36px;height:36px;border-radius:11px;flex:none;display:grid;place-items:center;
  color:#fff;font-size:13px;font-weight:700;box-shadow:inset 0 1px 0 rgba(255,255,255,.25)}

/* ---------- 会话列表 / 聊天 ---------- */
.session-layout{display:grid;grid-template-columns:300px 1fr;grid-template-rows:minmax(0,1fr);gap:14px;flex:1;min-height:0}
.session-list{min-height:0}
.session-list-head{padding:12px 13px 8px;flex:none}
.search{position:relative;display:flex;align-items:center}
.search svg{position:absolute;left:11px;width:15px;height:15px;stroke:var(--muted-2);fill:none;stroke-width:2;pointer-events:none}
.search input{width:100%;padding:9px 12px 9px 34px;border-radius:12px;border:1px solid var(--stroke);
  background:var(--field-bg);color:var(--ink);font-size:13px;transition:border-color .2s,box-shadow .2s}
.search input::placeholder{color:var(--muted-2)}
.search input:focus{outline:none;border-color:var(--brand);box-shadow:var(--ring)}
.filter-row{display:flex;gap:6px}
.mini-select{flex:1;min-width:0;padding:6px 10px;border-radius:10px;border:1px solid var(--stroke);
  background:var(--field-bg);color:var(--ink);font-size:12px;font-weight:600;cursor:pointer;transition:border-color .2s}
.mini-select:focus{outline:none;border-color:var(--brand);box-shadow:var(--ring)}
/* 原生下拉弹层不继承页面主题，显式给 option 配色，避免暗色下浅字浅底看不清 */
select option{background:#15161f;color:#f4f5f9}
html[data-theme="light"] select option{background:#ffffff;color:#1a1c25}
/* 主题切换瞬间关闭过渡与动画，避免整页模糊层重绘造成的卡顿 */
html.theme-switching *,html.theme-switching *::before,html.theme-switching *::after{
  transition:none !important;animation-play-state:paused !important}
.session-scroll{flex:1;overflow-y:auto;padding:2px 9px 11px;min-height:0}
.session-row{position:relative;display:flex;align-items:center;gap:10px;width:100%;padding:9px 11px;margin-bottom:6px;
  border-radius:14px;border:1px solid transparent;background:transparent;color:inherit;text-align:left;
  transition:all .2s var(--ease)}
.session-row:hover{background:var(--glass-2)}
.session-row.active{background:var(--brand-soft);border-color:rgba(255,45,85,.35)}
.s-main{flex:1;min-width:0}
.s-line{display:flex;align-items:center;gap:6px}
.s-line b{font-size:13.5px;font-weight:660;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.s-line .time{margin-left:auto;font-size:11px;color:var(--muted-2);white-space:nowrap}
.s-sub{font-size:11.5px;color:var(--muted-2);margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chat-panel{min-height:0}
.chat-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding:15px 18px;flex:none;
  border-bottom:1px solid var(--line-2);flex-wrap:wrap;background:linear-gradient(180deg,var(--sheen),transparent)}
.chat-title{flex:1 1 180px;min-width:0;display:flex;align-items:center;gap:10px}
.chat-title>div{min-width:0}
.chat-title .t{font-size:14px;font-weight:720;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chat-title h3{margin:0;font-size:14px;font-weight:720;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chat-title .s{font-size:11px;color:var(--muted-2);margin-top:1px}
.chat-actions{display:flex;gap:7px;flex-wrap:wrap;justify-content:flex-end}
.chat-body{flex:1;overflow-y:auto;padding:14px 16px;display:flex;flex-direction:column;gap:10px;min-height:0}
.chat-task{margin:0 0 12px;padding:10px 13px;background:var(--warn-soft);border:1px solid rgba(224,134,0,.3);
  border-radius:12px;font-size:12.5px;color:var(--warn);display:flex;gap:9px;align-items:flex-start}
.chat-task::before{content:"待办";font-weight:700;font-size:11px;background:var(--warn);color:#1a1204;
  padding:1px 7px;border-radius:6px;flex:none;margin-top:1px}
.chat-time{display:flex;justify-content:center;margin:2px 0 10px}
.chat-time span{font-size:11px;color:var(--muted-2);background:var(--soft);border:1px solid var(--line-2);
  padding:3px 11px;border-radius:999px;font-variant-numeric:tabular-nums}
.msg{display:flex;gap:9px;max-width:82%}
.msg.inbound{align-self:flex-start}
.msg.outbound{align-self:flex-end;flex-direction:row-reverse}
.msg-avatar{width:34px;height:34px;border-radius:11px;flex:none;display:grid;place-items:center;
  font-size:13px;font-weight:720;color:#fff;background:linear-gradient(135deg,#6366f1,#8b5cf6);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.28)}
.msg.outbound .msg-avatar{background:linear-gradient(135deg,var(--red),#8f0e2e)}
.msg-col{min-width:0}
.msg-sender{font-size:10.5px;color:var(--muted-2);margin-bottom:3px}
.bubble{position:relative;padding:9px 13px;border-radius:14px;font-size:13px;line-height:1.65;
  white-space:pre-wrap;word-break:break-word;box-shadow:var(--glass-shadow-sm)}
.msg.inbound .bubble{background:var(--glass-2);border:1px solid var(--stroke);border-top-left-radius:5px}
.msg.outbound .bubble{background:linear-gradient(135deg,rgba(255,45,85,.16),rgba(255,45,85,.08));
  border:1px solid rgba(255,45,85,.28);border-top-right-radius:5px}
html[data-theme="light"] .msg.inbound .bubble{background:rgba(255,255,255,.85)}
.msg-time{font-size:10px;color:var(--muted-2);margin-top:3px}
.msg-ops{display:flex;gap:6px;margin-top:4px}
.msg.outbound .msg-ops{justify-content:flex-end}
.msg-ops button{border:0;background:var(--soft);color:var(--muted);font-size:10.5px;line-height:1;
  padding:4px 8px;border-radius:7px;cursor:pointer;opacity:.72;transition:background .15s,color .15s,opacity .15s}
.msg-ops button:hover{opacity:1;background:var(--glass-2);color:var(--ink)}
.msg-ops button[data-act="msg-delete"]:hover{background:var(--danger-soft);color:var(--danger)}
.msg-sys-row{display:flex;align-items:center;justify-content:center;gap:8px;align-self:center;max-width:92%;flex-wrap:wrap}
.msg-sys-row .msg-ops{margin-top:0}
.msg-sys{align-self:center;font-size:11px;color:var(--muted-2);background:var(--soft);
  padding:3px 12px;border-radius:99px;text-align:center;max-width:90%}
.composer{flex:none;border-top:1px solid var(--line-2);padding:12px 18px 14px;background:linear-gradient(0deg,var(--sheen),transparent)}
.composer textarea{width:100%;min-height:58px;resize:vertical;border-radius:14px;border:1px solid var(--line);
  background:var(--field-bg);color:var(--ink);padding:11px 13px;font-size:13.5px;line-height:1.6;
  transition:border-color .2s,box-shadow .2s}
.composer textarea:focus{outline:none;background:var(--glass-strong);border-color:var(--brand);box-shadow:var(--ring)}
.composer-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:10px;flex-wrap:wrap}
.composer-bar .tip{font-size:11.5px;color:var(--muted-2);display:flex;align-items:center;gap:6px}
.composer-bar .tip::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--ok);
  box-shadow:0 0 0 3px var(--ok-soft);flex:none}
.composer textarea{flex:1;min-height:44px;max-height:130px;resize:none;border-radius:12px;
  border:1px solid var(--stroke);background:var(--field-bg);color:var(--ink);padding:10px 12px;font-size:13px;
  transition:border-color .2s,box-shadow .2s}
.composer textarea:focus{outline:none;border-color:var(--brand);box-shadow:var(--ring)}
.composer .tip{font-size:10.5px;color:var(--muted-2);margin-top:7px}
.tip{font-size:11px;color:var(--muted-2)}

/* ---------- 表单 ---------- */
.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:11px}
.form-grid .field.full{grid-column:1 / -1}
.field{display:flex;flex-direction:column;gap:5px;min-width:0}
.field label{font-size:11.5px;font-weight:640;color:var(--muted);letter-spacing:.02em}
.field input,.field select,.field textarea{width:100%;padding:9px 12px;border-radius:12px;
  border:1px solid var(--stroke);background:var(--field-bg);color:var(--ink);font-size:13px;
  transition:border-color .2s,box-shadow .2s}
.field textarea{resize:vertical;min-height:64px;line-height:1.6}
.field input:focus,.field select:focus,.field textarea:focus{outline:none;border-color:var(--brand);box-shadow:var(--ring)}
.hint{font-size:11px;color:var(--muted-2);line-height:1.55}
.note{background:var(--card-in);border:1px solid var(--line-2);border-radius:12px;padding:9px 12px;
  font-size:12.5px;line-height:1.65;color:var(--ink);white-space:pre-wrap;word-break:break-word}
.muted{color:var(--muted-2)}
.empty{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;
  color:var(--muted-2);font-size:12.5px;text-align:center;padding:22px 14px;line-height:1.7}
.loading{display:inline-block;width:13px;height:13px;vertical-align:-2px;margin-right:2px;
  border:2px solid var(--brand-soft);border-top-color:var(--brand);border-radius:50%;animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.section-title{font-size:12.5px;font-weight:700;color:var(--muted);letter-spacing:.04em;margin:16px 0 8px}

/* ---------- 设置分组 ---------- */
.settings-group{border:1px solid var(--line);border-radius:16px;background:var(--card-in);
  margin-bottom:11px;overflow:hidden}
.settings-group summary{display:flex;align-items:center;gap:8px;padding:12px 15px;cursor:pointer;
  font-size:13px;font-weight:700;list-style:none;user-select:none}
.settings-group summary::-webkit-details-marker{display:none}
.settings-group summary::after{content:"";width:8px;height:8px;border-right:2px solid var(--muted-2);
  border-bottom:2px solid var(--muted-2);transform:rotate(45deg);margin-left:auto;transition:transform .25s}
.settings-group[open] summary::after{transform:rotate(-135deg)}
.settings-group summary:hover{color:var(--brand)}
.group-body{padding:2px 15px 15px;display:flex;flex-direction:column;gap:11px}

/* ---------- 客户档案 ---------- */
.analysis-list{display:flex;flex-direction:column;gap:6px;max-height:calc(100vh - 250px);overflow-y:auto;padding-right:2px}
.analysis-list .session-row{padding:8px 10px}
.a-sum{display:flex;flex-direction:column;gap:7px;word-break:break-word}
.a-sum-line{display:flex;align-items:flex-start;gap:12px;padding:10px 13px;border-radius:11px;background:var(--card-in);border:1px solid var(--line-2);min-width:0}
.a-sum-k{flex:none;font-size:12px;font-weight:750;color:var(--brand-ink);letter-spacing:.02em;min-width:64px;padding-top:1px;line-height:1.75}
html[data-theme="light"] .a-sum-k{color:var(--brand)}
.a-sum-v{font-size:13px;font-weight:520;line-height:1.75;color:var(--ink);min-width:0;white-space:pre-wrap}

/* ---------- 客户阶段时间轴（整体客户分析） ---------- */
.stage-timeline{display:flex;align-items:stretch;overflow-x:auto;padding:6px 2px 8px;gap:2px}
.stage-node{position:relative;flex:1 0 96px;min-width:96px;display:flex;flex-direction:column;align-items:center;gap:3px;
  background:transparent;border:1px solid transparent;border-radius:12px;padding:8px 4px 7px;cursor:pointer;
  transition:background .2s,border-color .2s,transform .2s}
.stage-node:hover{background:var(--soft);transform:translateY(-1px)}
.stage-node::before{content:"";position:absolute;top:23px;left:-50%;width:100%;height:2px;background:var(--line);z-index:0}
.stage-node:first-child::before{display:none}
.stage-node .dot{position:relative;z-index:1;width:28px;height:28px;border-radius:50%;display:grid;place-items:center;
  font-size:11px;font-weight:760;background:var(--card-in);border:2px solid var(--line);color:var(--muted)}
.stage-node .cnt{font-size:16px;font-weight:780;line-height:1.15;color:var(--ink);font-variant-numeric:tabular-nums}
.stage-node .st{font-size:11px;font-weight:650;white-space:nowrap;color:var(--muted)}
.stage-node.has .dot{background:var(--brand-soft);border-color:var(--brand);color:var(--brand-ink)}
.stage-node.has .st{color:var(--ink)}
.stage-node.zero{opacity:.5}
.stage-node.zero:hover{opacity:.85}
.stage-node.active{background:var(--brand-soft);border-color:rgba(255,45,85,.35)}
.stage-node.active .dot{background:var(--brand);border-color:var(--brand);color:#fff}
.stage-node.active .st{color:var(--brand-ink);font-weight:750}
html[data-theme="light"] .stage-node.active .st{color:var(--brand)}
.unk-list{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:6px}
.unk-list li{padding:7px 10px;border-radius:10px;background:var(--card-in);border:1px solid var(--line-2);font-size:12.5px;font-weight:620;color:var(--ink);line-height:1.5}
.unk-list li .unk-ask{display:block;margin-top:3px;font-size:11px;font-weight:500;color:var(--muted-2)}
.a-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.a-metric{border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:var(--card-in)}
.a-metric .mk{font-size:11px;color:var(--muted-2);font-weight:600}
.a-metric .mv{font-size:19px;font-weight:760;margin-top:3px;color:var(--ink);font-variant-numeric:tabular-nums}
.a-metric .mv.warn{color:var(--warn)}
.a-kv{display:grid;grid-template-columns:1fr 1fr;gap:8px 18px}
.a-kv .k{font-size:11px;color:var(--muted-2);font-weight:600;margin-bottom:2px}
.a-kv .v{font-size:13px;color:var(--ink);font-weight:650;word-break:break-word}
.a-kv-row{display:flex;align-items:baseline;gap:12px;padding:7px 0;border-top:1px dashed var(--line-2);min-width:0}
.a-kv-row:first-child{border-top:none;padding-top:0}
.a-kv-row .k{flex:none;width:76px;font-size:11.5px;color:var(--muted-2);font-weight:600}
.a-kv-row .v{font-size:12.5px;color:var(--ink);font-weight:640;min-width:0;word-break:break-word;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.a-dim{display:grid;grid-template-columns:92px 1fr;gap:12px;padding:9px 0;border-top:1px dashed var(--line)}
.a-dim:first-child{border-top:none}
.a-dim .dk{font-size:12px;font-weight:700;color:var(--muted)}
.a-dim .dt{font-size:13px;color:var(--ink);line-height:1.6}
.a-dim .de{font-size:11px;color:var(--muted-2);margin-top:4px}
.a-chip{display:inline-block;font-size:11px;padding:2px 9px;border:1px solid var(--line);border-radius:999px;
  color:var(--muted);margin:0 6px 4px 0;background:var(--soft);font-weight:600}
.cf-high{background:var(--ok-soft);color:var(--ok);border:none}
.cf-mid{background:var(--warn-soft);color:var(--warn);border:none}
.cf-low{background:var(--danger-soft);color:var(--danger);border:none}
.cf-unknown{background:var(--line-2);color:var(--muted);border:none;font-weight:500}

/* ---------- 智能体 ---------- */
.p-item{padding:10px 12px;border:1px solid var(--line);border-radius:12px;margin-top:8px;background:var(--card-in)}
.p-item.off{opacity:.66}
.p-item.off .p-topic,.p-item.off .p-body{text-decoration:line-through;color:var(--muted)}
.p-topic{font-size:13px;font-weight:750;color:var(--ink)}
.p-body{font-size:12.5px;color:var(--muted);margin-top:4px;line-height:1.6}
.p-meta{font-size:11px;color:var(--muted-2);margin-top:6px}

/* ---------- 近30天成交 ---------- */
.outcome-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:8px}
.outcome-item{background:var(--card-in);border:1px solid var(--line-2);border-radius:13px;padding:9px 11px;
  display:flex;flex-direction:column;gap:2px}
.outcome-item.hi{border-color:rgba(255,45,85,.35);background:var(--brand-soft)}
.olab{font-size:10.5px;color:var(--muted-2);font-weight:600}
.oval{font-size:18px;font-weight:760;font-variant-numeric:tabular-nums}
.outcome-item.hi .oval{color:var(--brand)}
.outcome-foot{margin-top:10px;display:flex;flex-direction:column;gap:5px}

/* ---------- 陪练评分 / 变体 ---------- */
.variant-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:9px}
.variant-card{border:1px solid var(--line);border-radius:14px;background:var(--card-in);padding:11px 13px;
  display:flex;flex-direction:column;gap:8px}
.variant-card b{font-size:12.5px;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.variant-card p{margin:0;font-size:12.5px;line-height:1.7;color:var(--ink);white-space:pre-wrap}

/* ---------- 弹窗 ---------- */
#modal{display:none;position:fixed;inset:0;z-index:50}
#modal.show{display:block}
.modal-mask{position:absolute;inset:0;background:rgba(4,5,9,.55);backdrop-filter:blur(9px);-webkit-backdrop-filter:blur(9px);
  animation:maskIn .22s ease both}
html[data-theme="light"] .modal-mask{background:rgba(26,28,37,.28)}
@keyframes maskIn{from{opacity:0}to{opacity:1}}
.modal{position:relative;margin:6vh auto;width:min(700px,92vw);max-height:86vh;display:flex;flex-direction:column;overflow:hidden;
  background:var(--glass-strong);backdrop-filter:blur(30px) saturate(1.5);-webkit-backdrop-filter:blur(30px) saturate(1.5);
  border:1px solid var(--stroke);border-radius:22px;box-shadow:0 40px 90px -40px rgba(0,0,0,.65);
  animation:pop .34s var(--ease)}
@keyframes pop{from{transform:translateY(14px) scale(.97);opacity:0}to{transform:none;opacity:1}}
.modal header{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:16px 20px;border-bottom:1px solid var(--line-2)}
.modal header h3{margin:0;font-size:16px;font-weight:740;min-width:0}
.modal header button{border:0;background:var(--soft);width:32px;height:32px;border-radius:10px;font-size:18px;
  line-height:1;color:var(--muted);transition:all .2s;flex:none}
.modal header button:hover{background:var(--danger-soft);color:var(--danger);transform:rotate(90deg)}
.modal-body{padding:18px 20px;overflow:auto;flex:1;min-height:0}
.modal footer{display:flex;justify-content:flex-end;gap:9px;padding:14px 20px;border-top:1px solid var(--line-2);
  background:var(--glass-2);flex-wrap:wrap}

/* ---------- Toast ---------- */
#toast{position:fixed;right:22px;bottom:22px;display:flex;flex-direction:column;gap:9px;z-index:80;pointer-events:none}
.toast{background:var(--modal-bg);color:var(--ink);padding:11px 16px;border-radius:13px;font-size:13px;font-weight:600;
  box-shadow:0 24px 54px -20px rgba(0,0,0,.55);border:1px solid var(--stroke);
  backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);
  animation:slidein .3s var(--ease);transition:opacity .25s}
.toast.err{background:rgba(160,26,26,.94);border-color:rgba(255,255,255,.14);color:#ffd7dc}
html[data-theme="light"] .toast.err{color:#fff}
.toast.ok{background:rgba(6,110,68,.94);border-color:rgba(255,255,255,.14);color:#d3ffe9}
html[data-theme="light"] .toast.ok{color:#fff}
@keyframes slidein{from{transform:translateX(24px) scale(.96);opacity:0}to{transform:none;opacity:1}}

/* ---------- 响应式 ---------- */
@media (max-width:1180px){
  .cols{grid-template-columns:1fr;grid-template-rows:none}
  .cols > .card{min-height:280px}
}
@media (max-width:980px){
  .session-layout,.two{grid-template-columns:1fr;grid-template-rows:none}
  .two.eq,.two.lg{grid-template-columns:1fr}
  .session-scroll{max-height:38vh}
  .kpis{grid-template-columns:repeat(auto-fit,minmax(128px,1fr))}
}
@media (prefers-reduced-motion:reduce){
  .aurora,.rings i,.logo,#spotlight,.dot{animation:none !important}
}

/* ---------- 分段切换 / 来源管理 / 多智能体 / 分析报告分组 ---------- */
.seg{display:flex;gap:4px;padding:3px;border:1px solid var(--stroke);border-radius:12px;background:var(--field-bg)}
.seg-btn{flex:1;border:0;background:transparent;padding:7px 10px;border-radius:8px;font-size:12px;font-weight:600;color:var(--muted);transition:all .2s var(--ease)}
.seg-btn.active{background:var(--brand);color:#fff;box-shadow:var(--glow-red)}
.src-badge{display:inline-flex;align-items:center;gap:4px;padding:1px 8px;border-radius:99px;font-size:11px;line-height:1.7;border:1px solid var(--stroke);background:var(--soft);color:var(--muted);max-width:190px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}
.src-badge i{width:6px;height:6px;border-radius:50%;background:var(--brand);flex:none}
.src-row{display:flex;gap:8px;align-items:flex-start;padding:9px;border:1px solid var(--stroke);border-radius:12px;margin-bottom:8px;background:var(--card-in)}
.src-row .field{flex:1;margin:0}
.ag-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}
.ag-card{border:1px solid var(--stroke);border-radius:14px;padding:11px 12px;background:var(--card-in);cursor:pointer;transition:border-color .2s var(--ease),transform .2s var(--ease);display:flex;flex-direction:column;gap:6px;min-width:0}
.ag-card:hover{border-color:var(--stroke-hi);transform:translateY(-1px)}
.ag-card.active{border-color:var(--brand);box-shadow:var(--ring)}
.ag-head{display:flex;align-items:center;gap:8px;min-width:0}
.ag-name{font-weight:700;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ag-meta{font-size:11px;color:var(--muted);display:flex;flex-wrap:wrap;gap:5px;align-items:center}
.ag-actions{display:flex;gap:6px;margin-top:2px}
.a-groups{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.a-group{border:1px solid var(--stroke);border-radius:14px;padding:11px 12px;background:var(--card-in);display:flex;flex-direction:column;gap:2px;min-width:0}
.a-group.wide{grid-column:1/-1}
.a-group-h{font-size:12px;font-weight:700;color:var(--muted);letter-spacing:.02em;display:flex;align-items:center;gap:6px;margin-bottom:4px}
.a-group .a-dim{padding:8px 0}
.a-note-add{margin-top:4px}
@media (max-width:1180px){
  .a-groups{grid-template-columns:1fr}
}
/* ---------- 问 AI 入口与抽屉 ---------- */
.ask-open{display:inline-flex;align-items:center;gap:7px;height:38px;padding:0 17px;border:none;border-radius:999px;flex:none;
  font-weight:760;font-size:13.5px;letter-spacing:.02em;color:#fff;white-space:nowrap;position:relative;overflow:hidden;
  background:linear-gradient(135deg,var(--brand) 0%,var(--brand-2) 58%,var(--brand-3) 100%);
  box-shadow:0 8px 24px -8px rgba(255,45,85,.7),inset 0 0 0 1px rgba(255,255,255,.18);
  transition:transform .2s var(--ease-spring),box-shadow .2s var(--ease),filter .2s}
.ask-open::after{content:"";position:absolute;top:0;left:-60%;width:42%;height:100%;pointer-events:none;
  background:linear-gradient(90deg,transparent,rgba(255,255,255,.5),transparent);transform:skewX(-20deg);animation:ask-shine 3.6s ease-in-out infinite}
@keyframes ask-shine{0%,58%{left:-60%}100%{left:135%}}
.ask-open:hover{transform:translateY(-1px);filter:brightness(1.06);box-shadow:0 12px 30px -8px rgba(255,45,85,.8)}
.ask-open:active{transform:translateY(0) scale(.97)}
.ask-open svg{width:16px;height:16px;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;flex:none}
@media (max-width:1020px){.ask-open{padding:0 12px}.ask-open svg{display:none}}
.ask-backdrop{position:fixed;inset:0;z-index:80;background:rgba(4,5,10,.5);backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);
  opacity:0;pointer-events:none;transition:opacity .3s var(--ease)}
.ask-backdrop.open{opacity:1;pointer-events:auto}
.ask-drawer{position:fixed;top:14px;right:14px;bottom:14px;width:min(470px,calc(100vw - 28px));z-index:81;
  display:flex;flex-direction:column;border-radius:22px;overflow:hidden;
  background:var(--modal-bg);border:1px solid var(--stroke);
  box-shadow:var(--shadow),0 0 70px -24px rgba(255,45,85,.45);
  backdrop-filter:blur(26px) saturate(1.4);-webkit-backdrop-filter:blur(26px) saturate(1.4);
  transform:translateX(calc(100% + 34px));opacity:0;pointer-events:none;
  transition:transform .38s var(--ease-spring),opacity .28s var(--ease)}
.ask-drawer.open{transform:translateX(0);opacity:1;pointer-events:auto}
.ask-head{display:flex;align-items:center;gap:10px;padding:13px 15px;border-bottom:1px solid var(--line);flex:none;min-width:0}
.ask-head .ask-badge{width:34px;height:34px;border-radius:11px;display:grid;place-items:center;flex:none;color:#fff;
  background:linear-gradient(135deg,var(--brand),var(--brand-2));box-shadow:0 6px 16px -6px rgba(255,45,85,.65)}
.ask-head .ask-badge svg{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.ask-head .ask-title{font-weight:760;font-size:15px;line-height:1.2}
.ask-head .ask-sub{font-size:11px;color:var(--muted);margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:230px}
.ask-head .ask-mode{margin-left:auto;font-size:10px;font-weight:700;padding:3px 8px;border-radius:999px;border:1px solid var(--stroke);
  color:var(--muted);white-space:nowrap;max-width:132px;overflow:hidden;text-overflow:ellipsis;flex:none}
.ask-head .ask-mode:empty{display:none}
.ask-head .ask-mode.live{color:var(--ok);border-color:rgba(48,224,133,.35);background:var(--ok-soft)}
.ask-head .ask-mode.local{color:var(--warn);border-color:rgba(255,179,64,.38);background:var(--warn-soft)}
.ask-head .ask-clear{height:28px;padding:0 9px;border-radius:9px;border:1px solid var(--stroke);background:transparent;color:var(--muted);font-size:11px;flex:none;transition:.18s}
.ask-head .ask-clear:hover{color:var(--ink);background:var(--soft)}
.ask-head .ask-icon{width:30px;height:30px;border-radius:9px;border:1px solid transparent;background:transparent;color:var(--muted);
  display:grid;place-items:center;font-size:18px;line-height:1;flex:none;transition:.18s}
.ask-head .ask-icon:hover{background:var(--soft);color:var(--ink);border-color:var(--stroke)}
.ask-msgs{flex:1;min-height:0;overflow-y:auto;padding:14px 14px 6px;display:flex;flex-direction:column;gap:10px}
.ask-msg{max-width:93%;padding:9px 12px;border-radius:15px;font-size:13px;line-height:1.62;word-break:break-word}
.ask-msg.user{align-self:flex-end;color:#fff;background:linear-gradient(135deg,var(--brand),var(--brand-2));
  border-bottom-right-radius:5px;box-shadow:0 8px 20px -12px rgba(255,45,85,.7);white-space:pre-wrap}
.ask-msg.assistant{align-self:flex-start;background:var(--glass-2);border:1px solid var(--stroke);border-bottom-left-radius:5px}
html[data-theme="light"] .ask-msg.assistant{background:#fff;border-color:var(--line)}
.ask-msg .ask-reply{white-space:pre-wrap}
.ask-actions{display:flex;flex-direction:column;gap:5px;margin-top:8px;padding-top:8px;border-top:1px dashed var(--stroke)}
.ask-act{display:flex;align-items:flex-start;gap:6px;font-size:11.5px;line-height:1.5;color:var(--muted)}
.ask-act .ic{flex:none;width:15px;height:15px;border-radius:50%;display:grid;place-items:center;font-size:10px;font-weight:800;margin-top:1px}
.ask-act.ok .ic{background:var(--ok-soft);color:var(--ok)}
.ask-act.err .ic{background:var(--danger-soft);color:var(--danger)}
.ask-act.err{color:var(--danger)}
.ask-act b{font-weight:700;color:var(--ink)}
.ask-act.err b{color:var(--danger)}
.ask-welcome{align-self:stretch;border:1px dashed var(--stroke);border-radius:16px;padding:12px 14px;font-size:12.5px;color:var(--muted);line-height:1.8}
.ask-welcome b{color:var(--ink)}
.ask-welcome .ask-ctx{margin-top:6px;color:var(--muted-2);font-size:11.5px;border-top:1px dashed var(--line);padding-top:6px}
.ask-chips{display:flex;flex-wrap:wrap;gap:6px;padding:8px 14px 10px;border-top:1px solid var(--line);flex:none}
.ask-chip{font-size:11.5px;padding:5px 10px;border-radius:999px;border:1px solid var(--stroke);background:var(--field-bg);
  color:var(--muted);white-space:nowrap;transition:.18s;cursor:pointer;font-family:inherit}
.ask-chip:hover{color:var(--ink);border-color:var(--brand);background:var(--brand-soft)}
.ask-form{display:flex;align-items:flex-end;gap:8px;padding:0 14px 14px;flex:none}
.ask-form textarea{flex:1;min-height:42px;max-height:132px;resize:none;border-radius:14px;padding:10px 12px;background:var(--field-bg);
  border:1px solid var(--stroke);color:var(--ink);font-size:13px;line-height:1.5;outline:none;transition:border-color .2s,box-shadow .2s}
.ask-form textarea:focus{border-color:var(--brand);box-shadow:var(--ring)}
.ask-form textarea::placeholder{color:var(--muted-2)}
.ask-send-btn{height:42px;padding:0 16px;border:none;border-radius:14px;font-weight:700;font-size:13px;color:#fff;flex:none;
  background:linear-gradient(135deg,var(--brand),var(--brand-2));box-shadow:0 8px 20px -10px rgba(255,45,85,.7);transition:.18s}
.ask-send-btn:disabled{opacity:.5;cursor:not-allowed;box-shadow:none}
.ask-send-btn:hover:not(:disabled){filter:brightness(1.08)}
.ask-typing{display:inline-flex;gap:4px;align-items:center;padding:3px 0}
.ask-typing i{width:5px;height:5px;border-radius:50%;background:var(--muted-2);animation:ask-dot 1.2s infinite}
.ask-typing i:nth-child(2){animation-delay:.15s}
.ask-typing i:nth-child(3){animation-delay:.3s}
@keyframes ask-dot{0%,80%,100%{opacity:.25;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}
</style>
</head>
<body>
<div class="ambient" aria-hidden="true">
  <div class="aurora"></div>
  <div class="scan"></div>
  <div class="rings"><i></i><i></i><i></i></div>
</div>
<div id="spotlight" aria-hidden="true"></div>
<div class="app">
  <aside class="sidebar">
    <div class="brand">
      <div class="logo">__BRAND_LOGO__</div>
      <div class="brand-text"><b>黑虎AI 签单王</b><small>成交副驾 · 工作台</small></div>
    </div>
    <button class="nav-fold" id="rail-fold" data-act="rail-fold" title="收起 / 展开菜单" aria-label="收起或展开菜单">
      <svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg>
      <span id="fold-lb">展开菜单</span>
    </button>
    <button class="nav-btn active" data-act="nav" data-view="overview">
      <svg viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1.6"/><rect x="14" y="3" width="7" height="7" rx="1.6"/><rect x="3" y="14" width="7" height="7" rx="1.6"/><rect x="14" y="14" width="7" height="7" rx="1.6"/></svg>
      <span class="nav-text">作战室</span><span class="count" id="nav-pending" style="display:none">0</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="sessions">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 12l6-4.2"/><path d="M12 3a9 9 0 0 1 9 9"/><circle cx="12" cy="12" r="1.3" fill="currentColor" stroke="none"/></svg>
      <span class="nav-text">客户雷达</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="analysis">
      <svg viewBox="0 0 24 24"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/><circle cx="10" cy="13" r="2"/><path d="M14 18a4 4 0 0 0-8 0"/></svg>
      <span class="nav-text">客户档案</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="imports">
      <svg viewBox="0 0 24 24"><path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg>
      <span class="nav-text">存量导入</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="knowledge">
      <svg viewBox="0 0 24 24"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5z"/><path d="M4 5.5V21"/></svg>
      <span class="nav-text">知识库</span><span class="count" id="nav-knowledge" style="display:none">0</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="objections">
      <svg viewBox="0 0 24 24"><path d="M12 3l8 3v6c0 5-3.5 7.5-8 9-4.5-1.5-8-4-8-9V6z"/><path d="m9 12 2 2 4-4"/></svg>
      <span class="nav-text">异议库</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="roleplay">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.4"/></svg>
      <span class="nav-text">销售陪练</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="agent">
      <svg viewBox="0 0 24 24"><rect x="5" y="8" width="14" height="11" rx="3"/><path d="M12 8V4"/><circle cx="9" cy="13" r="1.1"/><circle cx="15" cy="13" r="1.1"/><path d="M9 17h6"/></svg>
      <span class="nav-text">智能体</span>
    </button>
    <button class="nav-btn" data-act="nav" data-view="settings">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06-2.83 2.83-.06-.06a1.7 1.7 0 0 0-1.88-.34 1.7 1.7 0 0 0-1.03 1.56V21h-4v-.08A1.7 1.7 0 0 0 8.96 19.4a1.7 1.7 0 0 0-1.88.34l-.06.06-2.83-2.83.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-1.56-1.03H3v-4h.08A1.7 1.7 0 0 0 4.6 8.96a1.7 1.7 0 0 0-.34-1.88l-.06-.06 2.83-2.83.06.06A1.7 1.7 0 0 0 8.96 4.6 1.7 1.7 0 0 0 10 3.04V3h4v.08A1.7 1.7 0 0 0 15.04 4.6a1.7 1.7 0 0 0 1.88-.34l.06-.06 2.83 2.83-.06.06A1.7 1.7 0 0 0 19.4 9c.07.3.36.98 1.56 1.03H21v4h-.08A1.7 1.7 0 0 0 19.4 15z"/></svg>
      <span class="nav-text">设置</span>
    </button>
    <div class="nav-sp"></div>
    <div class="side-foot">
      <div class="side-note">数据仅存本机 · data 目录<br>关闭窗口即退出程序</div>
    </div>
  </aside>

  <main class="main">
    <header class="topbar">
      <div>
        <h1 id="view-title">作战室</h1>
        <p id="view-sub">待确认话术、待办任务与近期成交一屏掌握</p>
        <div class="view-tabs" id="view-tabs"></div>
      </div>
      <div class="top-actions">
        <button class="ask-open" data-act="ask-toggle" id="ask-toggle" title="问 AI：一句话让 AI 帮你新增客户、改资料、改消息、分析客户、建任务等">
          <svg viewBox="0 0 24 24"><path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"/></svg>
          <span>问 AI</span>
        </button>
        <span class="status-chip" id="channel-chip" style="display:none" title="">渠道</span>
        <span class="status-chip"><span class="dot" id="conn-dot" title="服务状态"></span><span id="conn-text">服务在线</span></span>
        <button class="icon-btn" data-act="theme" id="theme-toggle" title="切换亮 / 暗主题" aria-label="切换主题">
          <svg class="moon" viewBox="0 0 24 24"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/></svg>
          <svg class="sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
        </button>
      </div>
    </header>
    <div class="content">
      <section class="view active" id="view-overview">
        <div class="kpis" id="kpis"></div>
        <div class="cols">
          <div class="card">
            <div class="card-h"><h3>待人工确认</h3><span class="sub" id="pending-count"></span></div>
            <div class="card-b" id="pending-list"></div>
          </div>
          <div class="card">
            <div class="card-h"><h3>最近客户</h3><span class="sub" id="recent-more">按最近互动排序</span></div>
            <div class="card-b" id="recent-sessions"></div>
          </div>
        </div>
        <div class="cols" style="margin-top:16px">
          <div class="card">
            <div class="card-h"><h3>待办任务</h3><span class="sub" id="task-count"></span></div>
            <div class="card-b" id="task-list"></div>
          </div>
          <div class="card">
            <div class="card-h"><h3>近 30 天成交</h3><span class="sub">赢单 / 流失 / 金额</span></div>
            <div class="card-b" id="outcome-box"></div>
          </div>
        </div>
      </section>

      <section class="view" id="view-sessions">
        <div class="session-layout">
          <div class="card session-list">
            <div class="session-list-head">
              <div class="search">
                <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
                <input id="session-search" placeholder="搜索客户名称 / 阶段">
              </div>
              <div class="filter-row">
                <select id="session-chan" class="mini-select">
                  <option value="">全部渠道</option><option value="wecom">企业微信</option><option value="wechat">个人微信</option>
                </select>
                <select id="session-account" class="mini-select"><option value="">全部账号</option></select>
                <select id="session-src" class="mini-select"><option value="">全部来源</option></select>
              </div>
            </div>
            <div class="session-scroll" id="session-list"></div>
          </div>
          <div class="card chat-panel" id="chat-panel">
            <div class="empty" style="margin:auto">从左侧选择一位客户查看会话</div>
          </div>
        </div>
      </section>

      <section class="view" id="view-imports">
        <div class="card" style="flex:none">
          <div class="card-h">
            <h3>一键导入本机聊天记录</h3>
            <span class="sub" id="extract-platform">支持 Windows / macOS（苹果电脑）与个人微信 / 企业微信，只导入 1v1 单聊</span>
          </div>
          <div class="card-b" id="extract-box"><div class="empty" style="line-height:1.8">尚未检测本机微信 / 企业微信账号。<br>打开软件时会自动检测；检测不到时点右上角「一键检测」重试。</div><div style="text-align:center;margin-bottom:8px"><button class="btn primary sm" data-act="extract-start">一键检测</button></div></div>
        </div>
        <div class="cols">
          <div class="card">
            <div class="card-h"><h3>导入存量客户</h3><span class="sub">文本 / 聊天截图</span></div>
            <div class="card-b">
              <div class="form-grid">
                <div class="field"><label>客户名称</label><input id="imp-name" placeholder="如：张经理 / 王总"></div>
                <div class="field"><label>所属渠道</label>
                  <select id="imp-channel"><option value="wecom">企业微信</option><option value="wechat">个人微信</option></select>
                </div>
                <div class="field full"><label>客户来源</label>
                  <div style="display:flex;gap:8px">
                    <select id="imp-source" style="flex:1"></select>
                    <button class="btn sm" data-act="source-manager">管理来源</button>
                  </div>
                  <span class="hint">如广告投放 / SEO / 转介绍，可在「管理来源」中新增并备注来源特点。</span>
                </div>
                <div class="field full"><label>聊天记录文本</label>
                  <textarea id="imp-text" style="min-height:150px" placeholder="支持格式：&#10;2026-01-01 客户：你们这款多少钱？&#10;2026-01-01 我：您好，具体看数量，方便说下需求吗？"></textarea>
                  <span class="hint">更推荐直接截图微信聊天记录后点「上传截图识别」；提交后先进入待确认队列，核对摘要无误再入库。</span>
                </div>
              </div>
              <div style="display:flex;gap:9px;margin-top:14px;flex-wrap:wrap">
                <button class="btn primary" data-act="import-text">提交文本导入</button>
                <button class="btn" type="button" data-act="import-file">上传截图识别</button>
                <input type="file" id="imp-file" accept="image/*" style="display:none">
                <span class="muted" id="imp-file-name" style="align-self:center;font-size:12px"></span>
              </div>
            </div>
          </div>
          <div class="card">
            <div class="card-h"><h3>待确认导入</h3><span class="sub" id="import-count"></span></div>
            <div class="card-b" id="import-list"></div>
          </div>
        </div>
      </section>

      <section class="view" id="view-knowledge">
        <div class="cols" style="grid-template-columns:1fr 1fr">
          <div class="card">
            <div class="card-h"><h3>我的投喂与沉淀</h3><span class="sub">主动投喂的文本 / 文件 / 链接，沉淀为可复用知识</span></div>
            <div class="card-b">
              <div class="form-grid">
                <div class="field"><label>投喂方式</label>
                  <div class="seg" id="kb-mode">
                    <button type="button" class="seg-btn active" data-act="kb-mode" data-mode="text">文本</button>
                    <button type="button" class="seg-btn" data-act="kb-mode" data-mode="file">文件</button>
                    <button type="button" class="seg-btn" data-act="kb-mode" data-mode="url">链接</button>
                  </div>
                </div>
                <div class="field"><label>主题分类</label><select id="kb-topic"></select></div>
                <div class="field"><label>沉淀到智能体</label><select id="kb-agent"></select></div>
                <div class="field full" id="kb-text-wrap"><label>投喂文本</label>
                  <textarea id="kb-text" style="min-height:120px" placeholder="粘贴销售经验、成交复盘、培训笔记、产品资料等内容"></textarea>
                </div>
                <div class="field full" id="kb-url-wrap" style="display:none"><label>文章链接</label>
                  <input id="kb-url" placeholder="https://… 粘贴公开文章 / 网页链接，自动抓取正文">
                  <span class="hint">仅读取公开可访问页面正文，失败时可改用文本或文件投喂。</span>
                </div>
                <div class="field full" id="kb-file-wrap" style="display:none"><label>上传文件</label>
                  <input type="file" id="kb-file" accept=".txt,.md,.csv,.json,.html,.htm,.pdf,.docx,.xlsx">
                  <span class="hint" id="kb-file-name">支持 txt / md / csv / json / html / pdf / docx / xlsx，最大 20MB。</span>
                </div>
              </div>
              <div style="display:flex;gap:9px;margin-top:12px;align-items:center;flex-wrap:wrap">
                <button class="btn primary" data-act="knowledge-feed">提交投喂</button>
                <label style="display:flex;align-items:center;gap:7px;font-size:12.5px;color:var(--muted);cursor:pointer">
                  <input type="checkbox" id="kb-distill" style="width:auto"> 同时蒸馏为该智能体打法
                </label>
              </div>
              <div class="section-title" style="margin-top:16px">我的投喂记录 <span class="sub" id="kb-feed-count"></span></div>
              <div id="knowledge-feed-list"><div class="empty">还没有投喂内容</div></div>
            </div>
          </div>
          <div class="card">
            <div class="card-h"><h3>AI 自动沉淀与总结</h3><span class="sub">日常演练对话中自动提炼，确认后进入话术库</span></div>
            <div class="card-b">
              <div class="section-title">待确认 <span class="sub" id="knowledge-pending-count"></span></div>
              <div id="knowledge-list"><div class="empty">暂无待确认知识</div></div>
              <div class="section-title" style="margin-top:16px">已沉淀话术与打法</div>
              <div id="knowledge-auto-list"><div class="empty">暂无已沉淀内容</div></div>
            </div>
          </div>
        </div>
      </section>

      <section class="view" id="view-objections">
        <div class="card">
          <div class="card-h"><h3>客户异议库</h3><span class="sub">出现次数 / 成交数 / 成交率 · 附话术库素材</span></div>
          <div class="card-b" id="objection-list"></div>
        </div>
      </section>

      <section class="view" id="view-roleplay">
        <div class="cols">
          <div class="card">
            <div class="card-h"><h3>发起陪练</h3><span class="sub">AI 扮演客户，练完自动评分</span></div>
            <div class="card-b" id="roleplay-setup"></div>
          </div>
          <div class="card">
            <div class="card-h"><h3>对练记录</h3><span class="sub" id="roleplay-status"></span></div>
            <div class="card-b" id="roleplay-log"></div>
          </div>
        </div>
      </section>

      <section class="view" id="view-analysis">
        <div class="card" style="flex:none">
          <div class="card-h"><h3>整体客户分析 · 阶段时间轴</h3><span class="sub" id="analysis-timeline-sub"></span></div>
          <div class="card-b" style="padding-bottom:8px"><div class="stage-timeline" id="analysis-timeline"></div></div>
        </div>
        <div class="cols" style="grid-template-columns:300px 1fr">
          <div class="card">
            <div class="card-h"><h3>客户列表</h3><span class="sub" id="analysis-count"></span></div>
            <div class="card-b">
              <div class="search" style="margin-bottom:8px">
                <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>
                <input id="analysis-search" placeholder="搜索客户名称 / 阶段 / 渠道">
              </div>
              <div class="filter-row" style="margin-bottom:10px">
                <select id="analysis-chan" class="mini-select">
                  <option value="">全部渠道</option><option value="wecom">企业微信</option><option value="wechat">个人微信</option>
                </select>
                <select id="analysis-account" class="mini-select"><option value="">全部账号</option></select>
                <select id="analysis-src" class="mini-select"><option value="">全部来源</option></select>
              </div>
              <div class="analysis-list" id="analysis-list"></div>
            </div>
          </div>
          <div class="card">
            <div class="card-h">
              <h3>客户分析</h3><span class="sub" id="analysis-sub"></span>
              <button class="btn sm" data-act="analysis-refresh">重新分析</button>
            </div>
            <div class="card-b" id="analysis-body"><div class="empty">选择左侧客户开始分析</div></div>
          </div>
        </div>
      </section>

      <section class="view" id="view-agent">
        <div class="card" style="flex:none">
          <div class="card-h">
            <h3>我的智能体</h3><span class="sub">可配置多个智能体，按使用场景自动匹配注入</span>
            <button class="btn sm primary" data-act="agent-new">＋ 新增智能体</button>
          </div>
          <div class="card-b" style="max-height:40vh" id="agent-grid"><div class="empty">加载中…</div></div>
        </div>
        <div class="cols" style="grid-template-columns:1fr 1fr">
          <div class="card">
            <div class="card-h">
              <h3>当前智能体</h3><span class="sub" id="agent-stats"></span>
              <button class="btn sm" data-act="agent-edit">编辑设定</button>
            </div>
            <div class="card-b" id="agent-box"><div class="empty">加载中…</div></div>
          </div>
          <div class="card">
            <div class="card-h"><h3>该智能体的打法库</h3><span class="sub" id="agent-playbook-count"></span></div>
            <div class="card-b" id="agent-feed-box"></div>
          </div>
        </div>
      </section>

      <section class="view" id="view-settings">
        <div class="card">
          <div class="card-h"><h3>运行设置</h3><span class="sub">修改后立即生效并写入 config.json</span></div>
          <div class="card-b" id="settings-box"><div class="empty">加载中…</div></div>
        </div>
      </section>
    </div>
  </main>
</div>
<div id="ask-backdrop" class="ask-backdrop" data-act="ask-close"></div>
<aside id="ask-drawer" class="ask-drawer" aria-label="问 AI 助手">
  <div class="ask-head">
    <span class="ask-badge"><svg viewBox="0 0 24 24"><path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"/></svg></span>
    <div style="min-width:0">
      <div class="ask-title">问 AI</div>
      <div class="ask-sub" id="ask-sub">新增客户、改资料、改消息、分析客户，一句话搞定</div>
    </div>
    <span class="ask-mode" id="ask-mode"></span>
    <button class="ask-clear" data-act="ask-clear" title="清空对话记录">清空</button>
    <button class="ask-icon" data-act="ask-close" title="收起（保留对话）" aria-label="关闭">×</button>
  </div>
  <div class="ask-msgs" id="ask-msgs"></div>
  <div class="ask-chips" id="ask-chips"></div>
  <div class="ask-form">
    <textarea id="ask-input" rows="1" placeholder="例如：新增客户张三，微信渠道，来源抖音；或：把当前客户阶段改为报价谈判，标签加上高意向…"></textarea>
    <button class="ask-send-btn" data-act="ask-send" id="ask-send">发送</button>
  </div>
</aside>
<div id="modal"></div>
<div id="toast"></div>
<script>

const $=(s,r=document)=>r.querySelector(s);
const $$=(s,r=document)=>Array.from(r.querySelectorAll(s));
$$('.nav-btn').forEach(b=>{const t=b.querySelector('.nav-text');if(t)b.dataset.tip=t.textContent;});
const state={stats:{},pending:[],imports:[],knowledge:[],knowledgeFeed:[],knowledgeAuto:[],knowledgePending:[],knowledgeAgents:[],knowledgeTopics:[],customer_sources:[],sessions:[],tasks:[],roleplay:{active:null,scenarios:[]},channels:{},accounts:[],extract:null};
let currentView='overview',curCustomer=null,curSession=null,curPending=null,curPendingVariant='',settingsLoaded=false,curAnalysis=null,curExtract=null;
let askHistory=[],askOpen=false,askBusy=false;

// ---------- 草稿持久化（localStorage，切页 / 刷新 / 关闭软件后保留） ----------
const DRAFT_STORE='hh-drafts-v1';
const DRAFT_SKIP=new Set(['session-search','session-chan','session-src','session-account','analysis-search','analysis-chan','analysis-src','analysis-account','set-assist_enabled']);
let _drafts={};
try{_drafts=JSON.parse(localStorage.getItem(DRAFT_STORE)||'{}')||{};}catch(e){_drafts={};}
function _draftFlush(){try{localStorage.setItem(DRAFT_STORE,JSON.stringify(_drafts));}catch(e){}}
function draftKey(el){
  if(!el||!el.id||el.type==='file'||DRAFT_SKIP.has(el.id))return '';
  if(el.dataset&&el.dataset.draft)return el.dataset.draft;
  const scope=el.closest?el.closest('[data-draft-scope]'):null;
  return scope?(scope.dataset.draftScope+':'+el.id):el.id;
}
function draftGet(key){return key&&Object.prototype.hasOwnProperty.call(_drafts,key)?_drafts[key]:null;}
function draftSet(key,val){
  if(!key)return;
  if(val==null||val===''){
    if(Object.prototype.hasOwnProperty.call(_drafts,key)){delete _drafts[key];_draftFlush();}
    return;
  }
  if(_drafts[key]===val)return;
  _drafts[key]=val;_draftFlush();
}
function draftSaveEl(el){
  const key=draftKey(el);if(!key)return;
  draftSet(key,el.type==='checkbox'?(el.checked?'1':'0'):el.value);
}
function draftClear(key){draftSet(key,'');}
function draftClearEl(el){const key=draftKey(el);if(key)draftSet(key,'');}
function clearWhere(test){
  let changed=false;
  for(const k in _drafts){if(test(k)){delete _drafts[k];changed=true;}}
  if(changed)_draftFlush();
}
function clearScope(scope){
  const pre=scope+':';
  clearWhere(k=>k===scope||k.indexOf(pre)===0);
}
function draftRestoreEl(el){
  const key=draftKey(el);if(!key)return false;
  const val=draftGet(key);if(val==null)return false;
  if(el.type==='checkbox'){el.checked=val==='1';return true;}
  if(el.tagName==='SELECT'){
    // 下拉选项可能异步填充，选项到位前先不应用
    if(!Array.from(el.options||[]).some(o=>o.value===val))return false;
    el.value=val;return true;
  }
  el.value=val;
  if(el.id==='ask-input'){el.style.height='auto';el.style.height=Math.min(el.scrollHeight,132)+'px';}
  return true;
}
function draftRestore(root){
  if(!root||!root.querySelectorAll)return;
  const els=[];
  if(root.matches&&root.matches('input,textarea,select'))els.push(root);
  root.querySelectorAll('input,textarea,select').forEach(el=>els.push(el));
  els.forEach(el=>{if(el.type!=='file')draftRestoreEl(el);});
}
function clearCustomerDrafts(cid){
  const tags=['note:','composer:','session-edit:','won:','lost:','logcall:'];
  clearWhere(k=>tags.some(t=>k===t+cid||k.indexOf(t+cid+':')===0));
}
function sourceList(){return Array.isArray(state.customer_sources)?state.customer_sources:[];}
function sourceOptions(sel){
  return '<option value="">未指定</option>'+sourceList().map(s=>{
    const name=String(s&&s.name||'');
    const note=String(s&&s.note||'');
    const label=note?(name+' · '+note):name;
    return '<option value="'+esc(name)+'"'+(String(sel||'')===name?' selected':'')+' title="'+esc(note)+'">'+esc(label)+'</option>';
  }).join('');
}
function renderImportSources(){
  const sel=$('#imp-source');if(!sel)return;
  const cur=sel.value;sel.innerHTML=sourceOptions(cur);if(cur)sel.value=cur;
}
function sourceRow(name,note,old){
  return '<div class="src-row" data-old="'+esc(old||'')+'">'+
    '<div class="field"><label>来源名称</label><input class="src-name" value="'+esc(name||'')+'" placeholder="如：广告投放 / SEO / 转介绍"></div>'+
    '<div class="field"><label>特点备注</label><input class="src-note" value="'+esc(note||'')+'" placeholder="特点说明，便于其他场景参考"></div>'+
    '<button class="btn sm danger" data-act="source-del-row" style="align-self:flex-end">删除</button></div>';
}
function openSourceManager(){
  let rowsData=sourceList().map(s=>({old:s.name,name:s.name,note:s.note}));
  const saved=draftGet('srcmgr');
  if(saved){try{const arr=JSON.parse(saved);if(Array.isArray(arr))rowsData=arr;}catch(e){}}
  const rows=rowsData.map(r=>sourceRow(r.name,r.note,r.old)).join('');
  const body='<div class="hint" style="margin-bottom:10px;color:var(--muted);font-size:12px;line-height:1.6">新增或调整客户来源，并备注其特点（如「广告投放：获客成本高但意向明确」），智能体与其他场景会参考这些说明。</div>'+
    '<div id="src-rows">'+(rows||'')+'</div>'+
    '<button class="btn sm" data-act="source-add-row">＋ 新增来源</button>';
  openModal('客户来源管理',body,'<button class="btn" data-act="close-modal">关闭</button><button class="btn primary" data-act="source-save-all">保存全部</button>','srcmgr');
}
function saveSourceDraft(){
  if(!$('#src-rows'))return;
  const arr=$$('#src-rows .src-row').map(row=>({
    old:(row.dataset.old||'').trim(),
    name:row.querySelector('.src-name')?.value||'',
    note:row.querySelector('.src-note')?.value||''
  }));
  draftSet('srcmgr',arr.length?JSON.stringify(arr):'');
}

const VIEW_META={
  overview:['作战室','待确认话术、待办任务与近期成交一屏掌握'],
  sessions:['客户雷达','会话追踪、话术辅助与成交登记'],
  analysis:['客户档案','逐客户画像与结论，可补充信息实时修订'],
  imports:['存量导入','一键导入本机 1v1 聊天记录，或粘贴文本 / 上传截图后确认入库'],
  knowledge:['知识库','主动投喂文件/链接，AI 对话自动沉淀话术与打法'],
  objections:['异议库','按出现频次与成交率排列，附可用话术素材'],
  roleplay:['销售陪练','AI 扮演客户，练完自动评分'],
  agent:['智能体','配置多个智能体与使用场景，按会话自动匹配注入'],
  settings:['设置','模型、渠道、业务画像与提醒配置']
};
// 同一导航项下的子页面：顶部以标签切换，侧边栏只保留一级入口
const GROUP_TABS={};
function groupOf(view){for(const g in GROUP_TABS){if(GROUP_TABS[g].some(t=>t[0]===view))return g;}return view;}
let _sessionSeq=0,_connDown=false;

function esc(v){return String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function fmt(t){if(!t)return '';const d=new Date(String(t).replace(' ','T'));if(isNaN(d))return esc(t);return d.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});}
function chLabel(c){return c==='wecom'?'企业微信':c==='wechat'?'个人微信':(c||'未知渠道');}
function acctBadge(a){return a?'<span class="badge b-account" title="所属账号：'+esc(a)+'">账号 '+esc(a)+'</span>':'';}
function chatDate(t){if(!t)return null;const d=new Date(String(t).replace(' ','T'));return isNaN(d)?null:d;}
function sameDay(a,b){return a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();}
function clock(d){return d.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'});}
function chatStamp(d){
  const now=new Date();
  const diff=Math.round((new Date(now.getFullYear(),now.getMonth(),now.getDate())-new Date(d.getFullYear(),d.getMonth(),d.getDate()))/86400000);
  const hm=clock(d);
  if(diff===0)return '今天 '+hm;
  if(diff===1)return '昨天 '+hm;
  if(diff===2)return '前天 '+hm;
  if(diff>2&&diff<7)return '星期'+'日一二三四五六'[d.getDay()]+' '+hm;
  const ymd=d.getFullYear()===now.getFullYear()?'':(d.getFullYear()+'年');
  return ymd+(d.getMonth()+1)+'月'+d.getDate()+'日 '+hm;
}
function chClass(c){return c==='wecom'?'b-wecom':c==='wechat'?'b-wechat':'b-gray';}
function tempClass(t){t=Number(t)||0;return t>=70?'hot':t>=40?'warm':'cold';}
function modeLabel(m){return ({nurture:'培育',sales:'推进',closing:'临门一脚',recovery:'唤醒',dead:'已停止',won:'已成交（售后/复购）'})[m]||(m||'—');}
function initials(name){name=String(name||'?').trim();return esc(name.slice(0,1).toUpperCase());}
function avatarColor(name){const PAL=['#6366f1','#0ea5e9','#10b981','#f59e0b','#ef4444','#8b5cf6','#14b8a6'];let h=0;for(const c of String(name||''))h=(h*31+c.charCodeAt(0))%997;return PAL[h%PAL.length];}
function toast(msg,kind){const d=document.createElement('div');d.className='toast '+(kind||'');d.textContent=msg;$('#toast').appendChild(d);setTimeout(()=>{d.style.opacity='0';d.style.transition='.25s';setTimeout(()=>d.remove(),260);},2600);}
async function api(path,body){
  const opt=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};
  const res=await fetch(path,opt);
  let data={};try{data=await res.json();}catch(e){}
  if(!res.ok){const err=new Error(data.error||('请求失败 HTTP '+res.status));err.code=data.code||'';err.payload=data;throw err;}
  return data;
}
// 复制到剪贴板：http 非安全上下文下 navigator.clipboard 可能不可用，回退 execCommand
function copyText(t){
  const txt=String(t==null?'':t);
  if(!txt)return Promise.resolve(false);
  if(navigator.clipboard&&navigator.clipboard.writeText){
    return navigator.clipboard.writeText(txt).then(()=>true).catch(()=>fallbackCopy(txt));
  }
  return Promise.resolve(fallbackCopy(txt));
}
function fallbackCopy(txt){
  try{
    const ta=document.createElement('textarea');
    ta.value=txt;ta.setAttribute('readonly','');
    ta.style.position='fixed';ta.style.top='-999px';ta.style.opacity='0';
    document.body.appendChild(ta);ta.select();ta.setSelectionRange(0,txt.length);
    const ok=document.execCommand('copy');ta.remove();return !!ok;
  }catch(e){return false;}
}
function pendingById(id){return (state.pending||[]).find(x=>String(x.id)===String(id));}

function openModal(title,body,footer,scope){
  const m=$('#modal');
  m.innerHTML='<div class="modal-mask"></div><div class="modal"><header><h3>'+esc(title)+'</h3><button data-act="close-modal">&times;</button></header><div class="modal-body">'+body+'</div><footer>'+(footer||'')+'</footer></div>';
  const box=m.querySelector('.modal');if(box&&scope)box.dataset.draftScope=scope;
  m.classList.add('show');
  m.querySelector('.modal-mask').onclick=closeModal;
}
function closeModal(){
  const m=$('#modal'),box=m.querySelector('.modal');
  if(box&&box.dataset.draftScope)clearScope(box.dataset.draftScope);
  m.classList.remove('show');m.innerHTML='';
}

// ---------- 问 AI 抽屉 ----------
const ASK_QUICK=[
  '新增客户：张三，微信渠道，来源抖音，标签高意向',
  '把当前客户阶段改为报价谈判，温度改为 80，标签加上高意向',
  '把当前客户备注改为已寄样，下周跟进',
  '针对当前客户重新分析，补充新信息：预算 3 万，下周三前要定',
  '帮当前客户生成一通电话话术',
  '帮我总结每个客户所处的阶段和下一步建议'
];
const ASK_ACT_LABELS={create_customer:'新增客户',update_customer:'更新客户资料',edit_message:'修改消息',add_message:'添加消息',
  add_note:'添加备注',update_note:'修改备注',delete_note:'删除备注',analyze_customer:'客户分析',add_task:'新增任务',
  complete_task:'完成任务',mark_won:'标记成交',mark_lost:'标记战败',takeover:'人工接管',recapture_customer:'重新采集',
  log_call:'记录通话',send_text:'记录已发送',call_script:'电话话术'};
function askCtxLabel(){
  if(curCustomer&&curSession){
    const n=curSession.display_name||curSession.customer_name||('#'+curCustomer);
    return '当前客户：'+n+'（AI 会自动带上该客户的会话、备注与分析上下文）';
  }
  if(curCustomer)return '当前客户 #'+curCustomer+'（AI 会带上该客户的上下文）';
  return '未选中客户：可在「客户会话」点开某位客户后再问，或直接说客户名；也可以让我新增客户。';
}
function askModeRender(llm){
  const m=$('#ask-mode');if(!m)return;
  llm=llm||{};
  let cls='local',txt='本地规则',tip='未接入真实大模型，按本地规则执行';
  if(llm.fallback){cls='local';txt='AI 不可用 · 本地处理';tip='AI 暂不可用：'+(llm.fallback_reason||'调用失败')+'，已用本地规则完成';}
  else if(!llm.fake&&llm.provider){cls='live';txt='AI · '+llm.provider;tip='已接入大模型：'+llm.provider;}
  else if(llm.fake){txt='演示模式 · 本地规则';}
  m.className='ask-mode '+cls;m.textContent=txt;m.title=tip;
}
function askRenderChips(){
  const box=$('#ask-chips');if(!box)return;
  box.innerHTML=ASK_QUICK.map((q,i)=>'<button class="ask-chip" data-act="ask-quick" data-i="'+i+'">'+esc(q.length>24?q.slice(0,23)+'…':q)+'</button>').join('');
}
function askAssistantHtml(m){
  let h='<div class="ask-msg assistant"><div class="ask-reply">'+esc(m.content||'').replace(/\n/g,'<br>')+'</div>';
  const acts=m.actions||[];
  if(acts.length){
    h+='<div class="ask-actions">'+acts.map(a=>{
      const ok=!!a.ok;
      const label=ASK_ACT_LABELS[a.type]||a.label||a.type||'动作';
      const text=ok?(a.message||'已完成'):(a.error||'失败');
      return '<div class="ask-act '+(ok?'ok':'err')+'"><span class="ic">'+(ok?'✓':'!')+'</span><span><b>'+esc(label)+'</b> · '+esc(text)+'</span></div>';
    }).join('')+'</div>';
  }
  return h+'</div>';
}
function askRenderHistory(pending){
  const box=$('#ask-msgs');if(!box)return;
  if(!askHistory.length&&!pending){
    box.innerHTML='<div class="ask-welcome">我可以直接帮你操作工作台：<br>· <b>新增客户</b>（渠道、来源、阶段、标签、温度）<br>· <b>改客户资料</b>（标签、阶段、备注等）<br>· <b>改历史消息</b>（修正识别错误的某条会话）<br>· <b>分析客户</b>（补充新信息并落库刷新分析）<br>· 任务、成交 / 战败、重新采集、电话话术、记录已发送消息等<div class="ask-ctx">'+esc(askCtxLabel())+'</div></div>';
    return;
  }
  const parts=[];
  askHistory.forEach(m=>{
    if(m.role==='user')parts.push('<div class="ask-msg user">'+esc(m.content)+'</div>');
    else parts.push(askAssistantHtml(m));
  });
  if(pending)parts.push('<div class="ask-msg assistant"><div class="ask-typing"><i></i><i></i><i></i></div></div>');
  box.innerHTML=parts.join('');
  box.scrollTop=box.scrollHeight;
}
function openAsk(){
  askOpen=true;
  const d=$('#ask-drawer'),b=$('#ask-backdrop');
  if(b)b.classList.add('open');
  if(d)d.classList.add('open');
  const chips=$('#ask-chips');
  if(chips&&!chips.dataset.ready){askRenderChips();chips.dataset.ready='1';}
  askRenderHistory(false);
  setTimeout(()=>{const i=$('#ask-input');if(i)i.focus();},280);
}
function closeAsk(){
  askOpen=false;
  const d=$('#ask-drawer'),b=$('#ask-backdrop');
  if(b)b.classList.remove('open');
  if(d)d.classList.remove('open');
}
function toggleAsk(){askOpen?closeAsk():openAsk();}
function clearAsk(){
  if(askBusy){toast('AI 正在处理，请稍候再清空','err');return;}
  askHistory=[];
  const i=$('#ask-input');if(i){i.value='';i.style.height='';draftClearEl(i);}
  askRenderHistory(false);
}
async function askSend(text){
  const input=$('#ask-input');
  const msg=String(text!=null?text:(input?input.value:'')).trim();
  if(!msg){if(input)input.focus();toast('请输入你想让 AI 做的事','err');return;}
  if(askBusy)return;
  if(!askOpen)openAsk();
  askBusy=true;
  const btn=$('#ask-send');if(btn)btn.disabled=true;
  const history=askHistory.slice(-12);
  askHistory.push({role:'user',content:msg});
  if(input){input.value='';input.style.height='';draftClearEl(input);}
  askRenderHistory(true);
  try{
    const r=await api('/api/ask',{
      message:msg,
      history:history,
      customer_id:curCustomer||0,
      channel:(curSession&&(curSession.channel||(curSession.data||{}).last_channel))||'wecom'
    });
    askModeRender(r.llm);
    askHistory.push({role:'assistant',content:r.reply||'',actions:r.actions||[]});
    if(r.ok===false)toast(r.error||r.reply||'操作未完成','err');
    askRenderHistory(false);
    if(r.changed){
      await loadState();
      const cid=Number(r.customer_id||0);
      if(cid){
        curCustomer=cid;
        if(currentView==='sessions'&&$('#chat-panel'))await openSession(cid);
        if(currentView==='analysis'){
          if(curAnalysis===cid||!curAnalysis){curAnalysis=cid;await loadAnalysis();}
        }
      }
    }
  }catch(e){
    toast(e.message||'AI 请求失败','err');
    askHistory.push({role:'assistant',content:'请求失败：'+(e.message||'未知错误'),actions:[]});
    askRenderHistory(false);
  }finally{
    askBusy=false;
    if(btn)btn.disabled=false;
    if(input)input.focus();
  }
}

async function loadState(){
  try{
    const s=await api('/api/state');
    Object.assign(state,s);
    if(_connDown){_connDown=false;toast('服务已恢复');}
    $('#conn-dot').classList.remove('off');
    $('#conn-text').textContent='服务在线';
    renderStatusChips();
    const np=state.stats.pending||0;
    const nb=$('#nav-pending');nb.textContent=np;nb.style.display=np>0?'':'none';
    const nk=$('#nav-knowledge'),nkc=(state.knowledge||[]).length;
    nk.textContent=nkc;nk.style.display=nkc>0?'':'none';
    renderOverview();refreshSourceFilters();refreshAccountFilters();renderSessionsList();renderImports();renderImportSources();renderKnowledge();renderRoleplay();
    if(currentView==='analysis')renderAnalysisList();
    if(currentView==='imports'&&state.extract&&!extractBusy)renderExtractPanel();
    if(currentView==='knowledge')loadKnowledge();
  }catch(e){
    $('#conn-dot').classList.add('off');
    $('#conn-text').textContent='连接中断';
    if(!_connDown){_connDown=true;toast('无法连接服务，恢复后自动重连：'+e.message,'err');}
  }
}

function renderStatusChips(){
  const chip=$('#channel-chip'),health=state.channel_health||{},names=Object.keys(health);
  if(!names.length){chip.style.display='none';return;}
  const ok=names.filter(n=>health[n].healthy).length;
  chip.style.display='';
  chip.className='status-chip '+(ok===names.length?'ok':'bad');
  chip.textContent='渠道 '+ok+'/'+names.length+' 在线';
  chip.title=names.map(n=>chLabel(n)+'：'+(health[n].detail||health[n].backend||'')).join('\n');
}

function switchView(view){
  currentView=view;
  const group=groupOf(view);
  $$('.nav-btn').forEach(b=>b.classList.toggle('active',b.dataset.view===group));
  $$('.view').forEach(v=>v.classList.toggle('active',v.id==='view-'+view));
  const meta=VIEW_META[view]||['',''];
  $('#view-title').textContent=meta[0];
  $('#view-sub').textContent=meta[1];
  const tabs=GROUP_TABS[group]||[[view,meta[0]]];
  $('#view-tabs').innerHTML=tabs.length>1?tabs.map(t=>'<button class="vtab '+(t[0]===view?'active':'')+'" data-act="nav" data-view="'+t[0]+'">'+t[1]+'</button>').join(''):'';
  if(view==='settings'&&!settingsLoaded)loadSettings();
  if(view==='sessions'&&!curCustomer&&state.sessions.length)openSession(state.sessions[0].customer_id);
  if(view==='analysis'){renderAnalysisList();loadAnalysis();}
  if(view==='knowledge')loadKnowledge();
  if(view==='agent')loadAgent();
  if(view==='objections')loadObjections();
  if(view==='imports'&&!state.extract)loadExtractInfo();
}

// 待确认卡片里的客户消息：聚合批次内每条一行，最多展示最近 4 条，超出部分给出条数提示
function pendingMsgLines(raw){
  const msgs=String(raw||'').split(/\n+/).map(s=>s.trim()).filter(Boolean);
  if(!msgs.length)return '（无客户消息）';
  const shown=msgs.slice(-4);
  return (msgs.length>shown.length?'<div class="msg-line more">更早 '+(msgs.length-shown.length)+' 条已略，点「查看」看全部</div>':'')+
    shown.map(m=>'<div class="msg-line">'+esc(m)+'</div>').join('');
}

function renderOverview(){
  const st=state.stats||{},usage=st.usage_today||{},out=st.outcome||{};
  const today=state.today||{},edit=st.edit||{};
  const kpis=[
    ['待人工确认',(st.pending||0),'项','amber'],
    ['今日待办',(today.task_total||0),'项',''],
    ['逾期未完成',(today.overdue||0),'项',(today.overdue?'amber':'')],
    ['客户总数',(st.sessions||0),'位',''],
    ['今日 Token',(usage.tokens||0),'','green'],
    ['近30天成交额','¥'+(out.revenue||0),'','green'],
    ['近30天赢单率',(out.win_rate||0),'%',''],
    ['AI 采纳率',(edit.adoption_rate||0),'%','green']
  ];
  $('#kpis').innerHTML=kpis.map(k=>'<div class="kpi '+k[3]+'"><div class="lab">'+k[0]+'</div><div class="val">'+k[1]+(k[2]?'<small>'+k[2]+'</small>':'')+'</div></div>').join('');
  const p=state.pending||[];
  $('#pending-count').textContent=p.length?p.length+' 条待处理':'全部已处理';
  // 待确认是用户每天最主要的动作，列表全部展示，不再截断
  $('#pending-list').innerHTML=p.length?p.map(x=>{
    return '<div class="row-item pending-row"><div class="pending-head"><div class="avatar" style="background:'+avatarColor(x.customer_name)+'">'+initials(x.customer_name)+'</div>'+
      '<div class="row-main"><div class="t">'+esc(x.customer_name||('客户 #'+x.customer_id))+'<span class="badge '+chClass(x.channel)+'">'+chLabel(x.channel)+'</span>'+acctBadge(x.account)+(x.priority==='high'||x.priority==='🚩'?'<span class="badge b-danger">高优先</span>':'')+'</div></div>'+
      '<div class="row-actions"><button class="btn sm" data-act="open-pending" data-id="'+x.id+'">查看</button><button class="btn sm" data-act="copy-pending" data-id="'+x.id+'">复制话术</button><button class="btn sm ok" data-act="pending-sent" data-id="'+x.id+'">已发送</button></div></div>'+
      '<div class="row-main pending-body"><div class="d msg-lines">'+pendingMsgLines(x.customer_message)+'</div>'+
      '<div class="suggest"><b>AI 建议</b>'+esc(x.ai_reply||'—')+'</div></div></div>';
  }).join(''):'<div class="empty">暂无待确认消息</div>';
  const total=state.session_total||state.sessions.length;
  const ss=(state.sessions||[]).slice(0,6);
  $('#recent-more').textContent=(total>ss.length?'共 '+total+' 位，':'')+'按最近互动排序 · 在「客户」中搜索全部';
  $('#recent-sessions').innerHTML=ss.length?ss.map(s=>{
    return '<button class="session-row" data-act="open-session" data-id="'+s.customer_id+'">'+
      '<span class="avatar" style="background:'+avatarColor(s.display_name)+'">'+initials(s.display_name)+'</span>'+
      '<span class="s-main"><span class="s-line"><b>'+esc(s.display_name||('客户 #'+s.customer_id))+'</b><span class="badge '+chClass(s.channel)+'">'+chLabel(s.channel)+'</span>'+acctBadge(s.account)+'</span>'+
      '<span class="s-sub">'+esc(s.stage||'未标注')+' · '+esc(s.last_message||'暂无消息')+'</span></span>'+
      '<span class="temp '+tempClass(s.temperature)+'">'+s.temperature+'°</span></button>';
  }).join(''):'<div class="empty">还没有客户会话</div>';
  const tasks=(today.tasks&&today.tasks.length)?today.tasks:(state.tasks||[]);
  $('#task-count').textContent=tasks.length?('今日 '+tasks.length+' 项'+((today.overdue||0)?(' · 逾期 '+(today.overdue||0)+' 项'):'')):'今日暂无待办';
  const TASK_KIND={first_touch:'首谈',followup:'跟进',objection:'异议',close:'临门一脚',callback:'回访',cold_start:'冷启动','tier:high':'高意向巡检','tier:mid':'中意向巡检'};
  $('#task-list').innerHTML=tasks.length?tasks.map(t=>{
    return '<div class="row-item"><div class="row-main"><div class="t">'+esc(t.title||'跟进任务')+'<span class="pill">'+(TASK_KIND[t.kind]||esc(t.kind)||'任务')+'</span>'+(t.overdue?'<span class="badge b-danger">逾期</span>':'')+'</div>'+
      '<div class="d">截止 '+esc(fmt(t.due_at)||'未设置')+(t.customer_id?(' · 客户 '+esc(t.customer_name||('#'+t.customer_id))+acctBadge(t.account)):'')+'</div></div><div class="row-actions"><button class="btn sm" data-act="open-session" data-id="'+t.customer_id+'">查看客户</button><button class="btn sm ok" data-act="task-done" data-id="'+t.id+'">完成</button></div></div>';
  }).join(''):'<div class="empty">今日暂无待办任务</div>';
  const funnel=st.funnel||[];
  const fmax=Math.max.apply(null,funnel.map(f=>f.total||0).concat([1]));
  const funnelHtml=funnel.length?('<div class="outcome-foot" style="margin-top:12px">成交漏斗 · 阶段 / 客户数 / 成交率</div>'+
    funnel.map(f=>{
      const pct=Math.max(6,Math.round((f.total||0)/fmax*100));
      return '<div style="display:flex;align-items:center;gap:8px;margin:4px 0"><span style="width:92px;font-size:12px;color:var(--muted)">'+esc(f.stage)+'</span>'+
        '<span style="flex:1;height:8px;border-radius:4px;background:var(--brand-soft);overflow:hidden"><span style="display:block;width:'+pct+'%;height:100%;background:var(--brand)"></span></span>'+
        '<span style="font-size:12px;color:var(--muted)">'+f.total+' 位 · 成交 '+f.won+' · '+(f.rate||0)+'%</span></div>';
    }).join('')):'';
  $('#outcome-box').innerHTML='<div class="outcome-grid">'+
    '<div class="outcome-item"><span class="olab">赢单</span><span class="oval">'+(out.won||0)+'</span></div>'+
    '<div class="outcome-item"><span class="olab">流失</span><span class="oval">'+(out.lost||0)+'</span></div>'+
    '<div class="outcome-item hi"><span class="olab">成交额</span><span class="oval">¥'+(out.revenue||0)+'</span></div>'+
    '<div class="outcome-item"><span class="olab">赢单率</span><span class="oval">'+(out.win_rate||0)+'%</span></div></div>'+
    '<div class="outcome-foot">异议 TOP：'+((state.stats.objections||[]).slice(0,3).map(o=>esc(o.objection||o.tag||'')).filter(Boolean).join('、')||'暂无数据')+'</div>'+funnelHtml;
}

// 列表筛选：渠道下拉为静态项，来源下拉按「来源管理 + 现有客户来源」合并去重后填充
function refreshSourceFilters(){
  const names=[...new Set([
    ...((state.customer_sources||[]).map(s=>String((s&&s.name)||s||'').trim())),
    ...((state.sessions||[]).map(s=>String(s.customer_source||'').trim()))
  ].filter(Boolean))];
  ['#session-src','#analysis-src'].forEach(sel=>{
    const el=$(sel);if(!el)return;
    const cur=el.value;
    el.innerHTML='<option value="">全部来源</option>'+
      names.map(n=>'<option value="'+esc(n)+'"'+(cur===n?' selected':'')+'>'+esc(n)+'</option>').join('');
    el.value=cur&&names.includes(cur)?cur:'';
  });
}
function listFilterValues(prefix){
  const chan=($('#'+prefix+'-chan')||{}).value||'';
  const src=($('#'+prefix+'-src')||{}).value||'';
  const account=($('#'+prefix+'-account')||{}).value||'';
  return {chan,src,account};
}
function refreshAccountFilters(){
  const names=[...new Set([...((state.accounts||[]).map(String)),...((state.sessions||[]).map(s=>String(s.account||'').trim()))].filter(Boolean))].sort();
  ['#session-account','#analysis-account'].forEach(sel=>{
    const el=$(sel);if(!el)return;
    const cur=el.value;
    el.innerHTML='<option value="">全部账号</option>'+names.map(n=>'<option value="'+esc(n)+'"'+(cur===n?' selected':'')+'>'+esc(n)+'</option>').join('');
    el.value=cur&&names.includes(cur)?cur:'';
  });
}

function renderSessionsList(){
  const kw=($('#session-search').value||'').trim().toLowerCase();
  const {chan,src,account}=listFilterValues('session');
  // 状态接口只带前 50 位客户；有关键字时用服务端全量搜索的结果
  const source=kw?(state.session_hits||[]):(state.sessions||[]);
  const list=source.filter(s=>
    (!chan||(s.channel||'')===chan)&&
    (!src||(s.customer_source||'')===src)&&
    (!account||(s.account||'')===account)&&
    (!kw||((s.display_name||'')+' '+(s.stage||'')+' '+(s.customer_key||'')+' '+(s.account||'')).toLowerCase().includes(kw)));
  $('#session-list').innerHTML=list.length?list.map(s=>{
    return '<button class="session-row '+(curCustomer===s.customer_id?'active':'')+'" data-act="open-session" data-id="'+s.customer_id+'">'+
      '<span class="avatar" style="background:'+avatarColor(s.display_name)+'">'+initials(s.display_name)+'</span>'+
      '<span class="s-main"><span class="s-line"><b>'+esc(s.display_name||('客户 #'+s.customer_id))+'</b><span class="badge '+chClass(s.channel)+'">'+chLabel(s.channel)+'</span>'+acctBadge(s.account)+'</span>'+
      '<span class="s-sub">'+esc(s.stage||'未标注')+' · '+esc(s.last_message||'暂无消息')+'</span></span>'+
      '<span class="temp '+tempClass(s.temperature)+'">'+s.temperature+'°</span></button>';
  }).join(''):'<div class="empty">'+((kw||chan||src||account)?'没有匹配的客户（试试调整搜索或筛选）':'没有匹配的客户')+'</div>';
}
let _searchTimer=0;
function scheduleSessionSearch(){
  clearTimeout(_searchTimer);
  _searchTimer=setTimeout(async()=>{
    const kw=($('#session-search').value||'').trim();
    if(!kw){state.session_hits=[];renderSessionsList();return;}
    try{
      const r=await api('/api/sessions?q='+encodeURIComponent(kw));
      state.session_hits=r.sessions||[];
    }catch(e){state.session_hits=[];}
    renderSessionsList();
  },250);
}
async function openSession(id){
  const seq=++_sessionSeq;
  curCustomer=Number(id);renderSessionsList();
  const panel=$('#chat-panel');
  panel.innerHTML='<div class="empty" style="margin:auto">加载会话…</div>';
  try{
    const d=await api('/api/session/'+id);
    if(seq!==_sessionSeq)return;
    curSession=d.session;
    renderChat(d);
  }catch(e){if(seq===_sessionSeq)panel.innerHTML='<div class="empty" style="margin:auto">'+esc(e.message)+'</div>';}
}

function renderChat(d){
  const s=d.session,msgs=d.messages||[],tasks=d.tasks||[];
  const panel=$('#chat-panel');
  // 接管、标记成交等操作会整页重绘，先留住用户正在编辑的内容和阅读位置
  const oldText=$('#composer')?$('#composer').value:'';
  const oldBody=$('#chat-body');
  const oldScroll=oldBody?(oldBody.scrollHeight-oldBody.scrollTop):null;
  const sameCustomer=panel.dataset.customer===String(s.customer_id);
  panel.dataset.customer=String(s.customer_id);
  const head='<div class="chat-head"><div class="chat-title"><span class="avatar" style="background:'+avatarColor(s.display_name)+'">'+initials(s.display_name)+'</span>'+
    '<div><h3>'+esc(s.display_name||('客户 #'+s.customer_id))+'</h3><div class="meta">'+
    '<span class="badge '+chClass(s.channel)+'">'+chLabel(s.channel)+'</span> '+acctBadge(s.account)+' '+
    (s.customer_source?'<span class="src-badge" title="客户来源"><i></i>'+esc(s.customer_source)+'</span> ':'')+
    '<span class="pill">'+esc(s.stage||'未标注')+'</span> '+
    '<span class="temp '+tempClass(s.temperature)+'">'+s.temperature+'°</span> '+(s.won?'<span class="badge b-wechat">已成交</span>':'')+(s.lost?'<span class="badge b-danger">已流失</span>':'')+
    '</div></div></div><div class="chat-actions">'+
    '<button class="btn sm" data-act="session-recapture">重新采集</button>'+
    '<button class="btn sm" data-act="session-edit">编辑资料</button>'+
    '<button class="btn sm" data-act="session-opening">生成开场白</button>'+
    '<button class="btn sm" data-act="session-call">电话逐字稿</button>'+
    '<button class="btn sm" data-act="session-quote">报价助手</button>'+
    '<button class="btn sm" data-act="open-analysis">客户分析</button>'+
    (!s.won?'<button class="btn sm ok" data-act="session-won">标记成交</button>':'')+
    (!s.lost?'<button class="btn sm danger" data-act="session-lost">标记流失</button>':'')+
    '</div></div>';
  // 仿微信：左右分侧带头像和发送人，间隔超过 5 分钟或跨天时插入居中时间条
  let lastAt=null;
  const body=msgs.length?msgs.map(m=>{
    const dir=m.direction||'inbound';
    const at=chatDate(m.occurred_at||m.created_at);
    const ops='<span class="msg-ops"><button type="button" data-act="msg-edit" data-id="'+m.id+'" data-body="'+esc(m.body||'')+'">编辑</button><button type="button" data-act="msg-delete" data-id="'+m.id+'" data-body="'+esc(m.body||'')+'">删除</button></span>';
    let stamp='';
    if(at&&(!lastAt||!sameDay(lastAt,at)||at-lastAt>5*60000))stamp='<div class="chat-time"><span>'+chatStamp(at)+'</span></div>';
    if(at)lastAt=at;
    if(dir==='call'||dir==='system'||m.msg_type==='call'){
      return stamp+'<div class="msg-sys-row"><span class="msg-sys">'+esc(m.msg_type==='call'?'电话：':'')+esc(m.body||'')+'</span>'+ops+'</div>';
    }
    const out=dir==='outbound';
    const name=out?(m.sender||'我'):(m.sender||s.display_name||'客户');
    return stamp+'<div class="msg '+(out?'outbound':'inbound')+'">'+
      '<span class="msg-avatar" style="background:'+avatarColor(name)+'">'+initials(name)+'</span>'+
      '<div class="msg-col"><div class="msg-sender">'+esc(name)+'</div>'+
      '<div class="bubble">'+esc(m.body||'')+'</div>'+
      (at?'<div class="msg-time">'+clock(at)+'</div>':'')+ops+'</div></div>';
  }).join(''):'<div class="empty">暂无对话记录，可在「存量导入」上传微信聊天截图或粘贴记录，也可在悬浮窗前台采集会话</div>';
  let taskHtml='';
  if(tasks.length){taskHtml='<div class="chat-task"><div style="flex:1">'+tasks.map(t=>'<div style="display:flex;align-items:center;gap:8px"><span style="flex:1">'+esc(t.title)+'</span><button class="btn sm" data-act="task-done" data-id="'+t.id+'">完成</button></div>').join('')+'</div></div>';}
  const composer='<div class="composer"><textarea id="composer" data-draft="composer:'+esc(s.customer_id)+'" placeholder="写下你准备发给客户的内容…"></textarea><div class="composer-bar"><span class="tip">本程序不代发：先复制到剪贴板，请手动粘贴到聊天窗口后再记录</span><button class="btn" data-act="composer-copy">复制内容</button><button class="btn primary" data-act="session-send">记录为已发送</button></div></div>';
  panel.innerHTML=head+'<div class="chat-body" id="chat-body">'+taskHtml+body+'</div>'+composer;
  if(sameCustomer&&oldText)$('#composer').value=oldText;
  const cb=$('#chat-body');
  if(sameCustomer&&oldScroll!=null&&oldScroll>80)cb.scrollTop=cb.scrollHeight-oldScroll;else cb.scrollTop=cb.scrollHeight;
}

async function doImportText(btn){
  const name=v('imp-name').trim()||'导入客户';const text=v('imp-text').trim();
  if(!text){toast('请粘贴聊天记录文本','err');return;}
  if(btn){btn.disabled=true;btn.innerHTML='<span class="loading"></span> 解析中';}
  try{await api('/api/import/text',{name:name,transcript:text,channel:v('imp-channel'),source:'工作台粘贴',customer_source:v('imp-source')});toast('已生成摘要，等待确认入库','ok');const ta=$('#imp-text');if(ta){ta.value='';draftClearEl(ta);}await loadState();}
  catch(e){toast(e.message,'err');}
  finally{if(btn){btn.disabled=false;btn.textContent='提交文本导入';}}
}
async function doRecapture(btn){
  if(!curCustomer){toast('请先打开一位客户的会话','err');return;}
  if(btn){btn.disabled=true;btn.textContent='采集中…';}
  try{
    const r=await api('/api/session/'+curCustomer+'/recapture',{});
    if(r&&r.ok===false){toast(r.error||r.message||'重新采集失败','err');}
    else{
      const added=(Number(r&&r.inbound)||0)+(Number(r&&r.outbound)||0);
      const fixed=Number(r&&r.updated)||0;
      const total=Number(r&&r.captured)||0;
      toast('重新采集完成：识别 '+total+' 条，新增 '+added+' 条'+(fixed?('，纠正 '+fixed+' 条'):''),'ok');
    }
    await loadState();
    await openSession(curCustomer);
  }catch(e){toast(e.message||'重新采集失败','err');}
  finally{if(btn){btn.disabled=false;btn.textContent='重新采集';}}
}

function openPending(id){
  const p=(state.pending||[]).find(x=>Number(x.id)===Number(id));if(!p)return;
  curPending=p;curPendingVariant='';
  // 多个候选版本并排展示，便于对比后选用，不必逐个点开
  const variants=(p.variants||[]).map((v,i)=>'<div class="variant-card"><b>'+esc(v.label||('版本 '+(i+1)))+(v.tag?'<span class="pill">'+esc(v.tag)+'</span>':'')+'</b><p>'+esc(v.text||v.body||'')+'</p><button class="btn sm" data-act="use-variant" data-idx="'+i+'">采用此版本</button></div>').join('');
  const advice=p.advice||{};
  const risk=[advice.risk,advice.followup,advice.next_step].filter(Boolean).map(x=>esc(x)).join('｜');
  const body='<div class="field"><label>客户消息</label><div class="note">'+esc(p.customer_message||'（无）')+'</div></div>'+
    '<div class="field" style="margin-top:14px"><label>拦截原因</label><div class="hint">'+esc(Array.isArray(p.reasons)?(p.reasons.join('；')||'—'):(p.reasons||'—'))+'</div></div>'+
    (variants?'<div class="field" style="margin-top:14px"><label>候选话术（对比后点「采用」填入下方）</label><div class="variant-grid">'+variants+'</div></div>':'')+
    '<div class="field" style="margin-top:14px"><label>回复内容（可编辑）</label><textarea id="pending-text" style="min-height:110px">'+esc(p.ai_reply||'')+'</textarea><div class="hint" style="margin-top:6px">步骤：点「复制话术」→ 到微信/企业微信窗口粘贴发送 → 回来点「已发送」记录出站，本程序不会替你发消息。</div></div>'+
    (risk?'<div class="muted" style="margin-top:10px;font-size:12px">建议：'+risk+'</div>':'');
  openModal('待确认 · '+(p.customer_name||('客户 #'+p.customer_id))+(p.account?('（账号 '+esc(p.account)+'）'):''),
    body,
    '<button class="btn danger" data-act="reject-pending" data-id="'+p.id+'">拒绝</button><button class="btn" data-act="copy-pending" data-id="'+p.id+'">复制话术</button><button class="btn primary" data-act="approve-pending" data-id="'+p.id+'">已发送</button>','pending:'+p.id);
}

// 弹窗内优先取用户编辑后的文本，其次取草稿，否则回退到队列里的 AI 建议
function pendingText(id){
  // 弹窗只对应 curPending；列表上其他条目不能误用弹窗里的文本
  const ta=$('#pending-text');
  if(ta&&curPending&&Number(curPending.id)===Number(id)&&String(ta.value||'').trim())return ta.value;
  const draft=draftGet('pending:'+id+':pending-text');
  if(draft&&String(draft).trim())return draft;
  const p=pendingById(id);
  return p?(p.ai_reply||''):'';
}
async function copyPendingText(id){
  const txt=pendingText(id);
  if(!txt){toast('没有可复制的话术','err');return;}
  const ok=await copyText(txt);
  toast(ok?'话术已复制，请手动粘贴到聊天窗口发送':'复制失败，请手动选中文字复制',ok?'ok':'err');
}
async function approvePending(id,text,variant){
  try{
    const r=await api('/api/pending/'+id+'/approve',{text:text||'',variant:variant||''});
    if(r&&r.status==='sent'){toast('已记录为人工发送','ok');closeModal();}
    else{toast((r&&r.message)||'记录失败，请刷新后重试','err');}
    await loadState();
  }catch(e){toast(e.message,'err');}
}
async function quickApprove(id){
  await approvePending(id,pendingText(id));
}
async function rejectPending(id){
  try{
    const r=await api('/api/pending/'+id+'/reject',{note:'工作台人工拒绝'});
    if(r&&r.status==='decided'){toast('已拒绝','ok');closeModal();}
    else{toast((r&&r.message)||'操作失败，请刷新后重试','err');}
    await loadState();
  }catch(e){toast(e.message,'err');}
}

function renderImports(){
  const list=state.imports||[];
  $('#import-count').textContent=list.length?list.length+' 条待确认':'暂无待确认';
  $('#import-list').innerHTML=list.length?list.map(r=>{
    return '<div class="row-item"><div class="row-main"><div class="t">'+esc(r.name||'未命名')+'<span class="badge '+chClass(r.channel)+'">'+chLabel(r.channel)+'</span>'+acctBadge(r.account)+(r.customer_source?'<span class="src-badge"><i></i>'+esc(r.customer_source)+'</span>':'')+'<span class="pill">'+r.messages+' 条</span></div>'+
      '<div class="d">'+esc(r.stage||'未标注')+' · '+esc(r.intent||'意图未知')+' · '+r.temperature+'°<br><span class="dim">'+esc(r.source||'')+' · '+fmt(r.created_at)+'</span></div></div>'+
      '<div class="row-actions"><button class="btn sm" data-act="import-view" data-id="'+r.id+'">预览</button><button class="btn sm ok" data-act="import-approve" data-id="'+r.id+'">入库</button><button class="btn sm danger" data-act="import-reject" data-id="'+r.id+'">放弃</button></div></div>';
  }).join(''):'<div class="empty">暂无待确认的导入记录</div>';
}

// ---------------- 本机聊天记录一键导入（存量导入） ----------------
const EXTRACT_STATUS={ready:['已就绪','b-wechat'],unsupported:['版本不支持','b-danger'],not_ready:['未就绪','b-brand'],unavailable:['工具不可用','b-danger']};
async function loadExtractInfo(force){
  const box=$('#extract-box');
  if(box&&!state.extract)box.innerHTML='<div class="empty"><span class="loading"></span> 正在检测本机微信 / 企业微信数据…</div>';
  try{
    const info=await api('/api/extract/info',{refresh:!!force});
    state.extract=info||{};
    renderExtractPanel();
  }catch(e){
    if(box)box.innerHTML='<div class="empty">检测失败：'+esc(e.message||'未知错误')+'</div><div style="text-align:center;margin-top:6px"><button class="btn primary sm" data-act="extract-scan">一键检测</button></div>';
  }
}
let extractBusy=false;
function renderExtractPanel(){
  if(extractBusy)return;
  const box=$('#extract-box');if(!box)return;
  const hadPanel=box.querySelector('.extract-ch')!==null;
  const prevDate=($('#extract-added')&&$('#extract-added').value)||'';
  const prevSel={};
  ['wechat','wecom'].forEach(ch=>{
    prevSel[ch]={accs:$$('input[name="extract-acc-'+ch+'"]:checked').map(k=>k.value),
      mode:((document.querySelector('input[name="extract-mode-'+ch+'"]:checked')||{}).value)||''};
  });
  const info=state.extract||{};
  const plat=info.platform_label||info.platform||'当前系统';
  const sub=$('#extract-platform');
  if(sub)sub.textContent='支持 Windows / macOS（苹果电脑） · 当前设备：'+plat+' · 仅导入 1v1 单聊 · 导入后自动写入客户档案并刷新项目数据';
  const channels=info.channels||{};
  const order=['wechat','wecom'];
  const html=order.map(ch=>{
    const c=channels[ch]||{name:ch,label:ch==='wechat'?'个人微信':'企业微信',status:'unavailable',message:'暂不支持',accounts:[]};
    const st=EXTRACT_STATUS[c.status]||[c.status||'未知','b-gray'];
    let h='<div class="extract-ch" data-channel="'+esc(ch)+'">'+
      '<div class="extract-ch-head"><b>'+esc(c.label||chLabel(ch))+'</b><span class="badge '+st[1]+'">'+st[0]+'</span>'+
      (c.version?'<span class="pill">版本 '+esc(c.version)+'</span>':'')+
      '<span class="pill">支持 Windows / macOS（苹果电脑）</span></div>';
    if(c.message)h+='<div class="hint" style="line-height:1.65">'+esc(c.message)+'</div>';
    const accounts=Array.isArray(c.accounts)?c.accounts:[];
    if(c.status==='ready'&&accounts.length){
      h+='<div class="extract-accounts">'+accounts.map((a,i)=>
        '<label class="extract-account"><input type="checkbox" name="extract-acc-'+esc(ch)+'" value="'+esc(a.id)+'"'+(i===0?' checked':'')+'>'+
        '<span><b>'+esc(a.label||a.id)+'</b><small>'+(a.last_import_at?('上次导入 '+fmt(a.last_import_at)+' · 累计新增 '+Number(a.messages||0)+' 条'+(a.last_mode==='incremental'?' · 增量':'')):'尚未导入')+'</small></span></label>'
      ).join('')+'</div>';
      h+='<div class="extract-mode">'+
        '<label><input type="radio" name="extract-mode-'+esc(ch)+'" value="full" checked>全量导入（完整历史）</label>'+
        '<label><input type="radio" name="extract-mode-'+esc(ch)+'" value="incremental">增量更新（只补新消息）</label></div>';
      h+='<div class="extract-actions"><button class="btn primary sm" data-act="extract-run" data-channel="'+esc(ch)+'">一键导入勾选账号</button>'+
        '<span class="extract-note">先勾选要导入的账号（可多选）；只导入 1v1 单聊，群聊、公众号、系统消息自动跳过；导入后仅作历史上下文，不会自动发送消息。</span></div>';
      if(c.last_run&&c.last_run.status&&c.last_run.status!=='running'){
        h+='<div class="extract-note">最近一次：'+esc(c.last_run.mode==='incremental'?'增量更新':'全量导入')+' · '+(c.last_run.status==='ok'?'成功':(c.last_run.status==='partial'?'部分成功':'失败'))+' · 新增 '+Number(c.last_run.new_messages||0)+' 条'+(c.last_run.error?' · '+esc(String(c.last_run.error).slice(0,120)):'')+'</div>';
      }
    }else if(c.status==='unsupported'){
      h+='<div class="extract-actions"><button class="btn sm" data-act="extract-manual" data-channel="'+esc(ch)+'">改用文本 / 截图上传</button></div>';
    }else if(c.status!=='ready'){
      h+='<div class="extract-actions"><button class="btn sm" data-act="extract-scan">重新检测</button><button class="btn sm" data-act="extract-manual" data-channel="'+esc(ch)+'">改用文本 / 截图上传</button></div>';
    }
    h+='</div>';
    return h;
  }).join('');
  const readyCh=order.filter(ch=>{const c=channels[ch];return c&&c.status==='ready'&&Array.isArray(c.accounts)&&c.accounts.length;});
  const dateStyle='padding:2px 6px;border:1px solid var(--line,#ddd);border-radius:6px;background:transparent;color:inherit';
  const bar='<div class="extract-bar" style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0 0 10px">'+
    '<span>可选：只导 <input type="date" id="extract-added" style="'+dateStyle+'"> 之后新加的客户（按首条消息时间近似添加时间，留空=不筛选；仅「全量导入」生效，增量更新只补新消息、不使用该筛选）</span>'+
    '<button class="btn primary sm" data-act="extract-scan" style="margin-left:auto">一键检测</button>'+
    (readyCh.length?'':'<span class="extract-note">渠道未就绪：请先打开并登录微信 / 企业微信，再点「一键检测」</span>')+
    '</div>';
  box.innerHTML=bar+'<div class="extract-grid">'+html+'</div>';
  if(hadPanel){
    const dateEl=$('#extract-added');if(dateEl&&prevDate)dateEl.value=prevDate;
    ['wechat','wecom'].forEach(ch=>{
      const accs=$$('input[name="extract-acc-'+ch+'"]');
      if(accs.length)accs.forEach(el=>{el.checked=prevSel[ch].accs.indexOf(el.value)>=0;});
      const radios=$$('input[name="extract-mode-'+ch+'"]');
      if(radios.length&&prevSel[ch].mode)radios.forEach(el=>{el.checked=el.value===prevSel[ch].mode;});
    });
  }
}
function extractUnsupportedModal(channel,message){
  const ch=channel==='wechat'?'个人微信':'企业微信';
  openModal(ch+'暂不支持一键导入',
    '<div class="field"><label>当前版本暂不支持自动读取</label><div class="hint" style="line-height:1.8">'+esc(message||'当前客户端版本暂不支持自动提取本机聊天记录。')+'</div></div>'+
    '<div class="field" style="margin-top:12px"><label>请改用以下方式上传</label><ul style="margin:0 0 0 18px;padding:0;line-height:1.9"><li>把与客户的 1v1 聊天记录逐屏<strong>截图</strong>，用「上传截图识别」导入</li><li>复制聊天文字，用「粘贴聊天记录」导入</li><li>两条路径都会先进入待确认队列，核对无误后再入库</li></ul></div>',
    '<button class="btn" data-act="close-modal">关闭</button><button class="btn" data-act="extract-use-text">粘贴文本上传</button><button class="btn primary" data-act="guide-shot" data-origin="extract">去上传截图</button>','extract-unsupported');
}
async function doExtractRun(btn){
  const channel=btn&&btn.dataset?btn.dataset.channel:'';
  const card=btn&&btn.closest?btn.closest('.extract-ch'):null;
  const accEls=card?$$('input[name="extract-acc-'+channel+'"]:checked'):[];
  const modeEl=card?card.querySelector('input[name="extract-mode-'+channel+'"]:checked'):null;
  const mode=modeEl?modeEl.value:'full';
  const addedSinceRaw=($('#extract-added')&&$('#extract-added').value)||'';
  const addedSince=mode==='full'?addedSinceRaw:'';
  const accounts=accEls.map(k=>k.value);
  if(!accounts.length){toast('请先勾选要导入的账号（可多选）','err');return;}
  if(!confirm('确认从本机'+chLabel(channel)+'的 '+accounts.length+' 个账号（'+accounts.join('、')+'）'+(mode==='incremental'?'增量更新':'全量导入')+' 1v1 聊天记录？'+(addedSince?('\n\n筛选：只导入 '+addedSince+' 之后新加的客户（按首条消息时间近似）。'):'')+'\n\n只读取单聊记录；导出后自动写入客户档案与聊天记录，不会发送任何消息。'))return;
  const oldText=btn.textContent;
  extractBusy=true;
  $$('[data-act=extract-run]').forEach(b=>{b.disabled=true;});
  btn.innerHTML='<span class="loading"></span> 正在读取并入库…';
  const warns=[];let nc=0,nm=0;
  try{
    for(const account of accounts){
      try{
        const r=await api('/api/extract/run',{channel:channel,account:account,mode:mode,added_since:addedSince});
        nc+=Number(r.new_customers||0);nm+=Number(r.new_messages||0);
        if(r.note)warns.push((r.account||account)+'：'+r.note);
        if(Array.isArray(r.warnings))r.warnings.forEach(w=>warns.push((r.account||account)+'：'+w));
      }catch(e){
        const msg=e.message||'导入失败';
        if(e.code==='unsupported_version')extractUnsupportedModal(channel,msg);
        else warns.push(account+'：'+msg);
      }
    }
    extractBusy=false;
    toast('导入完成：'+nc+' 位新客户 / '+nm+' 条新消息','ok');
    if(warns.length){
      openModal('导入完成，部分提示','<div class="hint" style="margin-bottom:10px">已成功写入 '+nm+' 条消息；其他说明：</div><div style="max-height:42vh;overflow:auto">'+warns.map(w=>'<div class="note" style="margin-bottom:6px">'+esc(w)+'</div>').join('')+'</div>','<button class="btn primary" data-act="close-modal">知道了</button>');
    }
    await loadState();
    await loadExtractInfo(true);
  }finally{
    extractBusy=false;
    $$('[data-act=extract-run]').forEach(b=>{b.disabled=false;});
    btn.disabled=false;btn.textContent=oldText;
  }
}

function applyKbMode(mode){
  $$('#kb-mode .seg-btn').forEach(b=>b.classList.toggle('active',b.dataset.mode===mode));
  const tw=$('#kb-text-wrap'),uw=$('#kb-url-wrap'),fw=$('#kb-file-wrap');
  if(tw)tw.style.display=mode==='text'?'':'none';
  if(uw)uw.style.display=mode==='url'?'':'none';
  if(fw)fw.style.display=mode==='file'?'':'none';
}
function renderKnowledge(){
  // 下拉选项：投喂主题与目标智能体
  const agents=state.knowledgeAgents||[];
  const agentSel=$('#kb-agent');
  if(agentSel){
    const cur=agentSel.value;
    agentSel.innerHTML=agents.length?agents.map(a=>'<option value="'+esc(a.id)+'">'+esc(a.name||a.id)+(a.scenario&&a.scenario!=='通用'?' · '+esc(a.scenario):'')+'</option>').join(''):'<option value="">默认智能体</option>';
    if(cur&&agents.some(a=>String(a.id)===String(cur)))agentSel.value=cur;
  }
  const topics=state.knowledgeTopics||[];
  const topicSel=$('#kb-topic');
  if(topicSel){
    const cur=topicSel.value;
    const list=topics.length?topics:['产品知识','话术经验','客户案例','异议处理','其他'];
    topicSel.innerHTML=list.map(t=>'<option value="'+esc(t)+'">'+esc(t)+'</option>').join('');
    if(cur&&list.some(t=>String(t)===String(cur)))topicSel.value=cur;
  }
  // AI 自动沉淀待确认
  const pending=state.knowledgePending||state.knowledge||[];
  const pl=$('#knowledge-list');
  if(pl)pl.innerHTML=pending.length?pending.map(k=>{
    return '<div class="row-item"><div class="row-main"><div class="t">'+esc(k.title||k.topic||'未命名知识')+'<span class="pill">'+esc(k.topic||'')+'</span></div>'+
      '<div class="d">'+esc(k.body||'')+'<br><span class="dim">来源：'+esc(k.source||'—')+' · '+fmt(k.created_at)+'</span></div></div>'+
      '<div class="row-actions"><button class="btn sm ok" data-act="knowledge-approve" data-id="'+k.id+'">采纳</button><button class="btn sm danger" data-act="knowledge-reject" data-id="'+k.id+'">忽略</button></div></div>';
  }).join(''):'<div class="empty">暂无待确认知识，销售过程中会自动沉淀异议与有效话术</div>';
  const pc=$('#knowledge-pending-count');if(pc)pc.textContent=pending.length?'· '+pending.length+' 条':'';
  // 已沉淀（非 pending 的 AI 自动沉淀）
  const auto=(state.knowledgeAuto||[]).filter(k=>k.status!=='pending');
  const al=$('#knowledge-auto-list');
  if(al)al.innerHTML=auto.length?auto.map(k=>{
    const ok=k.status==='approved'||k.status==='active';
    return '<div class="row-item"><div class="row-main"><div class="t">'+esc(k.title||k.topic||'未命名知识')+'<span class="pill">'+esc(k.topic||'')+'</span><span class="badge '+(ok?'b-wechat':'b-gray')+'">'+(ok?'已生效':'已忽略')+'</span></div>'+
      '<div class="d">'+esc(k.body||'')+'</div></div>'+
      '<div class="row-actions"><button class="btn sm danger" data-act="knowledge-delete" data-id="'+k.id+'">删除</button></div></div>';
  }).join(''):'<div class="empty">暂无已沉淀内容</div>';
  // 我的投喂记录
  const feed=state.knowledgeFeed||[];
  const fl=$('#knowledge-feed-list');
  if(fl)fl.innerHTML=feed.length?feed.map(k=>{
    const ok=k.status==='approved'||k.status==='active'||k.status==='ready';
    return '<div class="row-item"><div class="row-main"><div class="t">'+esc(k.title||k.topic||'投喂内容')+'<span class="pill">'+esc(k.topic||'')+'</span><span class="badge '+(ok?'b-wechat':'b-gray')+'">'+(ok?'已沉淀':'已记录')+'</span></div>'+
      '<div class="d" style="max-height:66px;overflow:hidden">'+esc(k.body||'')+'<br><span class="dim">来源：'+esc(k.source||'主动投喂')+' · '+fmt(k.created_at)+'</span></div></div>'+
      '<div class="row-actions"><button class="btn sm danger" data-act="knowledge-delete" data-id="'+k.id+'">删除</button></div></div>';
  }).join(''):'<div class="empty">还没有投喂内容，可粘贴文本、上传文件或输入链接</div>';
  const fc=$('#kb-feed-count');if(fc)fc.textContent='· '+feed.length+' 条';
}

function applyKnowledge(d){
  if(!d)return;
  state.knowledgeFeed=d.feed||[];
  state.knowledgeAuto=d.auto||[];
  state.knowledgePending=d.pending||[];
  state.knowledge=d.pending||[];
  if(d.agents)state.knowledgeAgents=d.agents;
  if(d.topics)state.knowledgeTopics=d.topics;
  const nk=$('#nav-knowledge'),nkc=(d.pending||[]).length;
  if(nk){nk.textContent=nkc;nk.style.display=nkc>0?'':'none';}
  renderKnowledge();
}
async function loadKnowledge(){
  try{
    const d=await api('/api/knowledge');
    applyKnowledge(d);
  }catch(e){toast(e.message,'err');}
}

function renderRoleplay(){
  const rp=state.roleplay||{},active=rp.active,scenarios=rp.scenarios||[];
  const setup=$('#roleplay-setup');
  // 每 10 秒刷新状态时不要清掉正在输入的回复
  const draft=$('#rp-text')?$('#rp-text').value:'';
  if(!active){
    setup.innerHTML='<div class="form-grid"><div class="field"><label>选择场景</label><select id="rp-scenario">'+
      scenarios.map(s=>'<option value="'+esc(s.id)+'">'+esc(s.name||s.id)+' · '+esc(s.industry||'')+'</option>').join('')+
      '</select></div><div class="field"><label>难度</label><select id="rp-difficulty"><option value="基础">基础</option><option value="进阶" selected>进阶</option><option value="困难">困难</option></select></div></div>'+
      '<div style="margin-top:14px"><button class="btn primary" data-act="rp-start">开始陪练</button></div>';
  }else{
    setup.innerHTML='<div class="muted" style="font-size:12.5px;margin-bottom:10px">场景：'+esc((active.scenario||{}).name||'')+' · 难度 '+esc(active.difficulty||'')+'</div>'+
      '<div class="field"><label>你的回复 <span class="hint" style="font-weight:400">Ctrl+Enter 发送</span></label><textarea id="rp-text" placeholder="以销售身份回应客户…"></textarea></div>'+
      '<div style="display:flex;gap:9px;margin-top:12px;flex-wrap:wrap"><button class="btn primary" data-act="rp-reply">发送回复</button><button class="btn" data-act="rp-finish">结束并评分</button></div>';
    if(draft)$('#rp-text').value=draft;
  }
  $('#roleplay-status').textContent=active?(active.finished?'已完成':'进行中'):'未开始';
  const log=$('#roleplay-log');
  if(!active){log.innerHTML='<div class="empty">选择场景开始陪练</div>';return;}
  const turns=active.turns||[];
  let html=turns.map(t=>{
    const cust=(t.role==='customer');
    return '<div class="msg '+(cust?'inbound':'outbound')+'"><div class="bubble">'+esc(t.text||'')+'</div><div class="msg-time">'+(cust?'客户':'我')+'</div></div>';
  }).join('');
  if(active.finished&&active.result){
    const r=active.result,scores=r.scores||{};
    const chips=Object.keys(scores).map(k=>'<span class="pill">'+esc(k)+' '+(scores[k]!=null?scores[k]:'-')+'</span>').join(' ');
    const ev=(r.evidence||[]).map(e=>'<li>'+esc((e.dimension||'')+'：'+(e.quote||'')+' — '+(e.comment||''))+'</li>').join('');
    const list=(title,items)=>'<div style="margin-top:8px"><div style="font-weight:600">'+esc(title)+'</div><ul style="margin:4px 0 0 18px">'+(items||[]).map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul></div>';
    html+='<div style="margin-top:12px;padding:14px;border-radius:12px;background:var(--brand-soft)">'+
      '<div style="font-size:22px;font-weight:700;color:var(--brand-ink)">评分 '+(r.total!=null?r.total:'-')+' / 100'+(r.level?' · '+esc(r.level):'')+'</div>'+
      '<div style="margin-top:6px">'+chips+'</div>'+
      list('做得好',r.strengths)+list('待改进',r.improvements)+
      (ev?'<div style="margin-top:8px"><div style="font-weight:600">原话依据</div><ul style="margin:4px 0 0 18px">'+ev+'</ul></div>':'')+
      list('复训任务',r.retraining)+'</div>';
  }
  log.innerHTML=html||'<div class="empty">等待开始</div>';
  log.scrollTop=log.scrollHeight;
}
function fld(label,id,val,opts){
  opts=opts||{};
  if(opts.area)return '<div class="field '+(opts.full?'full':'')+'"><label>'+label+'</label><textarea id="'+id+'" style="min-height:'+(opts.h||84)+'px" placeholder="'+esc(opts.ph||'')+'">'+esc(val==null?'':val)+'</textarea>'+(opts.hint?'<span class="hint">'+esc(opts.hint)+'</span>':'')+'</div>';
  return '<div class="field '+(opts.full?'full':'')+'"><label>'+label+'</label><input id="'+id+'" type="'+(opts.num?'number':(opts.password?'password':'text'))+'" value="'+esc(val==null?'':val)+'" placeholder="'+esc(opts.ph||'')+'">'+(opts.hint?'<span class="hint">'+esc(opts.hint)+'</span>':'')+'</div>';
}
function chk(label,id,on,hint){
  return '<div class="field full"><label style="display:flex;align-items:center;gap:9px;cursor:pointer"><input id="'+id+'" type="checkbox" style="width:auto"'+(on?' checked':'')+'>'+label+'</label>'+(hint?'<span class="hint">'+esc(hint)+'</span>':'')+'</div>';
}
function selFld(label,id,val,opts){
  return '<div class="field"><label>'+label+'</label><select id="'+id+'">'+opts.map(o=>'<option value="'+esc(o[0])+'"'+(String(val)===String(o[0])?' selected':'')+'>'+esc(o[1])+'</option>').join('')+'</select></div>';
}
function csv(v){return Array.isArray(v)?v.join('，'):(v||'');}

// ---------------- 客户分析 ----------------
const DIM_ORDER=['identity','need','pain','budget','authority','objection','risk','temperature','stage','next_move','evidence','unknowns'];
const REASON_LABEL={cached:'来自缓存',init:'首次生成',note:'已按补充信息修订',manual:'手动重新分析',not_generated:'尚未分析'};
const CF_LABEL={high:'高',mid:'中',low:'低',unknown:'暂无法判断'};

function analysisRows(){
  const src=(state.customers&&state.customers.length)?state.customers:(state.sessions||[]);
  return src.map(c=>({
    id:(c.id!=null?c.id:c.customer_id),
    name:c.display_name||c.name||'',
    channel:c.channel,
    account:c.account||'',
    stage:c.stage||'',
    temperature:c.temperature,
    customer_source:c.customer_source||'',
    messages:(c.messages==null?null:c.messages)
  }));
}

let analysisStageFilter='';
function analysisStageList(){
  return (Array.isArray(state.stages)&&state.stages.length)?state.stages:['新客接入','需求确认','方案匹配','报价谈判','样品验证','小批量试单','批量决策','疑似成交','成交','复购推荐'];
}
function stageKey(c){return String((c&&c.stage)||'').trim()||'未标注';}
function renderStageTimeline(){
  const box=$('#analysis-timeline');if(!box)return;
  const all=analysisRows();
  const counts={};
  all.forEach(c=>{const k=stageKey(c);counts[k]=(counts[k]||0)+1;});
  const stages=analysisStageList();
  const items=[{key:'',label:'全部客户',short:'总',count:all.length}];
  stages.forEach(s=>items.push({key:s,label:s,short:s.slice(0,1),count:counts[s]||0}));
  if(counts['未标注'])items.push({key:'未标注',label:'未标注',short:'?',count:counts['未标注']});
  box.innerHTML=items.map(it=>{
    const active=(it.key==='')?(!analysisStageFilter):(analysisStageFilter===it.key);
    return '<button type="button" class="stage-node '+(it.count?'has ':'zero ')+(active?'active':'')+'" data-act="analysis-stage" data-stage="'+esc(it.key)+'" title="'+esc(it.label+'：'+it.count+' 位客户')+'">'+
      '<span class="dot">'+esc(it.short)+'</span>'+
      '<span class="cnt">'+it.count+'</span><span class="st">'+esc(it.label)+'</span></button>';
  }).join('');
  const sub=$('#analysis-timeline-sub');
  if(sub)sub.textContent='共 '+all.length+' 位客户'+(analysisStageFilter?(' · 当前筛选：'+analysisStageFilter):' · 点击阶段筛选客户列表');
}
function renderAnalysisList(){
  const box=$('#analysis-list');if(!box)return;
  renderStageTimeline();
  const all=analysisRows();
  const kw=($('#analysis-search').value||'').trim().toLowerCase();
  const {chan,src,account}=listFilterValues('analysis');
  const list=all.filter(c=>
    (!analysisStageFilter||stageKey(c)===analysisStageFilter)&&
    (!chan||(c.channel||'')===chan)&&
    (!src||(c.customer_source||'')===src)&&
    (!account||(c.account||'')===account)&&
    (!kw||((c.name||'')+' '+(c.stage||'')+' '+chLabel(c.channel)+' '+(c.account||'')).toLowerCase().includes(kw)));
  const cnt=$('#analysis-count');if(cnt)cnt.textContent=(analysisStageFilter||chan||src||account||kw)?('筛选后 '+list.length+' / 共 '+all.length+' 位客户'):('共 '+all.length+' 位客户');
  box.innerHTML=list.length?list.map(c=>
    '<button class="session-row '+(curAnalysis===c.id?'active':'')+'" data-act="analysis-pick" data-id="'+c.id+'">'+
      '<span class="avatar" style="background:'+avatarColor(c.name)+'">'+initials(c.name)+'</span>'+
      '<span class="s-main"><span class="s-line"><b>'+esc(c.name||('客户 #'+c.id))+'</b>'+
      '<span class="badge '+chClass(c.channel)+'">'+chLabel(c.channel)+'</span>'+acctBadge(c.account)+'</span>'+
      '<span class="s-sub">'+esc(c.stage||'未标注')+(c.messages!=null?(' · '+c.messages+' 条消息'):'')+'</span></span>'+
      '<span class="temp '+tempClass(c.temperature)+'">'+(Number(c.temperature)||0)+'°</span></button>').join('')
    :'<div class="empty">没有匹配的客户</div>';
}

function aNum(x){return (x==null||x==='')?'—':(Math.round(Number(x)*10)/10);}
function aMetric(k,val,warn){return '<div class="a-metric"><div class="mk">'+esc(k)+'</div><div class="mv'+(warn?' warn':'')+'">'+val+'</div></div>';}
function aKV(k,val){return '<div><div class="k">'+esc(k)+'</div><div class="v">'+val+'</div></div>';}

function renderAnalysisLoading(){
  const sub=$('#analysis-sub');if(sub)sub.innerHTML='<span class="loading"></span> 分析中';
  const box=$('#analysis-body');if(box)box.innerHTML='<div class="empty"><span class="loading"></span> 正在生成客户画像与结论…</div>';
}

async function loadAnalysis(){
  if(!curAnalysis)curAnalysis=curCustomer||((analysisRows()[0]||{}).id||null);
  renderAnalysisList();
  const sub=$('#analysis-sub'),box=$('#analysis-body');
  if(!curAnalysis){
    if(sub)sub.textContent='';
    if(box)box.innerHTML='<div class="empty">还没有客户，先去「存量导入」录入聊天记录</div>';
    return;
  }
  const row=analysisRows().filter(c=>c.id===curAnalysis)[0]||{};
  if(sub)sub.textContent=row.name?('客户：'+row.name+(row.account?(' · 账号 '+row.account):'')):'';
  renderAnalysisLoading();
  try{renderAnalysisResult(await api('/api/customer/'+curAnalysis+'/analysis'));}
  catch(e){if(sub)sub.textContent='';if(box)box.innerHTML='<div class="empty">'+esc(e.message)+'</div>';}
}

function summaryRows(raw){
  const s=String(raw||'').trim();
  if(!s)return [];
  let parts;
  if(/\n/.test(s)){
    parts=s.split(/\n+/);
  }else if(/^(客户现状|核心判断|下一步动作)\s*[：:]/.test(s)){
    parts=s.split(/(?=(?:客户现状|核心判断|下一步动作)\s*[：:])/);
  }else{
    parts=s.split(/[；;]+/);
  }
  const rows=[];
  parts.map(x=>x.trim()).filter(Boolean).forEach(p=>{
    let t=p
      .replace(/^[-*•·]\s*/,'')
      .replace(/^需求[：:]\s*需求[：:]\s*/,'需求：')
      .replace(/^需求[：:]\s*模型判定意图[：:]\s*/,'需求：')
      .replace(/^下一步[：:]\s*建议下一步[：:]\s*/,'下一步：')
      .replace(/^下一步[：:]\s*模型建议[：:]\s*/,'下一步：');
    const i=t.search(/[：:]/);
    let k='',v=t;
    if(i>0&&i<=8){k=t.slice(0,i).trim();v=t.slice(i+1).trim()||'—';}
    else{
      const seg=t.split(/\s*\/\s*/);
      if(seg.length===2&&seg[0]&&seg[1]){k=seg[0].trim();v=seg[1].trim();}
    }
    if(k)rows.push({k:k,v:v});
    else if(rows.length)rows[rows.length-1].v=(rows[rows.length-1].v?rows[rows.length-1].v+'\n':'')+v;
    else rows.push({k:'',v:v});
  });
  return rows;
}
function summaryHtml(raw){
  const rows=summaryRows(raw);
  if(!rows.length)return '<div class="a-sum"><div class="a-sum-line"><span class="a-sum-v">暂无结论摘要</span></div></div>';
  return '<div class="a-sum">'+rows.map(r=>'<div class="a-sum-line">'+(r.k?'<span class="a-sum-k">'+esc(r.k)+'</span>':'')+'<span class="a-sum-v">'+esc(r.v||'—')+'</span></div>').join('')+'</div>';
}
function unknownItems(raw){
  const pick=(blob,name)=>{
    const m=String(blob||'').match(new RegExp("['\"]"+name+"['\"]\\s*:\\s*['\"]([^'\"]*)['\"]"));
    return m?m[1].trim():'';
  };
  const out=[];
  if(typeof raw==='string'){
    const s=raw.trim();
    if(!s)return out;
    if(s.indexOf('{')>=0){
      const blocks=s.match(/\{[^{}]*\}/g)||[];
      blocks.forEach(b=>{
        const gap=pick(b,'gap')||pick(b,'question')||pick(b,'text');
        const ask=pick(b,'next_question');
        if(gap)out.push({text:gap,ask:ask});
      });
      if(out.length)return out;
      const loose=pick(s,'gap');
      if(loose)return [{text:loose,ask:pick(s,'next_question')}];
    }
    return s.split(/[、；;\n]+/).map(x=>x.trim()).filter(Boolean).map(x=>({text:x}));
  }
  if(raw&&typeof raw==='object'&&!Array.isArray(raw)&&typeof raw.text==='string'){
    const parsed=unknownItems(raw.text);
    if(parsed.length)return parsed;
  }
  const arr=Array.isArray(raw)?raw:(raw&&typeof raw==='object'?[raw]:[]);
  arr.forEach(x=>{
    if(typeof x==='string'){if(x.trim())out.push({text:x.trim()});return;}
    if(!x||typeof x!=='object')return;
    const t=String(x.gap||x.question||x.text||x.label||'').trim();
    if(!t)return;
    out.push({text:t,ask:String(x.next_question||x.ask||'').trim()});
  });
  return out;
}
function unknownHtml(raw){
  const items=unknownItems(raw);
  if(!items.length){
    const txt=(raw&&typeof raw==='object')?String(raw.text||raw.gap||'—'):String(raw||'—');
    return '<div class="dt">'+esc(txt)+'</div>';
  }
  return '<ul class="unk-list">'+items.map(x=>'<li>'+esc(x.text)+(x.ask?'<span class="unk-ask">建议追问：'+esc(x.ask)+'</span>':'')+'</li>').join('')+'</ul>';
}
function renderAnalysisResult(r){
  const d=r||{},pack=d.pack||{},tl=pack.timeline||{},ch=pack.channel||{},lc=pack.lifecycle||{};
  const detail=d.detail||{},labels=d.labels||{},notes=pack.notes||[];
  const row=analysisRows().filter(c=>c.id===curAnalysis)[0]||{};
  const sub=$('#analysis-sub');
  if(sub)sub.textContent=(row.name?('客户：'+row.name+' · '):'')+(REASON_LABEL[d.reason]||d.reason||'')+(d.updated_at?(' · '+fmt(d.updated_at)):'');
  const st=[lc.won?'<span class="badge b-wechat">已成交</span>':'',
            lc.lost?'<span class="badge b-danger">已流失</span>':'',
            '<span class="badge b-gray">'+(Number(lc.temperature)||0)+'°</span>'].filter(Boolean).join(' ');
  // 核心结论
  const analysisHint=!d.updated_at
    ? '<div class="hint" style="margin-bottom:10px;line-height:1.7">尚未分析：打开页面不会自动调用模型；点击右上角「重新分析」后才会生成客户画像与结论。</div>'
    : (d.stale?'<div class="hint" style="margin-bottom:10px;line-height:1.7">检测到新的聊天记录或补充信息；点击右上角「重新分析」更新结论。</div>':'');
  let h=analysisHint+'<div class="a-group wide" style="margin-bottom:10px">'+
    '<div class="a-group-h">核心结论</div>'+
    summaryHtml(d.summary)+
    '<div class="ag-meta" style="margin-top:8px">'+st+
      '<span class="dim">'+esc(REASON_LABEL[d.reason]||'分析结果')+(d.updated_at?(' · 更新于 '+esc(fmt(d.updated_at))):'')+'</span></div></div>';
  // 关键指标
  h+='<div class="a-metrics" style="margin-bottom:12px">'+
    aMetric('消息总数',aNum(tl.messages))+
    aMetric('我发 / 客户回',aNum(tl.outbound)+' / '+aNum(tl.inbound))+
    aMetric('静默天数',aNum(tl.silent_days),(Number(tl.silent_days)||0)>3)+
    aMetric('往返轮次',aNum(tl.exchanges))+
    aMetric('最长空档',esc(tl.max_gap||'—'))+
    aMetric('平均空档',esc(tl.avg_gap||'—'))+
    aMetric('客户平均回复',esc(tl.customer_avg_reply||'—'))+
  '</div>';
  // 维度分组
  const dimHtml=k=>{
    const raw=detail[k];
    const it=(raw&&typeof raw==='object')?raw:{text:raw};
    const cf=String(it.confidence||'').toLowerCase();
    const cfk=(cf==='high'||cf==='mid'||cf==='low')?cf:'unknown';
    const ev=Array.isArray(it.evidence)?it.evidence[0]:it.evidence;
    if(k==='unknowns'){
      return '<div class="a-dim"><div class="dk">'+esc(labels[k]||'待确认')+'</div><div>'+
        unknownHtml(raw)+
        (ev?('<div class="de">依据：'+esc(String(ev))+'</div>'):'')+
        '</div></div>';
    }
    return '<div class="a-dim"><div class="dk">'+esc(labels[k]||k)+'</div><div>'+
      '<div class="dt">'+esc(it.text||'—')+' <span class="pill cf-'+cfk+'">'+esc(CF_LABEL[cfk])+'</span></div>'+
      (ev?('<div class="de">依据：'+esc(String(ev))+'</div>'):'')+
      '</div></div>';
  };
  const present=k=>detail[k]||k==='unknowns';
  const profileKeys=['identity','need','pain','budget','authority'].filter(present);
  const pushKeys=['objection','risk','temperature','stage','next_move'].filter(present);
  const evKeys=['evidence','unknowns'].filter(present);
  if(profileKeys.length||pushKeys.length||evKeys.length){
    h+='<div class="section-title">维度分析</div><div class="a-groups">';
    if(profileKeys.length)h+='<div class="a-group"><div class="a-group-h">客户画像</div>'+profileKeys.map(dimHtml).join('')+'</div>';
    if(pushKeys.length)h+='<div class="a-group"><div class="a-group-h">推进策略</div>'+pushKeys.map(dimHtml).join('')+'</div>';
    if(evKeys.length)h+='<div class="a-group wide"><div class="a-group-h">证据与未知</div>'+evKeys.map(dimHtml).join('')+'</div>';
    h+='</div>';
  }else{
    h+='<div class="empty" style="margin-top:12px">暂无维度结论，点「重新分析」生成</div>';
  }
  // 渠道与生命周期
  const objs=lc.objections||[];
  const src=row.customer_source||lc.customer_source||'';
  h+='<div class="section-title" style="margin-top:14px">渠道与生命周期</div><div class="a-group"><div class="a-kv">'+
    aKV('渠道',esc(ch.display_name||chLabel(ch.name))+(ch.confirmed===false?'<span class="muted" style="font-size:11px">（未确认）</span>':''))+
    aKV('所属账号',(ch.account||row.account)?acctBadge(ch.account||row.account):'<span class="muted">未指定</span>')+
    aKV('客户来源',src?'<span class="src-badge"><i></i>'+esc(src)+'</span>':'<span class="muted">未指定</span>')+
    aKV('阶段',esc(lc.stage||'—'))+
    aKV('温度','<span class="temp '+tempClass(lc.temperature)+'">'+(Number(lc.temperature)||0)+'°</span>')+
    aKV('模式',esc(modeLabel(lc.mode)))+
    aKV('意向',esc(lc.intent||'—'))+
    aKV('下次跟进',esc(lc.next_followup||'—'))+
    aKV('状态',st||'跟进中')+
    aKV('异议',objs.length?objs.map(o=>'<span class="a-chip">'+esc(typeof o==='string'?o:String((o&&((o.objection||o.tag)+'')||'')))+'</span>').join(''):'<span class="muted">暂无</span>')+
  '</div></div>';
  // 人工补充信息
  h+='<div class="section-title" style="margin-top:14px">人工补充信息</div>';
  h+=notes.length?notes.map(n=>
    '<div class="note" style="margin-bottom:8px;display:flex;gap:12px;align-items:flex-start">'+
      '<div style="flex:1"><div>'+esc(n.body||'')+'</div>'+
      '<div class="muted" style="font-size:11px;margin-top:4px">'+esc(n.kind||'info')+' · '+esc(fmt(n.created_at))+'</div></div>'+
      '<button class="btn sm" data-act="note-del" data-id="'+n.id+'">删除</button></div>').join('')
    :'<div class="muted" style="font-size:12.5px;margin-bottom:10px">写下你知道但聊天里没有的事实（预算已审批、决策人是老板等），补充后结论会立即修订。</div>';
  h+='<div class="field" style="margin-top:6px"><label>补充客户信息</label>'+
    '<textarea id="note-input" data-draft="note:'+esc(curAnalysis==null?'':curAnalysis)+'" style="min-height:76px" placeholder="如：预算已审批 / 决策人是老板 / 下周再来询价"></textarea>'+
    '<span class="hint">补充后点按钮会立即重新修订分析结论</span></div>';
  h+='<div style="margin-top:10px"><button class="btn sm primary" data-act="note-add">添加并修订结论</button></div>';
  $('#analysis-body').innerHTML=h;
}

// ---------------- 智能体 ----------------
async function loadAgent(){
  const box=$('#agent-box');if(!box)return;
  box.innerHTML='<div class="empty"><span class="loading"></span> 加载智能体…</div>';
  try{renderAgent(await api('/api/agent'));}
  catch(e){box.innerHTML='<div class="empty">'+esc(e.message)+'</div>';}
}

function agentScenarios(){
  const sc=(window.__agentData&&window.__agentData.scenarios)||state.agentScenarios||[];
  return Array.isArray(sc)&&sc.length?sc:['通用'];
}

function renderAgent(data,feedRes){
  const d=data||{};window.__agentData=d;
  const agents=(d.agents&&d.agents.length)?d.agents:(d.agent?[d.agent]:[]);
  const a=d.agent||agents[0]||{};
  const stats=d.stats||{};
  const active=(stats.items&&stats.items.length)?stats.items:(d.items||[]);
  const disabled=stats.disabled||[];
  const items=active.concat(disabled);
  // 顶部卡片网格
  const grid=$('#agent-grid');
  if(grid){
    grid.innerHTML=agents.length?('<div class="ag-grid">'+agents.map(it=>{
      const cur=String(it.id)===String(a.id);
      return '<div class="ag-card'+(cur?' active':'')+'" data-act="agent-select" data-id="'+esc(it.id)+'">'+
        '<div class="ag-head"><div class="ag-name">'+esc(it.name||'未命名智能体')+'</div>'+
          '<span class="badge '+(it.enabled?'b-wechat':'b-gray')+'">'+(it.enabled?'启用':'停用')+'</span></div>'+
        '<div class="ag-meta"><span class="pill">'+esc(it.scenario||'通用')+'</span><span>打法 '+Number(it.playbook||0)+' 条</span>'+
          (it.auto_learn?'<span>· 自动吸收</span>':'')+'</div>'+
        '<div class="ag-actions">'+
          '<button class="btn sm" data-act="agent-edit" data-id="'+esc(it.id)+'">编辑</button>'+
          '<button class="btn sm danger" data-act="agent-delete" data-id="'+esc(it.id)+'">删除</button>'+
        '</div></div>';
    }).join('')+'</div>'):'<div class="empty">还没有智能体，点右上角「新增智能体」创建</div>';
  }
  // 当前智能体详情
  const statEl=$('#agent-stats');
  if(statEl)statEl.textContent=(a.name||'')+(a.scenario?(' · '+a.scenario):'')+(a.enabled?'':' · 已停用');
  const box=$('#agent-box');
  if(box){
    const kv=(k,val)=>'<div class="a-kv-row"><div class="k">'+esc(k)+'</div><div class="v">'+val+'</div></div>';
    const block=(k,val)=>val?('<div class="note" style="margin-top:10px;white-space:pre-wrap;font-size:12.5px"><b>'+esc(k)+'</b><br>'+esc(val)+'</div>'):'';
    box.innerHTML='<div class="a-group"><div class="a-group-h">基础设定</div>'+
      kv('名称',esc(a.name||'未命名'))+
      kv('使用场景','<span class="pill">'+esc(a.scenario||'通用')+'</span>')+
      kv('状态',a.enabled?'<span class="badge b-wechat">已启用</span>':'<span class="badge b-gray">已停用</span>')+
      kv('自动吸收',a.auto_learn?'<span class="badge b-wechat">开</span>':'<span class="badge b-gray">关</span>')+
      kv('注入上限',esc(String(a.max_items||6))+' 条 / 次')+
      '</div>'+
      block('角色定位',a.role)+block('目标',a.goals)+block('语气风格',a.style)+
      block('打法铁律',a.rules)+block('禁忌',a.avoid)+
      (block('角色定位',a.role)||block('目标',a.goals)||block('语气风格',a.style)||block('打法铁律',a.rules)||block('禁忌',a.avoid)?
        '':'<div class="muted" style="font-size:12.5px;margin-top:12px">还没有填写人设细节，点「编辑设定」补充角色定位、目标、打法铁律等。</div>')+
      '<div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap"><button class="btn sm" data-act="agent-edit" data-id="'+esc(a.id||'')+'">编辑设定</button>'+
      '<button class="btn sm danger" data-act="agent-delete" data-id="'+esc(a.id||'')+'">删除该智能体</button></div>';
  }
  // 打法库
  const feedBox=$('#agent-feed-box');
  if(feedBox&&box){
    feedBox.dataset.draftScope='agent-feed:'+(a.id||'');
    const pc=$('#agent-playbook-count');if(pc)pc.textContent='生效 '+active.length+' 条 / 共 '+items.length+' 条';
    const keep=feedRes?'':(v('ag-item')||'');
    let fh='<div class="section-title">手动新增打法</div>';
    fh+='<div class="form-grid">'+
      fld('主题（可留空）','ag-item-topic','',{full:true})+
      fld('打法内容','ag-item','',{full:true,area:true,h:64})+
      '</div>';
    fh+='<div style="margin-top:6px"><button class="btn sm" data-act="agent-add">添加到该智能体</button></div>';
    if(feedRes&&feedRes.points&&feedRes.points.length){
      fh+='<div class="section-title" style="margin-top:16px">本次提炼（'+(feedRes.added||0)+' 条）</div>';
      fh+=feedRes.points.map(p=>'<div class="note" style="margin-bottom:7px;font-size:12.5px">'+
        (p.topic?('<b>'+esc(p.topic)+'</b> '):'')+esc(p.body||'')+'</div>').join('');
    }
    fh+='<div class="section-title" style="margin-top:16px">已沉淀打法</div>';
    fh+=items.length?items.map(it=>{
      const off=(it.status==='disabled');
      return '<div class="p-item'+(off?' off':'')+'">'+
        '<div class="p-topic">'+esc(it.topic||it.kind||'打法')+'</div>'+
        '<div class="p-body">'+esc(it.body||'')+'</div>'+
        '<div class="p-meta">'+esc(it.source||'manual')+' · 命中 '+(Number(it.hits)||0)+' 次 · '+esc(fmt(it.created_at)||'—')+
        (off?' · 已停用':'')+'</div>'+
        '<div style="margin-top:8px"><button class="btn sm" data-act="agent-item" data-id="'+it.id+'" data-status="'+(off?'active':'disabled')+'">'+(off?'恢复':'停用')+'</button></div>'+
        '</div>';
    }).join(''):'<div class="empty">该智能体还没有打法，可在「知识库-我的投喂与沉淀」投喂内容并选择它</div>';
    feedBox.innerHTML=fh;
    const ta=$('#ag-item');if(ta)ta.value=keep;
  }
}

function openAgentModal(a){
  a=a||{};
  const sc=agentScenarios();
  const body='<div class="form-grid">'+
    fld('智能体名称','am-name',a.name||'',{full:true,ph:'如：新客接待助手'})+
    '<div class="field"><label>使用场景</label><select id="am-scenario">'+sc.map(s=>'<option value="'+esc(s)+'"'+(String(a.scenario||'通用')===String(s)?' selected':'')+'>'+esc(s)+'</option>').join('')+'</select><span class="hint">生成话术时按会话阶段 / 模式自动匹配该场景的智能体</span></div>'+
    fld('每次注入打法上限','am-max_items',a.max_items||6,{num:true})+
    chk('启用该智能体','am-enabled',a.enabled!==false)+
    chk('知识库通过后自动吸收为打法','am-auto_learn',!!a.auto_learn)+
    fld('角色定位','am-role',a.role||'',{full:true,area:true,h:64})+
    fld('目标','am-goals',a.goals||'',{full:true,area:true,h:64})+
    fld('语气风格','am-style',a.style||'',{full:true,area:true,h:56})+
    fld('打法铁律','am-rules',a.rules||'',{full:true,area:true,h:84,hint:'每行一条，模型必须遵守'})+
    fld('禁忌','am-avoid',a.avoid||'',{full:true,area:true,h:56})+
  '</div>';
  openModal(a.id?'编辑智能体':'新增智能体',body,
    '<button class="btn" data-act="close-modal">取消</button><button class="btn primary" data-act="modal-agent-save" data-id="'+esc(a.id||'')+'">保存</button>','agent-modal:'+(a.id||'new'));
}

// ---------------- 客户资料全维度编辑 ----------------
function selOptions(values,cur,blank){
  const arr=(Array.isArray(values)&&values.length)?values:[];
  const v=String(cur||'');
  const list=(v&&arr.indexOf(v)<0)?arr.concat([v]):arr;
  return [['',blank||'未标注']].concat(list.map(x=>[String(x),String(x)]));
}
function openSessionEdit(){
  const s=(curSession&&curSession.session)||curSession||{};
  if(!curCustomer&&!s.customer_id){toast('请先打开一位客户的会话','err');return;}
  const stages=(Array.isArray(state.stages)&&state.stages.length)?state.stages:['新客接入','需求确认','方案匹配','报价谈判','样品验证','小批量试单','批量决策','疑似成交','成交','复购推荐'];
  const intents=(Array.isArray(state.intents)&&state.intents.length)?state.intents:['真买','比价','探路'];
  const confs=(Array.isArray(state.confidences)&&state.confidences.length)?state.confidences:['高','中','低'];
  const modes=(Array.isArray(state.modes)&&state.modes.length)?state.modes:['nurture','sales','closing','recovery','dead','won'];
  const actions=(Array.isArray(state.action_types)&&state.action_types.length)?state.action_types:['发文字','转人工','触发逼单','停止跟进','售后跟进','复购回访','建议打电话'];
  const modeCur=String(s.mode||'');
  const modeVals=(modeCur&&modes.indexOf(modeCur)<0)?modes.concat([modeCur]):modes;
  const modeOpts=[['','未标注']].concat(modeVals.map(m=>[String(m),modeLabel(String(m))]));
  const body='<div class="form-grid">'+
    fld('客户名称','se-display_name',s.display_name||'')+
    fld('所属账号','se-account',s.account||'',{ph:'一键导入自动写入；也可手动填写',hint:'用于区分同一渠道下的多个微信 / 企业微信账号'})+
    '<div class="field"><label>所属渠道</label><select id="se-channel">'+[['wecom','企业微信'],['wechat','个人微信']].map(o=>'<option value="'+o[0]+'"'+(String(s.channel||'')===o[0]?' selected':'')+'>'+o[1]+'</option>').join('')+'</select></div>'+
    '<div class="field full"><label>客户来源</label><div style="display:flex;gap:8px"><select id="se-customer_source" style="flex:1">'+sourceOptions(s.customer_source||'')+'</select><button class="btn sm" data-act="source-manager">管理来源</button></div></div>'+
    fld('客户标识 customer_key','se-customer_key',s.customer_key||'')+
    selFld('阶段','se-stage',s.stage||'',selOptions(stages,s.stage))+
    selFld('意向','se-intent',s.intent||'',selOptions(intents,s.intent))+
    fld('温度（0-100）','se-temperature',Math.round(Number(s.temperature)||0),{num:true})+
    selFld('置信度','se-confidence',s.confidence==null?'':s.confidence,selOptions(confs,s.confidence))+
    selFld('模式','se-mode',s.mode||'',modeOpts)+
    fld('成交金额','se-deal_amount',Number(s.deal_amount)||0,{num:true})+
    fld('成交日期','se-deal_date',s.deal_date||'')+
    fld('流失原因','se-lost_reason',s.lost_reason||'')+
    fld('话术版本','se-script_variant',s.script_variant||'')+
    fld('下次跟进','se-next_followup',s.next_followup||'')+
    selFld('动作类型','se-action_type',s.action_type||'',selOptions(actions,s.action_type))+
    chk('待人工确认','se-pending_human',!!s.pending_human)+
    chk('已成交','se-won',!!s.won)+
    chk('已流失','se-lost',!!s.lost)+
  '</div>';
  openModal('编辑客户资料',body,
    '<button class="btn danger" style="margin-right:auto" data-act="session-delete">删除客户</button><button class="btn" data-act="close-modal">取消</button><button class="btn primary" data-act="modal-session-save">保存资料</button>','session-edit:'+curCustomer);
}

async function loadSettings(){
  try{const s=await api('/api/settings');renderSettings(s);settingsLoaded=true;}
  catch(e){$('#settings-box').innerHTML='<div class="empty">'+esc(e.message)+'</div>';}
}
const settingsOpen=new Set();
function grp(id,title,body){
  return '<details class="settings-group" data-group="'+id+'"'+(settingsOpen.has(id)?' open':'')+'>'+
    '<summary>'+title+'</summary><div class="group-body">'+body+'</div></details>';
}
function renderSettings(s){
  const m=s.models||{},b=s.business||{},n=s.notify||{},th=s.thresholds||{};
  window.__assistEnabled = !(s.assist && s.assist.enabled === false);
  $('#settings-box').innerHTML=
    grp('models','模型接入',
      '<div class="form-grid">'+
        fld('接口地址 base_url','set-base_url',m.base_url,{full:true,ph:'https://api.openai.com/v1'})+
        fld('API Key','set-api_key','',{ph:m.api_key_set?'已保存，留空表示不修改':'填入 API Key',hint:'仅保存在本机 config.json'})+
        fld('判定模型 judge','set-judge_model',m.judge_model,{ph:'gpt-4o-mini'})+
        fld('生成模型 writer','set-writer_model',m.writer_model,{ph:'gpt-4o-mini'})+
        fld('超时（秒）','set-timeout',m.timeout,{num:true})+
        chk('使用演示模型（不调用真实 LLM）','set-use_fake',m.use_fake,'关闭后使用上面的地址与 Key 调用真实模型')+
      '</div>')+
    grp('business','业务画像',
      '<div class="form-grid">'+
        fld('品牌/产品名称','set-brand',b.brand)+
        fld('产品和服务','set-offer',b.offer,{full:true,area:true})+
        fld('目标客户画像','set-icp',b.icp,{full:true,area:true})+
        fld('价格政策','set-price_policy',b.price_policy,{full:true,area:true,hint:'写清楚报价规则、可让幅度与底线，价格越权的拦截依据来自这里'})+
        fld('其他','set-extra',b.extra,{full:true,area:true,hint:'补充给模型的业务背景，例如交期、产能、案例、售后承诺等'})+
      '</div>')+
    grp('assist','AI 悬浮助手',
      chk('开启常驻悬浮窗','set-assist_enabled',!s.assist||s.assist.enabled!==false,'勾选或取消立即生效，无需再点保存；关闭后悬浮窗隐藏，会话采集与话术生成不可用')+
      selFld('默认采集通道','set-assist_channel',(s.assist&&s.assist.channel)||'wecom',[['wecom','企业微信（截图 OCR）'],['wechat','个人微信（wxauto 桌面自动化）']])+
      selFld('关闭主窗口时','set-assist_close_action',(s.assist&&s.assist.close_action)||'tray',[['tray','最小化到系统托盘（默认）'],['exit','直接退出程序']])+
      '<div class="hint" style="margin-top:10px;font-size:12.5px">悬浮窗常驻置顶，按住窗口任意空白处即可拖到桌面任意位置（不遮挡企微/微信窗口即可），默认展示企微/个微、采集会话、生成话术入口。先点「采集会话」同步该客户未入库的消息（对应窗口需处于前台），再点并列的「生成话术」查看 3 条建议；复制后请手动发送，不会自动发消息。采集前会先弹窗建议直接截图微信聊天记录导入。</div>')+
    grp('thresholds','提醒与阈值',
      '<div class="form-grid">'+
        fld('提醒 Webhook','set-webhook_url',n.webhook_url,{full:true,ph:'企业微信/钉钉机器人地址，可留空'})+
        chk('提醒演练模式（不真正推送）','set-notify_dry_run',n.dry_run)+
        fld('初始温度','set-base_temp',th.base_temp,{num:true})+
        fld('销售机会温度','set-sales_temp',th.sales_temp,{num:true})+
        fld('临门一脚温度','set-closing_temp',th.closing_temp,{num:true})+
      '</div>')+
    '<div style="display:flex;gap:10px;margin-top:22px;align-items:center">'+
      '<button class="btn primary" data-act="settings-save">保存并生效</button>'+
      '<button class="btn" data-act="settings-reload">放弃修改</button>'+
      '<span class="muted" style="font-size:12px">保存后立即重建模型连接与渠道</span>'+
    '</div>';
}
function v(id){const el=document.getElementById(id);return el?el.value:'';}
function vc(id){const el=document.getElementById(id);return !!(el&&el.checked);}
async function saveSettings(){
  const btn=document.querySelector('[data-act="settings-save"]');
  if(btn){btn.disabled=true;btn.innerHTML='<span class="loading"></span> 保存中';}
  const payload={
    models:{base_url:v('set-base_url'),api_key:v('set-api_key'),judge_model:v('set-judge_model'),writer_model:v('set-writer_model'),timeout:v('set-timeout'),use_fake:vc('set-use_fake')},
    business:{brand:v('set-brand'),offer:v('set-offer'),icp:v('set-icp'),price_policy:v('set-price_policy'),extra:v('set-extra')},
    notify:{webhook_url:v('set-webhook_url'),dry_run:vc('set-notify_dry_run')},
    thresholds:{base_temp:v('set-base_temp'),sales_temp:v('set-sales_temp'),closing_temp:v('set-closing_temp')},
    assist:{enabled:vc('set-assist_enabled'),channel:v('set-assist_channel'),close_action:v('set-assist_close_action')}
  };
  const wasAssistOn = window.__assistEnabled !== false;
  const assistEnabled = vc('set-assist_enabled');
  try{const s=await api('/api/settings',payload);clearWhere(k=>k.indexOf('set-')===0);renderSettings(s);settingsLoaded=true;
    const applied=!(s.assist&&s.assist.applied===false);
    toast(applied?'设置已保存并生效':'设置已保存，但悬浮窗未能即时显示/隐藏，请用上方开关重试','ok');
    loadState();
    if(applied&&wasAssistOn&&!assistEnabled){alert('已关闭 AI 悬浮助手：会话采集与话术生成将不可用，可随时回到此处重新开启。');}
  }
  catch(e){toast(e.message,'err');if(btn){btn.disabled=false;btn.textContent='保存并生效';}}
}
function listBlock(v){
  if(Array.isArray(v))return '<ul style="margin:6px 0 0 18px;padding:0">'+v.map(x=>'<li>'+esc(typeof x==='object'?(x.objection?x.objection+' → '+x.response:JSON.stringify(x)):x)+'</li>').join('')+'</ul>';
  return '<div style="white-space:pre-wrap">'+esc(v||'—')+'</div>';
}
function block(title,content){return '<div style="margin-bottom:14px"><div style="font-size:12.5px;font-weight:700;color:var(--muted);margin-bottom:4px">'+esc(title)+'</div><div class="note">'+content+'</div></div>';}

async function openCallScript(){
  if(!curCustomer)return;
  try{
    const r=await api('/api/call-script/'+curCustomer,{});
    const sc=r.script||{};
    const body=block('开场白',esc(sc.opening||'—'))+
      block('需求确认',listBlock(sc.confirm_needs))+
      block('异议应对',listBlock(sc.objection_handling))+
      block('下一步',esc(sc.next_step||'—'))+
      (sc.tips?'<div class="muted" style="font-size:12px">提示：'+esc(Array.isArray(sc.tips)?sc.tips.join('；'):sc.tips)+'</div>':'')+
      '<div class="section-title" style="margin-top:18px">记录通话</div><div class="form-grid">'+
      fld('通话总结','log-summary','',{full:true,area:true,ph:'客户关心什么、结论是什么'})+
      selFld('通话结果','log-outcome','',[['','请选择'],['connected','已接通'],['no_answer','未接通'],['callback','约定回访'],['deal','达成意向']])+
      fld('时长（分钟）','log-duration','',{num:true})+'</div>';
    openModal('电话逐字稿 · '+(curSession.display_name||''),body,
      '<button class="btn" data-act="close-modal">关闭</button><button class="btn primary" data-act="modal-log-call">保存通话记录</button>','logcall:'+curCustomer);
  }catch(e){toast(e.message,'err');}
}

/* ---------- 报价助手 ---------- */
async function openQuoteAssist(){
  if(!curCustomer)return;
  try{
    const r=await api('/api/customer/'+curCustomer+'/quote');
    const q=r.quote||{};
    const body=block('报价判定',q.can_quote?'<span class="badge b-wechat">前置信息基本齐全，可人工报价</span>':'<span class="badge b-danger">缺失 '+(q.missing_count||0)+' 项（阈值 '+(q.threshold||0)+'），先提问不报价</span>')+
      block('已具备',listBlock(q.present||[]))+
      block('仍缺失',listBlock(q.missing||[]))+
      (q.questions&&q.questions.length?block('建议先问',listBlock(q.questions)):'')+
      block('可参考档位',(q.tiers&&q.tiers.length)?listBlock(q.tiers.map(t=>t.name+'：'+t.detail)):'<span class="muted">未配置档位</span>')+
      (q.price_policy?'<div class="field"><label>报价政策</label><div class="note">'+esc(q.price_policy)+'</div></div>':'')+
      '<div class="muted" style="font-size:12px;margin-top:8px">'+esc(q.next_step||'')+'</div>';
    openModal('报价助手 · '+(curSession.display_name||''),body,'<button class="btn" data-act="close-modal">关闭</button>');
  }catch(e){toast(e.message,'err');}
}

/* ---------- 异议库 ---------- */
async function loadObjections(){
  const box=$('#objection-list');if(!box)return;
  try{
    const r=await api('/api/objections');
    const rows=r.objections||[];
    box.innerHTML=rows.length?rows.map(o=>{
      const sn=(o.snippets||[]).map(s=>'<div class="note" style="margin-top:6px"><b>'+esc(s.heading||s.file||'')+'</b><div class="hint" style="white-space:pre-wrap">'+esc(s.body||'')+'</div></div>').join('');
      return '<div class="row-item"><div class="row-main"><div class="t">'+esc(o.objection||'')+'<span class="pill">'+o.count+' 次</span><span class="pill">成交 '+o.won+'</span><span class="pill">成交率 '+(o.rate||0)+'%</span></div>'+sn+'</div></div>';
    }).join(''):'<div class="empty">暂无异议数据，先导入存量聊天记录或等待客户对话分析</div>';
  }catch(e){box.innerHTML='<div class="empty">加载失败：'+esc(e.message)+'</div>';}
}

/* ---------- 主题切换 ---------- */
let _themeSwitchTimer=0;
function applyTheme(t,persist){
  if(t!=='dark')t='light';
  const root=document.documentElement;
  if(root.getAttribute('data-theme')!==t){
    root.classList.add('theme-switching');
    root.setAttribute('data-theme',t);
    clearTimeout(_themeSwitchTimer);
    _themeSwitchTimer=setTimeout(()=>root.classList.remove('theme-switching'),80);
  }
  const b=$('#theme-toggle');
  if(b){b.setAttribute('aria-pressed',t==='dark'?'true':'false');b.title=t==='dark'?'切换到亮色主题':'切换到暗色主题';}
  if(persist){
    try{localStorage.setItem('hh-theme',t);}catch(e){}
    api('/api/assist/theme',{theme:t}).catch(()=>{}); // 悬浮窗跟随主界面主题（后端中转）
  }
}
function toggleTheme(){
  const dark=document.documentElement.getAttribute('data-theme')==='dark';
  applyTheme(dark?'light':'dark',true);
  toast(dark?'已切换到亮色主题':'已切换到暗色主题','ok');
}

async function handleAction(act,el){
  if(act==='nav'){switchView(el.dataset.view);return;}
  if(act==='theme'){toggleTheme();return;}
  if(act==='ask-toggle'){toggleAsk();return;}
  if(act==='ask-close'){closeAsk();return;}
  if(act==='ask-clear'){clearAsk();return;}
  if(act==='ask-send'){await askSend();return;}
  if(act==='ask-quick'){
    const q=ASK_QUICK[Number(el.dataset.i)||0]||el.textContent||'';
    await askSend(q);
    return;
  }
  if(act==='close-modal'){closeModal();return;}
  if(act==='open-session'){switchView('sessions');await openSession(el.dataset.id);return;}
  if(act==='open-pending'){openPending(el.dataset.id);return;}
  if(act==='copy-pending'){await copyPendingText(el.dataset.id);return;}
  if(act==='pending-sent'){await quickApprove(el.dataset.id);return;}
  if(act==='approve-pending'){await approvePending(el.dataset.id,pendingText(el.dataset.id),curPendingVariant);return;}
  if(act==='reject-pending'){await rejectPending(el.dataset.id);return;}
  if(act==='use-variant'){
    const p=curPending||{};const idx=Number(el.dataset.idx);const vv=(p.variants||[])[idx];
    if(vv&&$('#pending-text')){const pta=$('#pending-text');pta.value=vv.text||'';draftSaveEl(pta);curPendingVariant=String(vv.label||('版本 '+(idx+1)));}
    return;
  }
  if(act==='task-done'){
    try{await api('/api/task/'+el.dataset.id+'/done',{});toast('任务已完成','ok');await loadState();if(curCustomer)await openSession(curCustomer);}catch(e){toast(e.message,'err');}return;
  }
  if(act==='import-view'){
    try{
      const r=await api('/api/import/'+el.dataset.id);
      const im=r.import||{},turns=(im.transcript||'').split(/\n+/).filter(Boolean);
      openModal('导入预览：'+(im.name||'未命名'),'<div class="hint" style="margin-bottom:10px">'+chLabel(im.channel)+' · '+(im.messages||0)+' 条 · '+esc(im.source||'')+' · '+fmt(im.created_at)+'</div><div style="max-height:52vh;overflow:auto;display:flex;flex-direction:column;gap:6px">'+turns.map(l=>'<div class="note" style="white-space:pre-wrap">'+esc(l)+'</div>').join('')+'</div>','<button class="btn" data-act="close-modal">关闭</button>');
    }catch(e){toast(e.message,'err');}return;
  }
  if(act==='session-opening'){
    el.disabled=true;const old=el.textContent;el.innerHTML='<span class="loading"></span> 生成中';
    try{const r=await api('/api/opening/'+curCustomer,{});const ta=$('#composer');if(ta){ta.value=r.opening||'';draftSaveEl(ta);ta.focus();}toast('开场白已生成，可编辑后复制，再手动粘贴发送','ok');}
    catch(e){toast(e.message,'err');}finally{el.disabled=false;el.textContent=old;}return;
  }
  if(act==='session-call'){await openCallScript();return;}
  if(act==='session-quote'){await openQuoteAssist();return;}
  if(act==='composer-copy'){
    const ta=$('#composer');const text=ta?(ta.value||''):'';
    if(!text.trim()){toast('输入框是空的，没有可复制的内容','err');return;}
    const ok=await copyText(text);
    toast(ok?'已复制到剪贴板，请手动粘贴到聊天窗口':'复制失败，请手动选中文字复制',ok?'ok':'err');return;
  }
  if(act==='session-send'){
    const ta=$('#composer');const text=ta?ta.value.trim():'';
    if(!text){toast('请输入你已经发出的内容','err');return;}
    const ok=await copyText(text);
    try{
      await api('/api/send',{customer_id:curCustomer,text:text});
      if(ta){ta.value='';draftClearEl(ta);}
      toast(ok?'话术已复制，请手动粘贴发送；本条已记录为人工发送':'复制失败，请手动选中文本发送；本条已记录为人工发送','ok');
      await openSession(curCustomer);
    }catch(e){toast(e.message,'err');}return;
  }
  if(act==='session-won'){
    const body='<div class="form-grid">'+fld('成交金额','won-amount',(curSession&&curSession.deal_amount)||'',{num:true})+
      fld('成交日期','won-date',new Date().toISOString().slice(0,10))+'</div>'+fld('备注','won-note','',{full:true,area:true});
    openModal('标记成交 · '+(curSession.display_name||''),body,'<button class="btn" data-act="close-modal">取消</button><button class="btn ok" data-act="modal-won">确认成交</button>','won:'+curCustomer);return;
  }
  if(act==='session-lost'){
    const body=fld('流失原因','lost-reason','',{full:true,ph:'如：价格、交期、选了竞品'})+fld('备注','lost-note','',{full:true,area:true});
    openModal('标记流失 · '+(curSession.display_name||''),body,'<button class="btn" data-act="close-modal">取消</button><button class="btn danger" data-act="modal-lost">确认流失</button>','lost:'+curCustomer);return;
  }
  if(act==='modal-won'){
    try{await api('/api/won/'+curCustomer,{amount:v('won-amount'),deal_date:v('won-date'),note:v('won-note')});toast('已记录成交','ok');closeModal();await loadState();await openSession(curCustomer);}catch(e){toast(e.message,'err');}return;
  }
  if(act==='modal-lost'){
    try{await api('/api/lost/'+curCustomer,{reason:v('lost-reason'),note:v('lost-note')});toast('已记录流失','ok');closeModal();await loadState();await openSession(curCustomer);}catch(e){toast(e.message,'err');}return;
  }
  if(act==='modal-log-call'){
    const summary=v('log-summary').trim();if(!summary){toast('请填写通话总结','err');return;}
    try{await api('/api/log-call/'+curCustomer,{summary:summary,outcome:v('log-outcome'),duration:v('log-duration')});toast('通话记录已保存','ok');closeModal();await loadState();await openSession(curCustomer);}catch(e){toast(e.message,'err');}return;
  }
  if(act==='import-text'){
    openModal('建议用截图导入聊天记录',
      '<div class="field"><label>推荐方式：截图微信聊天记录导入</label><div class="hint" style="line-height:1.8">直接把微信 / 企业微信里与客户的聊天记录截图，通过「上传截图识别」导入，识别更完整，也能避免复制文本时遗漏消息或混淆说话人。</div></div>'+
      '<div class="field" style="margin-top:12px"><label>截图要点</label><ul style="margin:0 0 0 18px;padding:0;line-height:1.9"><li>让目标客户的聊天窗口处于前台，避免遮挡或切到别的会话</li><li>逐屏滚动截图，尽量覆盖完整上下文</li><li>截图识别后同样先进入待确认队列，核对摘要无误再入库</li></ul></div>',
      '<button class="btn" data-act="close-modal">取消</button><button class="btn" data-act="guide-import-confirm">仍用文本导入</button><button class="btn primary" data-act="guide-shot" data-origin="import">去上传截图</button>');
    return;
  }
  if(act==='guide-import-confirm'){closeModal();await doImportText(null);return;}
  if(act==='guide-recapture-confirm'){closeModal();await doRecapture(null);return;}
  if(act==='extract-scan'||act==='extract-start'){
    if(el){const t=el.textContent;el.disabled=true;el.innerHTML='<span class="loading"></span> 检测中…';
      try{await loadExtractInfo(true);}finally{el.disabled=false;el.textContent=t;}}
    else await loadExtractInfo(true);
    return;
  }
  if(act==='extract-run'){await doExtractRun(el);return;}
  if(act==='extract-manual'){
    const ch=el.dataset.channel||'';
    extractUnsupportedModal(ch, '当前环境暂时无法直接读取本机'+ (ch==='wechat'?'个人微信':'企业微信') +'记录，请改用下面的文本或截图上传方式。');
    return;
  }
  if(act==='extract-use-text'){
    closeModal();switchView('imports');
    const ta=$('#imp-text');if(ta){ta.scrollIntoView({block:'center'});ta.focus();}
    toast('请把聊天记录粘贴到下方文本框后提交','ok');
    return;
  }
  if(act==='import-file'){const f=$('#imp-file');if(f)f.click();return;}
  if(act==='guide-shot'){
    const origin=el.dataset.origin||'';
    if(origin==='recapture'){
      const s=(curSession&&curSession.session)||curSession||{};
      if(s.display_name&&$('#imp-name')){$('#imp-name').value=s.display_name;draftSaveEl($('#imp-name'));}
      if(s.channel&&$('#imp-channel')){$('#imp-channel').value=s.channel;draftSaveEl($('#imp-channel'));}
      if(s.customer_source&&$('#imp-source')){
        const opt=Array.from($('#imp-source').options||[]).find(o=>o.value===s.customer_source);
        if(opt){$('#imp-source').value=s.customer_source;draftSaveEl($('#imp-source'));}
      }
    }
    closeModal();switchView('imports');
    const f=$('#imp-file');if(f)f.click();
    return;
  }
  if(act==='import-approve'||act==='import-reject'){
    const id=el.dataset.id;const action=act==='import-approve'?'approve':'reject';
    try{await api('/api/import/'+id+'/'+action,{});toast(action==='approve'?'已入库':'已放弃','ok');await loadState();}catch(e){toast(e.message,'err');}return;
  }
  if(act==='knowledge-approve'||act==='knowledge-reject'){
    const id=el.dataset.id;const action=act==='knowledge-approve'?'approve':'reject';
    try{await api('/api/knowledge/'+id+'/'+action,{});toast('操作成功','ok');await loadKnowledge();await loadState();}catch(e){toast(e.message,'err');}return;
  }
  if(act==='source-manager'){openSourceManager();return;}
  if(act==='source-add-row'){
    const box=$('#src-rows');if(!box)return;
    const tmp=document.createElement('div');tmp.innerHTML=sourceRow('','','');
    const row=tmp.firstElementChild;if(row)box.appendChild(row);
    saveSourceDraft();
    return;
  }
  if(act==='source-del-row'){
    const row=el.closest('.src-row');if(!row)return;
    const old=(row.dataset.old||'').trim();const name=(row.querySelector('.src-name')?.value||old||'').trim();
    if(!old){row.remove();saveSourceDraft();return;}
    if(!confirm('确定删除客户来源「'+name+'」？已有客户上的来源标记不会被清空。'))return;
    try{
      const r=await api('/api/customer-sources/delete',{name:old});
      if(r.ok===false){toast(r.error||'删除失败','err');return;}
      state.customer_sources=r.customer_sources||[];
      row.remove();saveSourceDraft();renderImportSources();toast('已删除来源','ok');
    }catch(e){toast(e.message,'err');}return;
  }
  if(act==='source-save-all'){
    const rows=$$('#src-rows .src-row');const jobs=[];
    for(const row of rows){
      const old=(row.dataset.old||'').trim();
      const name=(row.querySelector('.src-name')?.value||'').trim();
      const note=(row.querySelector('.src-note')?.value||'').trim();
      if(!name){if(old){toast('来源名称不能为空：'+old,'err');return;}continue;}
      jobs.push({name:name,note:note,old_name:old});
    }
    if(!jobs.length){toast('请先填写来源名称','err');return;}
    el.disabled=true;const oldTxt=el.textContent;el.textContent='保存中…';
    try{
      let last=null;
      for(const job of jobs){
        const r=await api('/api/customer-sources/save',job);
        if(r.ok===false){toast(r.error||'保存失败','err');return;}
        last=r;
      }
      state.customer_sources=(last&&last.customer_sources)||state.customer_sources;
      draftClear('srcmgr');closeModal();renderImportSources();await loadState();toast('客户来源已保存','ok');
    }catch(e){toast(e.message,'err');}finally{el.disabled=false;el.textContent=oldTxt;}return;
  }
  if(act==='kb-mode'){
    const mode=el.dataset.mode||'text';
    applyKbMode(mode);
    try{localStorage.setItem('hh-kb-mode',mode);}catch(e){}
    return;
  }
  if(act==='knowledge-feed'){
    const mode=(($('#kb-mode .seg-btn.active')||{}).dataset||{}).mode||'text';
    const payload={topic:v('kb-topic'),agent_id:v('kb-agent'),distill:$('#kb-distill')?!!$('#kb-distill').checked:true};
    let displayText='';
    if(mode==='text'){
      const text=v('kb-text').trim();
      if(!text){toast('请粘贴要投喂的内容','err');return;}
      payload.kind='text';payload.text=text;displayText=text;
    }else if(mode==='url'){
      const url=v('kb-url').trim();
      if(!url){toast('请输入要投喂的链接','err');return;}
      payload.kind='url';payload.url=url;displayText=url;
    }else{
      const f=$('#kb-file');if(!f||!f.files||!f.files.length){toast('请选择要上传的文件','err');return;}
      const file=f.files[0];
      if(file.size>20*1024*1024){toast('文件不能超过 20MB','err');return;}
      el.disabled=true;const oldTxt=el.textContent;el.innerHTML='<span class="loading"></span> 读取文件';
      try{
        const dataUrl=await new Promise((resolve,reject)=>{
          const fr=new FileReader();
          fr.onload=()=>resolve(String(fr.result||''));
          fr.onerror=()=>reject(new Error('文件读取失败'));
          fr.readAsDataURL(file);
        });
        payload.kind='file';payload.file=dataUrl;payload.filename=file.name;
        el.innerHTML='<span class="loading"></span> 解析中';
        const r=await api('/api/knowledge/feed',payload);
        if(r.ok===false){toast(r.error||'投喂失败','err');if(r.feed||r.auto)applyKnowledge(r);return;}
        applyKnowledge(r);toast('已投喂并入库'+(r.learned?'，沉淀 '+r.learned+' 条打法':''),'ok');
        f.value='';const fn=$('#kb-file-name');if(fn)fn.textContent='支持 txt / md / docx / pdf / xlsx / csv，单文件不超过 20MB';
      }catch(e){toast(e.message,'err');}finally{el.disabled=false;el.textContent=oldTxt;}
      return;
    }
    el.disabled=true;const oldTxt=el.textContent;el.innerHTML='<span class="loading"></span> 处理中';
    try{
      const r=await api('/api/knowledge/feed',payload);
      if(r.ok===false){toast(r.error||'投喂失败','err');if(r.feed||r.auto)applyKnowledge(r);return;}
      if(mode==='text'){const ta=$('#kb-text');if(ta){ta.value='';draftClearEl(ta);}}
      if(mode==='url'){const ua=$('#kb-url');if(ua){ua.value='';draftClearEl(ua);}}
      applyKnowledge(r);toast('已投喂并入库'+(r.learned?'，沉淀 '+r.learned+' 条打法':''),'ok');
    }catch(e){toast(e.message,'err');}finally{el.disabled=false;el.textContent=oldTxt;}return;
  }
  if(act==='knowledge-delete'){
    const id=el.dataset.id;
    if(!confirm('确定删除这条知识？'))return;
    try{const r=await api('/api/knowledge/'+id+'/delete',{});applyKnowledge(r);toast('已删除','ok');}catch(e){toast(e.message,'err');}return;
  }
  if(act==='settings-save'){await saveSettings();return;}
  if(act==='settings-reload'){clearWhere(k=>k.indexOf('set-')===0);await loadSettings();toast('已重新载入','ok');return;}
  if(act==='rp-start'){
    try{const r=await api('/api/roleplay/start',{scenario:v('rp-scenario'),difficulty:v('rp-difficulty')});state.roleplay=r.roleplay;const t=$('#rp-text');if(t)t.value='';draftClear('rp-text');renderRoleplay();toast('陪练已开始','ok');}catch(e){toast(e.message,'err');}return;
  }
  if(act==='rp-reply'){
    const text=v('rp-text').trim();if(!text){toast('请输入你的回复','err');return;}
    try{const r=await api('/api/roleplay/reply',{text:text});state.roleplay=r.roleplay;const t0=$('#rp-text');if(t0)t0.value='';draftClear('rp-text');renderRoleplay();const t=$('#rp-text');if(t)t.focus();}catch(e){toast(e.message,'err');}return;
  }
  if(act==='rp-finish'){
    try{const r=await api('/api/roleplay/finish',{});state.roleplay=r.roleplay;const t0=$('#rp-text');if(t0)t0.value='';draftClear('rp-text');renderRoleplay();toast('评分完成','ok');}catch(e){toast(e.message,'err');}return;
  }
  if(act==='open-analysis'){curAnalysis=curCustomer;switchView('analysis');return;}
  if(act==='analysis-pick'){curAnalysis=Number(el.dataset.id);renderAnalysisList();loadAnalysis();return;}
  if(act==='analysis-stage'){
    const st=el.dataset.stage||'';
    analysisStageFilter=(!st||analysisStageFilter===st)?'':st;
    renderAnalysisList();
    return;
  }
  if(act==='analysis-refresh'){
    if(!curAnalysis){toast('请先选择客户','err');return;}
    el.disabled=true;const old=el.textContent;el.innerHTML='<span class="loading"></span> 分析中';renderAnalysisLoading();
    try{const r=await api('/api/customer/'+curAnalysis+'/analysis',{});renderAnalysisResult(r);renderAnalysisList();toast('已重新分析','ok');}
    catch(e){toast(e.message,'err');}
    finally{el.disabled=false;el.textContent=old;}
    return;
  }
  if(act==='note-add'){
    const txt=(v('note-input')||'').trim();
    if(!txt){toast('请先填写补充信息','err');return;}
    if(!curAnalysis){toast('请先选择客户','err');return;}
    el.disabled=true;const old=el.textContent;el.innerHTML='<span class="loading"></span> 修订中';
    try{
      await api('/api/customer/'+curAnalysis+'/notes',{body:txt});
      const ta=$('#note-input');if(ta){ta.value='';draftClearEl(ta);}
      await loadAnalysis();toast('已补充，结论已修订','ok');
    }catch(e){toast(e.message,'err');el.disabled=false;el.textContent=old;}
    return;
  }
  if(act==='note-del'){
    el.disabled=true;
    try{await api('/api/note/'+el.dataset.id+'/delete',{});await loadAnalysis();toast('已删除补充信息','ok');}
    catch(e){toast(e.message,'err');el.disabled=false;}
    return;
  }
  if(act==='agent-new'){openAgentModal({});return;}
  if(act==='agent-edit'){
    const id=el.dataset.id;
    const d=window.__agentData||{};
    const agents=d.agents||[];
    const a=agents.find(x=>String(x.id)===String(id))||d.agent||{};
    openAgentModal(a);return;
  }
  if(act==='agent-select'){
    try{await api('/api/agent/select',{agent_id:el.dataset.id});await loadAgent();}catch(e){toast(e.message,'err');}return;
  }
  if(act==='agent-delete'){
    const id=el.dataset.id;
    if(!confirm('确定删除该智能体？其打法库将一并移除（至少保留一个智能体）。'))return;
    el.disabled=true;
    try{
      const r=await api('/api/agent/delete',{agent_id:id});
      if(r.ok===false){toast(r.error||'删除失败','err');el.disabled=false;return;}
      toast('已删除','ok');await loadAgent();
    }catch(e){toast(e.message,'err');el.disabled=false;}
    return;
  }
  if(act==='modal-agent-save'){
    const payload={
      agent_id:el.dataset.id||'',
      name:v('am-name').trim()||'未命名智能体',
      scenario:v('am-scenario'),
      enabled:!!$('#am-enabled')&&$('#am-enabled').checked,
      auto_learn:!!$('#am-auto_learn')&&$('#am-auto_learn').checked,
      max_items:Number(v('am-max_items'))||6,
      role:v('am-role'),goals:v('am-goals'),style:v('am-style'),
      rules:v('am-rules'),avoid:v('am-avoid'),
    };
    el.disabled=true;el.textContent='保存中…';
    try{
      const r=await api('/api/agent/settings',payload);
      if(r.ok===false){toast(r.error||'保存失败','err');el.disabled=false;return;}
      renderAgent(r);closeModal();await loadAgent();toast('智能体设定已保存','ok');
    }catch(e){toast(e.message,'err');el.disabled=false;}
    return;
  }
  if(act==='agent-add'){
    const body=(v('ag-item')||'').trim();
    if(!body){toast('请填写打法内容','err');return;}
    el.disabled=true;el.innerHTML='<span class="loading"></span> 添加中';
    const ag=(window.__agentData&&window.__agentData.agent)||{};
    try{
      const r=await api('/api/agent/add',{body:body,topic:v('ag-item-topic').trim(),agent_id:ag.id||''});
      if(r.ok===false){toast(r.error||'添加失败','err');el.disabled=false;el.textContent='手动添加打法';return;}
      clearScope('agent-feed:'+(ag.id||''));renderAgent(r);toast('已添加打法','ok');
    }catch(e){toast(e.message,'err');el.disabled=false;el.textContent='手动添加打法';}
    return;
  }
  if(act==='agent-item'){
    el.disabled=true;
    try{
      const r=await api('/api/agent/item',{id:Number(el.dataset.id),status:el.dataset.status});
      renderAgent(r);toast(el.dataset.status==='disabled'?'已停用该打法':'已恢复该打法','ok');
    }catch(e){toast(e.message,'err');el.disabled=false;}
    return;
  }
  if(act==='session-delete'){
    const s=(curSession&&curSession.session)||curSession||{};
    const name=s.display_name||('客户 #'+curCustomer);
    const body='<div class="hint" style="margin-bottom:10px">将永久删除该客户的<strong>全部信息</strong>，删除后不可恢复：</div>'+
      '<ul style="margin:0 0 12px 18px;padding:0;line-height:1.9"><li>客户资料与会话状态</li><li>全部聊天记录（含已导入 / 采集的消息）</li><li>待人工确认队列、任务、客户分析和编辑记录</li><li>客户备注与长期画像资料</li></ul>'+
      '<div class="note">确认删除客户「'+esc(name)+'」及其所有资料？</div>';
    openModal('删除客户 · '+name,body,'<button class="btn" data-act="close-modal">取消</button><button class="btn danger" data-act="modal-session-delete">确认删除</button>');
    return;
  }
  if(act==='modal-session-delete'){
    const cid=curCustomer;if(!cid){toast('请先打开一位客户的会话','err');return;}
    el.disabled=true;el.textContent='删除中…';
    try{
      const r=await api('/api/session/'+cid+'/delete',{});
      if(r&&r.ok===false){toast(r.error||'删除失败','err');el.disabled=false;el.textContent='确认删除';return;}
      clearCustomerDrafts(cid);
      closeModal();curCustomer=0;curSession=null;
      const panel=$('#chat-panel');if(panel){panel.dataset.customer='';panel.innerHTML='<div class="empty" style="margin:auto">从左侧选择一位客户查看会话</div>';}
      await loadState();renderSessionsList();toast('客户及全部资料已删除','ok');
    }catch(e){toast(e.message,'err');el.disabled=false;el.textContent='确认删除';}
    return;
  }
  if(act==='msg-edit'){
    const mid=el.dataset.id;const raw=el.dataset.body||'';
    openModal('编辑消息',
      '<div class="field"><label>消息内容</label><textarea id="msg-edit-text" style="min-height:120px">'+esc(raw)+'</textarea><span class="hint">仅修改本程序记录的会话文本，不会改动微信 / 企业微信里的原始消息。</span></div>',
      '<button class="btn" data-act="close-modal">取消</button><button class="btn primary" data-act="modal-msg-save" data-id="'+mid+'">保存修改</button>','msg-edit:'+mid);
    return;
  }
  if(act==='modal-msg-save'){
    const mid=el.dataset.id;const text=(v('msg-edit-text')||'').trim();
    if(!text){toast('消息内容不能为空','err');return;}
    el.disabled=true;el.textContent='保存中…';
    try{
      const r=await api('/api/message/'+mid+'/update',{body:text});
      if(r&&r.ok===false){toast(r.error||'保存失败','err');el.disabled=false;el.textContent='保存修改';return;}
      toast('消息已修改','ok');closeModal();
      if(curCustomer)await openSession(curCustomer);
      await loadState();
    }catch(e){toast(e.message,'err');el.disabled=false;el.textContent='保存修改';}
    return;
  }
  if(act==='msg-delete'){
    const mid=el.dataset.id;const raw=el.dataset.body||'';
    const preview=raw.length>120?(raw.slice(0,120)+'…'):raw;
    openModal('删除消息',
      '<div class="hint" style="margin-bottom:10px">删除后不可恢复，确定要删除这条会话记录吗？</div><div class="note" style="white-space:pre-wrap">'+esc(preview||'（空）')+'</div>',
      '<button class="btn" data-act="close-modal">取消</button><button class="btn danger" data-act="modal-msg-delete" data-id="'+mid+'">确认删除</button>');
    return;
  }
  if(act==='modal-msg-delete'){
    const mid=el.dataset.id;
    el.disabled=true;el.textContent='删除中…';
    try{
      const r=await api('/api/message/'+mid+'/delete',{});
      if(r&&r.ok===false){toast(r.error||'删除失败','err');el.disabled=false;el.textContent='确认删除';return;}
      toast('消息已删除','ok');closeModal();
      if(curCustomer)await openSession(curCustomer);
      await loadState();
    }catch(e){toast(e.message,'err');el.disabled=false;el.textContent='确认删除';}
    return;
  }
  if(act==='session-edit'){openSessionEdit();return;}
  if(act==='session-recapture'){
    if(!curCustomer){toast('请先打开一位客户的会话','err');return;}
    const s=(curSession&&curSession.session)||curSession||{};
    openModal('建议用截图重新采集会话',
      '<div class="field"><label>推荐方式：截图微信聊天记录补充会话</label><div class="hint" style="line-height:1.8">自动采集只能读取当前处于前台的'+esc(chLabel(s.channel||'wecom'))+'聊天窗口，窗口不在前台或被遮挡时会失败。更稳妥的方式：把与客户的聊天记录逐屏截图，在「存量导入 → 上传截图识别」中导入，核对识别结果后即可补充该客户的会话记录。</div></div>'+
      '<div class="field" style="margin-top:12px"><label>注意事项</label><ul style="margin:0 0 0 18px;padding:0;line-height:1.9"><li>若自动采集，请先打开该客户的聊天窗口并保持在最前面</li><li>截图尽量覆盖完整上下文，一次可选择多张图片</li><li>自动采集不会读取后台窗口信息，也不会在读取失败时捏造内容</li></ul></div>',
      '<button class="btn" data-act="close-modal">取消</button><button class="btn" data-act="guide-recapture-confirm">仍要自动采集</button><button class="btn primary" data-act="guide-shot" data-origin="recapture">去上传截图</button>');
    return;
  }
  if(act==='modal-session-save'){
    const payload={
      display_name:v('se-display_name').trim(),
      channel:v('se-channel'),
      account:v('se-account').trim(),
      customer_source:v('se-customer_source'),
      customer_key:v('se-customer_key').trim(),
      stage:v('se-stage').trim(),
      intent:v('se-intent').trim(),
      temperature:Number(v('se-temperature'))||0,
      mode:v('se-mode').trim(),
      deal_amount:Number(v('se-deal_amount'))||0,
      deal_date:v('se-deal_date').trim(),
      lost_reason:v('se-lost_reason').trim(),
      script_variant:v('se-script_variant').trim(),
      next_followup:v('se-next_followup').trim(),
      action_type:v('se-action_type').trim(),
      pending_human:!!$('#se-pending_human')&&$('#se-pending_human').checked,
      won:!!$('#se-won')&&$('#se-won').checked,
      lost:!!$('#se-lost')&&$('#se-lost').checked,
    };
    const conf=v('se-confidence').trim();
    if(conf)payload.confidence=conf;
    el.disabled=true;el.textContent='保存中…';
    try{
      const r=await api('/api/session/'+curCustomer+'/update',payload);
      if(r.ok===false){toast(r.error||'保存失败','err');el.disabled=false;return;}
      closeModal();
      curSession=r.session;renderChat(r);
      if(currentView==='analysis'&&curAnalysis===curCustomer)await loadAnalysis();
      await loadState();toast('客户资料已保存','ok');
    }catch(e){toast(e.message,'err');el.disabled=false;}
    return;
  }
}

document.addEventListener('click',e=>{
  const el=e.target.closest('[data-act]');if(!el)return;
  handleAction(el.dataset.act,el).catch(err=>toast(err.message||'操作失败','err'));
});
document.addEventListener('toggle',e=>{
  const d=e.target;
  if(!d||!d.dataset||!d.dataset.group)return;
  if(d.open)settingsOpen.add(d.dataset.group);else settingsOpen.delete(d.dataset.group);
},true);
document.addEventListener('input',e=>{
  if(e.target&&e.target.tagName&&/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName))draftSaveEl(e.target);
  if(e.target.closest&&e.target.closest('#src-rows'))saveSourceDraft();
  if(e.target.id==='session-search'){renderSessionsList();scheduleSessionSearch();}
  if(e.target.id==='analysis-search')renderAnalysisList();
  if(e.target.id==='ask-input'){const t=e.target;t.style.height='auto';t.style.height=Math.min(t.scrollHeight,132)+'px';}
});
document.addEventListener('change',e=>{
  if(e.target&&e.target.tagName&&/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName))draftSaveEl(e.target);
  if(e.target.id==='session-chan'||e.target.id==='session-src'||e.target.id==='session-account')renderSessionsList();
  if(e.target.id==='analysis-chan'||e.target.id==='analysis-src'||e.target.id==='analysis-account')renderAnalysisList();
});
document.addEventListener('keydown',e=>{
  if(e.target.id==='ask-input'&&e.key==='Enter'&&!e.shiftKey&&!e.isComposing){
    e.preventDefault();
    askSend().catch(err=>toast(err.message||'发送失败','err'));
    return;
  }
  if(e.key==='Escape'&&askOpen&&!$('#modal').classList.contains('show')){closeAsk();return;}
  if(e.target.id==='rp-text'&&(e.ctrlKey||e.metaKey)&&e.key==='Enter'){
    e.preventDefault();
    handleAction('rp-reply',e.target).catch(err=>toast(err.message||'发送失败','err'));
  }
});
document.addEventListener('change',async e=>{
  if(e.target.id==='set-assist_enabled'){await toggleAssist(e.target);return;}
});
async function toggleAssist(el){
  const on=!!el.checked;
  el.disabled=true;
  try{
    const s=await api('/api/assist/settings',{enabled:on});
    window.__assistEnabled=on;
    if(s&&s.applied===false){
      el.checked=!on;window.__assistEnabled=!on;
      toast(on?'悬浮窗未能显示，请稍后重试':'悬浮窗未能隐藏，请稍后重试','err');
    }else{
      toast(on?'已开启 AI 悬浮助手，悬浮窗已置顶显示':'已关闭 AI 悬浮助手，悬浮窗已隐藏','ok');
      if(!on)alert('已关闭 AI 悬浮助手：会话采集与话术生成将不可用，可随时回到此处重新开启。');
    }
  }catch(err){
    el.checked=!on;window.__assistEnabled=!on;
    toast((err&&err.message)||'开关失败','err');
  }finally{el.disabled=false;}
}
$('#imp-file').addEventListener('change',async e=>{
  const file=e.target.files&&e.target.files[0];if(!file)return;
  $('#imp-file-name').textContent=file.name;
  const reader=new FileReader();
  reader.onload=async ()=>{
    try{
      await api('/api/import/image',{name:v('imp-name').trim()||('截图导入 '+new Date().toLocaleDateString('zh-CN')),image:String(reader.result),filename:file.name,channel:v('imp-channel'),customer_source:v('imp-source')});
      toast('截图已识别，等待确认入库','ok');await loadState();
    }catch(err){toast(err.message,'err');}
    e.target.value='';$('#imp-file-name').textContent='';
  };
  reader.readAsDataURL(file);
});
$('#kb-file').addEventListener('change',e=>{
  const fn=$('#kb-file-name');if(!fn)return;
  const file=e.target.files&&e.target.files[0];
  fn.textContent=file?(file.name+' · '+(file.size/1024/1024).toFixed(2)+' MB'):'支持 txt / md / docx / pdf / xlsx / csv，单文件不超过 20MB';
});


/* ---------- 指针光斑 / KPI 3D 倾斜 / 按钮涟漪 ---------- */
let _tilt=null,_tiltRaf=0,_spotRaf=0;
function _resetTilt(){
  if(!_tilt)return;
  _tilt.style.setProperty('--rx','0deg');
  _tilt.style.setProperty('--ry','0deg');
  _tilt=null;
}
document.addEventListener('pointermove',e=>{
  const card=e.target&&e.target.closest?e.target.closest('.kpi'):null;
  if(card!==_tilt){_resetTilt();_tilt=card;}
  if(card&&!_tiltRaf){
    const cx=e.clientX,cy=e.clientY;
    _tiltRaf=requestAnimationFrame(()=>{
      _tiltRaf=0;if(!_tilt)return;
      const r=_tilt.getBoundingClientRect();
      const px=(cx-r.left)/Math.max(r.width,1),py=(cy-r.top)/Math.max(r.height,1);
      _tilt.style.setProperty('--ry',((px-.5)*8).toFixed(2)+'deg');
      _tilt.style.setProperty('--rx',((.5-py)*8).toFixed(2)+'deg');
      _tilt.style.setProperty('--px',(px*100).toFixed(1)+'%');
      _tilt.style.setProperty('--py',(py*100).toFixed(1)+'%');
    });
  }
  if(!_spotRaf){
    const x=e.clientX,y=e.clientY;
    _spotRaf=requestAnimationFrame(()=>{
      _spotRaf=0;
      const s=document.documentElement.style;
      s.setProperty('--mx',x+'px');
      s.setProperty('--my',y+'px');
    });
  }
},{passive:true});
document.addEventListener('pointerleave',_resetTilt,{passive:true});

document.addEventListener('pointerdown',e=>{
  const el=e.target&&e.target.closest?e.target.closest('.btn,.icon-btn'):null;
  if(!el)return;
  const r=el.getBoundingClientRect();
  const d=Math.max(r.width,r.height);
  const s=document.createElement('span');
  s.className='ripple';
  s.style.width=s.style.height=d+'px';
  s.style.left=(e.clientX-r.left-d/2)+'px';
  s.style.top=(e.clientY-r.top-d/2)+'px';
  if(getComputedStyle(el).position==='static')el.style.position='relative';
  el.appendChild(s);
  setTimeout(()=>{if(s.parentNode)s.parentNode.removeChild(s);},680);
},{passive:true});

applyTheme(document.documentElement.getAttribute('data-theme'),true);

// 侧边栏折叠 / 展开
(function(){
  const body=document.body;
  function railApply(open){
    body.classList.toggle('nav-open',open);
    const lb=$('#fold-lb');if(lb)lb.textContent=open?'收起菜单':'展开菜单';
    const btn=$('#rail-fold');if(btn)btn.title=open?'收起菜单':'展开菜单';
    try{localStorage.setItem('hh-rail',open?'open':'fold');}catch(e){}
  }
  const btn=$('#rail-fold');
  if(btn)btn.addEventListener('click',function(){railApply(!body.classList.contains('nav-open'));});
  let saved=null;try{saved=localStorage.getItem('hh-rail');}catch(e){}
  railApply(saved==='open');
})();

draftRestore(document.body);
let _kbMode='text';try{_kbMode=localStorage.getItem('hh-kb-mode')||'text';}catch(e){}
applyKbMode(_kbMode);
// 局部重绘 / 弹窗 / 下拉选项后自动恢复草稿
new MutationObserver(muts=>{
  muts.forEach(m=>{
    m.addedNodes.forEach(n=>{
      if(!n||n.nodeType!==1)return;
      if(n.tagName==='OPTION'&&n.parentElement&&n.parentElement.tagName==='SELECT'){draftRestoreEl(n.parentElement);return;}
      draftRestore(n);
    });
  });
}).observe(document.body,{childList:true,subtree:true});

loadState();
setInterval(loadState,10000);

</script>
</body>
</html>
"""

INDEX_HTML = _TEMPLATE.replace("__BRAND_LOGO__", _brand_markup()).replace(
    "__FAVICON__", _favicon_markup()
)
