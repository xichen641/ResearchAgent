from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from xixi_server.schemas.chat import BasisRef, StaleBasisDiff, StaleBasisOut
from xixi_server.schemas.notes import DependencyIssue, DependencySnapshotItem


@dataclass(frozen=True)
class ResultCurrentState:
    result_id: UUID
    label: str
    current_revision: int
    status: str
    value_display: str


@dataclass(frozen=True)
class NoteCurrentState:
    note_id: UUID
    title: str
    kind: str
    current_revision: int
    status: str
    depends_on: tuple[DependencySnapshotItem, ...]


def evaluate_note_dependency_issues(
    note_id: UUID,
    notes_by_id: dict[UUID, NoteCurrentState],
    results_by_id: dict[UUID, ResultCurrentState],
    *,
    _visited: frozenset[UUID] = frozenset(),
) -> list[DependencyIssue]:
    """Recursively evaluate `depends_on` staleness for a research note.

    Semantics mirror PG17 `WITH RECURSIVE`:
    - Only `relation == 'depends_on'` propagates staleness (`mentions` never propagates).
    - Direct experiment_result revision bump or withdrawal marks dependent notes stale.
    - Transitive research_note dependencies propagate full human-readable paths.
    """
    note = notes_by_id.get(note_id)
    if note is None or note.status != "active" or note_id in _visited:
        return []

    visited = _visited | {note_id}
    issues: list[DependencyIssue] = []

    for link in note.depends_on:
        if link.target_kind == "experiment_result":
            res = results_by_id.get(link.target_id)
            if res is None:
                issues.append(
                    DependencyIssue(
                        target_kind="experiment_result",
                        target_id=link.target_id,
                        expected_revision=link.target_revision,
                        current_revision=None,
                        current_status="missing",
                        reason="依赖的实验结果不存在",
                        path=[note.title, f"结果 {link.target_id}（缺失）"],
                    )
                )
            elif res.status != "active":
                issues.append(
                    DependencyIssue(
                        target_kind="experiment_result",
                        target_id=link.target_id,
                        expected_revision=link.target_revision,
                        current_revision=res.current_revision,
                        current_status=res.status,
                        reason=f"依赖的实验结果「{res.label}」已被撤回（v{res.current_revision}）",
                        path=[
                            note.title,
                            f"{res.label} v{link.target_revision or res.current_revision}（已撤回）",
                        ],
                    )
                )
            elif link.target_revision is not None and res.current_revision > link.target_revision:
                issues.append(
                    DependencyIssue(
                        target_kind="experiment_result",
                        target_id=link.target_id,
                        expected_revision=link.target_revision,
                        current_revision=res.current_revision,
                        current_status=res.status,
                        reason=(
                            f"依赖的实验结果「{res.label}」已从 v{link.target_revision} "
                            f"更正为 v{res.current_revision}（{res.value_display}）"
                        ),
                        path=[
                            note.title,
                            (
                                f"{res.label} v{link.target_revision} → "
                                f"v{res.current_revision}（{res.value_display}）"
                            ),
                        ],
                    )
                )
        elif link.target_kind == "research_note":
            target_note = notes_by_id.get(link.target_id)
            if target_note is None:
                issues.append(
                    DependencyIssue(
                        target_kind="research_note",
                        target_id=link.target_id,
                        expected_revision=link.target_revision,
                        current_revision=None,
                        current_status="missing",
                        reason="依赖的研究判断不存在",
                        path=[note.title, f"判断 {link.target_id}（缺失）"],
                    )
                )
                continue

            if target_note.status != "active":
                issues.append(
                    DependencyIssue(
                        target_kind="research_note",
                        target_id=link.target_id,
                        expected_revision=link.target_revision,
                        current_revision=target_note.current_revision,
                        current_status=target_note.status,
                        reason=f"依赖的研究判断「{target_note.title}」已撤回",
                        path=[note.title, f"{target_note.title}（已撤回）"],
                    )
                )
                continue

            if (
                link.target_revision is not None
                and target_note.current_revision > link.target_revision
            ):
                issues.append(
                    DependencyIssue(
                        target_kind="research_note",
                        target_id=link.target_id,
                        expected_revision=link.target_revision,
                        current_revision=target_note.current_revision,
                        current_status=target_note.status,
                        reason=(
                            f"依赖的研究判断「{target_note.title}」已从 v{link.target_revision} "
                            f"更新为 v{target_note.current_revision}"
                        ),
                        path=[
                            note.title,
                            (
                                f"{target_note.title} v{link.target_revision} → "
                                f"v{target_note.current_revision}"
                            ),
                        ],
                    )
                )

            # Recursive propagation even when direct note revision did not change!
            upstream = evaluate_note_dependency_issues(
                target_note.note_id,
                notes_by_id,
                results_by_id,
                _visited=visited,
            )
            for item in upstream:
                issues.append(
                    DependencyIssue(
                        target_kind=item.target_kind,
                        target_id=item.target_id,
                        expected_revision=item.expected_revision,
                        current_revision=item.current_revision,
                        current_status=item.current_status,
                        reason=item.reason,
                        path=[note.title, *item.path],
                    )
                )

    return issues


def evaluate_draft_dependencies(
    dependency_snapshot: list[DependencySnapshotItem],
    notes_by_id: dict[UUID, NoteCurrentState],
    results_by_id: dict[UUID, ResultCurrentState],
) -> list[DependencyIssue]:
    """Validate every dependency in a draft snapshot (direct + recursive upstream)."""
    virtual_note_id = UUID(int=0)
    virtual_state = NoteCurrentState(
        note_id=virtual_note_id,
        title="待确认草稿",
        kind="observation",
        current_revision=1,
        status="active",
        depends_on=tuple(dependency_snapshot),
    )
    extended_notes = dict(notes_by_id)
    extended_notes[virtual_note_id] = virtual_state
    return evaluate_note_dependency_issues(virtual_note_id, extended_notes, results_by_id)


def compute_stale_basis(
    basis_refs: list[BasisRef],
    results_by_id: dict[UUID, ResultCurrentState],
    notes_by_id: dict[UUID, NoteCurrentState],
) -> StaleBasisOut:
    """Compute whether a historical assistant message's underlying evidence has changed."""
    diffs: list[StaleBasisDiff] = []
    for ref in basis_refs:
        if ref.kind == "experiment_result":
            curr = results_by_id.get(ref.id)
            if curr is None:
                diffs.append(
                    StaleBasisDiff(
                        kind="experiment_result",
                        id=ref.id,
                        label=ref.label or str(ref.id),
                        recorded_revision=ref.revision,
                        recorded_value_display=ref.value_display,
                        current_revision=None,
                        current_status="missing",
                        current_value_display=None,
                        reason="原依据的实验结果已不存在",
                    )
                )
            elif curr.status != "active":
                diffs.append(
                    StaleBasisDiff(
                        kind="experiment_result",
                        id=ref.id,
                        label=ref.label or curr.label,
                        recorded_revision=ref.revision,
                        recorded_value_display=ref.value_display,
                        current_revision=curr.current_revision,
                        current_status=curr.status,
                        current_value_display=curr.value_display,
                        reason=(
                            f"回答时基于 {ref.label or curr.label} v{ref.revision} = "
                            f"{ref.value_display or ''}，当前已撤回"
                        ),
                    )
                )
            elif ref.revision is not None and curr.current_revision > ref.revision:
                diffs.append(
                    StaleBasisDiff(
                        kind="experiment_result",
                        id=ref.id,
                        label=ref.label or curr.label,
                        recorded_revision=ref.revision,
                        recorded_value_display=ref.value_display,
                        current_revision=curr.current_revision,
                        current_status=curr.status,
                        current_value_display=curr.value_display,
                        reason=(
                            f"回答时基于 {ref.label or curr.label} v{ref.revision} = "
                            f"{ref.value_display or ''}，当前已更正为 v{curr.current_revision} = "
                            f"{curr.value_display}"
                        ),
                    )
                )
        elif ref.kind == "research_note":
            curr_note = notes_by_id.get(ref.id)
            if curr_note is None:
                continue
            if curr_note.status != "active" or (
                ref.revision is not None and curr_note.current_revision > ref.revision
            ):
                diffs.append(
                    StaleBasisDiff(
                        kind="research_note",
                        id=ref.id,
                        label=ref.label or curr_note.title,
                        recorded_revision=ref.revision,
                        recorded_value_display=None,
                        current_revision=curr_note.current_revision,
                        current_status=curr_note.status,
                        current_value_display=None,
                        reason=f"依据的研究判断「{curr_note.title}」状态或修订已变化",
                    )
                )

    return StaleBasisOut(changed=len(diffs) > 0, diffs=diffs)
