import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import type { DatabaseSync } from "node:sqlite";

export const MIGRATION_VERSION = 48;

const schemaPath = path.join(path.dirname(fileURLToPath(import.meta.url)), "schema.sql");

export function migrate(db: DatabaseSync): void {
	const current = db.prepare("PRAGMA user_version").get() as { user_version: number };
	if (current.user_version >= MIGRATION_VERSION) return;

	// v10:先补 knowledge_documents.category 列,再执行全量 schema(索引引用该列)
	if (current.user_version < 10) {
		const hasKd = db
			.prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_documents'")
			.get();
		if (hasKd) {
			const kdCols = db.prepare("PRAGMA table_info(knowledge_documents)").all() as Array<{ name: string }>;
			if (!kdCols.some((col) => col.name === "category")) {
				db.exec("ALTER TABLE knowledge_documents ADD COLUMN category TEXT;");
			}
		}
	}

	// v16:客户地区来源(customers.region)
	if (current.user_version < 16) {
		const hasCustomers = db.prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'customers'").get();
		if (hasCustomers) {
			const custCols = db.prepare("PRAGMA table_info(customers)").all() as Array<{ name: string }>;
			if (!custCols.some((col) => col.name === "region")) {
				db.exec("ALTER TABLE customers ADD COLUMN region TEXT;");
			}
		}
	}

	const sql = readFileSync(schemaPath, "utf8");
	db.exec(sql);
	// v13:门店/销售/成交/对话原文/工具缓存;并给 customers、conversations 补列
	if (current.user_version < 13) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("customers", "phone", "TEXT");
		addCol("conversations", "sales_id", "TEXT REFERENCES sales(id) ON DELETE SET NULL");
		addCol("conversations", "sales_phone", "TEXT");
		addCol("conversations", "store_id", "TEXT REFERENCES stores(id) ON DELETE SET NULL");
		addCol("conversations", "followup_advice", "TEXT");
	}

	// v17:销售漏斗阶段 + 成交明细(折扣)
	if (current.user_version < 17) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("customers", "funnel_stage", "TEXT");
		addCol("customers", "lost_reason", "TEXT");
		addCol("customers", "funnel_stage_changed_at", "TEXT");
		addCol("deals", "discount_amount", "REAL NOT NULL DEFAULT 0");
		addCol("next_step_tasks", "sales_id", "TEXT REFERENCES sales(id) ON DELETE SET NULL");
		// 存量客户阶段回填:成交→closed_won;洽谈中/未知→contacted
		db.exec(`/* system */ UPDATE customers SET funnel_stage = CASE
			WHEN stage IN ('成交','已成交','closed') THEN 'closed_won'
			WHEN stage IS NOT NULL AND stage <> '' THEN 'contacted'
			ELSE funnel_stage END,
			funnel_stage_changed_at = COALESCE(funnel_stage_changed_at, updated_at)
			WHERE funnel_stage IS NULL;`);
	}
	// v23:自定义任务间隔周期字段 + 内置任务启停开关表
	if (current.user_version < 23) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("automation_jobs", "interval_days", "INTEGER");
	}
	// v24:自定义任务间隔单位(day/hour)
	if (current.user_version < 24) {
		const cols = db.prepare("PRAGMA table_info(automation_jobs)").all() as Array<{ name: string }>;
		if (!cols.some((c) => c.name === "interval_unit")) {
			db.exec("ALTER TABLE automation_jobs ADD COLUMN interval_unit TEXT NOT NULL DEFAULT 'day';");
		}
	}
	// v25:一次性定时任务(指定日期 YYYY-MM-DD,到点执行一次后自动停用)
	if (current.user_version < 25) {
		const cols = db.prepare("PRAGMA table_info(automation_jobs)").all() as Array<{ name: string }>;
		if (!cols.some((c) => c.name === "once_date")) {
			db.exec("ALTER TABLE automation_jobs ADD COLUMN once_date TEXT;");
		}
	}
	// v26:真实数据导入扩展字段(话术点/对话/消息)
	if (current.user_version < 26) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("knowledge_documents", "source_id", "TEXT");
		addCol("knowledge_documents", "key_content", "TEXT");
		addCol("knowledge_documents", "kind_code", "TEXT");
		addCol("knowledge_documents", "necessity", "INTEGER");
		addCol("knowledge_documents", "score", "INTEGER");
		addCol("knowledge_documents", "status", "INTEGER");
		addCol("knowledge_documents", "tag_ids", "TEXT");
		addCol("knowledge_documents", "kind_path_json", "TEXT");
		addCol("knowledge_documents", "cust_id", "TEXT");
		addCol("conversations", "source_id", "TEXT");
		addCol("conversations", "audio_date", "TEXT");
		addCol("conversations", "complex_url", "TEXT");
		addCol("conversations", "info_json", "TEXT");
		addCol("conversations", "raw_json", "TEXT");
		addCol("conversation_messages", "start_ms", "INTEGER");
		addCol("conversation_messages", "end_ms", "INTEGER");
		addCol("conversation_messages", "speaker", "TEXT");
		addCol("conversation_messages", "file_start_time", "TEXT");
	}
	// v29:修复 FTS 删除触发器(node:sqlite 下 'delete' 命令不可用,改为直接删除行)
	if (current.user_version < 29) {
		db.exec("DROP TRIGGER IF EXISTS knowledge_chunks_ad;");
		db.exec("CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN DELETE FROM knowledge_chunks_fts WHERE chunk_id = old.id; END;");
	}
	// v28:话术沉淀候选二次确认(建议动作/相似度/旧版本快照)
	if (current.user_version < 28) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("knowledge_candidates", "suggest_action", "TEXT");
		addCol("knowledge_candidates", "matched_title", "TEXT");
		addCol("knowledge_candidates", "similarity_score", "REAL");
		addCol("knowledge_candidates", "old_title", "TEXT");
		addCol("knowledge_candidates", "old_content", "TEXT");
		addCol("knowledge_candidates", "review_note", "TEXT");
	}
	// v31:关键词三级分类目录(category_l1/l2/l3)
	if (current.user_version < 31) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("keywords", "category_l1", "TEXT");
		addCol("keywords", "category_l2", "TEXT");
		addCol("keywords", "category_l3", "TEXT");
	}
	// v33:agent_events / agent_plans 增加 thread_id(删除会话时级联清理该会话的运行记录)
	if (current.user_version < 33) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("agent_events", "thread_id", "TEXT");
		addCol("agent_plans", "thread_id", "TEXT");
	}
	// v34:工作流执行记录(workflow_runs)+ 扩展 workflows 定义列(version/status,兼容既有 enabled 表)
	if (current.user_version < 34) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("workflows", "version", "INTEGER NOT NULL DEFAULT 1");
		addCol("workflows", "status", "TEXT NOT NULL DEFAULT 'enabled'");
	}
	// v35:对话已挖掘标记
	if (current.user_version < 35) {
		const cols = db.prepare("PRAGMA table_info(conversations)").all() as Array<{ name: string }>;
		if (!cols.some((c) => c.name === "keyword_mined_at")) {
			db.exec("ALTER TABLE conversations ADD COLUMN keyword_mined_at TEXT;");
		}
	}
	// v37:工作流来源与去重签名(origin / source_signature)+ 知识向量索引表(语义检索旁路)
	if (current.user_version < 37) {
		const addCol = (table: string, col: string, ddl: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("workflows", "origin", "TEXT NOT NULL DEFAULT 'manual'");
		addCol("workflows", "source_signature", "TEXT");
		// 既有记录:已启用/停用的按人工预定义看待;此前挖掘产出若存在则归为 mined
		db.exec("/* system */ UPDATE workflows SET origin = 'mined' WHERE source_signature IS NOT NULL;");
		db.exec("CREATE INDEX IF NOT EXISTS idx_wf_sig ON workflows (source_signature);");
	}
	// v45:微信按登录账号分机器人 —— 三张 weixin 表加 owner_id,唯一键收敛到 owner 维度。
	// 老库里的历史数据归到 'default'(不登录时的 owner),不会丢。
	if (current.user_version < 45) {
		const tables = db.prepare("SELECT name FROM sqlite_master WHERE type = 'table'").all() as Array<{ name: string }>;
		const has = (t: string) => tables.some((row) => row.name === t);
		const ensureOwner = (table: string) => {
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === "owner_id")) db.exec(`ALTER TABLE ${table} ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'default';`);
		};
		for (const t of ["weixin_users", "weixin_messages", "weixin_threads"]) if (has(t)) ensureOwner(t);
		// 唯一键 / 索引重建到 (owner_id, ...):SQLite 不能改约束,只能重建表 ——
		// 但这里的数据是运行期缓存性质(联系人/审计/会话目录),重建代价低、也允许重来。
		if (has("weixin_users")) {
			db.exec("DROP INDEX IF EXISTS idx_wxu;");
			db.exec("DROP INDEX IF EXISTS idx_wxu_thread;");
			db.exec("CREATE INDEX IF NOT EXISTS idx_wxu ON weixin_users (owner_id, last_active_at DESC);");
			db.exec("CREATE INDEX IF NOT EXISTS idx_wxu_thread ON weixin_users (owner_id, thread_id);");
		}
		if (has("weixin_messages")) {
			db.exec("DROP INDEX IF EXISTS idx_wxm;");
			db.exec("DROP INDEX IF EXISTS idx_wxm_msgid;");
			db.exec("CREATE INDEX IF NOT EXISTS idx_wxm ON weixin_messages (owner_id, created_at DESC);");
			db.exec("CREATE INDEX IF NOT EXISTS idx_wxm_msgid ON weixin_messages (owner_id, direction, message_id);");
		}
		if (has("weixin_threads")) {
			db.exec("DROP INDEX IF EXISTS idx_wxt;");
			db.exec("CREATE INDEX IF NOT EXISTS idx_wxt ON weixin_threads (owner_id, openid, last_active_at DESC);");
		}
	}

	// v46:去掉微信联系人的"绑定身份"(bound_kind / bound_id)—— 这块功能已下线。
	// SQLite 3.35+ 支持 DROP COLUMN;老版本删不掉就留着(SELECT * 不受影响,代码不再读它)。
	if (current.user_version < 46) {
		const tables = db.prepare("SELECT name FROM sqlite_master WHERE type = 'table'").all() as Array<{ name: string }>;
		if (tables.some((row) => row.name === "weixin_users")) {
			const cols = db.prepare("PRAGMA table_info(weixin_users)").all() as Array<{ name: string }>;
			for (const c of ["bound_kind", "bound_id"]) {
				if (!cols.some((x) => x.name === c)) continue;
				try {
					db.exec(`ALTER TABLE weixin_users DROP COLUMN ${c};`);
				} catch {
					// 老 SQLite 不支持 DROP COLUMN:列留着也无害(代码不再使用)
				}
			}
		}
	}

	// v47:按登录账号隔离数据 —— users 加 sales_id(账号绑销售身份),agent_threads 加 owner_id(会话归属)。
	if (current.user_version < 47) {
		const addCol = (table: string, col: string, ddl: string) => {
			const tables = db.prepare("SELECT name FROM sqlite_master WHERE type = 'table'").all() as Array<{ name: string }>;
			if (!tables.some((t) => t.name === table)) return;
			const cols = db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
			if (!cols.some((c) => c.name === col)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${ddl};`);
		};
		addCol("users", "sales_id", "TEXT");
		addCol("agent_threads", "owner_id", "TEXT");
		db.exec("CREATE INDEX IF NOT EXISTS idx_at ON agent_threads (owner_id, updated_at DESC);");
	}

	// v48:必须在 schema.sql 之后(老库此时还缺 owner_id),引用该列的索引由本函数创建
	if (current.user_version < 48) migrateArtifactOwner(db);

	db.exec(`PRAGMA user_version = ${MIGRATION_VERSION}`);
}

/**
 * v48:晨报 / 通知产物按登录账号归属 —— 两张产物表加 owner_id,
 * digests 唯一键改为 (owner_id, digest_date)。
 *
 * 单独导出便于直接对「老库」做迁移测试。引用 owner_id 的索引**不能写在 schema.sql 里**:
 * migrate() 会先无条件执行 schema.sql,老库此时还没加列,建索引会直接报 no such column。
 */
export function migrateArtifactOwner(db: DatabaseSync): void {
	const tableExists = (table: string): boolean =>
		db.prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?").get(table) !== undefined;
	const hasColumn = (table: string, col: string): boolean =>
		(db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>).some((c) => c.name === col);

	if (tableExists("notification_logs")) {
		if (!hasColumn("notification_logs", "owner_id")) {
			db.exec("ALTER TABLE notification_logs ADD COLUMN owner_id TEXT NOT NULL DEFAULT '';");
		}
		db.exec("CREATE INDEX IF NOT EXISTS idx_nl_owner_created ON notification_logs (owner_id, created_at DESC);");
	}

	// SQLite 不支持原地修改 UNIQUE 约束:重建表并回填,历史全店产物统一归到 owner_id=''
	if (tableExists("digests")) {
		if (!hasColumn("digests", "owner_id")) {
			db.exec(`
				ALTER TABLE digests RENAME TO digests_v47;
				CREATE TABLE digests (
					id TEXT PRIMARY KEY,
					owner_id TEXT NOT NULL DEFAULT '',
					digest_date TEXT NOT NULL,
					title TEXT NOT NULL,
					content TEXT NOT NULL,
					stats_json TEXT NOT NULL DEFAULT '{}',
					created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
					UNIQUE (owner_id, digest_date)
				);
				INSERT INTO digests (id, owner_id, digest_date, title, content, stats_json, created_at)
					SELECT id, '', digest_date, title, content, stats_json, created_at FROM digests_v47;
				DROP TABLE digests_v47;
				CREATE INDEX IF NOT EXISTS idx_digests_created ON digests (created_at);
			`);
		}
		db.exec("CREATE INDEX IF NOT EXISTS idx_digests_owner_created ON digests (owner_id, created_at DESC);");
	}
}
