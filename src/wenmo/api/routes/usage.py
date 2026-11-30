"""Project-level model usage and totals for a conversation, run or job."""

import uuid

from fastapi import APIRouter
from pydantic import BaseModel

from wenmo.api.deps import SessionDep
from wenmo.models.usage import project_usage
from wenmo.writing.structure import get_project

router = APIRouter(tags=["model-usage"])


class UsageTotals(BaseModel):
    calls: int
    reported_calls: int
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    cached_input_tokens: int | None
    cache_measured_input_tokens: int | None
    cache_reported_calls: int


class UsageCategory(UsageTotals):
    category: str


class ModelUsageOut(BaseModel):
    total: UsageTotals
    by_category: list[UsageCategory]


@router.get("/projects/{project_id}/model-usage", response_model=ModelUsageOut)
def get_model_usage(
    project_id: uuid.UUID, session: SessionDep,
    operation_id: uuid.UUID | None = None, conversation_id: uuid.UUID | None = None,
) -> ModelUsageOut:
    get_project(session, project_id)
    return ModelUsageOut.model_validate(project_usage(
        session, project_id, operation_id=operation_id, conversation_id=conversation_id
    ))
