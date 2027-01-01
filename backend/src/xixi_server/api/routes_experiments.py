from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query

from xixi_server.api.deps import AppContainer, get_container, require_bearer_auth
from xixi_server.schemas.experiments import (
    CompareRunsResponse,
    ExperimentCreate,
    ExperimentOut,
    ExperimentResultRevisionOut,
    ExperimentResultUpsertRequest,
    ExperimentResultWithdrawRequest,
    ExperimentRunCreate,
    ExperimentRunOut,
    ExperimentRunPatch,
    ResultMutationResponse,
)

router = APIRouter(prefix="/api/v1", tags=["experiments"], dependencies=[Depends(require_bearer_auth)])


@router.post("/spaces/{space_id}/experiments", response_model=ExperimentOut, status_code=201)
def create_experiment(
    space_id: UUID,
    req: ExperimentCreate,
    container: AppContainer = Depends(get_container),
) -> ExperimentOut:
    return container.repo.create_experiment(space_id, req)


@router.get("/spaces/{space_id}/experiments", response_model=list[ExperimentOut])
def list_experiments(
    space_id: UUID,
    container: AppContainer = Depends(get_container),
) -> list[ExperimentOut]:
    return container.repo.list_experiments(space_id)


@router.post("/experiments/{experiment_id}/runs", response_model=ExperimentRunOut, status_code=201)
def create_experiment_run(
    experiment_id: UUID,
    req: ExperimentRunCreate,
    container: AppContainer = Depends(get_container),
) -> ExperimentRunOut:
    return container.repo.create_experiment_run(experiment_id, req)


@router.get("/experiment-runs/{run_id}", response_model=ExperimentRunOut)
def get_experiment_run(
    run_id: UUID,
    container: AppContainer = Depends(get_container),
) -> ExperimentRunOut:
    return container.repo.get_experiment_run(run_id)


@router.patch("/experiment-runs/{run_id}", response_model=ExperimentRunOut)
def patch_experiment_run(
    run_id: UUID,
    req: ExperimentRunPatch,
    container: AppContainer = Depends(get_container),
) -> ExperimentRunOut:
    return container.repo.patch_experiment_run(run_id, req)


@router.post("/experiment-runs/{run_id}/results", response_model=ResultMutationResponse, status_code=201)
def upsert_experiment_result(
    run_id: UUID,
    req: ExperimentResultUpsertRequest,
    container: AppContainer = Depends(get_container),
) -> ResultMutationResponse:
    return container.repo.upsert_experiment_result(run_id, req)


@router.post("/experiment-results/{result_id}/withdraw", response_model=ResultMutationResponse)
def withdraw_experiment_result(
    result_id: UUID,
    req: ExperimentResultWithdrawRequest,
    container: AppContainer = Depends(get_container),
) -> ResultMutationResponse:
    return container.repo.withdraw_experiment_result(result_id, req)


@router.get("/experiment-results/{result_id}/revisions", response_model=list[ExperimentResultRevisionOut])
def list_result_revisions(
    result_id: UUID,
    container: AppContainer = Depends(get_container),
) -> list[ExperimentResultRevisionOut]:
    return container.repo.list_result_revisions(result_id)


@router.get("/compare/runs", response_model=CompareRunsResponse)
def compare_runs(
    baseline: UUID = Query(..., description="Baseline experiment_run ID"),
    candidate: UUID = Query(..., description="Candidate experiment_run ID"),
    container: AppContainer = Depends(get_container),
) -> CompareRunsResponse:
    return container.repo.compare_runs(baseline, candidate)
