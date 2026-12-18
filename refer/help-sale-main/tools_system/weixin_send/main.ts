import path from "node:path";
import { fileURLToPath } from "node:url";
import { config } from "../../backend/env.js";
import type { DataScope } from "../../backend/services/routes/helpers.js";
import { listOwnerStateIds, readAccount } from "../../3party/weixin/store.js";
import { sendWeixinText } from "../../3party/weixin/send.js";

/**
 * 微信出站工具:让 agent 主动给人发微信,和收消息回复走同一套发送实现。
 *
 * 出站身份口径(与入站按 owner 分槽一致):
 *   - 成员:固定用自己账号那个机器人,参数里指定别人的 ownerId 一律拒绝;
 *   - 管理员 / 未开登录的单人形态:优先用部署级配置账号;否则按已登录的机器人槽,
 *     只有一个槽就自动选它,有多个槽必须显式指定 ownerId,不会静默用 default 发错身份;
 *   - 没配部署级账号且没有已登录槽时,明确提示先扫码登录。
 */

interface ToolContext {
	db: unknown;
	scope?: DataScope;
}

interface Params {
	to?: string;
	text?: string;
	/** 管理员在多机器人场景下显式指定要用哪个账号的机器人;成员忽略(强制用自己) */
	ownerId?: string;
}

const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

function dataDir(): string {
	return path.isAbsolute(config.dataDir) ? config.dataDir : path.join(repoRoot, config.dataDir);
}

function reply(text: string, details?: Record<string, unknown>) {
	return { content: [{ type: "text" as const, text }], details: details ?? null };
}

/**
 * 解析出站用哪个账号的机器人。抽成纯函数便于单测,不触碰网络与配置文件。
 */
export function resolveWeixinOwner(
	baseDir: string,
	scope: DataScope | undefined,
	requested?: string,
): { ownerId: string } | { error: string } {
	const memberOwner = scope && !scope.all ? scope.ownerId : undefined;
	const wanted = requested?.trim() || undefined;
	if (memberOwner) {
		// 成员不允许通过参数挑别人的机器人(防伪造身份发消息)
		if (wanted && wanted !== memberOwner) return { error: "当前账号只能使用自己的微信机器人,不能指定其它账号" };
		return { ownerId: memberOwner };
	}
	if (config.weixinAccountId && config.weixinToken) {
		// 部署级单一机器人:所有账号共用同一个身份,无需按 owner 分槽
		return { ownerId: wanted ?? "default" };
	}
	if (wanted) return { ownerId: wanted };
	const ids = listOwnerStateIds(baseDir);
	if (ids.length === 1) return { ownerId: ids[0] };
	if (ids.length === 0) return { error: "尚未登录微信:先在控制台调用 POST /api/v1/weixin/login 扫码登录。" };
	return { error: `检测到 ${ids.length} 个已登录机器人,当前账号未限定归属,请在参数里指定 ownerId 后再发送。` };
}

function currentAccount(ownerId: string) {
	if (config.weixinAccountId && config.weixinToken) {
		return { accountId: config.weixinAccountId, token: config.weixinToken, baseUrl: config.weixinBaseUrl, userId: "", savedAt: "" };
	}
	return readAccount(dataDir(), ownerId);
}

export async function execute(ctx: ToolContext, params: Params) {
	if (!config.weixinEnabled) {
		return reply("微信通道未启用（platform.config.yaml 的 weixin.enabled=false）,无法发送。");
	}
	const to = String(params?.to ?? "").trim();
	const text = String(params?.text ?? "").trim();
	if (!to || !text) return reply("to 与 text 都是必填的。");

	const resolved = resolveWeixinOwner(dataDir(), ctx?.scope, params?.ownerId);
	if ("error" in resolved) return reply(resolved.error);

	const account = currentAccount(resolved.ownerId);
	if (!account) return reply(`账号 ${resolved.ownerId} 尚未登录微信:先在控制台「微信」页扫码登录。`);

	const result = await sendWeixinText(
		{
			dataDir: dataDir(),
			// context_token / 同步游标也按 owner 分槽,不能再用 default
			ownerId: resolved.ownerId,
			baseUrl: account.baseUrl || config.weixinBaseUrl,
			accountId: account.accountId,
			token: account.token,
			maxLength: config.weixinMaxMessageLength,
			retries: config.weixinSendRetries,
			retryDelayMs: config.weixinSendRetryDelayMs,
		},
		to,
		text,
	);
	if (!result.ok) return reply(`发送失败:${result.error ?? "unknown"}|`, { ok: false, chunks: result.chunks, ownerId: resolved.ownerId });
	return reply(`已发送（${result.chunks} 条）`, { ok: true, chunks: result.chunks, ownerId: resolved.ownerId });
}
