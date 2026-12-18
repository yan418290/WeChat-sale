import { approveCandidate, listCandidates, rejectCandidate } from "../../backend/integrations_pi/tables/knowledge/candidates.js";
import { config } from "../../backend/env.js";
import type { DataScope } from "../../backend/services/routes/helpers.js";

interface ToolContext { db: any; scope: DataScope; }

const deny = (text: string) => ({ content: [{ type: "text" as const, text }], details: null });

export async function execute(ctx: ToolContext, params: any) {
	const op = params?.op ?? "list";
	// 知识候选是全店共享的沉淀产物(表无 owner_id / sales_id,拆不出「我的那份」)。
	// approve/reject 会改写全店知识库,候选正文也可能来自他人会话:非管理员视角一律拒绝 / 空集,
	// 与 /api/v1/knowledge/candidates 的 C 类收口口径一致。工具通道(agent / MCP / 子代理)
	// 必须和 HTTP 端点同步收口,否则端点门禁会被模型调用直接绕开。
	if (!ctx.scope?.all) {
		return deny(op === "list" ? "暂无待沉淀候选。" : "知识候选审批需要管理员权限。");
	}
	if (op === "approve") {
		const c = await approveCandidate(ctx.db, String(params.candidateId ?? ""));
		return { content: [{ type: "text", text: c ? `已入库:${c.draftTitle}(建议:${c.suggestAction ?? "add"})` : "未找到候选。" }], details: c };
	}
	if (op === "reject") {
		const c = rejectCandidate(ctx.db, String(params.candidateId ?? ""));
		return { content: [{ type: "text", text: c ? `已拒绝:${c.draftTitle}` : "未找到候选。" }], details: c };
	}
	const items = listCandidates(ctx.db, "pending", params.limit ?? config.knowledgeCandidatesLimit);
	return {
		content: [{ type: "text", text: items.length ? items.map((c: any) => `${c.id.slice(0, 10)}… [${c.intent}] ${c.draftTitle}: ${c.draftContent.slice(0, 100)}${c.suggestAction ? `(建议:${c.suggestAction})` : ""}`).join("\n") : "暂无待沉淀候选。" }],
		details: { candidates: items },
	};
}
