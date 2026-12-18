// notifications 域路由(由 v1 routes/list_for_view.ts 拆分而来)
import type { FastifyInstance } from "fastify";
import { listNotificationLogs } from "../../integrations_pi/tables/automation/notifications.js";
import { notifyOverdue } from "../notifications.js";
import { config } from "../../env.js";
import { artifactOwnerOf, requireAdmin, type RouteDeps } from "./helpers.js";

export function registerNotificationRoutes(app: FastifyInstance, deps: RouteDeps): void {
app.post("/api/v1/notifications/trigger", async (request, reply) => {
		if (!requireAdmin(request, reply)) return;
		const result = await notifyOverdue(deps.db, {
			reminders: deps.reminders,
			webhookUrl: config.notificationEnabled ? config.notificationWebhookUrl : undefined,
			ownerId: artifactOwnerOf(request) ?? "",
		});
		return reply.send(result);
	});

app.get("/api/v1/notifications", async (request) => {
		// 共享库登录态残缺时 artifactOwnerOf 返回 undefined,必须 fail-closed 给空集
		const ownerId = artifactOwnerOf(request);
		if (ownerId === undefined) return { logs: [] };
		return { logs: listNotificationLogs(deps.db, 20, ownerId) };
	});
}
