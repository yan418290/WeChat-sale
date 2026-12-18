/**
 * 生产重启脚本的静态回归:验证「记录真实 Node PID + 先发信号等退出 + 超时才强杀」。
 * PowerShell 代码无法在 Vitest 里直接执行,这里对脚本源码做契约断言。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const script = readFileSync(
	path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "scripts", "restart-service.ps1"),
	"utf8",
);

describe("restart-service.ps1", () => {
	it("直接启动 node,pid 文件记录的是真实服务进程而不是 cmd.exe launcher", () => {
		expect(script).not.toContain("Start-Process -FilePath 'cmd.exe'");
		expect(script).not.toContain("$cmdLine");
		expect(script).toContain("Start-Process -FilePath $nodeExe");
		expect(script).toContain("-PassThru");
		expect(script).toContain("$proc.Id | Out-File -FilePath $pidFile");
	});

	it("定义了 Ctrl+Break 发送与退出等待,信号走 Win32 控制台事件", () => {
		expect(script).toContain("GenerateConsoleCtrlEvent");
		expect(script).toContain("AttachConsole");
		expect(script).toContain("function Send-CtrlBreak");
		expect(script).toContain("function Wait-ForServiceExit");
		expect(script).toContain("function Request-GracefulStop");
	});

	it("停止路径先发信号并等待,只有超时才调用强杀兜底", () => {
		const stopSection = script.slice(script.indexOf("# ── 1)"), script.indexOf("# ── 2)"));
		expect(stopSection).toContain("Request-GracefulStop ([int]$oldPid)");
		expect(stopSection).toContain("Request-GracefulStop ([int]$ownerPid)");
		// 旧实现会在这一段直接强杀,现在强杀只能出现在兜底函数定义里
		expect(stopSection).not.toContain("Stop-ProcessTree ([int]$oldPid)");
		const graceful = script.slice(script.indexOf("function Request-GracefulStop"), script.indexOf("# ── 1)"));
		expect(graceful).toContain("Send-CtrlBreak $ProcessId");
		expect(graceful).toContain("Wait-ForServiceExit $ProcessId $port $graceSeconds");
		expect(graceful).toContain("Stop-ProcessTree $ProcessId");
	});

	it("强杀只在兜底函数里出现,且带明确告警", () => {
		expect(script).toContain("Stop-Process -Id $ProcessId -Force");
		expect(script).toContain("Write-Warning");
		expect(script).toContain("清理钩子可能未执行完");
	});
});
