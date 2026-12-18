import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { createSalesAgentTools } from "../backend/integrations_pi/agent-tools.js";
import { adminScope, denyScope } from "../backend/services/data-scope-sql.js";
import type { DataScope } from "../backend/services/routes/helpers.js";
import type { SessionStore } from "../backend/integrations_pi/sessions.js";

const stubStore = {
	createConversation: async () => { throw new Error("not used"); },
	openConversation: async () => { throw new Error("not used"); },
	close: async () => undefined,
} as unknown as SessionStore;

const member = (salesId: string): DataScope => ({ all: false, ownerId: "U1", salesId, denySales: false });

/** 两个客户分别只与 S1 / S2 的会话关联:客户归属完全靠 conversations.sales_id 推导。 */
function seed(db: DatabaseSync): void {
	db.exec("PRAGMA foreign_keys = OFF");
	db.exec(`
		INSERT INTO customers (id, key, name, phone) VALUES
			('cu1', 'k1', '客户甲', '13800000001'),
			('cu2', 'k2', '客户乙', '13800000002'),
			('cu3', 'k3', '孤儿客户', '13800000003');
		INSERT INTO conversations (id, customer_id, sales_id) VALUES
			('cv1', 'cu1', 'S1'),
			('cv2', 'cu2', 'S2');
	`);
}

async function customerQuery(scope: DataScope, params: Record<string, unknown> = { view: "list" }) {
	const tools = await createSalesAgentTools({ db, store: stubStore, scope });
	const tool = tools.find((t) => t.name === "customer_query")!;
	return (await tool.execute("t1", params)) as { content: Array<{ text: string }>; details?: { customers?: Array<{ key: string }> } };
}

let db: DatabaseSync;
beforeEach(() => {
	db = openDatabase(":memory:");
	seed(db);
});
afterEach(() => db.close());

describe("业务工具按账号可见范围收敛(工具级集成)", () => {
	it("店员只看到与自己销售身份关联会话的客户", async () => {
		const s1 = await customerQuery(member("S1"));
		expect(s1.details?.customers?.map((c) => c.key)).toEqual(["k1"]);
		expect(s1.content[0].text).toContain("客户甲");
		expect(s1.content[0].text).not.toContain("客户乙");

		const s2 = await customerQuery(member("S2"));
		expect(s2.details?.customers?.map((c) => c.key)).toEqual(["k2"]);
		expect(s2.content[0].text).not.toContain("客户甲");
	});

	it("管理员看全部,包含没有会话的孤儿客户", async () => {
		const out = await customerQuery(adminScope());
		expect(out.details?.customers?.map((c) => c.key).sort()).toEqual(["k1", "k2", "k3"]);
	});

	it("未绑销售身份:统一 wrapper 直接短路,不查库", async () => {
		const out = await customerQuery(denyScope());
		expect(out.content[0].text).toContain("未绑定销售身份");
		expect(out.details?.customers).toBeUndefined();
	});

	it("详情视图越权访问别人的客户返回「未找到」,不暴露存在", async () => {
		const own = await customerQuery(member("S1"), { view: "profile", customerKey: "k1" });
		expect(own.content[0].text).toContain("客户甲");
		const other = await customerQuery(member("S1"), { view: "profile", customerKey: "k2" });
		expect(other.content[0].text).toContain("未找到该客户");
		const orphan = await customerQuery(member("S1"), { view: "profile", customerKey: "k3" });
		expect(orphan.content[0].text).toContain("未找到该客户");
	});

	it("缺 DataScope 的工具调用一律拒绝执行", async () => {
		const tools = await createSalesAgentTools({ db, store: stubStore, scope: undefined as unknown as DataScope });
		const tool = tools.find((t) => t.name === "customer_query")!;
		await expect(tool.execute("t1", { view: "list" })).rejects.toThrow(/缺少 DataScope/);
	});
});
