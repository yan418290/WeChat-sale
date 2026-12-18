// vector 域路由(由 v1 routes/list_for_view.ts 拆分而来)
import type { FastifyInstance } from "fastify";
import type { DatabaseSync } from "node:sqlite";
import { countLocalVectors, flushVectorQueue, milvusReachable, reindexAll, searchSimilarChunks } from "../vector-store.js";
import { countVectors, milvusEnabled } from "../milvus.js";
import { config } from "../../env.js";
import { dataScopeOf, requireAdmin, type RouteDeps } from "./helpers.js";

export function registerVectorRoutes(app: FastifyInstance, deps: RouteDeps): void {
app.get("/api/v1/knowledge/vector-status", async (request) => {
		// C 类:向量服务状态是部署级运维信息,含内网 baseUrl / collection 与全库分块计数,
		// 拆不出「我的那份」。member 返回同结构脱敏态(不暴露内网地址、不暴露全库计数),
		// 避免前端渲染报错,同时不泄露基础设施信息。
		if (!dataScopeOf(deps.db, request).all) {
			return {
				enabled: false, provider: "", baseUrl: "", collection: "", reachable: false,
				localVectors: 0, remoteVectors: null, unindexedChunks: 0,
				note: "向量服务状态仅管理员可见",
			};
		}
		const unindexed = db_scalar(deps.db, `SELECT COUNT(*) AS n FROM knowledge_chunks kc WHERE kc.id NOT IN (SELECT chunk_id FROM knowledge_embeddings)`, []);
		const remote = milvusEnabled() ? await milvusReachable() : false;
		return {
			enabled: milvusEnabled(),
			provider: config.vectorProvider,
			baseUrl: config.vectorBaseUrl,
			collection: config.vectorCollection,
			reachable: remote,
			localVectors: countLocalVectors(deps.db),
			remoteVectors: remote ? await countVectors() : null,
			unindexedChunks: unindexed,
			note: remote ? null : "Milvus 未启用或不可达,语义检索走本地向量兜底(FTS5 关键词检索不受影响)",
		};
	});

	// 全量重建:补齐"本地没有向量的分块"(首次接入 Milvus / 历史数据 / 索引失败后补救)

app.post<{ Body: { limit?: number } }>("/api/v1/knowledge/vector-reindex", async (request, reply) => {
	// 全量重建会遍历全库分块并逐批调 embedding,是部署级资源操作(C 类),member 不得触发
	if (!requireAdmin(request, reply)) return;
	const limit = Math.max(1, Math.min(Number(request.body?.limit ?? 200) || 200, 2000));
		await flushVectorQueue(deps.db);
		const result = await reindexAll(deps.db, limit);
		await flushVectorQueue(deps.db);
		return { ...result, remaining: db_scalar(deps.db, `SELECT COUNT(*) AS n FROM knowledge_chunks kc WHERE kc.id NOT IN (SELECT chunk_id FROM knowledge_embeddings)`, []) };
	});

	// 语义检索预览:验证"这句话会命中哪些话术",便于排查阈值与索引问题
	// 知识库是全店公共资产(§3.4 C 类「公共知识检索保留可读」),member 保留可用;
	// 真正的写/重建在上面 vector-reindex,已 requireAdmin。

app.get<{ Querystring: { q?: string; topK?: string; threshold?: string; category?: string } }>("/api/v1/knowledge/semantic-search", async (request, reply) => {
		const q = String(request.query.q ?? "").trim();
		if (!q) return reply.code(400).send({ error: "q is required" });
		const topK = Math.max(1, Math.min(Number(request.query.topK ?? 5) || 5, 20));
		const threshold = Number(request.query.threshold ?? config.vectorScoreThreshold);
		const category = request.query.category ? String(request.query.category) : undefined;
		await flushVectorQueue(deps.db);
		const hits = await searchSimilarChunks(deps.db, q, { topK, scoreThreshold: threshold, category });
		const rows = hits.map((h) => {
			const row = db_row(deps.db, "SELECT kc.content, kd.title, kd.category FROM knowledge_chunks kc JOIN knowledge_documents kd ON kd.id = kc.document_id WHERE kc.id = ?", [h.chunkId]) as { content: string; title: string; category: string | null } | undefined;
			return row ? { chunkId: h.chunkId, score: Number(h.score.toFixed(4)), title: row.title, category: row.category, snippet: row.content.slice(0, 120) } : null;
		}).filter(Boolean);
		return { query: q, threshold, hits: rows, backend: milvusEnabled() ? "milvus-or-local-fallback" : "local" };
	});
}

/** 取单个计数列(列名未知时用键取第一个值)。 */
function db_scalar(db: DatabaseSync, sql: string, params: Array<string | number>): number {
	const row = db.prepare(sql).get(...params) as Record<string, unknown> | undefined;
	if (!row) return 0;
	return Number(Object.values(row)[0] ?? 0);
}
function db_row(db: DatabaseSync, sql: string, params: Array<string | number>): unknown {
	return db.prepare(sql).get(...params);
}
