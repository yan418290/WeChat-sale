"""配置加载与默认值。

所有可调参数集中在 config.json，未配置项使用本文件的默认值。
"""

from __future__ import annotations

import json
import os
from dataclasses import MISSING, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

from .models import DRAFT_SENSITIVE_WORDS


@dataclass
class ModelConfig:
    """LLM 配置。judge 用于 M3+M4 判断，writer 用于 M7 话术生成。"""

    base_url: str = ""
    api_key: str = ""
    judge_model: str = ""
    writer_model: str = ""
    timeout: int = 45
    judge_temperature: float = 0.2
    writer_temperature: float = 0.7
    judge_max_tokens: int = 1600
    writer_max_tokens: int = 1200
    # 为 True 时使用确定性 Fake 模型（仅用于沙盒演示与测试）
    use_fake: bool = True


@dataclass
class BusinessConfig:
    """业务画像。决策层用它判断「我方信息是否足够报价」。"""

    business_type: str = "B2B 工业品"
    products: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=lambda: ["1688", "阿里国际站"])
    price_policy: str = ""
    bottom_line: str = ""
    levers: str = ""
    batna: str = ""
    payment_terms: str = ""
    icp: str = ""
    persona: str = ""
    price_tiers: dict[str, str] = field(default_factory=dict)
    moq: str = ""
    lead_time: str = ""
    # 报价前必须有答案的「我方信息」条目；缺失项数达到阈值时禁止生成报价话术
    quote_prerequisites: list[str] = field(
        default_factory=lambda: ["产品型号", "目标数量", "交期要求", "收货地区", "认证要求"]
    )
    quote_prerequisite_threshold: int = 3
    # ---- 业务画像：设置页只暴露下面这 5 类自由输入，其余字段留给老配置与内部策略 ----
    brand: str = ""            # 品牌/产品名称
    offer: str = ""            # 产品和服务（整段自由描述）
    extra: str = ""            # 其他（补充给模型的业务背景）

    def profile(self) -> dict[str, str]:
        """业务画像五类，供提示词与设置页共用。"""
        return {
            "品牌/产品名称": self.brand,
            "产品和服务": (self.offer or "、".join(self.products)),
            "目标客户画像": self.icp,
            "价格政策": self.price_policy,
            "其他": self.extra,
        }


@dataclass
class SendConfig:
    # 消息聚合窗口：客户连发多条时等待多久再判断
    debounce_seconds: int = 20
    # 24 小时内最多主动触达次数（用于人工跟进节奏提示）
    max_touch_24h: int = 3


@dataclass
class ThresholdConfig:
    base_temp: float = 10.0
    decay_per_day: float = 1.0
    signal_window_days: int = 7
    sales_temp: float = 50.0
    closing_temp: float = 75.0
    recovery_days: int = 7
    ghost_3d: int = 3
    ghost_7d: int = 7
    quote_silence_days: int = 3
    max_followups: int = 3
    breaker_failures: int = 3


@dataclass
class GuardConfig:
    """三态门控词表。"""

    block_keywords: list[str] = field(
        default_factory=lambda: [
            "退款", "退货", "退钱", "赔偿", "投诉", "起诉", "律师函", "曝光",
            "差评", "举报", "315", "私人账户", "个人账户", "私下转账", "水单",
            "回扣", "返点", "订单状态", "物流到哪", "发货了吗",
        ]
    )
    sensitive_keywords: list[str] = field(
        default_factory=lambda: list(DRAFT_SENSITIVE_WORDS)
    )
    competitor_names: list[str] = field(default_factory=list)
    max_draft_chars: int = 600
    # 知识库检索覆盖率低于该值时，含事实断言的草稿降级为低风险（转人工）
    min_retrieval_score: float = 0.5
    # 校验草稿中的数字是否都能在资料/客户原话中找到（防幻觉）
    check_numbers: bool = True


@dataclass
class NotifyConfig:
    webhook_url: str = ""
    dry_run: bool = True
    digest_hour: int = 10


@dataclass
class WeComConfig:
    """企业微信接入配置（原方案：桌面窗口截图 + OCR + 剪贴板发送）。

    backend:
      - auto: Windows 企业微信客户端桌面自动化（截图 OCR 采集，剪贴板粘贴发送）
      - filebridge: JSONL 文件桥（调试，或由外部采集进程对接）

    桌面方案不依赖官方接口，按「屏幕上看得到什么就采集什么」工作：
    截取窗口客户区 → OCR 识别会话列表与聊天区 → 未读会话逐条采集 → 发送时
    定位输入框，写入剪贴板后 Ctrl+V + Enter。布局参数按本机窗口自适应，
    下列比例与像素值为 1920×1080 / 100% 缩放下的经验值，可逐项覆盖。
    """

    backend: str = "auto"
    # 窗口类名，兼容 WXWorkWindow / WeComWindow 等旧版本
    window_class: str = "WeWorkWindow"
    window_title_hint: str = "企业微信"
    # strict: 采集时校验会话标题，防止 OCR 抖动认错人；off: 不校验
    verify_mode: str = "strict"
    # 三栏布局：导航 / 会话列表 / 聊天区
    # 导航栏宽度基本固定（约 56px），>0 时优先于 nav_width_ratio；设 0 则回退到比例
    nav_width_px: int = 56
    nav_width_ratio: float = 0.153
    list_width_ratio: float = 0.238
    chat_top_margin_px: int = 56
    chat_bottom_margin_px: int = 110
    input_bottom_offset_px: int = 60
    unread_strip_px: int = 28
    ocr_min_confidence: float = 0.5
    focus_timeout_seconds: float = 3.0
    state_file: str = "wecom_auto.json"


# 悬浮窗是贴边常驻的小工具，尺寸必须受约束：历史版本默认 380×560 明显过大，
# 且会把旧尺寸固化进用户配置，因此读写两侧都做上下限归一。
# 默认启动为紧凑态，只显示「标题条 + 企微/个微/采集会话/生成话术」工具条；
# 展开后放大窗口显示待确认速览、客户卡与建议话术；用户不能手动拉伸。
ASSIST_MIN_WIDTH = 280
ASSIST_MAX_WIDTH = 420
ASSIST_FOLDED_WIDTH = 320
ASSIST_COLLAPSED_HEIGHT = 96
ASSIST_EXPANDED_HEIGHT = 760
ASSIST_MIN_HEIGHT = 72
ASSIST_MAX_HEIGHT = ASSIST_EXPANDED_HEIGHT
ASSIST_DEFAULT_WIDTH = ASSIST_FOLDED_WIDTH
ASSIST_DEFAULT_HEIGHT = ASSIST_COLLAPSED_HEIGHT

# 窗口即卡片：悬浮窗本身与页面卡片尺寸一致，四周不留透明投影边距。
# 页面透明背景 + .app 自绘圆角，再由 assist_window 给原生窗口设置颜色键
# 把圆角外的窗体默认灰底抠成透明，圆角边缘因此是抗锯齿平滑过渡。
ASSIST_FRAME_PAD_X = 0
ASSIST_FRAME_PAD_TOP = 0
ASSIST_FRAME_PAD_BOTTOM = 0
# 四角圆角半径（CSS px）：必须与 assist_ui.py 里 .app 的 border-radius 保持一致。
ASSIST_CORNER_RADIUS = 16


def clamp_assist_size(width: Any, height: Any) -> tuple[int, int]:
    """把悬浮窗尺寸收敛到允许区间，非法值回落到默认尺寸。"""
    try:
        w = int(width)
    except (TypeError, ValueError):
        w = ASSIST_DEFAULT_WIDTH
    try:
        h = int(height)
    except (TypeError, ValueError):
        h = ASSIST_DEFAULT_HEIGHT
    w = max(ASSIST_MIN_WIDTH, min(ASSIST_MAX_WIDTH, w))
    h = max(ASSIST_MIN_HEIGHT, min(ASSIST_MAX_HEIGHT, h))
    return w, h


@dataclass
class AssistConfig:
    """悬浮助手：常驻置顶小窗，手动采集会话并按需生成建议话术。"""

    enabled: bool = True
    x: int = 40
    y: int = 80
    width: int = ASSIST_DEFAULT_WIDTH
    height: int = ASSIST_DEFAULT_HEIGHT
    # 上次使用的采集通道：wecom / wechat
    channel: str = "wecom"
    # 关闭主窗口时：tray=最小化到系统托盘（默认，服务与悬浮窗继续运行）；exit=直接退出程序
    close_action: str = "tray"


# 智能体可选的「使用场景」：生成话术时按当前会话阶段匹配注入对应智能体
AGENT_SCENARIOS = (
    "通用",
    "新客接待",
    "需求确认",
    "报价成交",
    "异议处理",
    "跟进唤醒",
    "售后复购",
)


@dataclass
class AgentConfig:
    """自定义智能体：用户可配置多个人设与打法，生成话术时按场景注入。

    能力条目存放在 state 库的 agent_playbook 表（按 agent_id 隔离）。
    """

    id: str = "agent-1"
    enabled: bool = True
    name: str = "销冠助理"
    # 使用场景：如 通用 / 新客接待 / 需求确认 / 报价成交 / 异议处理 / 跟进唤醒 / 售后复购
    scenario: str = "通用"
    # 角色定位：它是谁、服务谁（空串则不注入提示词）
    role: str = "资深销售顾问，陪一线卖家推进客户成交与复购"
    # 目标：它要帮你达成什么
    goals: str = "判断客户所处阶段与真实顾虑，给出能推动下一步（回复、试用、报价、下单）的具体做法"
    # 语气与风格
    style: str = "口语化、简洁、有礼貌；先回应客户的问题再推进，不堆砌卖点"
    # 必须遵守的打法铁律
    rules: str = "先回答再推进；报价前先确认型号、数量、交期；每次只推动一个下一步；不确定的信息不编造，标注需人工确认"
    # 明确禁忌
    avoid: str = "不承诺未经确认的价格、账期、交期；不贬低竞品；不生硬推销、不连续追问"
    # 知识库条目通过审核后，自动蒸馏成智能体打法
    auto_learn: bool = True
    # 单次生成注入的打法条目上限，避免提示词膨胀
    max_items: int = 6


@dataclass
class BackupConfig:
    """SQLite 每日自动备份（方案 §12：保留 14 天）。"""

    enabled: bool = True
    keep_days: int = 14
    include_narad: bool = True


@dataclass
class WeChatConfig:
    """个人微信接入配置。

    backend:
      - wxauto: Windows 微信客户端桌面自动化（需保持微信登录且窗口可操作）
      - ocr: 截图 OCR 备选方案（与企微渠道同一套采集核心）
      - auto: 优先 wxauto；wxauto 失效（如微信升级后 UIA 接口变化）时
        自动无感降级到 OCR，无需人工干预（默认）
      - filebridge: JSONL 文件桥
    """

    backend: str = "auto"
    # 为空表示监听全部会话；填写后只监听这些会话
    watch_sessions: list[str] = field(default_factory=list)
    # 已读消息 hash，持久化在 data/channels 下，重启后不会重复导入
    state_file: str = "wechat_wxauto.json"
    # ---- 截图 OCR 备选方案（backend=auto 降级时 / backend=ocr 时使用）----
    ocr_state_file: str = "wechat_ocr.json"
    # 降级到 OCR 后，每隔多少秒探测一次 wxauto 是否恢复；0 = 不自动切回，
    # 保持 OCR 采集直到重启程序或改回配置（探测会短暂抢焦点，默认关闭）
    ocr_probe_seconds: int = 0
    # 个微窗口布局参数（与企微渠道同含义）：左侧导航宽 / 会话列表宽占比 /
    # 聊天区上下留白。4.x（Weixin.exe）真机截图实测：导航约 70px，
    # 列表占比约 0.27；顶部需盖住「系统标题栏 + 会话标题行」两层
    ocr_nav_width_px: int = 70
    ocr_list_width_ratio: float = 0.26
    ocr_chat_top_margin_px: int = 70
    ocr_chat_bottom_margin_px: int = 150


@dataclass
class Config:
    data_dir: str = "data"
    narad_db: str = "data/narad.db"
    phrases_dir: str = "refer/trade-chat-coach-skills-main"
    bridge_dir: str = "data/bridge"
    models: ModelConfig = field(default_factory=ModelConfig)
    business: BusinessConfig = field(default_factory=BusinessConfig)
    send: SendConfig = field(default_factory=SendConfig)
    thresholds: ThresholdConfig = field(default_factory=ThresholdConfig)
    guard: GuardConfig = field(default_factory=GuardConfig)
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    wecom: WeComConfig = field(default_factory=WeComConfig)
    wechat: WeChatConfig = field(default_factory=WeChatConfig)
    assist: AssistConfig = field(default_factory=AssistConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    # 多智能体配置；为空时自动从 agent 兼容生成一个默认智能体
    agents: list[AgentConfig] = field(default_factory=list)
    backup: BackupConfig = field(default_factory=BackupConfig)

    def ensure_agents(self) -> list[AgentConfig]:
        """保证至少有一个智能体，并补齐唯一 id。"""
        items = [a for a in (self.agents or []) if isinstance(a, AgentConfig)]
        if not items:
            base = self.agent
            clone = AgentConfig(
                **{f.name: getattr(base, f.name) for f in fields(AgentConfig)}
            )
            clone.id = (clone.id or "").strip() or "agent-1"
            items = [clone]
        seen: set[str] = set()
        for i, a in enumerate(items):
            aid = (a.id or "").strip()
            if not aid or aid in seen:
                aid = f"agent-{i + 1}"
                while aid in seen:
                    aid = f"{aid}-x"
            a.id = aid
            seen.add(aid)
            a.scenario = (a.scenario or "通用").strip() or "通用"
        self.agents = items
        self.agent = items[0]
        return items
    # ---- 派生路径 ----
    @property
    def prompt_version(self) -> str:
        """提示词内容 hash 版本：提示词改动后自动变化，决定记录可据此归因。"""
        from .llm.prompts import prompt_version

        return prompt_version()

    @property
    def state_db(self) -> Path:
        return Path(self.data_dir) / "copilot.db"

    @property
    def narad_path(self) -> Path:
        return Path(self.narad_db)

    @property
    def channels_dir(self) -> Path:
        return Path(self.data_dir) / "channels"

    @property
    def backup_dir(self) -> Path:
        return Path(self.data_dir) / "backups"

    # ---- 加载/保存 ----
    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> "Config":
        candidate = path or os.environ.get("COPILOT_CONFIG") or "config.json"
        p = Path(candidate)
        if not p.exists():
            return cls()
        raw = json.loads(p.read_text(encoding="utf-8"))
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Config":
        known = {f.name for f in fields(cls)}
        kwargs: dict[str, Any] = {k: v for k, v in raw.items() if k in known}
        for f in fields(cls):
            sub_cls = _dataclass_type(f)
            if sub_cls is None:
                continue
            sub_raw = raw.get(f.name, {})
            if isinstance(sub_raw, dict):
                kwargs[f.name] = _merge_dataclass(sub_cls, sub_raw)
        cfg = cls(**kwargs)
        agents_raw = raw.get("agents")
        if isinstance(agents_raw, list):
            parsed: list[AgentConfig] = []
            for item in agents_raw:
                if isinstance(item, dict):
                    parsed.append(_merge_dataclass(AgentConfig, item))
            cfg.agents = parsed
        cfg.ensure_agents()
        # 老配置里可能存在超大尺寸，读入时统一收敛
        cfg.assist.width, cfg.assist.height = clamp_assist_size(
            cfg.assist.width, cfg.assist.height
        )
        if cfg.assist.close_action not in ("tray", "exit"):
            cfg.assist.close_action = "tray"
        return cfg

    def save(self, path: str | os.PathLike[str]) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(_to_plain(self), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def ensure_dirs(self) -> None:
        Path(self.data_dir).mkdir(parents=True, exist_ok=True)
        Path(self.bridge_dir).mkdir(parents=True, exist_ok=True)
        self.channels_dir.mkdir(parents=True, exist_ok=True)
        self.narad_path.parent.mkdir(parents=True, exist_ok=True)


def _dataclass_type(f) -> type | None:
    """取字段对应的 dataclass 类型（兼容 default_factory 写法）。"""
    if is_dataclass(f.default):
        return f.default.__class__
    if f.default_factory is not MISSING:
        try:
            sample = f.default_factory()
        except Exception:  # noqa: BLE001
            return None
        if is_dataclass(sample):
            return sample.__class__
    return None


def _merge_dataclass(cls: type, raw: dict[str, Any]) -> Any:
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in raw.items() if k in names})


def _to_plain(obj: Any) -> Any:
    if is_dataclass(obj):
        return {f.name: _to_plain(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_plain(v) for v in obj]
    return obj
