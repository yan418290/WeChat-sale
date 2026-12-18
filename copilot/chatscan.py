"""聊天窗口文本的公共解析：时间分隔条、正文归一化与增量比对键。

两个桌面渠道（个人微信 / 企业微信）手动采集拿到的都是「当前窗口可见的一屏消息」，
其中夹着微信自己插入的时间分隔条（「14:32」「昨天 15:04」「星期三 上午9:20」
「12月14日 08:30」），它们既不是客户发言也不是我方发言，要单独识别出来当作
其后消息的发生时间。

入库前还要把这一屏消息与数据库里已有的消息比对，只写增量；比对键统一用
「方向 + 归一化正文」，这样重复点「采集会话」不会写出重复行。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

__all__ = [
    "SKIP_CONVERSATIONS",
    "is_group_conversation",
    "message_key",
    "normalize_body",
    "parse_chat_timestamp",
    "resolve_capture_times",
    "should_skip_conversation",
]

# 非客户会话：采集话术与轮询采集都要跳过
SKIP_CONVERSATIONS = frozenset({
    "文件传输助手",
    "折叠的聊天",
    "折叠聊天",
    "微信团队",
    "微信支付",
    "公众号",
    "服务号",
    "服务通知",
    "客服消息",
    "订阅号",
    "腾讯新闻",
    "客户联系",
    "可能的商务伙伴",
    "企业微信开发者中心",
    "企业微信团队",
    "企业名片",
    "腾讯广告转化宝",
    "腾讯广告线索通",
    "企业数据存档",
    "上下游",
})

_GROUP_NAME_SUFFIXES = (
    "(群)", "（群）", "(群聊)", "（群聊）",
    "(外部群)", "（外部群）", "(外部群聊)", "（外部群聊）",
)
# 群聊标题常带成员数，如「项目群 (5)」
_GROUP_COUNT_SUFFIX = re.compile(r"[（(]\s*\d+\s*[)）]\s*$")


def is_group_conversation(name: object) -> bool:
    """按会话名识别群聊（@chatroom / 群后缀 / 成员数后缀）。"""
    text = normalize_body(str(name or ""))
    if not text:
        return False
    if "@chatroom" in text.lower():
        return True
    if text.endswith(_GROUP_NAME_SUFFIXES):
        return True
    return bool(_GROUP_COUNT_SUFFIX.search(text))


def should_skip_conversation(name: object) -> bool:
    """采集时需要跳过的会话：群聊与系统/平台会话。"""
    text = normalize_body(str(name or ""))
    if not text:
        return False
    return text in SKIP_CONVERSATIONS or is_group_conversation(text)

# 时间分隔条是「纯时间」文本，出现句读就说明是真实消息，不能当时间条吃掉
_PUNCTUATION = "。！？，,.!?;；~～"
_ABS_DATE = re.compile(r"^(?:(\d{4})\s*[-/年]\s*)?(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*[日号]?")
_REL_DATE = re.compile(r"^(今天|今日|昨天|昨日|前天)")
_WEEKDAY = re.compile(r"^(?:星期|礼拜|周)([一二三四五六日天])")
_MERIDIEM = re.compile(r"^(上午|早上|凌晨|中午|下午|晚上)")
_CLOCK = re.compile(r"^(\d{1,2})\s*[:：]\s*(\d{1,2})")

_REL_DAYS = {"今天": 0, "今日": 0, "昨天": 1, "昨日": 1, "前天": 2}
_WEEKDAY_INDEX = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_MERIDIEM_SHIFT = {"上午": 0, "早上": 0, "凌晨": 0, "中午": 0, "下午": 12, "晚上": 12}


def normalize_body(text: str) -> str:
    """折叠 OCR / UIA 文本里的多余空白，用于比对与落库。"""
    return " ".join(str(text or "").split()).strip()


def message_key(direction: str, body: str) -> str:
    """同一条消息在「数据库」和「采集结果」两边算出的键必须一致。"""
    return f"{str(direction or '').strip().lower()}\x1f{normalize_body(body)}"


def parse_chat_timestamp(text: object, now: datetime | None = None) -> datetime | None:
    """把聊天窗口里的时间分隔条解析成 datetime；不是纯时间条时返回 None。

    支持「14:32」「下午2:05」「昨天 15:04」「前天 9:00」「星期三 08:30」
    「12月14日 08:30」「2025年12月14日」；带正文的句子一律返回 None。
    """
    raw = " ".join(str(text or "").split()).strip()
    if not raw or len(raw) > 30 or any(ch in raw for ch in _PUNCTUATION):
        return None

    now = now or datetime.now()
    rest = raw
    date: datetime | None = None

    matched = _ABS_DATE.match(rest)
    if matched:
        month, day = int(matched.group(2)), int(matched.group(3))
        year = int(matched.group(1)) if matched.group(1) else now.year
        try:
            date = datetime(year, month, day)
        except ValueError:
            return None
        rest = rest[matched.end():].lstrip()
    else:
        matched = _REL_DATE.match(rest)
        if matched:
            date = (now - timedelta(days=_REL_DAYS[matched.group(1)])).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            rest = rest[matched.end():].lstrip()
        else:
            matched = _WEEKDAY.match(rest)
            if matched:
                target = _WEEKDAY_INDEX[matched.group(1)]
                today = now.replace(hour=0, minute=0, second=0, microsecond=0)
                # 微信只在跨天时标注星期，当天不会出现，所以命中即取上一个同名日
                delta = (today.weekday() - target) % 7 or 7
                date = today - timedelta(days=delta)
                rest = rest[matched.end():].lstrip()

    hour, minute = 0, 0
    has_clock = False
    matched = _MERIDIEM.match(rest)
    meridiem = ""
    if matched:
        meridiem = matched.group(1)
        rest = rest[matched.end():].lstrip()
    matched = _CLOCK.match(rest)
    if matched:
        hour, minute = int(matched.group(1)), int(matched.group(2))
        if hour > 23 or minute > 59:
            return None
        has_clock = True
        rest = rest[matched.end():].lstrip()

    if rest or (date is None and not has_clock):
        return None
    if meridiem and hour < 12:
        hour += _MERIDIEM_SHIFT[meridiem]
    if date is None:
        date = now.replace(hour=0, minute=0, second=0, microsecond=0)
    stamp = date.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if has_clock and stamp > now:
        # 只给时刻时，比现在晚的只能是昨天
        stamp -= timedelta(days=1)
    return stamp


def _coerce(value: object, now: datetime) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return parse_chat_timestamp(text, now)


def resolve_capture_times(values: list[object], now: datetime | None = None) -> list[datetime]:
    """按页面顺序补齐每条消息的发生时间。

    页面顶部往往落在上一屏，第一条时间分隔条之前的消息只知道「更早」，
    统一按第一条时间往前挪一分钟，保证落库后仍按先后顺序展示；
    整屏都没读到时间条时（微信刚打开、OCR 漏识别）退化成采集时刻。
    """
    now = now or datetime.now()
    stamps = [_coerce(value, now) for value in values]
    known = next((item for item in stamps if item is not None), None)
    if known is None:
        return [now] * len(stamps)
    fallback_start = known - timedelta(minutes=1)

    resolved: list[datetime] = []
    last: datetime | None = None
    for stamp in stamps:
        current = stamp or (last or fallback_start)
        if last is not None and current < last:
            current = last
        resolved.append(current)
        last = current
    return resolved
