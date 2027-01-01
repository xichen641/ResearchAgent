from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from xixi_server.schemas.common import (
    ExperimentStatus,
    MetricDirection,
    MetricUnit,
    ResultAction,
    RevisionStatus,
    RunStatus,
    SourceType,
    StrictModel,
    VerificationStatus,
)


class ExperimentCreate(StrictModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    purpose: str = Field(default="", max_length=4000)
    linked_version_id: UUID | None = None
    changed_variables: dict[str, Any] = Field(default_factory=dict)
    controlled_conditions: dict[str, Any] = Field(default_factory=dict)

    @field_validator("code")
    @classmethod
    def _clean_code(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Experiment code cannot be empty")
        return cleaned


class ExperimentRunCreate(StrictModel):
    label: str = Field(default="", max_length=200)
    run_status: RunStatus = "completed"
    dataset_name: str | None = Field(default=None, max_length=200)
    eval_split: str | None = Field(default=None, max_length=120)
    eval_protocol: str | None = Field(default=None, max_length=200)
    model_backbone: str | None = Field(default=None, max_length=200)
    code_version: str | None = Field(default=None, max_length=200)
    seed: str | None = Field(default=None, max_length=64)
    train_config: dict[str, Any] = Field(default_factory=dict)
    log_ref: str | None = Field(default=None, max_length=500)
    notes: str = Field(default="", max_length=4000)


class ExperimentRunPatch(StrictModel):
    label: str | None = Field(default=None, max_length=200)
    run_status: RunStatus | None = None
    dataset_name: str | None = Field(default=None, max_length=200)
    eval_split: str | None = Field(default=None, max_length=120)
    eval_protocol: str | None = Field(default=None, max_length=200)
    model_backbone: str | None = Field(default=None, max_length=200)
    code_version: str | None = Field(default=None, max_length=200)
    seed: str | None = Field(default=None, max_length=64)
    train_config: dict[str, Any] | None = None
    log_ref: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=4000)


class ExperimentResultUpsertRequest(StrictModel):
    operation_id: UUID
    metric_name: str = Field(min_length=1, max_length=120)
    protocol_key: str = Field(default="", max_length=200)
    value_numeric: Decimal
    value_display: str | None = Field(default=None, max_length=64)
    unit: MetricUnit
    direction: MetricDirection = "higher_is_better"
    log_ref: str | None = Field(default=None, max_length=500)
    reason: str = Field(default="", max_length=1000)
    expected_revision: int | None = Field(default=None, ge=1)
    source_type: SourceType = "workspace_ui"

    @field_validator("value_numeric")
    @classmethod
    def _validate_finite(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("value_numeric must be finite")
        return value.quantize(Decimal("0.000001"))

    def resolved_display(self) -> str:
        if self.value_display is not None and self.value_display.strip():
            return self.value_display.strip()
        normalized = format(self.value_numeric.normalize(), "f")
        if "." in normalized:
            normalized = normalized.rstrip("0").rstrip(".")
        if self.unit == "percent":
            return f"{normalized}%"
        if self.unit == "ms":
            return f"{normalized} ms"
        return normalized


class ExperimentResultWithdrawRequest(StrictModel):
    operation_id: UUID
    expected_revision: int = Field(ge=1)
    reason: str = Field(default="", max_length=1000)


class ExperimentResultRevisionOut(BaseModel):
    result_id: UUID
    revision: int
    space_id: UUID
    records_revision: int
    operation_id: UUID
    action: ResultAction
    status: RevisionStatus
    value_numeric: str
    value_display: str
    unit: MetricUnit
    direction: MetricDirection
    information_type: Literal["user_result"] = "user_result"
    verification_status: VerificationStatus
    log_ref: str | None = None
    source_type: SourceType
    source_session_id: UUID | None = None
    source_message_id: UUID | None = None
    source_run_id: UUID | None = None
    reason: str
    created_at: datetime


class ExperimentResultOut(BaseModel):
    id: UUID
    experiment_run_id: UUID
    space_id: UUID
    metric_name: str
    protocol_key: str
    current_revision: int
    created_at: datetime
    latest: ExperimentResultRevisionOut


class ExperimentRunOut(BaseModel):
    id: UUID
    experiment_id: UUID
    experiment_code: str
    experiment_name: str
    space_id: UUID
    run_number: int
    label: str
    run_status: RunStatus
    dataset_name: str | None = None
    eval_split: str | None = None
    eval_protocol: str | None = None
    model_backbone: str | None = None
    code_version: str | None = None
    seed: str | None = None
    train_config: dict[str, Any] = Field(default_factory=dict)
    log_ref: str | None = None
    notes: str
    missing_conditions: list[str] = Field(default_factory=list)
    results: list[ExperimentResultOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ExperimentOut(BaseModel):
    id: UUID
    space_id: UUID
    code: str
    name: str
    purpose: str
    linked_version_id: UUID | None = None
    changed_variables: dict[str, Any] = Field(default_factory=dict)
    controlled_conditions: dict[str, Any] = Field(default_factory=dict)
    status: ExperimentStatus
    runs: list[ExperimentRunOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AffectedNoteSummary(BaseModel):
    note_id: UUID
    title: str
    kind: str
    current_revision: int
    path: list[str]


class ResultMutationResponse(BaseModel):
    result: ExperimentResultOut
    revision: ExperimentResultRevisionOut
    idempotent_replay: bool = False
    affected_notes: list[AffectedNoteSummary] = Field(default_factory=list)


ComparabilityStatus = Literal["comparable", "incomparable", "incomplete"]


class ConditionDiffRow(BaseModel):
    key: str
    label: str
    baseline_value: str | None = None
    candidate_value: str | None = None
    status: Literal["match", "mismatch", "missing"]
    required_for_comparability: bool = True


class MetricCompareRow(BaseModel):
    metric_name: str
    protocol_key: str
    baseline_result_id: UUID | None = None
    baseline_revision: int | None = None
    baseline_value_display: str | None = None
    baseline_unit: MetricUnit | None = None
    baseline_verification: VerificationStatus | None = None
    candidate_result_id: UUID | None = None
    candidate_revision: int | None = None
    candidate_value_display: str | None = None
    candidate_unit: MetricUnit | None = None
    candidate_verification: VerificationStatus | None = None
    direction: MetricDirection | None = None
    comparable: bool
    delta_numeric: str | None = None
    delta_display: str | None = None
    delta_unit_label: str | None = None
    reason: str | None = None


class CompareRunsResponse(BaseModel):
    baseline_run: ExperimentRunOut
    candidate_run: ExperimentRunOut
    comparability: ComparabilityStatus
    summary: str
    blocking_reasons: list[str] = Field(default_factory=list)
    missing_conditions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    condition_rows: list[ConditionDiffRow] = Field(default_factory=list)
    metric_rows: list[MetricCompareRow] = Field(default_factory=list)
    records_revision: int
