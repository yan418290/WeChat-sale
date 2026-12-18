import { describe, expect, it } from "vitest";
import { assertMcpUrlAllowed } from "../backend/configs/mcp-url.js";

/**
 * 出站 MCP URL 白名单。
 *
 * 定位:URL 来自配置(部署方可信输入),所以这不是典型 SSRF;这里防的是"配置写错 / 把 MCP
 * 指向元数据服务或内网端口"这类误踩,成本很低、语义清楚。域名解析到内网不在这一层判断。
 */

const key = "mcp.servers[0].url";

describe("MCP 出站 URL:协议与凭证", () => {
	it("http/https 放行", () => {
		expect(assertMcpUrlAllowed("https://api.githubcopilot.com/mcp", key).hostname).toBe("api.githubcopilot.com");
		expect(assertMcpUrlAllowed("http://mcp.internal.example/api", key).hostname).toBe("mcp.internal.example");
	});

	it("非 http(s) 协议拒绝(file/ftp/ws 等)", () => {
		for (const bad of ["file:///etc/passwd", "ftp://x.example/a", "ws://x.example/mcp"]) {
			expect(() => assertMcpUrlAllowed(bad, key)).toThrow(/只支持 http\/https/);
		}
	});

	it("URL 里带账号密码拒绝(应改用 headers / pat)", () => {
		expect(() => assertMcpUrlAllowed("https://user:pw@x.example/mcp", key)).toThrow(/不要.*账号密码/);
	});

	it("非法 URL 拒绝", () => {
		expect(() => assertMcpUrlAllowed("not-a-url", key)).toThrow(/不是合法 URL/);
	});
});

describe("MCP 出站 URL:内网与回环", () => {
	it("回环 / 私有段 / 链路本地 默认拒绝", () => {
		const bad = [
			"http://127.0.0.1:3000/mcp",
			"http://localhost:3000/mcp",
			"http://10.0.0.5/mcp",
			"http://172.16.3.4/mcp",
			"http://192.168.1.10/mcp",
			"http://169.254.169.254/latest/meta-data", // 云元数据服务
			"http://[::1]:3000/mcp",
			"http://0.0.0.0/mcp",
		];
		for (const url of bad) expect(() => assertMcpUrlAllowed(url, key)).toThrow(/内网\/回环/);
	});

	it("公网地址不受影响(含 172.32 这类非私有段)", () => {
		expect(assertMcpUrlAllowed("https://mcp.example.com/mcp", key).hostname).toBe("mcp.example.com");
		expect(assertMcpUrlAllowed("http://172.32.0.1/mcp", key).hostname).toBe("172.32.0.1");
	});

	it("allowHosts 显式放行本机/内网(开发自建 MCP)", () => {
		const policy = { allowHosts: ["127.0.0.1", "localhost"] };
		expect(assertMcpUrlAllowed("http://127.0.0.1:3000/mcp", key, policy).port).toBe("3000");
		expect(assertMcpUrlAllowed("http://localhost:8080/mcp", key, policy).hostname).toBe("localhost");
		// 没放行的内网地址仍然拒绝
		expect(() => assertMcpUrlAllowed("http://10.1.2.3/mcp", key, policy)).toThrow(/内网\/回环/);
	});
});