"""M13 知识库冷启动：多格式解析 → 去重 → 结构化拆分 → 主题归档 → BM25 检索。

解析结果先进入 pending 队列，人工确认后才参与 M7 话术生成。
纯标准库实现：txt / md / csv / docx（zip+xml）/ URL；PDF 需要可选依赖 pypdf。
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.request import urlopen
from xml.etree import ElementTree

from .store import Store

__all__ = ["KnowledgeError", "KnowledgeBase", "TOPICS"]

TOPICS = ("产品", "价格", "案例", "异议", "其他")

TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "价格": ("价格", "报价", "多少钱", "单价", "折扣", "优惠", "成本", "费用", "价格表"),
    "案例": ("案例", "客户", "效果", "案例分享", "见证", "落地", "复购", "成交"),
    "异议": ("异议", "担心", "顾虑", "太贵", "不放心", "对比", "竞品", "为什么选", "质疑"),
    "产品": ("产品", "参数", "规格", "功能", "型号", "材质", "认证", "标准", "成分"),
}

CHUNK_SIZE = 700
CHUNK_OVERLAP = 80


class KnowledgeError(Exception):
    """知识库导入失败（格式不支持、解析失败等）。"""


class KnowledgeBase:
    def __init__(self, store: Store):
        self.store = store
        self._bm25: dict[str, BM25Index] = {}

    # ---------------- 导入 ----------------
    def import_file(
        self, path: str | Path, confirm: bool = False, topic: str = "", origin: str = "ai"
    ) -> dict[str, Any]:
        p = Path(path)
        if not p.exists():
            raise KnowledgeError(f"文件不存在：{p}")
        text = read_file_text(p)
        return self.preview_text(
            text, source=p.name, confirm=confirm, topic=topic, origin=origin
        )

    def import_url(
        self, url: str, confirm: bool = False, topic: str = "", origin: str = "ai"
    ) -> dict[str, Any]:
        text = read_url_text(url)
        return self.preview_text(
            text, source=url, confirm=confirm, topic=topic, origin=origin
        )

    def preview_text(
        self,
        text: str,
        source: str = "手工录入",
        confirm: bool = False,
        topic: str = "",
        origin: str = "ai",
    ) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise KnowledgeError("内容为空")
        origin = origin or "ai"
        known = self.store.knowledge_hashes()
        created: list[int] = []
        duplicates = 0
        for title, body in _split_chunks(text):
            digest = _content_hash(body)
            if digest in known:
                duplicates += 1
                continue
            known.add(digest)
            assigned = topic if topic in TOPICS else _classify(title, body)
            kid = self.store.add_knowledge(
                source=source,
                title=title,
                body=body,
                topic=assigned,
                content_hash=digest,
                status="approved" if confirm else "pending",
                origin=origin,
            )
            created.append(kid)
        if not created and duplicates:
            return {
                "source": source,
                "added": 0,
                "duplicates": duplicates,
                "ids": [],
                "status": "duplicate",
                "origin": origin,
            }
        self._bm25.clear()
        return {
            "source": source,
            "added": len(created),
            "duplicates": duplicates,
            "ids": created,
            "status": "approved" if confirm else "pending",
            "origin": origin,
        }

    def delete(self, knowledge_id: int) -> bool:
        ok = self.store.delete_knowledge(knowledge_id)
        if ok:
            self._bm25.clear()
        return ok

    def approve(self, knowledge_id: int) -> bool:
        ok = self.store.resolve_knowledge(knowledge_id, "approved")
        if ok:
            self._bm25.clear()
        return ok

    def reject(self, knowledge_id: int) -> bool:
        return self.store.resolve_knowledge(knowledge_id, "rejected")

    def approve_all(self) -> int:
        count = 0
        for item in self.store.list_knowledge("pending"):
            if self.store.resolve_knowledge(int(item["id"]), "approved"):
                count += 1
        if count:
            self._bm25.clear()
        return count

    # ---------------- 检索 ----------------
    def search(
        self, query: str, topic: str = "", limit: int = 5
    ) -> list[dict[str, Any]]:
        query = (query or "").strip()
        topic = (topic or "").strip()
        if not query:
            return []
        # 索引按话题分开缓存：否则第一次检索的话题过滤会一直沿用
        if topic not in self._bm25:
            docs = self.store.list_knowledge("approved")
            if topic:
                docs = [d for d in docs if d.get("topic") == topic]
            self._bm25[topic] = BM25Index(docs)
        hits = self._bm25[topic].search(query, limit=limit)
        return hits


# ---------------- 解析 ----------------
def read_file_text(path: str | Path) -> str:
    """解析本地文件为纯文本（支持 txt/md/csv/docx/pdf/html）。"""
    p = Path(path)
    if not p.exists():
        raise KnowledgeError(f"文件不存在：{p}")
    return _parse_file(p)


def read_url_text(url: str) -> str:
    """抓取并提取网页正文。"""
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise KnowledgeError("只支持 http/https 网址")
    try:
        with urlopen(url, timeout=15) as resp:  # noqa: S310 - 用户主动导入的公开资料
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
    except Exception as exc:  # 网络/编码问题统一提示
        raise KnowledgeError(f"抓取失败：{exc}") from exc
    try:
        html = raw.decode(charset, errors="replace")
    except LookupError:
        html = raw.decode("utf-8", errors="replace")
    text = _html_to_text(html)
    if not text.strip():
        raise KnowledgeError("网页未提取到有效正文")
    return text


def _parse_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md", ".markdown"):
        return _read_text(path)
    if suffix == ".csv":
        return _parse_csv(path)
    if suffix == ".docx":
        return _parse_docx(path)
    if suffix == ".pdf":
        return _parse_pdf(path)
    if suffix in (".html", ".htm"):
        return _html_to_text(_read_text(path))
    raise KnowledgeError(f"暂不支持的格式：{suffix or '未知'}（支持 txt/md/csv/docx/pdf/html）")


def _read_text(path: Path) -> str:
    for encoding in ("utf-8", "gb18030", "utf-16"):
        try:
            return path.read_text(encoding=encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _parse_csv(path: Path) -> str:
    text = _read_text(path)
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as exc:
        raise KnowledgeError(f"CSV 解析失败：{exc}") from exc
    lines = []
    for row in rows:
        cells = [c.strip() for c in row if c and c.strip()]
        if cells:
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _parse_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise KnowledgeError(f"DOCX 解析失败：{exc}") from exc
    root = ElementTree.fromstring(xml)
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    for para in root.iter(f"{ns}p"):
        parts = [node.text or "" for node in para.iter(f"{ns}t")]
        line = "".join(parts).strip()
        if line:
            paragraphs.append(line)
    return "\n".join(paragraphs)


def _parse_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        try:
            from PyPDF2 import PdfReader  # type: ignore
        except ImportError as exc:
            raise KnowledgeError(
                "PDF 解析需要安装可选依赖 pypdf（pip install pypdf）"
            ) from exc
    try:
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as exc:
        raise KnowledgeError(f"PDF 解析失败：{exc}") from exc


_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.I | re.S)
_BLOCK_RE = re.compile(r"</?(p|div|br|li|tr|h[1-6])[^>]*>", re.I)
_ANY_TAG_RE = re.compile(r"<[^>]+>")


def _html_to_text(html: str) -> str:
    text = _TAG_RE.sub("", html)
    text = _BLOCK_RE.sub("\n", text)
    text = _ANY_TAG_RE.sub("", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
    )
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


# ---------------- 拆分与归档 ----------------
def _split_chunks(text: str) -> list[tuple[str, str]]:
    """按标题/空行拆分，单块过大时按段落切分并保留少量重叠。"""
    sections: list[tuple[str, str]] = []
    current_title = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer, current_title
        body = "\n".join(buffer).strip()
        if body:
            sections.append((current_title or _first_line(body), body))
        buffer = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.*)$", line)
        if heading:
            flush()
            current_title = heading.group(2).strip()
            continue
        if not line.strip():
            if buffer:
                flush()
            continue
        buffer.append(line)
    flush()

    chunks: list[tuple[str, str]] = []
    for title, body in sections:
        if len(body) <= CHUNK_SIZE:
            chunks.append((title, body))
            continue
        paragraphs = [p for p in re.split(r"\n+", body) if p.strip()]
        piece = ""
        for para in paragraphs:
            if piece and len(piece) + len(para) > CHUNK_SIZE:
                chunks.append((title, piece.strip()))
                piece = piece[-CHUNK_OVERLAP:] + "\n" + para
            else:
                piece = f"{piece}\n{para}" if piece else para
        if piece.strip():
            chunks.append((title, piece.strip()))
    return chunks


def _first_line(text: str) -> str:
    line = text.splitlines()[0].strip()
    return line[:40] if line else "未命名资料"


def _content_hash(text: str) -> str:
    normalized = re.sub(r"\s+", "", text)
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()


def _classify(title: str, body: str) -> str:
    sample = f"{title}\n{body}"[:1200]
    scores = {
        topic: sum(sample.count(word) for word in words)
        for topic, words in TOPIC_KEYWORDS.items()
    }
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] > 0 else "其他"


# ---------------- BM25 ----------------
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    tokens: list[str] = [w.lower() for w in _WORD_RE.findall(text)]
    chars = _CJK_RE.findall(text)
    tokens.extend(chars)
    tokens.extend(chars[i] + chars[i + 1] for i in range(len(chars) - 1))
    return tokens


class BM25Index:
    def __init__(self, docs: list[dict[str, Any]], k1: float = 1.5, b: float = 0.75):
        self.docs = docs
        self.k1 = k1
        self.b = b
        self.term_freqs: list[Counter[str]] = []
        self.lengths: list[int] = []
        df: Counter[str] = Counter()
        for doc in docs:
            tokens = tokenize(f"{doc.get('title') or ''}\n{doc.get('body') or ''}")
            tf = Counter(tokens)
            self.term_freqs.append(tf)
            self.lengths.append(len(tokens))
            for term in tf:
                df[term] += 1
        self.avg_len = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0
        n = len(docs)
        self.idf = {
            term: math.log(1 + (n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        if not self.docs:
            return []
        query_terms = set(tokenize(query))
        # 单字噪声太大，覆盖率只看长度≥2 的词（中文二元组 / 英文单词），
        # 用于判断「本次检索到底命中了多少查询关键词」。
        strong_terms = {t for t in query_terms if len(t) >= 2}
        scores: list[tuple[float, int]] = []
        for idx, tf in enumerate(self.term_freqs):
            length = self.lengths[idx] or 1
            score = 0.0
            for term in query_terms:
                if term not in tf:
                    continue
                freq = tf[term]
                idf = self.idf.get(term, 0.0)
                denom = freq + self.k1 * (1 - self.b + self.b * length / (self.avg_len or 1))
                score += idf * freq * (self.k1 + 1) / denom
            if score > 0:
                scores.append((score, idx))
        scores.sort(reverse=True)
        results = []
        for score, idx in scores[:limit]:
            doc = dict(self.docs[idx])
            doc["score"] = round(score, 4)
            if strong_terms:
                hit = len(strong_terms & set(self.term_freqs[idx]))
                doc["coverage"] = round(hit / len(strong_terms), 4)
            else:
                doc["coverage"] = 0.0
            results.append(doc)
        return results
