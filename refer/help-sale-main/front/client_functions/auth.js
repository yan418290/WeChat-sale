// 登录与请求(客户端 /console 与客户端主页共用)
//
// 为什么要单独一个文件:编排端(console.html)与业务端(client.html)是两个独立页面,
// 但都要"带令牌请求 + 401 弹登录 + 退出登录"。以前编排端自己写了一份不带令牌的 api(),
// 结果登录后进编排端全是 401。这里收成一份,两个页面都从这里取。

const HS_TOKEN_KEY = "hs_auth_token";
function hsToken() { try { return window.localStorage.getItem(HS_TOKEN_KEY) || ""; } catch (e) { return ""; } }
function hsAuthHeaders() { const t = hsToken(); return t ? { Authorization: "Bearer " + t } : {}; }
function hsClearToken() { try { window.localStorage.removeItem(HS_TOKEN_KEY); } catch (e) { /* 忽略 */ } }
function hsLogout() { hsClearToken(); location.reload(); }

/**
 * 登录门:未登录时把主界面藏起来,只显示登录卡片。
 * 以前是"整个界面先渲染好、再盖一层遮罩",看起来像系统加载完了却被挡住;现在未登录就不显示主界面。
 */
function hsSetAppVisible(visible) {
  document.querySelectorAll("[data-hs-app]").forEach(function (el) {
    el.style.display = visible ? "" : "none";
  });
  let mask = document.getElementById("hs-login-mask");
  if (visible) {
    if (mask) mask.remove();
    return;
  }
  if (mask) return;
  mask = document.createElement("div");
  mask.id = "hs-login-mask";
  mask.style.cssText = "position:fixed;inset:0;background:#0f172a;display:flex;align-items:center;justify-content:center;z-index:99999;padding:20px";
  document.body.appendChild(mask);
}

function hsShowLogin(message) {
  hsSetAppVisible(false);
  const mask = document.getElementById("hs-login-mask");
  if (!mask) return;
  const box = document.createElement("div");
  box.style.cssText = "background:#fff;border-radius:14px;padding:26px 28px;width:340px;box-shadow:0 24px 60px rgba(0,0,0,.35);font-size:14px";
  box.innerHTML =
    '<div style="font-size:17px;font-weight:700;margin-bottom:16px">助销 agent 平台</div>';
  const tip = document.createElement("div");
  tip.style.cssText = "color:#b91c1c;min-height:18px;margin-bottom:8px";
  tip.textContent = message || "";
  // 输入框不带占位/默认值,并关掉浏览器自动填充,避免框里出现"看起来是默认内容"的残留
  const user = document.createElement("input");
  user.type = "text";
  user.autocomplete = "off";
  user.style.cssText = "width:100%;box-sizing:border-box;padding:9px 11px;margin-bottom:8px;border:1px solid #cbd5e1;border-radius:8px;font-size:14px";
  const pass = document.createElement("input");
  pass.type = "password";
  pass.autocomplete = "new-password";
  pass.style.cssText = user.style.cssText;
  const btn = document.createElement("button");
  btn.textContent = "登录";
  btn.style.cssText = "width:100%;padding:10px 0;border:0;border-radius:8px;background:#2563eb;color:#fff;cursor:pointer;font-size:14px;margin-top:4px";
  const submit = async () => {
    tip.textContent = "";
    btn.disabled = true;
    try {
      const res = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: user.value.trim(), password: pass.value }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.token) throw new Error(data.message || ("HTTP " + res.status));
      window.localStorage.setItem(HS_TOKEN_KEY, data.token);
      location.reload();
    } catch (err) {
      tip.textContent = err && err.message ? err.message : "登录失败";
      btn.disabled = false;
    }
  };
  btn.addEventListener("click", submit);
  pass.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  box.appendChild(tip); box.appendChild(user); box.appendChild(pass); box.appendChild(btn);
  mask.innerHTML = "";
  mask.appendChild(box);
  user.focus();
}

async function hsEnsureLoggedIn() {
  const cfg = window.APP_CONFIG || {};
  if (cfg.authEnabled === false) { hsSetAppVisible(true); return true; }
  try {
    const res = await fetch("/api/v1/auth/me", { headers: Object.assign({}, hsAuthHeaders()) });
    if (res.ok) {
      const me = await res.json();
      if (me && me.authEnabled === false) { hsSetAppVisible(true); return true; }
      if (me && me.userId) { hsSetAppVisible(true); hsRenderLogout(me); return true; }
    }
  } catch (e) { /* 网络问题当作未登录处理 */ }
  hsClearToken();
  hsShowLogin("请先登录");
  return false;
}

/** 右下角:当前登录用户 + 退出。 */
function hsRenderLogout(me) {
  if (document.getElementById("hs-logout")) return;
  const wrap = document.createElement("div");
  wrap.id = "hs-logout";
  wrap.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:9998;display:flex;align-items:center;gap:8px;padding:6px 12px;border:1px solid #cbd5e1;border-radius:999px;background:#fff;color:#334155;font-size:12px;box-shadow:0 4px 14px rgba(15,23,42,.08)";
  const who = document.createElement("span");
  const name = (me && (me.username || me.userId)) || "已登录";
  const role = me && me.role === "admin" ? "管理员" : "成员";
  who.textContent = name + "(" + role + ")";
  const btn = document.createElement("button");
  btn.textContent = "退出登录";
  btn.style.cssText = "border:0;background:transparent;color:#2563eb;cursor:pointer;font-size:12px;font-family:inherit;padding:0";
  btn.addEventListener("click", hsLogout);
  wrap.appendChild(who); wrap.appendChild(btn);
  document.body.appendChild(wrap);
}

/** 统一请求:带令牌、20s 超时、401 回登录框。 */
async function api(path, opt) {
  const o = opt || {};
  const headers = Object.assign({}, hsAuthHeaders());
  if (o.body != null) headers["Content-Type"] = "application/json";
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(new Error("请求超时(20s),请重试")), 20000);
  try {
    const res = await fetch(path, Object.assign({}, o, { headers: Object.assign(headers, o.headers || {}), signal: ctrl.signal }));
    if (res.status === 401) { hsClearToken(); hsShowLogin("登录已过期,请重新登录"); }
    if (!res.ok) { let msg = "HTTP " + res.status; try { msg = (await res.json()).message || msg; } catch { } throw new Error(msg); }
    return res.json();
  } finally {
    clearTimeout(timer);
  }
}