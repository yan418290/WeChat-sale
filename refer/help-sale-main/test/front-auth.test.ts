import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * 前端"登录与请求"的静态契约(不跑浏览器,只做源码级断言)。
 *
 * 为什么需要:曾经 orchestration 页(console.html)自己写了一份不带 Authorization 的 api(),
 * 登录后进编排端满屏 401 —— 这类"两个页面各写一份、其中一份漏了令牌"的缺陷,
 * 光靠后端测试发现不了。这里把三条契约钉死:
 *   1) 认证只有一份实现(front/client_functions/auth.js),且会带 Bearer 头;
 *   2) 两个页面都加载了它(客户端走 CLIENT_FUNC_FILES,编排端走 SHARED_FUNCTIONS 占位);
 *   3) 登录输入框不带默认值与浏览器自动填充(避免"框里像是有默认内容")。
 */

const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const frontDir = path.join(repoRoot, "front");
const read = (p: string) => readFileSync(path.join(frontDir, p), "utf8");
const readBackend = (p: string) => readFileSync(path.join(repoRoot, p), "utf8");

describe("前端登录契约", () => {
	it("auth.js 提供带令牌的请求与登录门", () => {
		const auth = read("client_functions/auth.js");
		expect(auth).toContain("function hsAuthHeaders()");
		expect(auth).toContain("Authorization: \"Bearer \" + t");
		expect(auth).toContain("async function api(");
		expect(auth).toContain("function hsEnsureLoggedIn()");
		expect(auth).toContain("function hsShowLogin(");
	});

	it("客户端与编排端都不再各自实现登录逻辑(base.js 已不再持有令牌常量)", () => {
		expect(read("client_functions/base.js")).not.toContain("HS_TOKEN_KEY");
		expect(read("console.html")).not.toContain("async function api(");
		expect(read("console.html")).toContain("<!--SHARED_FUNCTIONS-->");
	});

	it("服务端把 auth.js 加进客户端脚本列表,并给编排端替换 SHARED_FUNCTIONS", () => {
		const app = readBackend("backend/app.ts");
		expect(app).toMatch(/CLIENT_FUNC_FILES\s*=\s*\["base\.js",\s*"auth\.js"/);
		expect(app).toContain("<!--SHARED_FUNCTIONS-->");
		expect(app).toContain("SHARED_FUNCTIONS");
	});

	it("登录输入框不带默认值与浏览器自动填充", () => {
		const auth = read("client_functions/auth.js");
		expect(auth).toContain('autocomplete = "off"');
		expect(auth).toContain('autocomplete = "new-password"');
		// 不再往输入框里塞默认文本(占位符/预填值)
		expect(auth).not.toMatch(/\.placeholder\s*=\s*"/);
		expect(auth).not.toMatch(/\.value\s*=\s*"[^"]+"/);
	});

	it("账号管理页的用户名/密码框同样不带默认内容", () => {
		const consoleHtml = read("console.html");
		// 用户名与密码框不再有看起来像"默认值"的占位文字
		expect(consoleHtml).not.toMatch(/id="newUserName"[^>]*placeholder/);
		expect(consoleHtml).not.toMatch(/id="newUserPass"[^>]*placeholder/);
		// 并关掉浏览器自动填充
		expect(consoleHtml).toMatch(/id="newUserName"[^>]*autocomplete="off"/);
		expect(consoleHtml).toMatch(/id="newUserPass"[^>]*autocomplete="new-password"/);
	});

	it("页面上不再展示部署形态提示条", () => {
		expect(readBackend("backend/app.ts")).not.toContain("deployInfo");
		expect(read("client.html")).not.toContain("deployBar");
		expect(read("console.html")).not.toContain("deployBar");
	});

	it("console 账号面板调的是账号管理接口(店长给店员开号)", () => {
		const consoleHtml = read("console.html");
		expect(consoleHtml).toContain("/api/v1/auth/users");
		expect(consoleHtml).toContain("userAddBtn");
		expect(consoleHtml).toContain("panel-users");
	});
});