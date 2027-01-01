from __future__ import annotations

from decimal import Decimal

from xixi_server.schemas.common import MetricUnit
from xixi_server.schemas.experiments import (
    ComparabilityStatus,
    CompareRunsResponse,
    ConditionDiffRow,
    ExperimentResultOut,
    ExperimentRunOut,
    MetricCompareRow,
)

# Strictly checked conditions for fair experimental comparison.
REQUIRED_CONDITION_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("dataset_name", "数据集", True),
    ("eval_split", "评测划分", True),
    ("eval_protocol", "评测协议", True),
    ("model_backbone", "模型架构", True),
    ("seed", "随机种子", True),
    ("code_version", "代码版本", False),
)

# Mismatch on core evaluation protocol fields blocks direct metric comparison immediately.
STRICT_EVAL_KEYS: frozenset[str] = frozenset({"dataset_name", "eval_split", "eval_protocol"})


def _clean_opt(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def compute_missing_conditions(
    *,
    dataset_name: str | None,
    eval_split: str | None,
    eval_protocol: str | None,
    model_backbone: str | None,
    seed: str | None,
) -> list[str]:
    values = {
        "dataset_name": _clean_opt(dataset_name),
        "eval_split": _clean_opt(eval_split),
        "eval_protocol": _clean_opt(eval_protocol),
        "model_backbone": _clean_opt(model_backbone),
        "seed": _clean_opt(seed),
    }
    missing: list[str] = []
    for key, label, required in REQUIRED_CONDITION_SPECS:
        if required and values.get(key) is None:
            missing.append(label)
    return missing


def _format_decimal_signed(delta: Decimal) -> str:
    sign = "+" if delta > 0 else ("-" if delta < 0 else "")
    magnitude = abs(delta)
    rendered = format(magnitude.normalize(), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return f"{sign}{rendered}"


def _format_delta(delta: Decimal, unit: MetricUnit) -> tuple[str, str]:
    signed = _format_decimal_signed(delta)
    if unit == "percent":
        return f"{signed} 个百分点", "个百分点"
    if unit == "ms":
        return f"{signed} ms", "ms"
    if unit == "ratio":
        return f"{signed} (ratio)", "ratio"
    if unit == "count":
        return signed, "count"
    return signed, "raw"


def compare_experiment_runs(
    baseline: ExperimentRunOut,
    candidate: ExperimentRunOut,
    records_revision: int,
) -> CompareRunsResponse:
    """Pure deterministic comparison between two experiment runs.

    Invariants:
    - Never silently converts between `percent` and `ratio`.
    - Uses exact `Decimal` arithmetic (`71.2 - 70.5 == +0.7`).
    - Disables delta computation when core eval protocol fields mismatch or are missing.
    - Excludes withdrawn results from active metric comparisons.
    """
    condition_rows: list[ConditionDiffRow] = []
    blocking_reasons: list[str] = []
    missing_conditions: list[str] = []
    warnings: list[str] = []

    has_strict_mismatch = False
    has_required_missing = False

    for key, label, required in REQUIRED_CONDITION_SPECS:
        base_val = _clean_opt(getattr(baseline, key))
        cand_val = _clean_opt(getattr(candidate, key))
        if base_val is None or cand_val is None:
            status = "missing"
            if required:
                has_required_missing = True
                which: list[str] = []
                if base_val is None:
                    which.append(f"{baseline.experiment_code}#{baseline.run_number}")
                if cand_val is None:
                    which.append(f"{candidate.experiment_code}#{candidate.run_number}")
                missing_conditions.append(f"{label}（缺少：{' / '.join(which)}）")
        elif base_val != cand_val:
            status = "mismatch"
            if key in STRICT_EVAL_KEYS:
                has_strict_mismatch = True
                blocking_reasons.append(
                    f"{label}不一致：{baseline.experiment_code} 第 {baseline.run_number} 次为 "
                    f"「{base_val}」，{candidate.experiment_code} 第 {candidate.run_number} 次为 "
                    f"「{cand_val}」"
                )
            elif required:
                warnings.append(
                    f"控制条件「{label}」存在差异（{base_val} vs {cand_val}），"
                    "可能引入混杂因素，请谨慎归因"
                )
        else:
            status = "match"

        condition_rows.append(
            ConditionDiffRow(
                key=key,
                label=label,
                baseline_value=base_val,
                candidate_value=cand_val,
                status=status,
                required_for_comparability=required,
            )
        )

    comparability: ComparabilityStatus
    if has_strict_mismatch:
        comparability = "incomparable"
        summary = "不可直接比较：" + "；".join(blocking_reasons) + "。已禁止计算指标差值与排名。"
    elif has_required_missing:
        comparability = "incomplete"
        summary = "待补条件：" + "、".join(missing_conditions) + "。补齐前暂不计算可比差值。"
    else:
        comparability = "comparable"
        summary = "已记录的必查评测条件匹配，可计算指标差值（单次观测差异不证明因果关系）。"

    base_active: dict[tuple[str, str], ExperimentResultOut] = {
        (r.metric_name, r.protocol_key): r
        for r in baseline.results
        if r.latest.status == "active"
    }
    cand_active: dict[tuple[str, str], ExperimentResultOut] = {
        (r.metric_name, r.protocol_key): r
        for r in candidate.results
        if r.latest.status == "active"
    }

    all_keys = sorted(set(base_active.keys()) | set(cand_active.keys()))
    metric_rows: list[MetricCompareRow] = []
    unverified_count = 0

    for metric_name, protocol_key in all_keys:
        b = base_active.get((metric_name, protocol_key))
        c = cand_active.get((metric_name, protocol_key))
        if b and b.latest.verification_status == "unverified":
            unverified_count += 1
        if c and c.latest.verification_status == "unverified":
            unverified_count += 1

        row_comparable = False
        delta_numeric: str | None = None
        delta_display: str | None = "不计算"
        delta_unit_label: str | None = None
        reason: str | None = None

        if b is None or c is None:
            reason = "其中一次运行缺少该指标有效结果"
        elif comparability == "incomparable":
            reason = "核心评测条件不一致，禁止计算差值"
        elif comparability == "incomplete":
            reason = "必查条件未补齐，暂不计算差值"
        elif b.latest.unit != c.latest.unit:
            reason = (
                f"单位不一致（{b.latest.unit} vs {c.latest.unit}），"
                "拒绝静默换算百分数与小数"
            )
            warnings.append(f"指标 {metric_name} {reason}")
        else:
            b_dec = Decimal(b.latest.value_numeric)
            c_dec = Decimal(c.latest.value_numeric)
            delta = (c_dec - b_dec).quantize(Decimal("0.000001"))
            delta_numeric = format(delta.normalize(), "f")
            if "." in delta_numeric:
                delta_numeric = delta_numeric.rstrip("0").rstrip(".")
            delta_display, delta_unit_label = _format_delta(delta, b.latest.unit)
            row_comparable = True

        metric_rows.append(
            MetricCompareRow(
                metric_name=metric_name,
                protocol_key=protocol_key,
                baseline_result_id=b.id if b else None,
                baseline_revision=b.current_revision if b else None,
                baseline_value_display=b.latest.value_display if b else None,
                baseline_unit=b.latest.unit if b else None,
                baseline_verification=b.latest.verification_status if b else None,
                candidate_result_id=c.id if c else None,
                candidate_revision=c.current_revision if c else None,
                candidate_value_display=c.latest.value_display if c else None,
                candidate_unit=c.latest.unit if c else None,
                candidate_verification=c.latest.verification_status if c else None,
                direction=(b.latest.direction if b else (c.latest.direction if c else None)),
                comparable=row_comparable,
                delta_numeric=delta_numeric,
                delta_display=delta_display,
                delta_unit_label=delta_unit_label,
                reason=reason,
            )
        )

    if unverified_count > 0:
        warnings.append(f"共有 {unverified_count} 项指标为用户自报（未附日志独立核验）。")
    if comparability == "comparable" and metric_rows:
        warnings.append("单次观测差异不证明因果关系，建议在关键结论前补充重复实验。")

    return CompareRunsResponse(
        baseline_run=baseline,
        candidate_run=candidate,
        comparability=comparability,
        summary=summary,
        blocking_reasons=blocking_reasons,
        missing_conditions=missing_conditions,
        warnings=warnings,
        condition_rows=condition_rows,
        metric_rows=metric_rows,
        records_revision=records_revision,
    )
