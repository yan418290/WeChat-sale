"""M3 验收工具：按金标准集统计 stage / intent 混淆矩阵与红线指标。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RISK = "风险"
TRUE_BUY = "真买"


class AcceptanceError(RuntimeError):
    """金标准集格式错误或无法读取。"""


def _pick(row: dict[str, Any], key: str, prefix: str) -> str:
    value = row.get(f"{prefix}_{key}")
    if value is None:
        value = (row.get(prefix) or {}).get(key)
    return str(value or "")


def evaluate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """统计一致率、混淆矩阵、风险漏判与真买误判率。"""
    stage_hit = 0
    intent_hit = 0
    both_hit = 0
    risk_missed: list[dict[str, str]] = []
    truebuy_false_positive = 0
    non_truebuy_total = 0
    stage_matrix: dict[str, dict[str, int]] = {}
    intent_matrix: dict[str, dict[str, int]] = {}

    total = 0
    for row in rows:
        expected_stage = _pick(row, "stage", "expected")
        predicted_stage = _pick(row, "stage", "predicted")
        expected_intent = _pick(row, "intent", "expected")
        predicted_intent = _pick(row, "intent", "predicted")
        if not expected_stage or not predicted_stage or not expected_intent or not predicted_intent:
            continue
        total += 1
        label = str(row.get("customer") or row.get("name") or f"#{total}")
        if expected_stage == predicted_stage:
            stage_hit += 1
        if expected_intent == predicted_intent:
            intent_hit += 1
        if expected_stage == predicted_stage and expected_intent == predicted_intent:
            both_hit += 1
        _bump(stage_matrix, expected_stage, predicted_stage)
        _bump(intent_matrix, expected_intent, predicted_intent)
        if expected_intent == RISK and predicted_intent != RISK:
            risk_missed.append({"customer": label, "predicted": predicted_intent})
        if expected_intent != TRUE_BUY:
            non_truebuy_total += 1
            if predicted_intent == TRUE_BUY:
                truebuy_false_positive += 1

    if total == 0:
        raise AcceptanceError("金标准集没有有效样本（需包含 expected/predicted 的 stage 与 intent）")
    return {
        "total": total,
        "stage_accuracy": round(stage_hit / total, 4),
        "intent_accuracy": round(intent_hit / total, 4),
        "consistency": round(both_hit / total, 4),
        "risk_missed": risk_missed,
        "risk_missed_count": len(risk_missed),
        "truebuy_false_positive_count": truebuy_false_positive,
        "truebuy_false_positive_rate": round(
            truebuy_false_positive / non_truebuy_total, 4
        ) if non_truebuy_total else 0.0,
        "stage_matrix": stage_matrix,
        "intent_matrix": intent_matrix,
    }


def summarize(
    report: dict[str, Any],
    min_accuracy: float = 0.9,
    max_false_positive: float = 0.1,
) -> dict[str, Any]:
    """按方案验收线给出是否达标。"""
    checks = {
        "stage_accuracy": report["stage_accuracy"] >= min_accuracy,
        "intent_accuracy": report["intent_accuracy"] >= min_accuracy,
        "risk_zero_miss": report["risk_missed_count"] == 0,
        "truebuy_false_positive": report["truebuy_false_positive_rate"] <= max_false_positive,
    }
    return {"checks": checks, "pass": all(checks.values())}


def load_gold(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        raise AcceptanceError(f"金标准集不存在：{target}")
    rows: list[dict[str, Any]] = []
    for index, line in enumerate(
        target.read_text(encoding="utf-8-sig").splitlines(), 1
    ):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AcceptanceError(f"第 {index} 行不是合法 JSON：{exc}") from exc
        if not isinstance(item, dict):
            raise AcceptanceError(f"第 {index} 行不是 JSON 对象")
        rows.append(item)
    return rows


def _bump(matrix: dict[str, dict[str, int]], expected: str, predicted: str) -> None:
    matrix.setdefault(expected, {})
    matrix[expected][predicted] = matrix[expected].get(predicted, 0) + 1
