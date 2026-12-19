"""企业微信真实接入：桌面窗口截图 + OCR 只读采集。

不做协议逆向、不调用官方接口，完全按「屏幕上看得见什么就采集什么」工作：

1. 用 ``PrintWindow`` 截取企业微信窗口客户区（后台抓图，不抢焦点）；
2. 用 RapidOCR 识别三栏布局：左侧导航、中间会话列表、右侧聊天区；
3. 通过会话列表的未读红点定位待处理会话，逐个点击并校验会话标题，防止采集错人；
4. 聊天区文本按行聚类，按气泡左右位置区分「客户」与「我方」；
5. 每个会话持久化已见消息哈希，只上报新消息，首次启动默认只建立基线。

本渠道只读不写：话术由人工复制后在客户端自行发送，程序不代发任何消息。

依赖：``pywin32``、``Pillow``、``numpy``、``rapidocr_onnxruntime``。
缺依赖或窗口不可用时，各方法返回空结果而不是抛异常打断编排层。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import threading
import time
from ctypes import wintypes
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable

from ..chatscan import normalize_body, parse_chat_timestamp, should_skip_conversation
from ..models import IncomingMessage

try:  # 仅 Windows 可用；缺失时 healthy() 返回 False
    import win32gui  # type: ignore

    _HAVE_WIN32 = True
except Exception:  # noqa: BLE001
    win32gui = None  # type: ignore
    _HAVE_WIN32 = False

WINDOW_CLASS_CANDIDATES = ("WeWorkWindow", "WXWorkWindow", "WeComWindow")
PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202

logger = logging.getLogger(__name__)

# 旧版状态文件里 seen 存的是 sha1 摘要，用 40 位十六进制识别
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", ctypes.c_ushort),
        ("biBitCount", ctypes.c_ushort),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


# ======================= 纯函数（可独立测试） =======================
def normalize_ocr_text(text: str) -> str:
    """去掉 OCR 常见噪声：多余空白、零宽字符。"""
    cleaned = (text or "").replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def name_matches(expected: str, actual: str) -> bool:
    """会话名匹配：忽略空白与标点，允许包含关系与轻微 OCR 误差。"""
    left = _normalize_name(expected)
    right = _normalize_name(actual)
    if not left or not right:
        return False
    if left == right:
        return True
    if len(left) >= 2 and len(right) >= 2 and (left in right or right in left):
        return True
    return SequenceMatcher(None, left, right).ratio() >= 0.8


def parse_ocr_result(raw: Iterable[Any], min_confidence: float = 0.0) -> list[dict[str, Any]]:
    """把 RapidOCR 的原始输出转成带坐标的文本块。"""
    items: list[dict[str, Any]] = []
    for entry in raw or []:
        try:
            box, text, score = entry[0], entry[1], float(entry[2])
        except (TypeError, ValueError, IndexError):
            continue
        text = normalize_ocr_text(str(text))
        if not text or score < min_confidence:
            continue
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        items.append(
            {
                "text": text,
                "x": min(xs),
                "y": min(ys),
                "w": max(xs) - min(xs),
                "h": max(ys) - min(ys),
                "cx": (min(xs) + max(xs)) / 2,
                "cy": (min(ys) + max(ys)) / 2,
                "score": score,
            }
        )
    return items


def _is_me_bubble(
    red: int,
    green: int,
    blue: int,
    hue_range: tuple[float, float],
    min_saturation: float,
) -> bool:
    """按 HSV 色相判定「我方气泡颜色」。

    真机实测（2026-12-19）：企业微信新版我方气泡是浅蓝 #C9E7FF
    （hue≈207°，sat≈0.21），个人微信我方气泡是绿色 #9DF29F
    （hue≈121°，sat≈0.35；经典 #95EC69 hue≈100°）——两个 App 我方
    气泡颜色完全不同，色相区间按渠道配置（企微=蓝、个微=绿）。
    白色/浅灰聊天底色饱和度≈0，不会误判。
    """
    mx = max(red, green, blue)
    mn = min(red, green, blue)
    if mx <= 0 or mx - mn <= 0:
        return False
    if (mx - mn) / mx < min_saturation:
        return False
    if mx == red:
        hue = 60.0 * (((green - blue) / (mx - mn)) % 6)
    elif mx == green:
        hue = 60.0 * ((blue - red) / (mx - mn) + 2)
    else:
        hue = 60.0 * ((red - green) / (mx - mn) + 4)
    return hue_range[0] <= hue <= hue_range[1]


def annotate_ocr_items(
    items: list[dict[str, Any]],
    image: Any,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    min_bg_ratio: float = 0.45,
    small_ratio: float = 0.6,
    me_hue_range: tuple[float, float] = (80.0, 175.0),
    me_min_saturation: float = 0.15,
) -> list[dict[str, Any]]:
    """按气泡底色给每个 OCR 框标注归属（借鉴 Jev OCR 方案）。

    对每个文本框取样内部区域的像素逐框判定，而不是只按左右位置猜：

    - 框内众数底色占比 < ``min_bg_ratio`` → 文字叠在图片上，丢弃（keep=False）；
    - 字高 < 0.6×正常行高 → 小字（时间/角标），丢弃；
    - 底色为我方气泡颜色（HSV 色相在 ``me_hue_range`` 内且饱和度 ≥
      ``me_min_saturation``）→ 我方（side_hint="out"）；企微我方气泡是
      浅蓝、个微是绿，色相区间按渠道配置（见渠道类注释）；
    - 浅底深字（灰度 p95-p5 ≥ 150）→ 客户气泡（side_hint="in"）；
    - 其余灰色文字（时间分隔条等）→ side_hint=None，不进正文。

    拿不到像素（依赖缺失/空图）时原样返回，调用方退回位置判定。
    """
    if not items:
        return items
    try:
        import numpy as np  # type: ignore

        pixels = np.asarray(image.convert("RGB"))
    except Exception:  # noqa: BLE001
        return items
    height_px, width_px = pixels.shape[:2]
    med_h = _median([it["h"] for it in items if it["h"] > 0]) or 0.0
    for item in items:
        item.setdefault("keep", True)
        item.setdefault("side_hint", None)
        # 取框内部 80% 区域，避免把气泡边缘外聊天底色一起算进来
        inset_x = item["w"] * 0.1
        inset_y = item["h"] * 0.1
        x0 = int(max(item["x"] - offset_x + inset_x, 0))
        y0 = int(max(item["y"] - offset_y + inset_y, 0))
        x1 = int(min(item["x"] - offset_x + item["w"] - inset_x, width_px))
        y1 = int(min(item["y"] - offset_y + item["h"] - inset_y, height_px))
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue
        region = pixels[y0:y1, x0:x1]
        quant = (region.reshape(-1, 3).astype(np.int32) >> 3)
        colors, counts = np.unique(quant, axis=0, return_counts=True)
        modal = colors[counts.argmax()]
        ratio = float(counts.max()) / quant.shape[0]
        if ratio < min_bg_ratio:
            item["keep"] = False
            item["drop_reason"] = "image"
            continue
        if med_h > 0 and item["h"] < small_ratio * med_h:
            item["keep"] = False
            item["drop_reason"] = "small"
            continue
        red, green, blue = (int(value) << 3 for value in modal)
        if _is_me_bubble(red, green, blue, me_hue_range, me_min_saturation):
            item["side_hint"] = "out"
            continue
        gray = (
            region[:, :, 0] * 0.299
            + region[:, :, 1] * 0.587
            + region[:, :, 2] * 0.114
        )
        p95, p5 = np.percentile(gray, 95), np.percentile(gray, 5)
        if float(p95) - float(p5) >= 150:
            item["side_hint"] = "in"
    return items


# 会话列表行过滤：时间分隔、日期、未读徽标（纯数字）。
# 组合式「昨天 15:04」「11月18日 13:48」「星期三 上午9:20」（个微常见）整行命中
_META_TEXT_RE = re.compile(
    r"^(?:(?:昨天|前天|今天|星期[一二三四五六日天]|周[一二三四五六日天]"
    r"|\d{1,2}月\d{1,2}日|\d{1,2}/\d{1,2})"
    r"(?:\s*(?:上午|下午|凌晨|晚上|中午)?\s*\d{1,2}[:：]\d{2})?"
    r"|(?:上午|下午|凌晨|晚上|中午)?\s*\d{1,2}[:：]\d{2}"
    r"|\d{1,3}|\d+\s*条.*)$"
)
# 聊天正文过滤：只过滤时间分隔与条数提示；价格/数量/电话等纯数字是有效消息，必须保留
_CHAT_META_RE = re.compile(
    r"^(?:(?:昨天|前天|今天|星期[一二三四五六日天]|周[一二三四五六日天]"
    r"|\d{1,2}月\d{1,2}日|\d{1,2}/\d{1,2})"
    r"(?:\s*(?:上午|下午|凌晨|晚上|中午)?\s*\d{1,2}[:：]\d{2})?"
    r"|(?:上午|下午|凌晨|晚上|中午)?\s*\d{1,2}[:：]\d{2}"
    r"|\d+\s*条.*)$"
)


def group_list_rows(
    items: Iterable[dict[str, Any]],
    tolerance: int = 10,
    right_limit: float | None = None,
) -> list[dict[str, Any]]:
    """按 y 聚类会话列表文本，返回 [{name, cy, y0, y1, items}]。

    每个会话通常占两行：第一行是姓名 + 时间，第二行是消息预览 + 未读徽标。
    因此调用方需要传入较大的 ``tolerance``（约 34px）把它们聚成一行；
    姓名取最上面一行的文本，并排除右侧时间/未读数区域。
    """
    rows: list[dict[str, Any]] = []
    for item in sorted(items, key=lambda it: (it["cy"], it["x"])):
        if rows and abs(rows[-1]["cy"] - item["cy"]) <= tolerance:
            row = rows[-1]
            row["items"].append(item)
            row["cy"] = sum(it["cy"] for it in row["items"]) / len(row["items"])
        else:
            rows.append({"cy": item["cy"], "items": [item]})
    for row in rows:
        row["items"].sort(key=lambda it: (it["cy"], it["x"]))
        row["y0"] = min(it["cy"] for it in row["items"])
        row["y1"] = max(it["cy"] for it in row["items"])
        row["name"] = _pick_row_name(row["items"], right_limit)
    return [row for row in rows if row["name"]]


def _pick_row_name(
    items: list[dict[str, Any]], right_limit: float | None
) -> str:
    """从一行（可能含姓名、预览、时间、未读数）中挑出会话名。"""
    candidates = [
        item
        for item in items
        if item["text"]
        and not _META_TEXT_RE.match(item["text"])
        and (right_limit is None or item["x"] < right_limit)
    ]
    if not candidates:
        return ""
    top_cy = min(item["cy"] for item in candidates)
    top = [item for item in candidates if item["cy"] <= top_cy + 12]
    top.sort(key=lambda it: it["x"])
    # 预览里的「[有人@我]」若与姓名行合并，会污染会话名，先剥除
    return _join_tokens(
        re.sub(r"\[有人@我\]", "", item["text"]) for item in top
    )


def group_ocr_messages(
    items: Iterable[dict[str, Any]], chat_left: float, chat_right: float
) -> list[dict[str, Any]]:
    """把聊天区文本块聚类成消息，并区分 in/out。

    有颜色标注（annotate_ocr_items）时优先按气泡颜色判定我方/客户，
    没有标注的灰字（时间分隔条等）不进正文；完全没有可用标注时退回
    传统的左右位置判定（中线取聊天区 55% 处）。
    """
    ordered = [
        item
        for item in sorted(items, key=lambda it: (it["cy"], it["x"]))
        if item.get("keep", True)
    ]
    if not ordered:
        return []
    hinted = [item for item in ordered if item.get("side_hint") in ("in", "out")]
    if hinted:
        ordered = hinted
    line_height = _median([it["h"] for it in ordered if it["h"] > 0]) or 16.0
    center = chat_left + (chat_right - chat_left) * 0.55
    lines: list[dict[str, Any]] = []
    for item in ordered:
        hint = item.get("side_hint")
        if hint in ("in", "out"):
            side = hint
        else:
            side = "out" if item["cx"] >= center else "in"
        if lines and abs(lines[-1]["cy"] - item["cy"]) <= line_height * 0.6:
            line = lines[-1]
            line["items"].append(item)
            line["cy"] = sum(it["cy"] for it in line["items"]) / len(line["items"])
        else:
            lines.append({"cy": item["cy"], "items": [item], "side": side})
    messages: list[dict[str, Any]] = []
    for line in lines:
        text = _join_tokens([it["text"] for it in sorted(line["items"], key=lambda it: it["x"])])
        if not text:
            continue
        if messages and messages[-1]["side"] == line["side"] and (
            line["cy"] - messages[-1]["cy"] <= line_height * 1.6
        ):
            merged = messages[-1]
            merged["text"] = _join_tokens([merged["text"], text])
            merged["cy"] = line["cy"]
        else:
            messages.append({"text": text, "side": line["side"], "cy": line["cy"]})
    return messages


def new_message_suffix(
    previous: list[str], current: list[str], max_lookback: int = 300
) -> list[str]:
    """在两次可见文本序列之间找出新增后缀（历史滚动时自动退化为全部）。"""
    if not current:
        return []
    if not previous:
        return list(current)
    prev = previous[-max_lookback:]
    for size in range(min(len(prev), len(current)), 0, -1):
        if prev[-size:] == current[:size]:
            return current[size:]
    return list(current)


def message_hashes(texts: Iterable[str]) -> list[str]:
    """为同一屏内的重复文本生成按出现次序区分的哈希。"""
    counts: dict[str, int] = {}
    hashes: list[str] = []
    for text in texts:
        occurrence = counts.get(text, 0)
        counts[text] = occurrence + 1
        digest = hashlib.sha1(f"{text}#{occurrence}".encode("utf-8")).hexdigest()
        hashes.append(digest)
    return hashes


def similar(left: str, right: str, threshold: float = 0.75) -> bool:
    """OCR 抖动容错比较：识别差异在容忍范围内时视为同一条消息。

    先做长度差早退，再允许等长文本有一处字符不同，最后才走
    SequenceMatcher 相似度；比较前会去掉空白/标点/大小写差异。
    """
    a = _normalize_name(left)
    b = _normalize_name(right)
    if not a or not b:
        return a == b
    if a == b:
        return True
    if abs(len(a) - len(b)) > max(2, min(len(a), len(b)) // 4):
        return False
    if len(a) == len(b) and len(a) >= 3:
        diffs = sum(1 for x, y in zip(a, b) if x != y)
        if diffs <= 1:
            return True
    return SequenceMatcher(None, a, b).ratio() >= threshold


def unread_intervals(red_rows: Iterable[int], tolerance: int = 6) -> list[tuple[int, int]]:
    """把未读红点的 y 坐标合并成区间。"""
    intervals: list[tuple[int, int]] = []
    for row in sorted(set(red_rows)):
        if intervals and row - intervals[-1][1] <= tolerance:
            intervals[-1] = (intervals[-1][0], row)
        else:
            intervals.append((row, row))
    return intervals


# ======================= 渠道适配器 =======================
class WeComAutoChannel:
    """企业微信桌面自动化渠道：截图 OCR 只读采集。"""

    name = "wecom"
    backend = "wecom-auto"
    # 报错文案里对用户展示的 App 名称，个微子类覆写
    app_label = "企业微信"
    # 子类（个人微信 OCR 备选）用 meta.source 区分消息来源
    meta_source = "wecom_auto"
    # 我方气泡 HSV 色相判定：企微新版我方气泡是浅蓝（真机 #C9E7FF，
    # hue≈207°，sat≈0.21）；个微子类覆写为绿色区间（#9DF29F hue≈121°）
    ocr_me_hue_range: tuple[float, float] = (190.0, 245.0)
    ocr_me_min_saturation: float = 0.15

    def __init__(
        self,
        state_path: str | os.PathLike[str],
        window_class: str = "WeWorkWindow",
        window_title_hint: str = "企业微信",
        poll_interval_seconds: int = 3,
        first_poll_emit: bool = False,
        verify_mode: str = "strict",
        nav_width_px: int = 56,
        nav_width_ratio: float = 0.153,
        list_width_ratio: float = 0.238,
        chat_top_margin_px: int = 56,
        chat_bottom_margin_px: int = 110,
        unread_strip_px: int = 28,
        ocr_min_confidence: float = 0.5,
        check_every_polls: int = 20,
        layout_alert_polls: int = 3,
    ):
        self.state_path = Path(state_path)
        self.window_class = window_class or "WeWorkWindow"
        self.window_title_hint = window_title_hint or "企业微信"
        self.poll_interval_seconds = max(int(poll_interval_seconds or 1), 1)
        self.first_poll_emit = bool(first_poll_emit)
        self.verify_mode = (verify_mode or "strict").lower()
        self.nav_width_px = max(int(nav_width_px or 0), 0)
        self.nav_width_ratio = float(nav_width_ratio)
        self.list_width_ratio = float(list_width_ratio)
        self.chat_top_margin_px = int(chat_top_margin_px)
        self.chat_bottom_margin_px = int(chat_bottom_margin_px)
        self.unread_strip_px = int(unread_strip_px)
        self.ocr_min_confidence = float(ocr_min_confidence)
        self.check_every_polls = max(int(check_every_polls or 1), 1)
        self.layout_alert_polls = max(int(layout_alert_polls or 1), 1)
        self._poll_count = 0
        self._layout_failures = 0
        self._layout_alert = ""
        self._state = self._load_state()
        self._lock = threading.Lock()
        self._ocr: Any = None

    # ---------- 状态 ----------
    def status_text(self) -> str:
        if self._layout_alert:
            return self._layout_alert
        if not _HAVE_WIN32:
            return "企业微信桌面接入不可用：缺少 pywin32（pip install pywin32）"
        if self._find_window() is None:
            return "企业微信桌面接入：已配置，但未找到企业微信窗口"
        return f"企业微信桌面接入正常（窗口类 {self.window_class}，截图 OCR + 剪贴板）"

    def healthy(self) -> bool:
        if self._layout_alert:
            return False
        try:
            return _HAVE_WIN32 and self._find_window() is not None
        except Exception:  # noqa: BLE001
            return False

    def selftest(self) -> tuple[bool, str]:
        if not _HAVE_WIN32:
            return False, f"缺少 pywin32，无法读取{self.app_label}窗口（pip install pywin32）"
        try:
            self._ocr_engine()
        except Exception as exc:  # noqa: BLE001
            return False, f"OCR 依赖不可用：{exc}（pip install rapidocr_onnxruntime）"
        hwnd = self._find_window()
        if hwnd is None:
            return False, f"未找到{self.app_label}窗口，请确认客户端已登录并保持窗口打开"
        try:
            width, height = _client_size(hwnd)
            image = _capture_client(hwnd, width, height)
            items = self._ocr_image(image)
        except Exception as exc:  # noqa: BLE001
            return False, f"截图或 OCR 失败：{exc}"
        if not items:
            return False, "截图成功但未识别到文字，请确认窗口没有最小化或完全被遮挡"
        return True, f"{self.app_label}桌面接入正常（识别到 {len(items)} 段文本）"

    # ---------- 收 ----------
    def poll(self) -> list[IncomingMessage]:
        if not _HAVE_WIN32:
            return []
        with self._lock:
            hwnd = self._find_window()
            if hwnd is None:
                return []
            width, height = _client_size(hwnd)
            if width < 400 or height < 300:
                return []
            regions = self._regions(width, height)
            image = _capture_client(hwnd, width, height)
            # P3 锚点自检哨兵：定期核对布局与固定比例预期，偏差超阈值先报警，
            # 连续多次失败则停用采集（防客户端改版后静默采错），恢复后自动解除
            self._poll_count += 1
            if self._poll_count % self.check_every_polls == 0 or self._layout_alert:
                ok, detail = layout_sentinel(image, regions)
                if ok:
                    if self._layout_alert or self._layout_failures:
                        logger.info("企业微信布局自检恢复：%s", detail)
                    self._layout_failures = 0
                    self._layout_alert = ""
                else:
                    self._layout_failures += 1
                    logger.warning(
                        "企业微信布局自检异常（第 %d 次）：%s", self._layout_failures, detail
                    )
                    if self._layout_failures >= self.layout_alert_polls:
                        self._layout_alert = (
                            f"{self.app_label}界面自检连续失败，已暂停采集："
                            f"{detail}（请检查客户端是否改版、有无弹窗遮挡）"
                        )
                    if self._layout_alert:
                        return []
            list_items = [
                item for item in self._ocr_image(image)
                if _inside(item, regions["list"])
            ]
            rows = group_list_rows(list_items, tolerance=34, right_limit=_list_right_limit(regions))
            rows = [row for row in rows if not self._skip_conversation(str(row.get("name") or ""))]
            if not rows:
                return []
            primed = bool(self._state.get("primed"))
            unread = self._unread_intervals(image, regions["list"])
            if primed and not self.first_poll_emit:
                targets = [row for row in rows if _row_unread(row, unread)]
            else:
                targets = rows

            messages: list[IncomingMessage] = []
            for row in targets:
                try:
                    collected = self._collect_conversation(hwnd, row, regions, primed)
                except Exception:  # noqa: BLE001 - 单个会话失败不影响其它会话
                    continue
                messages.extend(collected)

            self._state["primed"] = True
            self._save_state()
            return messages

    def capture_current(self) -> dict[str, Any]:
        """采集当前正打开的会话（只读，不点击、不切换）。

        返回 {ok, conversation, messages:[{text, side, sender, time}], error}。
        """
        if not _HAVE_WIN32:
            return {"ok": False, "conversation": "", "messages": [], "error": "缺少 pywin32，无法采集企业微信"}
        with self._lock:
            hwnd = self._find_window()
            if hwnd is None:
                return {"ok": False, "conversation": "", "messages": [], "error": "未找到企业微信窗口，请确认客户端已登录"}
            if not _ensure_foreground(hwnd):
                return {
                    "ok": False,
                    "conversation": "",
                    "messages": [],
                    "error": "企业微信窗口当前不在前台（或已最小化、被其它窗口遮挡），请先切换到企业微信并打开客户聊天窗口后重试",
                }
            width, height = _client_size(hwnd)
            if width < 400 or height < 300:
                return {"ok": False, "conversation": "", "messages": [], "error": "企业微信窗口过小，无法采集"}
            regions = self._regions(width, height)
            image = _capture_client(hwnd, width, height)
            conversation = self._current_conversation(image, regions)
            if not conversation:
                return {"ok": False, "conversation": "", "messages": [], "error": "未能识别当前会话，请先在企业微信中打开客户聊天"}
            if self._skip_conversation(conversation):
                return {
                    "ok": False,
                    "conversation": conversation,
                    "messages": [],
                    "error": f"「{conversation}」是群聊或系统会话，不采集话术",
                }
            chat_image = image.crop(tuple(int(v) for v in regions["chat"]))
            items = self._ocr_image(
                chat_image,
                offset_x=regions["chat"][0],
                offset_y=regions["chat"][1],
            )
            items = annotate_ocr_items(
                items,
                chat_image,
                offset_x=regions["chat"][0],
                offset_y=regions["chat"][1],
                me_hue_range=self.ocr_me_hue_range,
                me_min_saturation=self.ocr_me_min_saturation,
            )
            grouped = group_ocr_messages(items, regions["chat"][0], regions["chat"][2])
            # 聊天区里居中的「14:32 / 昨天 15:04」是时间分隔条，用来给其后的消息定时间
            hints: list[tuple[float, str]] = []
            for item in items:
                stamp = parse_chat_timestamp(item.get("text"))
                if stamp is not None:
                    hints.append((float(item.get("cy") or 0), stamp.isoformat(timespec="seconds")))
            messages = []
            for msg in grouped:
                text = normalize_body(msg.get("text"))
                if not text or _CHAT_META_RE.fullmatch(text):
                    continue
                stamp = ""
                for cy, value in hints:
                    if cy <= float(msg.get("cy") or 0) + 8:
                        stamp = value
                messages.append({"text": text, "side": "out" if msg["side"] == "out" else "in",
                                 "sender": "", "time": stamp})
            if not messages:
                return {
                    "ok": False,
                    "conversation": conversation,
                    "messages": [],
                    "error": f"未识别到「{conversation}」的聊天内容，请确认企业微信已打开该客户聊天窗口且消息在可见区域后重试",
                }
            return {"ok": True, "conversation": conversation, "messages": messages, "error": ""}

    def _current_conversation(
        self,
        image: Any,
        regions: dict[str, tuple[int, int, int, int]],
    ) -> str:
        """识别聊天面板顶部的会话名称（取该区域最左侧的有效文本）。"""
        chat_x0, _y0, chat_x1, _y1 = regions["chat"]
        top = max(self.chat_top_margin_px + 12, 1)
        title_rect = (chat_x0, 0, min(chat_x1, chat_x0 + 520), top)
        items = self._ocr_image(image.crop(title_rect), offset_x=title_rect[0], offset_y=0)
        candidates = [
            item for item in items
            if str(item.get("text") or "").strip()
            and not _CHAT_META_RE.fullmatch(str(item["text"]).strip())
        ]
        if not candidates:
            return ""
        candidates.sort(key=lambda item: (item["x"], item["cy"]))
        return str(candidates[0]["text"]).strip()

    def _collect_conversation(
        self,
        hwnd: Any,
        row: dict[str, Any],
        regions: dict[str, tuple[float, float, float, float]],
        primed: bool,
    ) -> list[IncomingMessage]:
        conversation = row["name"]
        if self._skip_conversation(conversation):
            return []
        list_x0, _list_y0, list_x1, _list_y1 = regions["list"]
        # 点击姓名区域（列表中部），不要点头像，否则部分版本不会切换会话
        _post_click(hwnd, int(list_x0 + (list_x1 - list_x0) * 0.45), int(row["cy"]))
        time.sleep(0.25)

        width, height = _client_size(hwnd)
        image = _capture_client(hwnd, width, height)
        if self.verify_mode == "strict" and not self._title_matches(image, conversation, regions):
            return []

        chat_image = image.crop(tuple(int(v) for v in regions["chat"]))
        items = self._ocr_image(chat_image, offset_x=regions["chat"][0], offset_y=regions["chat"][1])
        items = annotate_ocr_items(
            items,
            chat_image,
            offset_x=regions["chat"][0],
            offset_y=regions["chat"][1],
            me_hue_range=self.ocr_me_hue_range,
            me_min_saturation=self.ocr_me_min_saturation,
        )
        grouped = group_ocr_messages(items, regions["chat"][0], regions["chat"][2])
        inbound = [msg["text"] for msg in grouped if msg["side"] == "in"]

        state = self._state.setdefault("conversations", {}).setdefault(
            conversation, {"seen": []}
        )
        # P2 抖动去重：OCR 每次可能把同一条消息识别得略有出入，精确哈希会把
        # 它当成新消息反复上报；改用文本相似度比对，旧状态文件里的摘要仍保留兼容
        legacy = [str(item) for item in state.get("seen") or []]
        legacy_hashes = [item for item in legacy if _HEX40_RE.fullmatch(item)]
        legacy_set = set(legacy_hashes)
        seen_texts = [str(item) for item in state.get("seen_texts") or []]
        hashes = message_hashes(inbound)
        fresh: list[str] = []
        fresh_hashes: list[str] = []
        for text, digest in zip(inbound, hashes):
            if digest in legacy_set:
                continue
            if any(similar(text, seen) for seen in seen_texts):
                continue
            fresh.append(text)
            fresh_hashes.append(digest)
        state["seen"] = (legacy_hashes + fresh_hashes)[-500:]
        state["seen_texts"] = (seen_texts + fresh)[-500:]
        state["last_scan"] = datetime.now().isoformat(timespec="seconds")

        if not primed and not self.first_poll_emit:
            return []
        out: list[IncomingMessage] = []
        for text in fresh:
            out.append(
                IncomingMessage(
                    channel=self.name,
                    customer_key=conversation,
                    text=text,
                    customer_name=conversation,
                    msg_type="text",
                    meta={"source": self.meta_source, "ocr": True},
                    external_id=hashlib.sha1(text.encode("utf-8")).hexdigest(),
                )
            )
        return out

    # ---------- 窗口与布局 ----------
    def _skip_conversation(self, name: str) -> bool:
        """会话过滤钩子；个人微信等子类可叠加群聊判定。"""
        return should_skip_conversation(name)

    def _find_window(self) -> Any:
        if not _HAVE_WIN32:
            return None
        candidates = {self.window_class, *WINDOW_CLASS_CANDIDATES}
        own_pid = os.getpid()
        found: list[Any] = []

        def _enum(hwnd: Any, _extra: Any) -> bool:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            try:
                class_name = win32gui.GetClassName(hwnd) or ""
                title = win32gui.GetWindowText(hwnd) or ""
            except Exception:  # noqa: BLE001
                return True
            if class_name not in candidates and self.window_title_hint not in title:
                return True
            pid = wintypes.DWORD()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == own_pid:
                return True
            try:
                left, top, right, bottom = win32gui.GetClientRect(hwnd)
            except Exception:  # noqa: BLE001
                return True
            if right - left >= 400 and bottom - top >= 300:
                found.append(hwnd)
            return True

        win32gui.EnumWindows(_enum, None)
        return found[0] if found else None

    def _regions(self, width: int, height: int) -> dict[str, tuple[int, int, int, int]]:
        # 导航栏宽度在不同分辨率下基本固定（约 56px），优先用像素值，避免比例在不同窗口宽度下错位
        nav_width = self.nav_width_px if self.nav_width_px > 0 else int(width * self.nav_width_ratio)
        list_width = max(int(width * self.list_width_ratio), 120)
        # 会话列表顶部有搜索框，从标题栏下方开始，避免把搜索框文字当成会话
        list_rect = (
            nav_width,
            self.chat_top_margin_px,
            nav_width + list_width,
            height,
        )
        chat_rect = (
            nav_width + list_width,
            self.chat_top_margin_px,
            width,
            max(self.chat_top_margin_px + 10, height - self.chat_bottom_margin_px),
        )
        return {"list": list_rect, "chat": chat_rect}

    def _title_matches(
        self,
        image: Any,
        conversation: str,
        regions: dict[str, tuple[int, int, int, int]],
    ) -> bool:
        chat_x0, _y0, chat_x1, _y1 = regions["chat"]
        title_rect = (
            chat_x0,
            0,
            min(chat_x1, chat_x0 + 520),
            max(self.chat_top_margin_px, 1),
        )
        items = self._ocr_image(
            image.crop(title_rect), offset_x=title_rect[0], offset_y=0
        )
        return any(name_matches(conversation, item["text"]) for item in items)

    def _unread_x_bounds(self, width: int) -> tuple[int, int]:
        """未读红点在会话列表行内的横向扫描范围（相对列表区左缘）。

        企微红点在行右侧竖条；个微（4.x）红点在头像右上角（行左侧），
        个微子类覆写。返回 (x0, x1)。
        """
        strip = max(6, min(self.unread_strip_px, width // 3))
        return width - strip, width

    def _unread_intervals(
        self, image: Any, list_rect: tuple[int, int, int, int]
    ) -> list[tuple[int, int]]:
        crop = image.crop(tuple(int(v) for v in list_rect))
        pixels = crop.load()
        width, height = crop.size
        x0, x1 = self._unread_x_bounds(width)
        red_rows: list[int] = []
        for y in range(height):
            for x in range(x0, x1):
                r, g, b = pixels[x, y][:3]
                if r >= 190 and g <= 110 and b <= 110:
                    red_rows.append(y)
                    break
        return [
            (start + int(list_rect[1]), end + int(list_rect[1]))
            for start, end in unread_intervals(red_rows)
        ]

    # ---------- OCR ----------
    def _ocr_engine(self) -> Any:
        if self._ocr is None:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            self._ocr = RapidOCR()
        return self._ocr

    def _ocr_image(
        self, image: Any, offset_x: float = 0, offset_y: float = 0
    ) -> list[dict[str, Any]]:
        import numpy as np  # type: ignore

        engine = self._ocr_engine()
        result, _elapsed = engine(np.array(image.convert("RGB")))
        items = parse_ocr_result(result or [], self.ocr_min_confidence)
        for item in items:
            item["x"] += offset_x
            item["y"] += offset_y
            item["cx"] += offset_x
            item["cy"] += offset_y
        return items

    # ---------- 状态持久化 ----------
    def _load_state(self) -> dict[str, Any]:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"primed": False, "conversations": {}}

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.state_path.with_suffix(".tmp")
            temp.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            temp.replace(self.state_path)
        except OSError:
            pass


# ======================= 布局自检（P3） =======================
def layout_sentinel(
    image: Any, regions: dict[str, tuple[int, int, int, int]]
) -> tuple[bool, str]:
    """锚点自检哨兵：核对截图与固定比例布局的预期是否仍然吻合。

    检查聊天区与会话列表的底色众数占比：正常情况下两者都以背景色为画面
    主体；弹窗遮挡、客户端大改版、深色弹层等会让占比显著下降。取不到
    像素时放行（宁可漏报也不误停）。
    """
    try:
        import numpy as np  # type: ignore

        pixels = np.asarray(image.convert("RGB"))
    except Exception:  # noqa: BLE001
        return True, "跳过布局自检（无法读取像素）"
    checks = (
        ("聊天区", regions["chat"], 0.40),
        ("会话列表", regions["list"], 0.25),
    )
    for label, (x0, y0, x1, y1), floor in checks:
        height_px, width_px = pixels.shape[:2]
        region = pixels[
            max(int(y0), 0): min(int(y1), height_px),
            max(int(x0), 0): min(int(x1), width_px),
        ]
        if region.size == 0:
            return False, f"{label}区域为空，布局比例与窗口尺寸不符"
        quant = (region.reshape(-1, 3).astype(np.int32) >> 3)
        _colors, counts = np.unique(quant, axis=0, return_counts=True)
        ratio = float(counts.max()) / quant.shape[0]
        if ratio < floor:
            return False, f"{label}底色占比仅 {ratio:.0%}（预期 ≥ {floor:.0%}），疑似弹窗遮挡或界面改版"
    return True, "布局正常"


# ======================= Windows 底层操作 =======================
def _setup_dlls() -> tuple[Any, Any]:
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    user32.GetDC.restype = ctypes.c_void_p
    user32.GetDC.argtypes = [ctypes.c_void_p]
    user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
    gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.GetDIBits.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
    ]
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    return user32, gdi32


def _client_size(hwnd: Any) -> tuple[int, int]:
    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    return max(right - left, 0), max(bottom - top, 0)


def _capture_client(hwnd: Any, width: int, height: int) -> Any:
    """用 PrintWindow 抓取窗口客户区，返回 PIL Image。"""
    from PIL import Image

    user32, gdi32 = _setup_dlls()
    hdc = user32.GetDC(hwnd)
    if not hdc:
        raise RuntimeError("GetDC 失败")
    mem_dc = gdi32.CreateCompatibleDC(hdc)
    bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
    old = gdi32.SelectObject(mem_dc, bitmap)
    ok = False
    try:
        ok = bool(user32.PrintWindow(hwnd, mem_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT))
        if not ok:
            ok = bool(user32.PrintWindow(hwnd, mem_dc, 0))
        if not ok:
            raise RuntimeError("PrintWindow 失败（窗口可能被最小化）")
        header = _BitmapInfoHeader()
        header.biSize = ctypes.sizeof(_BitmapInfoHeader)
        header.biWidth = width
        header.biHeight = -height
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0
        buffer = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(
            mem_dc, bitmap, 0, height, buffer, ctypes.byref(header), 0
        )
        return Image.frombuffer("RGB", (width, height), buffer, "raw", "BGRX", 0, 1)
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hdc)


def _ensure_foreground(hwnd: Any, timeout: float = 1.5) -> bool:
    """把目标窗口切到前台并确认它确实是当前前台窗口。

    PrintWindow 对后台/被遮挡/最小化的窗口仍可能返回旧画面，导致把不是当前
    聊天的内容当成客户会话。只有窗口确实可见且位于前台时才允许采集。
    """
    try:
        user32 = ctypes.windll.user32
    except Exception:  # noqa: BLE001 - 非 Windows 环境
        return False
    try:
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetForegroundWindow.argtypes = []
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_bool
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_bool
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        handle = ctypes.c_void_p(int(hwnd))
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, 9)  # SW_RESTORE
        if not user32.IsWindowVisible(handle):
            user32.ShowWindow(handle, 5)  # SW_SHOW
        target = int(hwnd)
        if int(user32.GetForegroundWindow() or 0) == target:
            return True
        user32.SetForegroundWindow(handle)
        deadline = time.monotonic() + max(timeout, 0.0)
        while time.monotonic() <= deadline:
            if int(user32.GetForegroundWindow() or 0) == target:
                return True
            time.sleep(0.05)
    except Exception:  # noqa: BLE001
        return False
    return False


def _post_click(hwnd: Any, x: int, y: int) -> None:
    user32 = ctypes.windll.user32
    lparam = (int(y) << 16) | (int(x) & 0xFFFF)
    user32.PostMessageW(hwnd, WM_LBUTTONDOWN, 1, lparam)
    user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam)


# ======================= 小工具 =======================
def _inside(item: dict[str, Any], rect: tuple[float, float, float, float]) -> bool:
    return rect[0] <= item["cx"] <= rect[2] and rect[1] <= item["cy"] <= rect[3]


def _row_unread(row: dict[str, Any], intervals: list[tuple[int, int]]) -> bool:
    y0 = float(row.get("y0", row["cy"]))
    y1 = float(row.get("y1", row["cy"]))
    return any(start - 8 <= y1 and y0 <= end + 8 for start, end in intervals)


def _list_right_limit(regions: dict[str, tuple[int, int, int, int]]) -> float:
    """时间/未读徽标所在的右侧区域，不参与会话名识别。"""
    x0, _y0, x1, _y1 = regions["list"]
    return x0 + (x1 - x0) * 0.78


def _normalize_name(name: str) -> str:
    return re.sub(r"[\s\W_]+", "", (name or "").lower())


def _join_tokens(tokens: Iterable[str]) -> str:
    parts = [token.strip() for token in tokens if token and token.strip()]
    if not parts:
        return ""
    text = parts[0]
    for part in parts[1:]:
        if _is_ascii_edge(text) and _is_ascii_edge(part):
            text += " " + part
        else:
            text += part
    return text


def _is_ascii_edge(text: str) -> bool:
    return bool(text) and ord(text[-1]) < 128


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[len(ordered) // 2]
