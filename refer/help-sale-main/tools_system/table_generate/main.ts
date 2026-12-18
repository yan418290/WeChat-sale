import { putCachedTable, touchCachedTable } from "../_shared/table-cache.js";
import type { DataScope } from "../../backend/services/routes/helpers.js";

interface ToolContext { db: any; scope: DataScope; }

function toMarkdownTable(rows: unknown[]): string {
	if (!Array.isArray(rows) || rows.length === 0) return "(空数据)";
	const first = rows[0];
	let headers: string[] = [];
	let body: string[][] = [];
	if (Array.isArray(first)) {
		headers = (first as unknown[]).map((_, i) => `列${i + 1}`);
		body = rows as string[][];
	} else if (first && typeof first === "object") {
		headers = Object.keys(first as Record<string, unknown>);
		body = (rows as Array<Record<string, unknown>>).map((r) => headers.map((h) => String(r[h] ?? "")));
	} else {
		headers = ["值"]; body = rows.map((r) => [String(r)]);
	}
	const lines = [`| ${headers.join(" | ")} |`, `| ${headers.map(() => "---").join(" | ")} |`];
	for (const row of body) lines.push(`| ${[...row, ...Array(Math.max(headers.length - row.length, 0)).fill("")].slice(0, headers.length).join(" | ")} |`);
	return lines.join("\n");
}

/**
 * 生成可渲染的表格(以及可选的 mermaid 图)。
 *
 * 分页:第一次调用把 rows 存进服务端缓存并返回 tableId,之后翻页只传 { tableId, page },
 * 不再把整份数据来回传(几千行时这是最贵的一步)。
 *
 * 缓存与 tableId 都绑定当前账号的 DataScope:拿别人的 tableId 来翻页会按"缓存已过期"处理,
 * 不会把别人按自己 scope 生成的表格内容吐出来(见 _shared/table-cache.ts)。
 */
export function execute(ctx: ToolContext, params: any) {
	const pageSize = 10;
	const tableIdParam = params?.tableId ? String(params.tableId) : "";
	const cached = tableIdParam ? touchCachedTable(tableIdParam, ctx.scope) : undefined;
	// 带了 tableId 却查不到:缓存过期或进程重启 —— 明确告知,不静默返回空表
	if (tableIdParam && !cached) {
		return { content: [{ type: "text", text: "表格数据已过期(服务端缓存 30 分钟),请重新生成这张表。" }], details: { expired: true, tableId: tableIdParam } };
	}

	const title = String(cached?.title ?? params?.title ?? "").trim();
	const chartType = String(cached?.chartType ?? params?.chartType ?? "table");
	const allRows = cached ? cached.rows : Array.isArray(params?.rows) ? (params.rows as unknown[]) : [];
	const graph = cached?.graph ?? params?.graph;
	const pie = cached?.pie ?? params?.pie;
	const page = Math.max(Number(params?.page ?? 1) || 1, 1);
	const totalPages = Math.max(Math.ceil(allRows.length / pageSize), 1);
	const p = Math.min(page, totalPages);
	const pageRows = allRows.slice((p - 1) * pageSize, p * pageSize);
	const tableText = toMarkdownTable(pageRows);

	const parts: string[] = [];
	if (title) parts.push(`### ${title}`);
	const footer = totalPages > 1 ? `\n(第 ${p}/${totalPages} 页 · 共 ${allRows.length} 行;用户要求查看更多时再传 page=${p + 1})` : "";
	if (chartType === "table" || chartType === "both") parts.push(tableText + footer);
	if (chartType === "mermaid" || chartType === "both") {
		if (Array.isArray(graph) && graph.length > 0) {
			const edges = graph.map((g: any, i: number) => `  n${i}[${String(g.from)}] --> n${i}x[${String(g.to)}]${g.label ? `|${String(g.label)}|` : ""}`).join("\n");
			parts.push("```mermaid\nflowchart LR\n" + edges + "\n```");
		}
		if (Array.isArray(pie) && pie.length > 0) {
			const data = pie.map((x: any) => `  "${String(x.label)}" : ${Number(x.value ?? 0)}`).join("\n");
			parts.push("```mermaid\npie\n" + data + "\n```");
		}
		if (!Array.isArray(graph) && !Array.isArray(pie)) parts.push("(未提供 graph/pie 数据,仅生成表格)");
	}

	// 首次生成时落缓存,之后按 tableId 翻页;翻页命中会刷新 TTL
	const tableId = tableIdParam || putCachedTable({ title, rows: allRows, chartType, graph, pie }, ctx.scope);
	return {
		content: [{ type: "text", text: parts.join("\n") || "(无内容)" }],
		details: { table: tableText, tableId, page: p, pageSize, totalRows: allRows.length, totalPages, hasMore: p < totalPages },
	};
}