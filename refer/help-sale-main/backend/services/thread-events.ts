/**
 * 会话事件的广播:外部渠道(微信)写入消息或改标题时推给网页端,
 * 让手机上发的消息在网页里同步出现。
 *
 * 单实例:进程内 Set<Listener> 直接分发。
 * 多实例:Redis 可用时挂上跨实例总线,每个实例都订阅同一频道;
 *   本实例产生的事件仍直接本地分发,同时广播给其它实例。
 *   消息带 origin 实例标识,订阅端过滤自己发出的回声,避免同一个人收到两遍。
 *   各实例在 SSE 侧仍按 thread owner 做归属过滤,跨实例不会绕过数据边界。
 */
export interface ThreadEvent {
	type: "message" | "title";
	threadId: string;
	role?: "user" | "assistant";
	text?: string;
	seq?: number;
	title?: string;
	at: number;
}

/** 跨实例广播频道(与子代理唤醒频道分开,避免互相干扰)。 */
export const THREAD_EVENT_CHANNEL = "help_sale:thread-events";

/** 只需要 cluster coordinator 的两个方法,便于单测注入假总线。 */
export interface ThreadEventBus {
	publish(channel: string, message: string): void;
	subscribe(channel: string, onMessage: (message: string) => void): () => void;
}

type Listener = (event: ThreadEvent) => void;

const listeners = new Set<Listener>();
let bus: ThreadEventBus | undefined;
let instanceId = "local";
let unsubscribeBus: (() => void) | undefined;

function dispatch(event: ThreadEvent): void {
	for (const listener of listeners) {
		try {
			listener(event);
		} catch {
			// 单个订阅者出错不影响其他订阅者与调用方
		}
	}
}

/**
 * 挂上跨实例总线。Redis 不可用时不要调用(保持纯进程内行为)。
 * 重复调用会先解绑旧总线,避免订阅叠加。
 */
export function attachThreadEventBus(next: ThreadEventBus, id: string): void {
	detachThreadEventBus();
	bus = next;
	instanceId = id;
	unsubscribeBus = next.subscribe(THREAD_EVENT_CHANNEL, (message) => {
		let envelope: { origin?: string; event?: ThreadEvent };
		try {
			envelope = JSON.parse(message) as { origin?: string; event?: ThreadEvent };
		} catch {
			return; // 别的版本 / 脏消息:忽略
		}
		if (!envelope.event || !envelope.event.threadId) return;
		if (envelope.origin === instanceId) return; // 自己广播出去的回声
		dispatch(envelope.event);
	});
}

/** 解绑总线(服务关闭时先于 Redis 连接关闭执行)。 */
export function detachThreadEventBus(): void {
	try {
		unsubscribeBus?.();
	} catch {
		// 忽略
	}
	unsubscribeBus = undefined;
	bus = undefined;
}

export function publishThreadEvent(event: Omit<ThreadEvent, "at">): void {
	const payload: ThreadEvent = { ...event, at: Date.now() };
	dispatch(payload);
	if (!bus) return;
	try {
		bus.publish(THREAD_EVENT_CHANNEL, JSON.stringify({ origin: instanceId, event: payload }));
	} catch {
		// 广播失败不能影响本实例的实时推送
	}
}

export function subscribeThreadEvents(listener: Listener): () => void {
	listeners.add(listener);
	return () => listeners.delete(listener);
}

/** 测试用:清空订阅者。 */
export function resetThreadEventListeners(): void {
	listeners.clear();
}
