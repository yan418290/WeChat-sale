# 打磨日志 · 方向C 正式版 v2 + AI 悬浮助手

## Round 1（第 1 轮自查 · Edge headless 截图逐张看）

**主界面（方向C-虎瞳脉冲指挥舱.html）**
1. 最伤：折叠态所有图标左对齐贴边、被裁切 —— 大改侧边栏时丢了 `align-items:center`。→ 补 `align-items:center`，展开态 `stretch`。
2. 最伤：隐藏标签（opacity:0）仍占位，把图标和折叠按钮的箭头挤出边框外。→ 全部改为 `display:none`，展开时用 `lblIn` 入场动画（带 .12s 延迟），过渡观感不变。
3. 展开态折叠按钮文字恒为「展开菜单」。→ 拆成 `lb-c`/`lb-o` 两个标签按状态切换（展开→「收起菜单」）。
4. 顺手修掉亮色主题一行损坏的 CSS（`--ink-3:#9success99ea9`）。

**悬浮窗（悬浮窗-AI销售副驾.html）**
5. 主题切换按钮 `position:absolute` 未设 top，飘在舞台中部。→ `top:22px`。
6. 折叠态速览条文字换行错乱（三行残字）。→ 缩短文案 + `white-space:nowrap;overflow:hidden`。

## Round 2（第 2 轮自查）

7. 黑虎头像在白色底衬内偏小、存在感弱。→ 主界面 40→44px，悬浮窗 mini logo 17→19px。
8. 复查折叠态裁剪放大图：图标居中 ✓、折叠按钮箭头居中 ✓、主题按钮正常 ✓、logo 暗底清晰可读 ✓ —— 找不出值得再改的第三处，收环。

## 已确认非问题
- 截图右侧空带：Edge headless 渲染视口特性，v1（shot-C.png）同样存在，浏览器实际打开是满宽的，不修。

## 最终产物
- 方向C-虎瞳脉冲指挥舱.html（#open 展开 / #open-light / #light 亮色）
- 悬浮窗-AI销售副驾.html（默认展开 · #folded 折叠 · #light / #light-folded 亮色）
- 截图：C-v2-{dark,light}-{open,fold}.png、assist-{dark,light}-{open,fold}.png

# v3 · 侧边栏与真实功能一一对应

对齐 copilot/webui.py 真实导航（nav-text L553-570 / view-map L752-760 / 二级分组 L764-766）：

1. 侧边栏 7 个演绎项 → 5 个真实项：收件箱 / 客户 / 知识库 / 销售陪练 / 设置；客户与知识库、设置带二级子项（对话记录·客户分析 / 知识话术·存量导入·异议库 / 运行设置·智能体），子项仅展开态显示（rn-sub，lblIn 入场）。底部「系统设置」删除（设置已是导航项），仅留主题切换。
2. 主区口径对齐：页题「收件箱 · 待人工确认」；顶栏 pill 改「渠道在线 · 企微/个微」+「演示模式」；KPI 改 待人工确认 / 今日待办 / 近 30 天成交 / 客户总数（对应 overview 区块与今日待办 stats）；待确认卡标题改「待人工确认」，加三步出站提示条（webui.py L1039 原口径：「复制话术 → 到微信/企微粘贴发送 → 回来点已发送，本程序不会替你发消息」）；右栏卡片副标标注对应模块（客户分析 / 对话记录 / 收件箱待办）。
3. 修掉一个存量布局 bug：`.app` 与 `.cols` 的隐式 grid 行会被卡片内容 max-content 撑破（980 视口下主题按钮被挤出屏）。→ 两层都加 `grid-template-rows:minmax(0,1fr)`，卡片内滚动生效。
4. headless 截图新增 `#shot` 模式（关闭 lblIn/msgIn 等入场动画），保证截到最终态。

最终产物：C-v3-{dark,light}-{open,fold}.png（对应 hash：#open / #open-light / #light / 空即可折叠态；加 -shot 关动画）

## v3.1 · 侧边栏扁平化（用户定稿）
去掉全部二级子项，改为 9 个一级项，仍与 webui.py 的 9 个 view 一一对应：作战室(overview) / 客户雷达(sessions) / 客户档案(analysis) / 存量导入(imports) / 知识库(knowledge) / 异议库(objections) / 销售陪练(roleplay) / 智能体(agent) / 设置(settings·运行设置)。页题同步改「作战室」，rn-sub 样式删除。

# v4 · 全页面覆盖（design-demos/方向C-全页面设计.html）

单文件 hash 路由（`#p=<view>+shot+open[+light]`），9 个视图 ↔ webui.py 9 个 view 一一对应，覆盖 55 个 UI 模块 + 6 类弹窗：

- **作战室 overview**：8 KPI（待人工确认/今日待办/逾期未完成/客户总数/今日Token/近30天成交额/近30天赢单率/AI采纳率）· 待确认队列（Guard PASS/LOW RISK/BLOCK 三态 + 三步出站提示）· 近30天成交（异议TOP + 四段漏斗）· 右栏：客户分析温度雷达 / 当前会话 / 今日待办 / 最近客户
- **客户雷达 sessions**：会话列表（未读徽标/防抖提示）· 聊天卡（Guard 合并条/typing/接管、AI建议、逐字稿、报价、标记成交/流失/客户分析）· composer（复制内容/记录为已发送，「本程序不代发」）
- **客户档案 analysis**：7 指标格 · 渠道与生命周期 8 kv · 12 维度卡（置信度 hi/mid/lo pill + 依据）· 人工补充信息（note 增删 + 修订结论）
- **存量导入 imports**：文本导入表单（渠道 select + 格式示例 + 先进待确认队列）· 截图识别上传 · 待确认导入（预览/入库/放弃 + 空态）
- **知识库 knowledge**：待确认知识（采纳/忽略）· 已生效列表
- **异议库 objections**：只读 6 行（出现次数/成交数/成交率 + 待破/可解/已破解/高流失/冷启动徽标）
- **销售陪练 roleplay**：场景×难度发起 · 对练进行中（textarea Ctrl+Enter）· 对练记录 + 评分块
- **智能体 agent**：助理设定（开关/名称/角色/目标/语气/打法铁律/禁忌/知识库自动吸收+注入上限）· 投喂学习 · 本次提炼待确认 · 已沉淀打法（含停用态[恢复]）
- **设置 settings**：模型接入（base_url/API Key/judge+writer/超时/演示模式）· 业务画像 · 渠道接入（企微/个微通道 select + OCR 阈值 + 测试连接）· AI 悬浮助手 · 提醒阈值（20/40/70 + Webhook + 演练模式）
- **弹窗**：待人工确认（3 版本网格 + sug 行 + 三步提示）· 标记成交 · 标记流失 · 电话逐字稿（含记录通话）· 报价助手（已具备/仍缺失 + 档位）· 导入预览

自查与修复（Round 1，Edge headless 12 张暗/亮逐张看）：

1. 最伤：作战室右栏（.rail）无 CSS 规则——分块写入时把 v3.1 的 `.rail{display:flex;...}` 整条丢了，右栏按普通块堆叠溢出视口，最近客户卡不可见。→ 补 `.rail{display:flex;flex-direction:column;gap;min-height:0;overflow-y:auto}` + 隐藏滚动条。
2. 根因排查用 headless --dump-dom 注入测量脚本实measure：115% DPI 下视口仅 854 CSS px，`.cols` 仅 ~657px，右栏三张固定卡 626px 装不下、「当前会话」被压成 2px。→ KPI 改单行 8 个（.kvi padding 10/13、kv 22px）+ topbar/app/view 全局间距收紧 + 雷达 88→62px、todo/最近客户行距紧凑化；会话卡 min-height:84 保底。
3. 排查中踩的坑（记录备查）：① Edge 对同一 file:// 路径缓存极顽固，?v=2 和 --disk-cache-size=1 都不生效——**截屏必须先 Copy-Item 到 %TEMP% 新文件名再截**；② Start-Process 批量循环复用同一 --user-data-dir 会挂到已运行实例、静默不产图——每次调用须独立 profile 目录并校验输出文件 mtime；③ Read 工具 offset 参数本会话多次失效（始终返回文件头），改用 PowerShell 切片定位。
4. 重截 12 张（F9-01~12）复核：overview 暗/亮右栏四卡全部可见 ✓，sessions/analysis/imports/knowledge/objections/roleplay/agent/settings 全部通过（agent/settings 右列/详情区内部滚动为预期行为）。

最终产物：方向C-全页面设计.html + F9-01~F9-12 截图（暗 9 + 亮 3）。查看方式：`#p=overview` 等 9 个 hash；`+open` 展开侧栏、`+light` 亮色、`+shot` 关动画（截图用）。

# v5 · 真实前端落地（copilot/webui.py）

把 v4 设计稿落到真实工作台，采用「外科手术式拼接」：全部 JS 数据逻辑与 9 个 view section 原封不动，只换皮——

1. `<style>` 块整体替换为方向C皮肤：暗色为 `:root` 默认、亮色走 `html[data-theme="light"]` 覆盖；旧变量名（--ink/--muted/--brand/--ok/--glass…）全部映射到新色板，保证 JS 内联 var() 兼容；保留旧 class/ID 名（nav-btn/kpi/row-item/session-row/msg/modal…）承载新视觉。
2. 骨架区（aurora→content 之间）替换为：极光 conic 渐变 + 扫描线 + 呼吸圆环 ambient、可折叠侧栏（76↔206px，body.nav-open + --railw，默认折叠，localStorage 'hh-rail'，#rail-fold 独立监听 + #fold-lb 标签）、logo 白色圆盘衬底（修复暗色看不清）、9 个一级导航（作战室/客户雷达/客户档案/存量导入/知识库/异议库/销售陪练/智能体/设置，#nav-pending/#nav-knowledge 角标保留）、主题按钮移入侧栏底部 side-foot + side-note。
3. JS 最小改动：VIEW_META 更新为 9 项新名称与副标题；GROUP_TABS={}（扁平导航，switchView 二级 tab 自然不再渲染）；漏斗 inline 色 #6366f1/#6b7280/rgba(99,102,241,.14) → var(--brand)/var(--muted)/var(--brand-soft)；head 主题脚本 fallback 改默认 dark；`<html data-theme>` 改 dark；尾部追加 railSet/rail-fold 折叠逻辑。
4. 自查修复：单卡片视图（设置/知识库等）卡片不撑满高度 → 补 `.view > .card{flex:1;min-height:0}`；KPI 网格改 auto-fit（适配任意 KPI 数量）；chat/msg/a-dim/toast/modal 等组件样式按真实 JS 输出结构逐一核对后编写。
5. 截图自查（Edge headless，暗 9 视图 + 亮 3 + 暗/亮展开态共 14 张）：布局、玻璃卡片、极光底、折叠/展开态、亮暗主题全部通过（无后端空态截图，数据区为空属预期）。

最终产物：copilot/webui.py（真实工作台方向C皮肤，py_compile 通过）+ .screenshots/dev5/F5-*.png（14 张）。AI 悬浮窗不在本轮范围。

# v6 · AI 悬浮窗 1:1 落地（copilot/assist_ui.py 等）

对照《design-demos/悬浮窗-AI销售副驾.html》全量重写（用户铁律：设计稿与实现 1:1，冲突先问）：

- **页面重写**：方向C「虎瞳脉冲」皮肤 + 设计稿结构（流光条 / 头部 / 折叠速览 / 工具行 / 状态行 / 客户行含温度 / 3 张话术卡 / block 警示条 / 空态）。去整体浮动动画，保留极光、呼吸环、流光条（用户确认）。
- **三卡徽章统一**：guard 按生成批次判定（PASS / LOW RISK / BLOCK），三张话术卡共用同一结论（用户确认）。
- **换一版**：新增后端 `POST /api/assist/regenerate`（orchestration.regenerate_variant：按条重生成并避开当前全部已展示文本；不推进温度/阶段、不落 pending 队列）+ 前端每卡按钮（用户确认）。
- **窗口尺寸按设计稿**：折叠 300 / 展开 368；config 限宽 MAX=368；原生桥新增 `AssistBridge.setWidth`（SetWindowPos 改宽，右缘越界自动左移）。
- **修复启动弹窗**：内嵌 Python 缺 pywin32 导致「wecom：企业微信直接接入不可用」→ 已装 pywin32；采集链路依赖 Pillow / numpy / rapidocr_onnxruntime → 一并补装。
- **自查踩坑（备查）**：① Edge headless 旧模式在 150% DPI 下截图裁切，必须 `--headless=new` + 窗口尺寸按 1.5 倍（368→552）换算；② 沙盒 Shell 结束时子进程会被回收，常驻服务须用 run_in_background 启动；③ 改了 assist_ui.py 必须重启 serve 再截图（页面由进程内模板提供）；④ 删除「驳回」响应的 `status` 实际为 `"decided"` 而非 `"rejected"`。
- **截图自查**：4 态（暗/亮 × 展开/折叠）+ 真实窗口抓屏（折叠 300×100 → 点击展开 368×150）全部通过。
- 最终产物：copilot/assist_ui.py、assist_window.py、orchestration.py、workbench.py、config.py + .screenshots/assist-v6/V6-*.png、real-*.png。
