
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.models.workflow import Workflow
from app.schemas import (
    WebhookRotateResponse,
    WorkflowCreate,
    WorkflowRead,
    WorkflowUpdate,
)
from app.services.webhooks import (
    generate_webhook_id,
    generate_webhook_secret,
    hash_webhook_secret,
)

router = APIRouter(prefix="/workflows", tags=["Workflows"])


@router.post(
    "",
    response_model=WorkflowRead,
    status_code=status.HTTP_201_CREATED,
)
def create_workflow(
    data: WorkflowCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    workflow = Workflow(
        name=data.name,
        description=data.description,
        definition=data.definition,
        owner_id=current_user.id,
    )

    db.add(workflow)
    db.commit()
    db.refresh(workflow)

    return workflow


@router.get("", response_model=list[WorkflowRead])
def list_workflows(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    statement = (
        select(Workflow)
        .where(Workflow.owner_id == current_user.id)
        .order_by(Workflow.created_at.desc())
    )

    return db.scalars(statement).all()


@router.get("/{workflow_id}", response_model=WorkflowRead)
def get_workflow(
    workflow_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    workflow = db.scalar(
        select(Workflow).where(
            Workflow.id == workflow_id,
            Workflow.owner_id == current_user.id,
        )
    )

    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")

    return workflow


@router.put("/{workflow_id}", response_model=WorkflowRead)
def update_workflow(
    workflow_id: int,
    data: WorkflowUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    workflow = db.scalar(
        select(Workflow).where(
            Workflow.id == workflow_id,
            Workflow.owner_id == current_user.id,
        )
    )

    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")

    updates = data.model_dump(exclude_unset=True)

    non_nullable_fields = {"name", "definition", "is_active"}
    null_fields = sorted(
        field
        for field, value in updates.items()
        if field in non_nullable_fields and value is None
    )
    if null_fields:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Fields cannot be null: {', '.join(null_fields)}.",
        )

    for field, value in updates.items():
        setattr(workflow, field, value)

    db.commit()
    db.refresh(workflow)

    return workflow


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workflow(
    workflow_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    workflow = db.scalar(
        select(Workflow).where(
            Workflow.id == workflow_id,
            Workflow.owner_id == current_user.id,
        )
    )

    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")

    db.delete(workflow)
    db.commit()


@router.post(
    "/{workflow_id}/webhook/rotate",
    response_model=WebhookRotateResponse,
)
def rotate_webhook_credentials(
    workflow_id: int,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create or rotate the webhook secret. The plaintext is returned once."""
    workflow = db.scalar(
        select(Workflow).where(
            Workflow.id == workflow_id,
            Workflow.owner_id == current_user.id,
        )
    )

    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")

    if workflow.webhook_id is None:
        workflow.webhook_id = generate_webhook_id()

    secret = generate_webhook_secret()
    workflow.webhook_secret_hash = hash_webhook_secret(secret)

    db.commit()
    db.refresh(workflow)

    response.headers["Cache-Control"] = "no-store"

    return WebhookRotateResponse(
        webhook_id=workflow.webhook_id,
        webhook_secret=secret,
    )
