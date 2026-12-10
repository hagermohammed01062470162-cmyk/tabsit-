"""Application wiring.

One :class:`AppContext` instance is created at startup and stored on the app.
It holds the configuration, the repository, the embedder, the model client and
the index cache, so nothing in the code base needs module-level mutable state.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.embeddings import Embedder
from app.core.errors import SubjectNotFoundError
from app.core.index import IndexCache, SubjectIndex, build_index
from app.core.models import AgentSource
from app.core.retrieval import Retriever
from app.services.agent import TeachingAgent
from app.services.auth import AuthService
from app.services.external import ExternalAnswerService
from app.services.extract import DocumentKind, extract_document
from app.services.ingest import (
    process_document,
    process_image,
    process_pdf,
    remove_files,
    store_file,
    store_pdf,
)
from app.services.llm import LLMClient
from app.services.planner import PlannerService
from app.services.qa import QAService
from app.services.quiz import QuizService
from app.services.search import SearchProvider, build_search_provider
from app.settings import Settings
from app.storage.profiles import LearningProfileStore
from app.storage.repository import Material, Repository
from app.storage.students import StudentRepository


@dataclass
class AppContext:
    """Everything a request needs, built once per process."""

    settings: Settings
    repository: Repository
    embedder: Embedder
    llm: LLMClient
    #: Accounts: who the app is working for.
    students: StudentRepository
    #: Sign-up, sign-in and session lookup.
    auth: AuthService
    #: The deterministic study planner, bound to the same database.
    planner: PlannerService
    #: Which explanation strategy worked, per topic.
    profiles: LearningProfileStore
    search: SearchProvider | None = None
    index_cache: IndexCache = field(default_factory=IndexCache)
    #: The link importer's network seams. None means the real network and the
    #: system resolver; the tests put a mock transport and a fixed resolver here.
    url_transport: Any = None
    url_resolver: Any = None

    def __post_init__(self) -> None:
        self._retriever = Retriever(self.embedder, self.settings)

    @property
    def retriever(self) -> Retriever:
        return self._retriever

    @property
    def data_dir(self) -> Path:
        return self.settings.data_dir

    def qa_service(self) -> QAService:
        return QAService(
            settings=self.settings,
            llm=self.llm,
            retriever=self._retriever,
            index_for=self.index_for,
            repository=self.repository,
        )

    @property
    def search_provider(self) -> SearchProvider:
        """The configured web-search adapter, built once and reused."""
        if self.search is None:
            self.search = build_search_provider(self.settings)
        return self.search

    @property
    def external_search_available(self) -> bool:
        """Whether the outside-your-material button can actually search."""
        return self.settings.external_search_enabled and self.search_provider.configured

    def external_service(self) -> ExternalAnswerService:
        return ExternalAnswerService(
            settings=self.settings, llm=self.llm, search=self.search_provider
        )

    def quiz_service(self) -> QuizService:
        return QuizService(
            settings=self.settings,
            llm=self.llm,
            repository=self.repository,
            index_for=self.index_for,
            profiles=self.profiles,
        )

    # --- the explanation layer --------------------------------------------
    def search_records(
        self, *, student_id: str, subject_id: str, query: str, top_k: int = 5
    ) -> list[AgentSource]:
        """Retrieve from one subject as citation-ready records.

        Same retriever, same index and same threshold as the answer path, so the
        agent cannot see a passage the product would not have used.
        """
        index = self.index_for(student_id, subject_id)
        if index is None:
            return []
        result = self.retriever.retrieve(index, query, top_k)
        if result.is_empty or result.best_score < self.settings.relevance_threshold:
            return []
        records: list[AgentSource] = []
        for passage in result.passages:
            records.append(
                AgentSource(
                    source_id=passage.chunk_id,
                    material=passage.material,
                    page=passage.page,
                    span=(0, len(passage.text)),
                    quote=passage.text,
                    score=passage.score,
                    text_quality=passage.text_quality,
                    page_kind=passage.page_kind,
                )
            )
        return records

    def teaching_agent(self, *, student_id: str, subject_id: str) -> TeachingAgent:
        """Build the explanation layer for one student and one subject."""
        quiz = self.quiz_service()

        def search(query: str, top_k: int) -> list[AgentSource]:
            return self.search_records(
                student_id=student_id, subject_id=subject_id, query=query, top_k=top_k
            )

        def profile() -> dict:
            mastery = self.repository.list_mastery(student_id, subject_id)
            return {
                "topics": [
                    {"topic": row.topic, "mastery": row.value, "attempts": row.attempts}
                    for row in mastery
                ],
                "strategies": self.profiles.performance_for(
                    student_id=student_id, subject_id=subject_id
                ),
                "misconceptions": [
                    row.topic for row in mastery if row.attempts >= 2 and row.value < 0.5
                ],
            }

        def create_quiz(topic: str, count: int, kinds) -> dict:
            generated = quiz.generate(
                student_id=student_id,
                subject_id=subject_id,
                count=count,
                types=list(kinds) or None,
                focus=topic,
            )
            return {
                "quiz_id": generated.id,
                "question_count": len(generated.questions),
                "topic": topic,
            }

        def manage_schedule(action: str, payload: dict) -> dict:
            return self.planner.manage_schedule(student_id=student_id, action=action, **payload)

        def record_exposure(topic: str, strategy_id: str) -> None:
            self.profiles.record_exposure(
                student_id=student_id,
                subject_id=subject_id,
                topic=topic,
                strategy_id=strategy_id,
            )

        return TeachingAgent(
            llm=self.llm,
            search=search,
            profile=profile,
            quiz=create_quiz,
            planner=manage_schedule,
            record_exposure=record_exposure,
        )

    def index_for(self, student_id: str, subject_id: str) -> SubjectIndex | None:
        """Return the cached index for a subject the student owns."""
        version = self.repository.subject_version(student_id, subject_id)
        if version is None:
            return None

        def build() -> SubjectIndex | None:
            records = self.repository.load_chunk_records(student_id, subject_id)
            if not records:
                return None
            return build_index(
                subject_id,
                records,
                k1=self.settings.bm25_k1,
                b=self.settings.bm25_b,
            )

        return self.index_cache.get_or_build(subject_id, version, build)

    def invalidate(self, subject_id: str) -> None:
        """Drop a cached index (writes also bump the version)."""
        self.index_cache.invalidate(subject_id)

    def _vision_client(self):
        """The model client, when it can read an image."""
        return self.llm if hasattr(self.llm, "transcribe_image") else None

    def ingest_pdf(
        self,
        *,
        student_id: str,
        subject_id: str,
        filename: str,
        content: bytes,
        vision_mode: str | None = None,
    ) -> Material:
        """Store, parse, transcribe picture pages, chunk, embed and register a PDF."""
        if self.repository.get_subject(student_id, subject_id) is None:
            raise SubjectNotFoundError()
        material_id = uuid.uuid4().hex
        stored_path = store_pdf(self.data_dir, material_id, content)
        try:
            processed = process_pdf(
                self.data_dir / stored_path,
                material_seq=self.repository.next_material_seq(student_id, subject_id),
                settings=self.settings,
                embedder=self.embedder,
                vision=self._vision_client(),
                vision_mode=vision_mode,
            )
            material = self._register(
                material_id, student_id, subject_id, filename, stored_path, processed
            )
        except Exception:
            remove_files(self.data_dir, [stored_path])
            raise
        self.invalidate(subject_id)
        return material

    def ingest_image(
        self,
        *,
        student_id: str,
        subject_id: str,
        filename: str,
        content: bytes,
        suffix: str = ".jpg",
    ) -> Material:
        """Transcribe one uploaded image and register it as a one-page material."""
        if self.repository.get_subject(student_id, subject_id) is None:
            raise SubjectNotFoundError()
        vision = self._vision_client()
        if vision is None:  # pragma: no cover - the client always has the method
            raise SubjectNotFoundError()
        material_id = uuid.uuid4().hex
        stored_path = store_file(self.data_dir, material_id, content, suffix)
        try:
            processed = process_image(
                content,
                material_seq=self.repository.next_material_seq(student_id, subject_id),
                settings=self.settings,
                embedder=self.embedder,
                vision=vision,
            )
            material = self._register(
                material_id, student_id, subject_id, filename, stored_path, processed
            )
        except Exception:
            remove_files(self.data_dir, [stored_path])
            raise
        self.invalidate(subject_id)
        return material

    def ingest_document(
        self,
        *,
        student_id: str,
        subject_id: str,
        filename: str,
        content: bytes,
        kind: str,
        page_kind: str,
        suffix: str,
        vision_mode: str | None = None,
        charset: str | None = None,
    ) -> Material:
        """Store, extract, chunk, embed and register md, txt, csv, xlsx, docx,
        pptx or a fetched web page. A slide that is a picture is transcribed."""
        if self.repository.get_subject(student_id, subject_id) is None:
            raise SubjectNotFoundError()
        mode = vision_mode or self.settings.vision_mode
        vision = self._vision_client()
        material_id = uuid.uuid4().hex
        stored_path = store_file(self.data_dir, material_id, content, suffix)
        try:
            extracted = extract_document(
                self.data_dir / stored_path,
                kind,
                want_images=mode != "off" and vision is not None,
                image_max_side=self.settings.vision_max_image_side,
                image_quality=self.settings.vision_jpeg_quality,
                charset=charset,
            )
            processed = process_document(
                extracted,
                kind=kind,
                page_kind=page_kind,
                material_seq=self.repository.next_material_seq(student_id, subject_id),
                settings=self.settings,
                embedder=self.embedder,
                vision=vision,
                vision_mode=mode,
            )
            material = self._register(
                material_id, student_id, subject_id, filename, stored_path, processed
            )
        except Exception:
            remove_files(self.data_dir, [stored_path])
            raise
        self.invalidate(subject_id)
        return material

    def ingest_upload(
        self,
        *,
        student_id: str,
        subject_id: str,
        filename: str,
        content: bytes,
        document: DocumentKind,
        vision_mode: str | None = None,
        charset: str | None = None,
    ) -> Material:
        """Register one classified file through the path its kind needs.

        ``charset`` is the one a web server declared for a fetched page; an
        upload has none and is read as UTF-8."""
        if document.kind == "pdf":
            return self.ingest_pdf(
                student_id=student_id,
                subject_id=subject_id,
                filename=filename,
                content=content,
                vision_mode=vision_mode,
            )
        if document.kind == "image":
            return self.ingest_image(
                student_id=student_id,
                subject_id=subject_id,
                filename=filename,
                content=content,
                suffix=document.suffix,
            )
        return self.ingest_document(
            student_id=student_id,
            subject_id=subject_id,
            filename=filename,
            content=content,
            kind=document.kind,
            page_kind=document.page_kind,
            suffix=document.suffix,
            vision_mode=vision_mode,
            charset=charset,
        )

    def _register(
        self, material_id, student_id, subject_id, filename, stored_path, processed
    ) -> Material:
        return self.repository.create_material(
            student_id,
            material_id=material_id,
            subject_id=subject_id,
            filename=filename,
            stored_path=stored_path,
            page_count=processed.page_count,
            char_count=processed.char_count,
            chunks=processed.chunks,
            vectors=processed.vectors,
            kind=processed.kind,
            vision_pages=len(processed.vision_pages),
            vision_failed=len(processed.vision_failed),
            page_kind=processed.page_kind,
        )

    def delete_subject(self, student_id: str, subject_id: str) -> bool:
        """Delete a subject with its materials and chunks."""
        if self.repository.get_subject(student_id, subject_id) is None:
            return False
        stored = self.repository.delete_subject(student_id, subject_id)
        remove_files(self.data_dir, stored)
        self.invalidate(subject_id)
        return True

    def delete_material(self, student_id: str, material_id: str) -> bool:
        """Delete one material with its chunks."""
        deleted = self.repository.delete_material(student_id, material_id)
        if deleted is None:
            return False
        subject_id, stored_path = deleted
        remove_files(self.data_dir, [stored_path])
        self.invalidate(subject_id)
        return True
