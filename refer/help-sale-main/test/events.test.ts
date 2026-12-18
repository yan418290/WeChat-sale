import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { appendAgentEvent, appendAgentEvents, listAgentEvents } from "../backend/integrations_pi/tables/agents/events.js";

/**
 * 运行轨迹落库(agent_events)。
 *
 * 为什么要测:落库失败是"吞错 + 告警"的设计(不拖垮对话),所以一旦占位符/列数对不上,
 * 表现是"轨迹悄悄消失",光看业务测试是发现不了的 —— 这里做最小回归。
 */

let db: DatabaseSync;

beforeEach(() => {
	db = openDatabase(":memory:");
});
afterEach(() => db.close());

describe("agent_events", () => {
	it("单条事件按会话自增 seq 落库", async () => {
		await appendAgentEvent(db, { conversationId: "conv-1", threadId: "th-1", eventType: "tool_start", toolName: "customer_query", payloadJson: "{\"a\":1}" });
		await appendAgentEvent(db, { conversationId: "conv-1", eventType: "tool_end", toolName: "customer_query" });
		const rows = listAgentEvents(db, "conv-1");
		expect(rows).toHaveLength(2);
		expect(rows.map((r) => r.seq)).toEqual([1, 2]);
		expect(rows[0].toolName).toBe("customer_query");
		expect(rows[0].payloadJson).toBe("{\"a\":1}");
		expect(rows[0].threadId).toBe("th-1");
	});

	it("批量事件一次写入,列数/参数数必须对齐(曾经的回归点)", async () => {
		const n = await appendAgentEvents(db, {
			conversationId: "conv-batch",
			threadId: "th-2",
			events: [
				{ eventType: "tool_start", toolName: "table_generate", payloadJson: "{\"rows\":[]}" },
				{ eventType: "tool_end", toolName: "table_generate", payloadJson: "{\"details\":{\"table\":\"| a |\"}}" },
			],
		});
		expect(n).toBe(2);
		const rows = listAgentEvents(db, "conv-batch");
		expect(rows).toHaveLength(2);
		expect(rows.map((r) => r.eventType)).toEqual(["tool_start", "tool_end"]);
		expect(rows[1].toolName).toBe("table_generate");
		expect(rows[1].payloadJson).toContain("| a |");
		expect(rows[0].threadId).toBe("th-2");
	});

	it("空事件列表直接返回 0,不写库", async () => {
		expect(await appendAgentEvents(db, { conversationId: "conv-empty", events: [] })).toBe(0);
		expect(listAgentEvents(db, "conv-empty")).toHaveLength(0);
	});
});