import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import SessionLocal
from app.models.workflow import Workflow
from app.models.workflow_run import WorkflowRun
from app.schemas import WorkflowRunRead
from app.services.dag import WorkflowValidationError
from app.services.executor import execute_workflow
from app.services.webhooks import (
    is_valid_webhook_id_format,
    verify_webhook_secret,
)

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])

WEBHOOK_SECRET_HEADER = "X-FlowOps-Webhook-Secret"
MAX_WEBHOOK_BODY_BYTES = 256 * 1024


def _authenticate_webhook(
    webhook_id: str,
    supplied_secret: str | None,
) -> int:
    """Authenticate a webhook and return its workflow ID."""
    with SessionLocal() as db:
        workflow = None

        if is_valid_webhook_id_format(webhook_id):
            workflow = db.scalar(
                select(Workflow).where(Workflow.webhook_id == webhook_id)
            )

        stored_hash = (
            workflow.webhook_secret_hash if workflow is not None else None
        )
        secret_ok = verify_webhook_secret(supplied_secret, stored_hash)

        if workflow is None or not secret_ok:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid webhook credentials.",
            )

        if not workflow.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Workflow is inactive.",
            )

        return workflow.id


async def _read_limited_body(request: Request, limit: int) -> bytes:
    """Read the request body without exceeding the configured size limit."""
    too_large = HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"Request body exceeds the {limit} byte limit.",
    )

    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            declared_length = int(declared)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            )

        if declared_length < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            )

        if declared_length > limit:
            raise too_large

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise too_large
        body.extend(chunk)

    return bytes(body)


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"Unsupported JSON constant: {value}")


def _parse_json_object(body: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(body, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request body must be valid JSON.",
        )

    if not isinstance(parsed, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Request body must be a JSON object.",
        )

    return parsed


def _run_webhook_workflow(
    workflow_id: int,
    supplied_secret: str | None,
    payload: dict[str, Any],
) -> WorkflowRunRead:
    """Re-authenticate and execute using a fresh, thread-local session."""
    with SessionLocal() as db:
        workflow = db.scalar(
            select(Workflow).where(Workflow.id == workflow_id)
        )

        if workflow is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid webhook credentials.",
            )

        if not verify_webhook_secret(
            supplied_secret,
            workflow.webhook_secret_hash,
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid webhook credentials.",
            )

        if not workflow.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Workflow is inactive.",
            )

        try:
            workflow_run = execute_workflow(
                db,
                workflow,
                input_data=payload,
                trigger_type="webhook",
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

        persisted = db.scalar(
            select(WorkflowRun)
            .options(selectinload(WorkflowRun.step_runs))
            .where(WorkflowRun.id == workflow_run.id)
        )

        return WorkflowRunRead.model_validate(persisted)


@router.post(
    "/{webhook_id}",
    response_model=WorkflowRunRead,
    status_code=status.HTTP_201_CREATED,
)
async def trigger_webhook(
    webhook_id: str,
    request: Request,
    secret: str | None = Header(
        default=None,
        alias=WEBHOOK_SECRET_HEADER,
    ),
):
    """Execute a saved workflow through its authenticated public webhook."""
    workflow_id = await run_in_threadpool(
        _authenticate_webhook,
        webhook_id,
        secret,
    )

    body = await _read_limited_body(
        request,
        MAX_WEBHOOK_BODY_BYTES,
    )
    payload = _parse_json_object(body)

    return await run_in_threadpool(
        _run_webhook_workflow,
        workflow_id,
        secret,
        payload,
    )
