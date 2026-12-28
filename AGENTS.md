# WeChat-sale ???????? Trae?

## Hard Constraints
- 本项目 v1 版本仅支持 1v1 单聊场景，群聊场景暂不纳入
- 双渠道（企业微信/个人微信）客户身份匹配键按渠道隔离：企微使用 external_userid，个人微信使用微信号，通过 interactions.channel 字段区分避免串号；禁止按昵称跨渠道合并客户
- 当前版本为「人工确认发送」：话术草稿经 Guard 三态门控后进入待确认队列，人工复制发送后点「已发送」记账；代码中没有任何自动发送实现，发送层仅预留。拟人化节律（8:00–23:00 时段白名单、5–60 秒随机打字延迟、个微强制开启）是后续启用自动发送时的要求，当前未实现
- 采集层必须实现双边对话回读（客户消息与我方已发送内容）。当前实现为：悬浮助手手动「采集当前会话」，或导入历史文本/截图（人工确认后落库）；渠道适配器的 poll() 未接入任何循环
- 故障熔断：决策层连续失败时转人工并告警，不自动回补积压消息

## Engineering Conventions
- 采用「渠道采集/发送层 + 独立编排决策层」的外挂架构：渠道仅负责消息的采集与投递，所有决策逻辑统一由编排层处理，不修改上游项目核心代码
- 双渠道共享同一套编排决策层与客户数据层，仅采集/发送实现差异化；渠道后端由 wecom.backend / wechat.backend 选择：wecom=filebridge（默认）/ auto（企微 OCR）；wechat=auto（默认，wxauto 优先、失效无感降级截图 OCR）/ wxauto / ocr / filebridge，文件桥目录为 data/bridge/<channel>/inbound.jsonl
- 个微 OCR 降级方案（2026-12-19）：wechat_auto.WeChatAutoChannel 门面包装 primary=WeChatWxAutoChannel + fallback=WeChatOcrChannel（继承 WeComAutoChannel，覆写窗口识别/群聊过滤/meta_source）；降级信号=primary poll 连续异常≥3 或 degraded property（consecutive_errors≥3 或 empty_polls≥10）；capture_current 仅对硬故障（"未安装 wxauto"/"无法连接微信客户端"）降级，前台类错误不降级；降级后默认保持 OCR（ocr_probe_seconds=0，探活 selftest 会抢焦点），>0 才定期探活切回。P1/P2/P3（气泡颜色判我方、OCR 模糊去重 similar()、布局自检哨兵 layout_sentinel）均实现于 wecom_auto.py，个微 OCR 子类直接复用；P4（一键回填输入框）用户明确不要，发送维持人工复制
- 气泡颜色判定教训（用户两次纠正，2026-12-19 真机抓屏定案）：**企微我方气泡是浅蓝不是绿**（#C9E7FF，hue≈207°，sat≈0.21），个微是绿（#9DF29F hue≈121°；经典 #95EC69 hue≈100°）；Jev 参考项目的绿判定照搬到企微会把蓝气泡判成对方消息（方向颠倒）。已改为 HSV 判定 `_is_me_bubble(red,green,blue,hue_range,min_saturation)`（mx==r/g/b 三分支 hue 公式，sat=(mx-mn)/mx，sat<0.15 或 mx<=mn 早退 False），企微渠道默认 `ocr_me_hue_range=(190.0,245.0)` 蓝、个微子类覆写 `(80.0,175.0)` 绿，`ocr_me_min_saturation=0.15` 两边共用；annotate_ocr_items 调用透传。注意：白底气泡 OCR 框内深色文字像素太稀时 p95-p5<150 判灰字 hint=None（设计行为，测试画点要密）
- 个微 4.x（Weixin.exe，Qt 窗口 896×648 真机实测）与企微 OCR 差异清单（2026-12-19 全面排查后已处理）：①气泡蓝/绿按渠道 hue 区间（见上）；②未读红点位置相反——个微在头像旁行左侧（真机红点 x≈45-60，覆写 `_unread_x_bounds` 返回 (36,80)，头像照片内红色像素会误报、代价仅多点击一次已读会话；企微在行右侧竖条），@我红字无解析；③个微群名无「(人数)」后缀，OCR 无法可靠判群聊（_skip_conversation docstring 已标注已知限制，靠 should_skip_conversation 名单兜底）；④布局默认值按个微实测：WeChatConfig ocr_nav_width_px=70（导航列图标 x≈8-56）、ocr_chat_top_margin_px=70（需盖住系统标题栏+会话标题行两层，首条消息 y≈78）、list_ratio=0.26、bottom=150 不变；⑤窗口识别只认 Qt51514QWindowIcon/3.x 类名且排除标题含"企业微信"；⑥组合式时间条（"昨天 15:04"/"11月18日 13:48"/"星期三 上午9:20"）正则已支持；⑦_ pick_row_name 剥除预览"[有人@我]"污染；⑧app_label 渠道化（企微"企业微信"/个微"个人微信"）用于 selftest 与报警文案。**已真机验证（2026-12-19）**：个微 4.x Qt 窗口对 PostMessage WM_LBUTTONDOWN/UP 合成点击完全响应（点文件传输助手→点回大吉大利，两图标题/选中行均跟随切换），会话轮询主链路可用，无需 SendInput。**仍待验证**：深色模式不支持
- 主链路：Orchestrator.run_once → process_pending（防抖聚合）→ handle_customer：M6 规则信号 → M3 状态标注 + M4 温度（合并为一次 LLM 调用）→ M5 plan_action 阶段调度 → 话术生成（知识库 BM25 检索 + 智能体打法）→ Guard 三态门控（pass / low_risk / block）→ 待确认队列
- 客户分层巡检：心跳按阈值/意向/阶段/承诺确定性分为高意向（tier:high）与中意向（tier:mid），调用 Orchestrator.inspect_customer 只读判定并生成草稿/建议，统一经 Guard 门控写入待确认队列（不自动发送）；同客户同分层每天一次（flag inspect:{cid}:{tier}:{day}），汇总提醒每天一次；跳过 takeover/dead/won/lost；巡检不推进客户温度与阶段
- 11 维客户画像（customer_analysis.py）由页面按需触发，不在自动链路内；知识库与销售陪练为独立模块
- 客户状态数据以本地 copilot.db 为主库，narad 仅作为适配回写层（原设计「narad 为唯一权威源」未落地）
- 消息聚合防抖：默认 20 秒窗口内的多条客户消息合并为一次输入，仅触发一次判断与回复
- 模型：models.use_fake=true 或 API 未配置时回退 FakeProvider（假模型）；联调真实模型需配置 base_url / api_key / judge_model / writer_model
- 成交副驾-完整方案.md 与 M3M4M5-字段与判定规则.md 顶部有「现状校准」节，记录设计稿与代码的差异；设计口径变更时必须同步更新该节，避免再次漂移
- 悬浮窗圆角方案：pywebview `transparent=True`（WebView2 透明背景）+ 页面自绘圆角卡片与投影，不做 DWM/GDI RGN 窗口裁切（二值裁切毛糙）；窗口=卡片+四周透明边距，边距常量在 copilot/config.py（ASSIST_FRAME_PAD_*）与 assist_ui.py JS（PAD_X/PAD_T/PAD_B）必须一致

## CI 打包（GitHub Actions 三平台安装包）
- 仓库 https://github.com/yan418290/WeChat-sale（Public，main 分支）。方案文件：.github/workflows/release.yml（tag v* 触发 + workflow_dispatch）、build_mac.sh、installer.iss（Inno Setup 6）、scripts/smoke_test.py（出包前自检：隔离 COPILOT_HOME → 等 data/instance.port → 轮询 /healthz）
- 用户数据与应用分离：launcher.user_home_dir() Windows=%LOCALAPPDATA%\黑虎AI签单王、macOS=~/Library/Application Support/黑虎AI签单王；升级安装器只覆盖应用目录即实现"增量更新+保留用户数据"，无需差分包
- 自检模式约定：环境变量 COPILOT_SMOKE=1 时 launcher 跳过单实例检测、直接 pick_port 选空闲端口——否则本机已有真实实例（占 8787）会导致 smoke 误超时
- macOS 适配要点：_MEIPASS 资源回退（windowed 模式下 _MEIPASS=Contents/Frameworks）；_fatal 的 ctypes.windll 调用需 os.name=="nt" 守卫；mac 构建不装 pythonnet/wxauto4/uiautomation/rapidocr（Windows 专属且懒加载，排除即安全）
- 发布流程：git push + 打 tag v* → Release 自动生成 Setup.exe / win portable zip / mac Intel DMG / mac arm64 DMG + SHA256SUMS.txt；mac 无签名（用户右键→打开放行 Gatekeeper），Windows 未签名有 SmartScreen 提示
- 2026-12-18 CI 打包测试已全绿（run 50249988158）：windows-latest / macos-15-intel（Intel）/ macos-15（Apple Silicon）三平台 PyInstaller + smoke 自检全部通过并产出 Artifacts
- ChineseSimplified.isl 已直接提交仓库（官方 issrc 已移除 Unofficial 中文翻译，raw.githubusercontent.com 会 404）；installer.iss 的 ignoreversion 与 replacesameversion 互斥（只用前者）
- build_exe.ps1 依赖装入 .build\venv（标准 site-packages 布局）：pywin32 的 pywintypes/pythoncom 在 pip --target 布局下 PyInstaller 定位不到，必须用 venv；pywin32/uiautomation/wxauto4/httpx/anytree/rapidocr 需显式安装（CI 全新环境无缓存）
- macOS 镜像：macos-13/14 已退役，用 macos-15（arm64）/ macos-15-intel

## Lessons Learned
- 同机并发运行多渠道采集发送层易发生窗口抢占、剪贴板串发冲突，需采用双机隔离或统一采集基座方案避免
- 设计从「自动发送」转向「人工确认发送」后方案文档未同步，导致文档与代码长期不一致；变更设计口径时需同步更新文档顶部「现状校准」与本项目记忆
- 用户反馈"改了没生效"时先核对 dist\黑虎AI签单王 的打包时间是否早于源码改动时间（2026-12-16 曾因旧包导致悬浮窗新交互被误报为缺失），改完源码需重新运行 build_exe.ps1
- 本机到 github.com 的 git 直连不稳（Connection was reset / 超时，api.github.com 反而可达）；push 后必须用 `git status -sb` 或 run 的 head_sha 确认远端已更新再触发 workflow——2026-12-18 曾因推送静默失败导致 CI 跑了旧提交白测一轮；连续失败时的有效做法是 20 秒间隔循环重试
- 用 `git add -A` 提交修复前先清理排查产生的 _*.json/_*.txt 临时文件，否则会误提交进仓库
