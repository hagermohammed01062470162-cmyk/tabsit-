"""FastAPI application factory.

Run it with::

    uvicorn app.main:app --reload
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import (
    activity,
    agent,
    ask,
    auth,
    export,
    external,
    health,
    materials,
    planner,
    quiz,
    subjects,
)
from app.api import (
    settings as settings_api,
)
from app.context import AppContext
from app.core import zones
from app.core.embeddings import Embedder, build_embedder
from app.core.errors import AppError
from app.services.auth import AuthService
from app.services.llm import LLMClient, build_llm
from app.services.planner import PlannerService
from app.services.search import build_search_provider
from app.settings import Settings
from app.storage import db
from app.storage.planner import SqlitePlannerStore
from app.storage.profiles import LearningProfileStore
from app.storage.repository import Repository
from app.storage.sessions import SessionRepository
from app.storage.students import StudentRepository

logger = logging.getLogger(__name__)

DESCRIPTION = """
خدمة RAG لمشروع تبسيط: كل مادة دراسية لها ملفاتها، والسؤال يُجاب من نصوص تلك الملفات فقط،
مع رقم الصفحة والاقتباس الحرفي. إن لم يكن الجواب موجودًا في المواد تُعاد رسالة رفض واضحة
بدل تخمين.
"""


def create_app(
    settings: Settings | None = None,
    *,
    embedder: Embedder | None = None,
    llm: LLMClient | None = None,
    search=None,
) -> FastAPI:
    """Build the application. ``embedder`` and ``llm`` are injectable for tests."""
    resolved = settings or Settings()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not zones.has_zone_database():
            logger.warning(
                "No IANA time zone database: Windows ships none of its own, and the "
                "tzdata package is not installed. Run 'pip install tzdata' and start "
                "the app again."
            )
        data_dir = resolved.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "materials").mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "tabsit.db"
        db.initialize(db_path)
        repository = Repository(
            db_path,
            fold_hamza=resolved.normalize_hamza,
            fold_taa_marbuta=resolved.normalize_taa_marbuta,
        )
        students = StudentRepository(db_path)
        context = AppContext(
            settings=resolved,
            repository=repository,
            embedder=embedder or build_embedder(resolved),
            llm=llm or build_llm(resolved),
            students=students,
            auth=AuthService(
                students=students,
                sessions=SessionRepository(db_path),
                ttl=timedelta(days=resolved.session_ttl_days),
                iterations=resolved.password_iterations,
            ),
            profiles=LearningProfileStore(db_path),
            planner=PlannerService(
                store=SqlitePlannerStore(db_path),
                students=students,
                activity=lambda student_id, kind, text: repository.record_activity(
                    student_id, subject_id=None, kind=kind, text=text
                ),
                weak_topics=repository.weakest_topics,
            ),
            search=search or build_search_provider(resolved),
        )
        app.state.context = context
        if not context.llm.configured:
            logger.warning(
                "No GROQ_API_KEY configured: /health still works, /api/ask will return a "
                "polite Arabic error until the key is added to .env."
            )
        logger.info(
            "Tabsit RAG ready: data_dir=%s llm=%s embedder=%s",
            data_dir,
            context.llm.name,
            context.embedder.name,
        )
        yield
        context.index_cache.clear()

    app = FastAPI(
        title=resolved.app_name,
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(subjects.router)
    app.include_router(materials.router)
    app.include_router(ask.router)
    app.include_router(external.router)
    app.include_router(quiz.router)
    app.include_router(activity.router)
    app.include_router(planner.router)
    app.include_router(settings_api.router)
    app.include_router(agent.router)
    app.include_router(export.router)

    # The frontend is mounted last, so /api, /docs, /openapi.json and /health are
    # matched first and only unknown paths fall through to the static files.
    if resolved.static_dir.exists():
        app.mount("/", StaticFiles(directory=resolved.static_dir, html=True), name="frontend")
        logger.info("Serving the frontend from %s", resolved.static_dir.resolve())
    else:
        logger.warning(
            "Frontend directory %s not found: the API runs alone and / returns 404.",
            resolved.static_dir,
        )

    if resolved.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved.cors_allow_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        """Three headers a browser can act on, and a policy the app already obeys.

        The frontend is same-origin: its scripts and fonts come from this server,
        its styles are one stylesheet plus the inline ``style`` attributes the
        markup already carries, and it loads no third-party anything. That is
        what the policy below allows, so nothing on screen changes.
        """
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
            "object-src 'none'; base-uri 'self'; form-action 'self'; "
            "frame-ancestors 'none'",
        )
        return response

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "code": exc.code},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        """Unknown paths and wrong methods answer in the app's own shape.

        The static frontend keeps its plain answer; anything under ``/api`` gets
        the same ``{detail, code}`` envelope as every other error, in Arabic.
        """
        if not request.url.path.startswith("/api"):
            return JSONResponse(
                {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
            )
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        detail = {
            "not_found": "هذا المسار غير موجود.",
            "method_not_allowed": "هذا المسار لا يقبل هذه الطريقة.",
        }.get(code, "تعذّر تنفيذ الطلب.")
        return JSONResponse(
            {"detail": detail, "code": code},
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "detail": "البيانات المرسلة غير صحيحة.",
                "code": "invalid_request",
                "errors": jsonable_encoder(exc.errors()),
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error: %s", exc)
        return JSONResponse(
            status_code=500,
            content={
                "detail": "حدث خطأ غير متوقع في الخادم. جرّب مرة أخرى.",
                "code": "internal_error",
            },
        )

    return app


app = create_app()
