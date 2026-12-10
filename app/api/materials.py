"""Material upload, listing and deletion.

Two upload shapes are accepted:

* a PDF, whose pages are read as text and, for pages a text layer cannot read,
  transcribed by the multimodal model;
* an image (JPG, PNG, WEBP), which becomes a one-page material whose text is the
  model's transcription. HEIC photos are rejected with a readable message,
  because Pillow cannot decode them without an extra plugin.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status

from app.api.deps import current_student, get_context
from app.api.schemas import UNAUTHORIZED_RESPONSE, MaterialResponse
from app.context import AppContext
from app.core.errors import (
    FileTooLargeError,
    InvalidRequestError,
    MaterialNotFoundError,
    SubjectNotFoundError,
    UnsupportedFileError,
)
from app.core.vision import preferred_mode, resolve_mode, sniff_image_mime
from app.storage.students import Student

router = APIRouter(tags=["materials"], responses=UNAUTHORIZED_RESPONSE)

_PDF_MAGIC = b"%PDF"
_HEIC_SUFFIXES = (".heic", ".heif")
_SUFFIX_FOR_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def _to_response(material) -> MaterialResponse:
    return MaterialResponse(
        id=material.id,
        subject_id=material.subject_id,
        filename=material.filename,
        page_count=material.page_count,
        char_count=material.char_count,
        chunk_count=material.chunk_count,
        created_at=material.created_at,
        kind=material.kind,
        vision_pages=material.vision_pages,
        vision_failed=material.vision_failed,
    )


def _sniff_kind(content: bytes, filename: str) -> tuple[str, str]:
    """Return ``(kind, suffix)`` for an upload, or raise a readable error."""
    from app.core.vision import is_heic

    if is_heic(content) or filename.lower().endswith(_HEIC_SUFFIXES):
        raise UnsupportedFileError(
            "صور iPhone بصيغة HEIC غير مدعومة. حوّل الصورة إلى JPG أو PNG من تطبيق الصور ثم ارفعها."
        )
    if (
        content[: len(_PDF_MAGIC)] == _PDF_MAGIC
        or content.lstrip()[: len(_PDF_MAGIC)] == _PDF_MAGIC
    ):
        return "pdf", ".pdf"
    mime = sniff_image_mime(content)
    if mime in _SUFFIX_FOR_MIME:
        return "image", _SUFFIX_FOR_MIME[mime]
    raise UnsupportedFileError()


@router.post(
    "/api/subjects/{subject_id}/materials",
    response_model=MaterialResponse,
    status_code=status.HTTP_201_CREATED,
    summary="رفع ملف PDF أو صورة لمادة",
)
def upload_material(
    subject_id: str,
    file: UploadFile = File(..., description="ملف PDF أو صورة JPG/PNG/WEBP"),
    vision: str | None = Form(
        default=None,
        description="تجاوز إعداد الرؤية لهذا الرفع فقط: off أو auto أو always",
    ),
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> MaterialResponse:
    """Store a PDF or an image and index its text for retrieval."""
    if context.repository.get_subject(student.id, subject_id) is None:
        raise SubjectNotFoundError()

    limit = context.settings.max_upload_mb * 1024 * 1024
    content = file.file.read(limit + 1)
    if not content:
        raise InvalidRequestError("الملف فارغ.")
    if len(content) > limit:
        raise FileTooLargeError(
            f"حجم الملف أكبر من الحد المسموح ({context.settings.max_upload_mb} ميجابايت)."
        )

    kind, suffix = _sniff_kind(content, file.filename or "")
    try:
        stored = context.repository.get_preferences(student.id)["read_images"]
        mode = resolve_mode(vision, preferred_mode(stored, context.settings.vision_mode))
    except ValueError:
        raise InvalidRequestError("قيمة vision يجب أن تكون off أو auto أو always.") from None

    filename = (file.filename or f"material{suffix}").strip() or f"material{suffix}"
    if kind == "pdf":
        material = context.ingest_pdf(
            student_id=student.id,
            subject_id=subject_id,
            filename=filename,
            content=content,
            vision_mode=mode,
        )
    else:
        material = context.ingest_image(
            student_id=student.id,
            subject_id=subject_id,
            filename=filename,
            content=content,
            suffix=suffix,
        )
    return _to_response(material)


@router.get(
    "/api/subjects/{subject_id}/materials",
    response_model=list[MaterialResponse],
    summary="ملفات مادة",
)
def list_materials(
    subject_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> list[MaterialResponse]:
    """List the files uploaded to a subject."""
    if context.repository.get_subject(student.id, subject_id) is None:
        raise SubjectNotFoundError()
    return [
        _to_response(material)
        for material in context.repository.list_materials(student.id, subject_id)
    ]


@router.delete(
    "/api/materials/{material_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="حذف ملف",
)
def delete_material(
    material_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> Response:
    """Delete one material, its chunks and its stored file."""
    if not context.delete_material(student.id, material_id):
        raise MaterialNotFoundError()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
