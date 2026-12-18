import { defineConfig } from "vitest/config";

// 全部测试统一放在仓库根 test/ 下,不再与模块 co-location。
// vitest 由 backend/package.json 的 npm test 启动(root = backend/),所以用 ../ 指回根目录的 test/。
// 静态体检类测试(读 schema.sql / 源码文本 / 前端文件)一律以 import.meta.url 所在目录为基准,
// 显式上溯到仓库根再拼出 backend/、front/、scripts/ 等路径,不再依赖"测试与被测文件同目录"这一前提。
export default defineConfig({
	test: {
		environment: "node",
		include: ["../test/**/*.test.ts"],
		exclude: ["node_modules/**"],
		pool: "forks",
		hookTimeout: 30_000,
		testTimeout: 30_000,
	},
});
