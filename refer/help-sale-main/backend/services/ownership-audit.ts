import type { DatabaseSync } from "node:sqlite";

/**
 * 共享库的数据归属体检。
 *
 * 客户归属不是客户档案自带属性,而是由 conversations.sales_id 推导;
 * 会话没标销售、成员账号没绑销售、或绑了台账里不存在的销售,都会让成员
 * 「静默看不到任何客户」且没有任何提示。启动时把这几类数量查出来并告警,
 * 只提示不阻断,也不改数据(修数据要管理员在维护窗口执行)。
 */
export interface OwnershipAudit {
	/** 没有 sales_id 的会话(这些会话关联的客户对任何成员都不可见) */
	orphanConversations: number;
	/** 启用中、但没绑销售身份的成员账号 */
	unboundMembers: number;
	/** 绑了销售 id、但台账里查不到该销售的账号 */
	staleBindingMembers: number;
	warnings: string[];
}

function count(db: DatabaseSync, sql: string): number {
	try {
		const row = db.prepare(sql).get() as { n?: number | bigint } | undefined;
		return Number(row?.n ?? 0);
	} catch {
		// 体检是旁路能力,库结构差异不能拖垮启动
		return 0;
	}
}

export function inspectOwnership(db: DatabaseSync): OwnershipAudit {
	const orphanConversations = count(
		db,
		"SELECT COUNT(*) AS n FROM conversations WHERE sales_id IS NULL OR sales_id = ''",
	);
	const unboundMembers = count(
		db,
		"SELECT COUNT(*) AS n FROM users WHERE enabled = 1 AND role = 'member' AND (sales_id IS NULL OR sales_id = '')",
	);
	const staleBindingMembers = count(
		db,
		"SELECT COUNT(*) AS n FROM users u WHERE u.enabled = 1 AND u.role = 'member' AND u.sales_id IS NOT NULL AND u.sales_id <> '' AND NOT EXISTS (SELECT 1 FROM sales s WHERE s.id = u.sales_id)",
	);
	const warnings: string[] = [];
	if (orphanConversations > 0) {
		warnings.push(`${orphanConversations} 条会话缺销售标识,关联客户对成员不可见,请回填销售归属`);
	}
	if (unboundMembers > 0) {
		warnings.push(`${unboundMembers} 个成员账号未绑销售身份,看不到客户/任务/成交等业务数据`);
	}
	if (staleBindingMembers > 0) {
		warnings.push(`${staleBindingMembers} 个成员账号绑定了台账里不存在的销售 id,请修正账号绑定`);
	}
	return { orphanConversations, unboundMembers, staleBindingMembers, warnings };
}

/** 启动时调用:有异常才输出告警,不抛错、不阻断服务。 */
export function runOwnershipAudit(db: DatabaseSync): OwnershipAudit {
	const audit = inspectOwnership(db);
	for (const warning of audit.warnings) console.warn(`[ownership] ${warning}`);
	return audit;
}
