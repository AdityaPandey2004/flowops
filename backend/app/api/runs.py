from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.models.workflow import Workflow
from app.models.workflow_run import WorkflowRun
from app.schemas import WorkflowRunRead, WorkflowRunRequest
from app.services.dag import WorkflowValidationError
from app.services.executor import execute_workflow

router = APIRouter(prefix="/workflows", tags=["Workflow Runs"])


def _get_owned_workflow(
    db: Session,
    workflow_id: int,
    user_id: int,
) -> Workflow:
    workflow = db.scalar(
        select(Workflow).where(
            Workflow.id == workflow_id,
            Workflow.owner_id == user_id,
        )
    )
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workflow not found",
        )
    return workflow


@router.post(
    "/{workflow_id}/run",
    response_model=WorkflowRunRead,
    status_code=status.HTTP_201_CREATED,
)
def run_workflow(
    workflow_id: int,
    payload: WorkflowRunRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Synchronously validate and execute a saved workflow in-process (v1)."""
    workflow = _get_owned_workflow(db, workflow_id, current_user.id)
    input_data = payload.input_data if payload is not None else {}

    try:
        workflow_run = execute_workflow(
            db,
            workflow,
            input_data=input_data,
            trigger_type="manual",
        )
    except WorkflowValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "message": exc.message,
                "code": exc.code,
                "details": exc.details,
            },
        ) from exc

    return db.scalar(
        select(WorkflowRun)
        .options(selectinload(WorkflowRun.step_runs))
        .where(WorkflowRun.id == workflow_run.id)
    )


@router.get(
    "/{workflow_id}/runs",
    response_model=list[WorkflowRunRead],
)
def list_workflow_runs(
    workflow_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List execution runs for an owned workflow, newest first."""
    _get_owned_workflow(db, workflow_id, current_user.id)

    statement = (
        select(WorkflowRun)
        .options(selectinload(WorkflowRun.step_runs))
        .where(WorkflowRun.workflow_id == workflow_id)
        .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
    )
    return db.scalars(statement).all()


@router.get(
    "/{workflow_id}/runs/{run_id}",
    response_model=WorkflowRunRead,
)
def get_workflow_run(
    workflow_id: int,
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve a single workflow run and its step details."""
    _get_owned_workflow(db, workflow_id, current_user.id)

    workflow_run = db.scalar(
        select(WorkflowRun)
        .options(selectinload(WorkflowRun.step_runs))
        .where(
            WorkflowRun.id == run_id,
            WorkflowRun.workflow_id == workflow_id,
        )
    )
    if workflow_run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workflow run not found",
        )
    return workflow_run
