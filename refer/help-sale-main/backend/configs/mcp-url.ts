/**
 * 出站 MCP URL 的白名单校验(SSRF 兜底)。
 *
 * 背景:MCP server 的 URL 来自**配置**(部署方可信输入),所以这不是"用户输入可被利用"的典型 SSRF;
 * 但配置写错、或有人把 MCP 指向元数据服务(169.254.169.254)这类内网地址时,出站请求会替我们踩坑。
 * 这里做的是"低成本、看得懂"的收口:协议只允许 http/https,主机不许是字面量的内网/回环/链路本地地址,
 * 也不许带用户名密码;域名是否解析到内网不在这里判断(那需要 DNS 解析,交给网络层的出站策略)。
 *
 * 想连本机开发用的 MCP(如 http://127.0.0.1:3000)时,把地址写进 mcp.allowHosts 显式放行即可。
 */
export interface McpUrlPolicy {
	/** 显式放行的主机(精确匹配,小写;用于本机/内网自建 MCP) */
	allowHosts?: string[];
}

/** 匹配"字面量内网/特殊地址":回环、私有段、链路本地、以及常见元数据地址。 */
function isPrivateHost(host: string): boolean {
	const h = host.replace(/^\[|\]$/g, "").toLowerCase();
	if (h === "localhost" || h.endsWith(".localhost")) return true;
	// IPv4:10/8、172.16/12、192.168/16、127/8、169.254/16、0.0.0.0
	const v4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
	if (v4) {
		const [a, b] = [Number(v4[1]), Number(v4[2])];
		if (a === 10 || a === 127 || a === 0) return true;
		if (a === 172 && b >= 16 && b <= 31) return true;
		if (a === 192 && b === 168) return true;
		if (a === 169 && b === 254) return true;
		return false;
	}
	// IPv6:回环 ::1、唯一本地 fc00::/7、链路本地 fe80::/10
	const v6 = h;
	if (v6 === "::1" || v6 === "::") return true;
	if (/^f[cd][0-9a-f]{2}:/.test(v6)) return true;
	if (/^fe[89ab][0-9a-f]:/.test(v6)) return true;
	return false;
}

/** 校验一个 MCP URL;不合法直接抛错(配置加载期就失败,不留到运行时)。 */
export function assertMcpUrlAllowed(rawUrl: string, keyPath: string, policy: McpUrlPolicy = {}): URL {
	let url: URL;
	try {
		url = new URL(rawUrl);
	} catch {
		throw new Error(`配置项 ${keyPath} 不是合法 URL:${rawUrl}`);
	}
	if (url.protocol !== "http:" && url.protocol !== "https:") {
		throw new Error(`配置项 ${keyPath} 只支持 http/https(当前:${url.protocol.replace(":", "")})`);
	}
	if (url.username || url.password) {
		throw new Error(`配置项 ${keyPath} 不要在 URL 里带账号密码(请用 headers / pat 传凭证)`);
	}
	const allow = (policy.allowHosts ?? []).map((h) => h.toLowerCase());
	if (allow.includes(url.hostname.toLowerCase())) return url;
	if (isPrivateHost(url.hostname)) {
		throw new Error(
			`配置项 ${keyPath} 指向内网/回环地址(${url.hostname}),默认拒绝以免误连元数据服务或内网端口。` +
				`确需连接请把主机加进 mcp.allowHosts。`,
		);
	}
	return url;
}