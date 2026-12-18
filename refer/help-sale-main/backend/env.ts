/**
 * 配置模块的唯一出口与汇总点。
 *
 * 解析实现按 platform.config.yaml 的配置段拆在 ./configs/ 下,这里负责把各段拼成完整配置并对外暴露:
 *
 *   server / logging                            → configs/runtime.ts
 *   data                                        → configs/data.ts
 *   model                                       → configs/model.ts
 *   context.compression                         → configs/context.ts
 *   knowledge / chunker / vector                → configs/retrieval.ts
 *   mysql / redis / notification / tools / mcp  → configs/integrations.ts
 *   defaults / company / userkey                → configs/defaults.ts
 *   subagents / automation / workflows / client → configs/features.ts
 *   milvus_backend / milvus_docker_compose      → configs/milvus.ts
 *   weixin                                      → configs/weixin.ts
 *
 * 各段返回类型都由 Pick<AppConfig> 派生,漏赋值或写错字段会在编译期报错,不会静默产出残缺配置。
 * 新增配置项的顺序:types.ts 的 AppConfig 加字段 → 对应 configs 子文件赋值 → 配置文件写注释说明。
 *
 * 铁律:**代码里不写任何配置默认值**。所有配置项都必须由 platform.config.yaml 显式提供,
 * 缺项、类型不对、取值非法都会在加载配置时抛错并指出具体配置键(见 configs/primitives.ts);
 * 要"关掉/留空"请在配置文件里显式写 false / "" / []。
 */
import { loadConfigFile, loadContextConfig, loadDataConfig, loadDefaultsConfig, loadFeaturesConfig, loadIntegrationsConfig, loadMilvusDeployConfig, loadModelConfig, loadRetrievalConfig, loadRuntimeConfig, loadWeixinConfig } from "./configs/index.js";
import type { AppConfig } from "./configs/types.js";

/** 按配置段汇总出完整配置对象,并校验跨段的安全组合。 */
export function loadConfig(): AppConfig {
	const file = loadConfigFile();
	const cfg: AppConfig = {
		...loadRuntimeConfig(file),
		...loadDataConfig(file),
		...loadModelConfig(file),
		...loadContextConfig(file),
		...loadRetrievalConfig(file),
		...loadIntegrationsConfig(file),
		...loadDefaultsConfig(file),
		...loadFeaturesConfig(file),
		...loadMilvusDeployConfig(file),
		...loadWeixinConfig(file),
	};
	// 共享库必须开登录 —— 这是整套 DataScope 隔离的前置条件。
	// data.mode=mysql 时 35 张业务表全在远程共享库,若 auth.enabled=false:
	//   dataScopeOf / requireAdmin / 微信 owner 三条链路同时退化成放行,
	//   匿名请求即可经 /api/v1/export 或 sql 工具拖走全店数据。
	// 在配置加载期硬失败(而不是运行时告警),防的是「一次误配让整套隔离失效」。
	if (cfg.dataMode === "mysql" && !cfg.authEnabled) {
		throw new Error(
			"配置冲突:data.mode=mysql(全店共享业务库)时 auth.enabled 必须为 true。" +
			"关闭登录会让 dataScopeOf / requireAdmin 全部放行,匿名请求可读全库。" +
			"请改 platform.config.yaml 的 auth.enabled: true(单机自用请改用 data.mode: local)。",
		);
	}
	return cfg;
}

/** 应用全局配置实例:各模块顶部直接 import { config } 使用,配置只来自 yaml。 */
export const config: AppConfig = loadConfig();

/** 配置文件定位/读取:留给测试与工具按需重载、校验配置文件本身。 */
export { loadConfigFile, locateConfigFile } from "./configs/index.js";
export type { AppConfig } from "./configs/types.js";
export type { FileConfig } from "./configs/file.js";
