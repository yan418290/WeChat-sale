import path from "node:path";
import { fileURLToPath } from "node:url";

const REPO_ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

/** 把相对仓库根(或仓库内绝对)路径解析为绝对路径;越出仓库根返回 null(安全拦截)。 */
export function resolveRepoPath(raw: string): string | null {
	if (!raw || typeof raw !== "string") return null;
	const p = path.resolve(REPO_ROOT, raw);
	if (p !== REPO_ROOT && !p.startsWith(REPO_ROOT + path.sep)) return null;
	return p;
}

/** 工具上下文里可覆盖的文件策略(测试/嵌入式用;线上由 config 决定) */
export interface FileScopeOverride {
	allowOutsideRepo?: boolean;
}

/** 由工具上下文算出文件策略:默认取配置,上下文的 fileScope 只用于覆盖单项。 */
export function fileScopeFor(
	ctx: { fileScope?: FileScopeOverride } | undefined,
	defaults: { allowOutsideRepo: boolean },
): FileScope {
	const override = ctx?.fileScope;
	return {
		allowOutsideRepo: override?.allowOutsideRepo ?? defaults.allowOutsideRepo,
	};
}

export function repoRoot(): string {
	return REPO_ROOT;
}

export interface FileScope {
	/** 是否允许写到仓库之外(tools.fileWrite.allowOutsideRepo) */
	allowOutsideRepo: boolean;
}

/**
 * 工具侧统一的路径策略(读与写共用):
 *   1) allowOutsideRepo=true:允许任意本地路径(开发/单机场景);
 *   2) 其它:只允许仓库内路径。
 */
export function resolveToolPath(raw: string, scope: FileScope): { path?: string; error?: string } {
	if (!raw || typeof raw !== "string") return { error: "路径为空。" };
	// 相对路径一律按仓库根解析(与 file_read/txt 的历史语义一致),绝对路径原样使用
	const target = path.resolve(REPO_ROOT, raw);
	if (scope.allowOutsideRepo) return { path: target };
	if (target === REPO_ROOT || target.startsWith(REPO_ROOT + path.sep)) return { path: target };
	return { error: `路径超出仓库范围(tools.fileWrite.allowOutsideRepo=false):${target}` };
}