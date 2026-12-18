import { afterEach, describe, expect, it } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
	attachThreadEventBus,
	detachThreadEventBus,
	publishThreadEvent,
	resetThreadEventListeners,
	subscribeThreadEvents,
	THREAD_EVENT_CHANNEL,
	type ThreadEvent,
} from "../backend/services/thread-events.js";

/** 跨实例广播回归:本地分发、远端转发、回声过滤、解绑与接线。 */

function fakeBus() {
	const published: string[] = [];
	let handler: ((message: string) => void) | undefined;
	let subscribeCount = 0;
	let unsubscribeCount = 0;
	return {
		bus: {
			publish(channel: string, message: string) {
				expect(channel).toBe(THREAD_EVENT_CHANNEL);
				published.push(message);
			},
			subscribe(channel: string, onMessage: (message: string) => void) {
				expect(channel).toBe(THREAD_EVENT_CHANNEL);
				subscribeCount++;
				handler = onMessage;
				return () => {
					unsubscribeCount++;
					handler = undefined;
				};
			},
		},
		published,
		get subscribeCount() { return subscribeCount; },
		get unsubscribeCount() { return unsubscribeCount; },
		remote(message: string) { handler?.(message); },
	};
}

const event = (overrides: Partial<ThreadEvent> = {}): ThreadEvent => ({
	type: "message", threadId: "t1", role: "assistant", text: "你好", at: 123, ...overrides,
});

afterEach(() => {
	detachThreadEventBus();
	resetThreadEventListeners();
});

describe("thread-events 跨实例广播", () => {
	it("未挂总线时只在进程内分发,不产生任何广播", () => {
		const seen: ThreadEvent[] = [];
		subscribeThreadEvents((e) => seen.push(e));
		publishThreadEvent({ type: "message", threadId: "t1", text: "本机消息" });
		expect(seen).toHaveLength(1);
		expect(seen[0].threadId).toBe("t1");
		expect(seen[0].at).toBeGreaterThan(0);
	});

	it("挂上总线后,本地事件既本地分发也广播到其它实例", () => {
		const f = fakeBus();
		attachThreadEventBus(f.bus, "instance-A");
		const seen: ThreadEvent[] = [];
		subscribeThreadEvents((e) => seen.push(e));
		publishThreadEvent({ type: "title", threadId: "t2", title: "新标题" });
		expect(seen).toHaveLength(1);
		expect(f.published).toHaveLength(1);
		const envelope = JSON.parse(f.published[0]) as { origin: string; event: ThreadEvent };
		expect(envelope.origin).toBe("instance-A");
		expect(envelope.event.threadId).toBe("t2");
		expect(envelope.event.title).toBe("新标题");
	});

	it("其它实例的事件转发给本地订阅者,且不会被重复广播", () => {
		const f = fakeBus();
		attachThreadEventBus(f.bus, "instance-A");
		const seen: ThreadEvent[] = [];
		subscribeThreadEvents((e) => seen.push(e));
		f.remote(JSON.stringify({ origin: "instance-B", event: event({ text: "来自 B" }) }));
		expect(seen).toHaveLength(1);
		expect(seen[0].text).toBe("来自 B");
		expect(seen[0].at).toBe(123);
		expect(f.published).toHaveLength(0);
	});

	it("自己广播出去的回声被过滤,脏消息与缺 threadId 的消息被忽略", () => {
		const f = fakeBus();
		attachThreadEventBus(f.bus, "instance-A");
		const seen: ThreadEvent[] = [];
		subscribeThreadEvents((e) => seen.push(e));
		f.remote(JSON.stringify({ origin: "instance-A", event: event() }));
		f.remote("not-json");
		f.remote(JSON.stringify({ origin: "instance-B", event: { type: "message" } }));
		expect(seen).toHaveLength(0);
	});

	it("detach 后停止订阅、不再广播;重复 attach 不会叠加订阅", () => {
		const f1 = fakeBus();
		attachThreadEventBus(f1.bus, "A");
		attachThreadEventBus(fakeBus().bus, "B");
		expect(f1.unsubscribeCount).toBe(1);
		detachThreadEventBus();
		publishThreadEvent({ type: "message", threadId: "t1", text: "x" });
		expect(f1.published).toHaveLength(0);
	});

	it("app.ts 只在 Redis 可用时挂总线,并在 onClose 里解绑", () => {
		const src = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "backend", "app.ts"), "utf8");
		expect(src).toContain("if (cluster.redisEnabled) attachThreadEventBus(cluster, cluster.instanceId)");
		const onClose = src.slice(src.indexOf("app.addHook(\"onClose\""));
		expect(onClose).toContain("detachThreadEventBus()");
		expect(onClose.indexOf("detachThreadEventBus()")).toBeLessThan(onClose.indexOf("await cluster.close()"));
	});
});
