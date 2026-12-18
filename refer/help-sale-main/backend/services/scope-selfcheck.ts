/**
 * 启动自检:凡 readme.json 声明 requiresScope=true 的工具,其实现必须出现
 * DataScope 相关标记之一,否则视为「声明了归属要求却没接线」,仅告警不阻断启动。
 *
 * 另做反向扫描:凡是实现里碰到业务表名 / 业务仓储、但 readme.json 没声明
 * requiresScope=true 的工具,也告警(防「直读业务数据却漏声明」)。
 *
 * 只做静态源码检查(不 import、不执行工具),零副作用;调用方自行决定在哪里触发。
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { scanExternalTools, externalToolPaths } from "./external-tools.js";

/** 实现里出现任一标记即视为已接入 scope。 */
const SCOPE_MARKERS = ["ctx.scope", "scopeWhere", "canSeeSalesRow", "forceInjectScope"];

/**
 * 只认「SQL 语句里 FROM/JOIN/UPDATE/INTO 后跟业务表名」这一种形态。
 * 早期版本做纯表名文本匹配,把注释里「别把 agent_events 撑爆」、返回对象的
 * `{ customers: [] }` 键也算命中,导致知识库/图表类工具误报 6 条启动错误。
 */
const BUSINESS_TABLE_RE = /\b(?:from|join|update|into)\s+`?(customers|conversations|conversation_messages|next_step_tasks|deals|customer_tags|agent_events|kanban_cards)\b/i;
/**
 * 只认「按销售/账号归属」的仓储 import(crm / sales / agents)。
 * knowledge / keywords 等公共仓储不算业务数据;`crm/messages.js` 只是 withToolCache
 * 缓存工具,不是业务表仓储,单独排除以免误报。
 */
function touchesBusinessRepo(code: string): boolean {
	const paths = [...code.matchAll(/integrations_pi\/tables\/([A-Za-z0-9_./-]+)/g)].map((m) => m[1]);
	return paths.some((p) => /^(crm|sales|agents)\//.test(p) && !p.includes("crm/messages"));
}

/** 去掉注释再做匹配,避免注释里提到的表名造成误报。 */
function stripComments(src: string): string {
	return src.replace(/\/\*[\s\S]*?\*\//g, " ").replace(/\/\/[^\n]*/g, " ");
}

/** 公共模块目录(_shared 等)不按「工具」处理,避免误报。 */
function isSharedModule(dirPath: string): boolean {
	return dirPath.split(/[\\/]/).includes("_shared");
}

/** 正向扫描认的标记(导出供单测断言,避免测试里硬编码另一份清单)。 */
export const SCOPE_MARKER_LIST = SCOPE_MARKERS;

/**
 * 纯函数:对一段工具入口源码做静态判定,供自检与单测共用。
 * - 业务数据命中只认「剥掉注释后的 SQL 关键字后表名 / 业务仓储 import」,避免注释与对象键误报;
 * - scope 标记按原文判断(实现里出现 ctx.scope 等即算已接线)。
 */
export function inspectToolSource(src: string): { touchesBusinessData: boolean; hasScopeMarker: boolean } {
	const code = stripComments(src);
	return {
		touchesBusinessData: BUSINESS_TABLE_RE.test(code) || touchesBusinessRepo(code),
		hasScopeMarker: SCOPE_MARKERS.some((m) => src.includes(m)),
	};
}

/**
 * 遍历 tools / tools_system,检查 requiresScope 工具的实现源码。
 * 缺失只 console.error 告警,不抛错、不 process.exit,避免启动失败。
 */
export function runScopeSelfcheck(): { checked: number; missing: string[] } {
	const roots = externalToolPaths();
	const rootByName = new Map(roots.map((r) => [path.basename(path.resolve(r)), r]));
	const tools = scanExternalTools(roots);
	const missing: string[] = [];
	let checked = 0;
	// —— 正向:已声明 requiresScope 的工具,实现必须出现 scope 标记 ——
	for (const tool of tools) {
		if (tool.requiresScope !== true) continue;
		checked += 1;
		const root = rootByName.get(tool.root);
		const entry = tool.entry ?? "main.ts";
		const srcPath = root ? path.join(root, tool.dir, entry) : undefined;
		let src = "";
		if (srcPath && existsSync(srcPath)) {
			try {
				src = readFileSync(srcPath, "utf8");
			} catch {
				// 读不到按「缺失」处理,交由下面的告警统一提示
			}
		}
		if (!inspectToolSource(src).hasScopeMarker) {
			missing.push(tool.name);
			console.error(`[scope-selfcheck] 工具 ${tool.name} 声明 requiresScope=true,但 ${tool.root}/${tool.dir}/${entry} 未出现任何范围约束标记(${SCOPE_MARKERS.join("/")}),请检查是否漏接 DataScope。`);
		}
	}

	// —— 反向:实现碰了业务数据却没在 readme 声明 requiresScope 的工具 ——
	// 只扫工具目录下的入口实现(main.ts / readme 的 entry),跳过 _shared 公共模块;
	// 已声明 requiresScope:true 的(如 tools_system/sql)视为合规,不再告警。
	const byDir = new Map<string, (typeof tools)[number]>();
	for (const tool of tools) byDir.set(`${tool.root}/${tool.dir}`, tool);
	for (const root of roots) {
		const rootName = path.basename(path.resolve(root));
		let dirs: string[];
		try {
			dirs = readdirSync(root, { withFileTypes: true })
				.filter((e) => e.isDirectory())
				.map((e) => e.name);
		} catch {
			continue;
		}
		for (const dir of dirs) {
			const dirPath = path.join(root, dir);
			if (isSharedModule(dirPath)) continue; // 公共模块不按工具处理
			const meta = byDir.get(`${rootName}/${dir}`);
			const entryFile = meta?.entry ?? "main.ts";
			let srcPath = path.join(dirPath, entryFile);
			if (!existsSync(srcPath)) srcPath = path.join(dirPath, "main.ts");
			if (!existsSync(srcPath)) continue;
			let src = "";
			try {
				src = readFileSync(srcPath, "utf8");
			} catch {
				continue;
			}
			if (!inspectToolSource(src).touchesBusinessData) continue;
			if (meta?.requiresScope === true) continue; // 已声明,合规(含 tools_system/sql)
			const name = meta?.name ?? dir;
			if (missing.includes(name)) continue; // 与正向扫描去重
			missing.push(name);
			console.error(`[scope-selfcheck] 工具 ${name} 的 ${rootName}/${dir}/${path.basename(srcPath)} 命中业务表名或业务仓储 import,但 readme.json 未声明 requiresScope:true,请补声明并接入 DataScope。`);
		}
	}
	return { checked, missing };
}
