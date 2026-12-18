import type { FastifyInstance } from "fastify";
import type { DatabaseSync } from "node:sqlite";
import type { LoginTicket } from "./login.js";
import type { WeixinSendResult } from "./types.js";
import { listWeixinMessages } from "./tables.js";
import { config } from "../../backend/env.js";
import { requireAdmin } from "../../backend/services/routes/helpers.js";
import type { WeixinBotRuntime, WeixinBotStatus } from "./index.js";

/**
 * 微信通道的 HTTP 接口。
 *
 * 权限模型(与"每个店员绑自己的微信"一致):
 *   - 登录后每个账号操作的是**自己那个机器人**:扫码登录、退出、发消息、审计
 *     全部按当前登录身份(ownerId)隔离,看不到也动不了别人的;
 *   - 没开登录(auth.enabled=false)时统一落到 owner "default";
 *   - `/api/v1/system/weixin` 是管理员视角:列出所有账号的机器人状态(只有状态,不含消息内容)。
 */

export interface WeixinContext {
	enabled: boolean;
	db: DatabaseSync;
	/** 取某个 owner 的运行时(每个登录账号一个机器人) */
	runtime(ownerId: string): WeixinBotRuntime;
	/** 部署级:所有已知 owner 的机器人状态(管理员) */
	statusAll(): WeixinBotStatus[];
	stop(ownerId?: string): void;
}

/** 当前请求属于哪个 owner:登录时是 userId;没开登录统一 default。 */
function ownerOf(request: { authUserId?: string }): string {
	return request.authUserId ?? "default";
}

export function registerWeixinRoutes(app: FastifyInstance, ctx: WeixinContext): void {
	/** 通道状态(自己那个机器人)。 */
	app.get("/api/v1/weixin/status", async (request) => {
		const status = ctx.runtime(ownerOf(request)).status();
		// 前端还读这两个开关,一起回给它
		return { ...status, autoReply: config.weixinAutoReply, commandsEnabled: config.weixinCommandsEnabled };
	});

	// 同时接受 GET 与 POST:浏览器直接打开就能拿到二维码,脚本调用也不用先凑一个 JSON body
	app.route({
		method: ["GET", "POST"],
		url: "/api/v1/weixin/login",
		handler: async (request, reply) => {
			if (!ctx.enabled) return reply.code(400).send({ error: "weixin_disabled", message: "微信通道未启用（weixin.enabled=false）。" });
			try {
				return await ctx.runtime(ownerOf(request)).startLogin();
			} catch (error) {
				return reply.code(502).send({ error: "weixin_login_failed", message: error instanceof Error ? error.message : String(error) });
			}
		},
	});

	app.get<{ Params: { id: string } }>("/api/v1/weixin/login/:id", async (request, reply) => {
		try {
			return await ctx.runtime(ownerOf(request)).pollLogin(request.params.id);
		} catch (error) {
			return reply.code(400).send({ error: "weixin_login_poll_failed", message: error instanceof Error ? error.message : String(error) });
		}
	});

	app.post("/api/v1/weixin/logout", async (request) => {
		const ownerId = ownerOf(request);
		ctx.runtime(ownerId).logout();
		return { ok: true };
	});

	app.post<{ Body: { to?: string; text?: string } }>("/api/v1/weixin/send", async (request, reply) => {
		const to = String(request.body?.to ?? "").trim();
		const text = String(request.body?.text ?? "").trim();
		if (!to || !text) return reply.code(400).send({ error: "invalid_request", message: "to 与 text 都是必填的。" });
		if (!ctx.enabled) return reply.code(400).send({ error: "weixin_disabled", message: "微信通道未启用（weixin.enabled=false）。" });
		const result = await ctx.runtime(ownerOf(request)).sendText(to, text);
		if (!result.ok) return reply.code(502).send({ error: "weixin_send_failed", message: result.error ?? "发送失败。", chunks: result.chunks });
		return result;
	});

	/** 收发审计:默认只看自己机器人上的;管理员带 ?ownerId= 可看指定账号的,不带则看全部。 */
	app.get<{ Querystring: { limit?: string; ownerId?: string } }>("/api/v1/weixin/messages", async (request, reply) => {
		const limit = Number(request.query?.limit ?? 50);
		const queryOwnerRaw = request.query?.ownerId;
		const queryOwner = queryOwnerRaw === undefined ? undefined : String(queryOwnerRaw).trim();
		let ownerId: string | undefined = ownerOf(request);
		if (queryOwner !== undefined) {
			// 显式指定 ownerId(含空串=看全部)需要管理员
			if (!requireAdmin(request, reply)) return;
			ownerId = queryOwner || undefined;
		}
		return { ownerId: ownerId ?? null, messages: listWeixinMessages(ctx.db, Number.isFinite(limit) ? limit : 50, ownerId) };
	});

	/**
	 * 部署级:所有账号的微信机器人状态(只给状态,不给消息内容;仅管理员)。
	 */
	app.get("/api/v1/system/weixin", async (request, reply) => {
		if (!requireAdmin(request, reply)) return;
		const accounts = ctx.statusAll();
		return {
			enabled: ctx.enabled,
			accounts,
			summary: {
				accounts: accounts.length,
				loggedIn: accounts.filter((a) => a.loggedIn).length,
				polling: accounts.filter((a) => a.polling).length,
				withError: accounts.filter((a) => a.lastError).map((a) => ({ ownerId: a.ownerId, lastError: a.lastError })),
			},
		};
	});
}