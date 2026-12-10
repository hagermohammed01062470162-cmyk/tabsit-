"""Liveness endpoint. Answers even when no model key is configured."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app import __version__
from app.api.deps import get_context
from app.api.schemas import HealthResponse
from app.context import AppContext
from app.services.external import external_status

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="حالة الخدمة")
def health(context: AppContext = Depends(get_context)) -> HealthResponse:
    """Report that the process is up and whether a model key is present."""
    return HealthResponse(
        status="ok",
        version=__version__,
        llm_backend=context.settings.llm_backend,
        llm_configured=bool(context.llm.configured),
        llm_model=context.settings.llm_model,
        embedder=context.embedder.name,
        external_search=external_status(context.settings, context.search_provider),
        max_upload_mb=context.settings.max_upload_mb,
    )
