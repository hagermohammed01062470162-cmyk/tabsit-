"""Material upload, listing and deletion.

Three ways in, one material shape out:

* ``POST .../materials`` - one file: a PDF, an image (JPG, PNG, WEBP, and HEIC
  when ``pillow-heif`` is installed), or a document (md, txt, csv, xlsx, docx,
  pptx). The bytes decide the kind, see :func:`app.services.extract.classify_upload`.
* ``POST .../materials/batch`` - a zip archive or several files in one request;
  every supported file becomes its own material, the rest are listed as skipped.
* ``POST .../materials/url`` - a public link, fetched under the guard in
  :mod:`app.services.fetch`.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    BatchCreatedView,
    BatchSkippedView,
    BatchUploadResponse,
    ErrorResponse,
    MaterialResponse,
    UrlImportRequest,
)
from app.context import AppContext
from app.core.errors import (
    AppError,
    FileTooLargeError,
    InvalidRequestError,
    LLMNotConfiguredError,
    LLMRateLimitedError,
    LLMUpstreamError,
    MaterialNotFoundError,
    StorageError,
    StorageUnavailableError,
    SubjectNotFoundError,
    UnsupportedFileError,
    UrlFetchError,
)
from app.core.vision import preferred_mode, resolve_mode
from app.services.extract import DocumentKind, classify_upload, extract_html
from app.services.fetch import fetch_url, resolve_host
from app.storage.students import Student

router = APIRouter(tags=["materials"], responses=UNAUTHORIZED_RESPONSE)

#: Limits on one batch, applied before anything is stored.
MAX_BATCH_MEMBERS = 100
MAX_BATCH_TOTAL_MB = 300

#: What the URL importer can read, named in its refusal.
URL_SUPPORTED_MESSAGE = (
    "نوع هذه الصفحة غير مدعوم. الروابط المدعومة: صفحة ويب (HTML)، PDF، صورة JPG أو PNG أو WEBP، "
    "أو ملف txt أو md أو csv."
)

#: Content types the URL importer maps to a file name, so the same classifier
#: that reads uploads reads fetched bytes.
_NAME_FOR_TYPE = {
    "application/pdf": "page.pdf",
    "text/plain": "page.txt",
    "text/markdown": "page.md",
    "text/x-markdown": "page.md",
    "text/csv": "page.csv",
    "image/png": "page.png",
    "image/jpeg": "page.jpg",
    "image/webp": "page.webp",
}
_HTML_TYPES = ("text/html", "application/xhtml+xml")
_URL_SUFFIXES = (".pdf", ".txt", ".md", ".csv", ".png", ".jpg", ".jpeg", ".webp")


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
        page_kind=material.page_kind,
    )


def _sniff_kind(content: bytes, filename: str) -> DocumentKind:
    """What an upload is, or a readable 415. One classifier for every route."""
    return classify_upload(content, filename)


def _vision_mode(context: AppContext, student_id: str, requested: str | None) -> str:
    try:
        stored = context.repository.get_preferences(student_id)["read_images"]
        return resolve_mode(requested, preferred_mode(stored, context.settings.vision_mode))
    except ValueError:
        raise InvalidRequestError("قيمة vision يجب أن تكون off أو auto أو always.") from None


def _too_large(limit_mb: int) -> FileTooLargeError:
    return FileTooLargeError(f"حجم الملف أكبر من الحد المسموح ({limit_mb} ميجابايت).")


@router.post(
    "/api/subjects/{subject_id}/materials",
    response_model=MaterialResponse,
    status_code=status.HTTP_201_CREATED,
    summary="رفع ملف لمادة: PDF أو صورة أو مستند",
)
def upload_material(
    subject_id: str,
    file: UploadFile = File(
        ..., description="PDF، أو صورة JPG/PNG/WEBP/HEIC، أو مستند md/txt/csv/xlsx/docx/pptx"
    ),
    vision: str | None = Form(
        default=None,
        description="تجاوز إعداد الرؤية لهذا الرفع فقط: off أو auto أو always",
    ),
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> MaterialResponse:
    """Store one PDF, image or document and index its text for retrieval."""
    if context.repository.get_subject(student.id, subject_id) is None:
        raise SubjectNotFoundError()

    limit = context.settings.max_upload_mb * 1024 * 1024
    content = file.file.read(limit + 1)
    if not content:
        raise InvalidRequestError("الملف فارغ.")
    if len(content) > limit:
        raise _too_large(context.settings.max_upload_mb)

    document = _sniff_kind(content, file.filename or "")
    mode = _vision_mode(context, student.id, vision)
    suffix = document.suffix
    filename = (file.filename or f"material{suffix}").strip() or f"material{suffix}"
    material = context.ingest_upload(
        student_id=student.id,
        subject_id=subject_id,
        filename=filename,
        content=content,
        document=document,
        vision_mode=mode,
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


# --- many files at once ----------------------------------------------------------

#: Failures that belong to one file, not to the batch: that file is skipped with
#: its reason and the others go on. A storage failure is not on the list; it
#: would fail the next file too, so it stops the batch.
_MEMBER_FAILURES = (AppError,)
_BATCH_STOPPERS = (StorageError, StorageUnavailableError, SubjectNotFoundError)


def _is_archive(content: bytes, filename: str) -> bool:
    """A plain zip archive, as opposed to an Office file (also a zip inside)."""
    if not content.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, ValueError):
        return False
    office = {"word/document.xml", "xl/workbook.xml", "ppt/presentation.xml"}
    return not (names & office)


def _unsafe_member(name: str) -> bool:
    """A member path that could land outside the archive's own folder."""
    if not name or name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name):
        return True
    normalized = name.replace("\\", "/")
    if any(part == ".." for part in normalized.split("/")):
        return True
    resolved = posixpath.normpath(posixpath.join("/archive", normalized))
    return not resolved.startswith("/archive/")


def _ignored_member(info: zipfile.ZipInfo) -> bool:
    """Folders, macOS resource forks and hidden files carry no material."""
    if info.is_dir():
        return True
    parts = info.filename.replace("\\", "/").split("/")
    hidden = any(part.startswith(".") and part not in (".", "..") for part in parts if part)
    return parts[0] == "__MACOSX" or hidden


def _expand_archive(content: bytes, *, member_limit: int, member_limit_mb: int):
    """``[(name, bytes)]`` for an archive, read in memory, and the unsafe names.

    Every limit is checked before anything is returned, so an archive over a cap
    stores nothing. Sizes are checked on the bytes actually read, not only on
    the sizes the archive declares, so a member that lies about its size is
    still stopped at the cap.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise InvalidRequestError("ملف zip هذا تالف ولا يمكن فتحه.") from exc
    with archive:
        infos = [info for info in archive.infolist() if not _ignored_member(info)]
        if any(info.flag_bits & 0x1 for info in infos):
            raise InvalidRequestError(
                "ملف zip هذا محمي بكلمة مرور. فك الحماية أو اضغط الملفات من جديد بدون كلمة مرور."
            )
        if len(infos) > MAX_BATCH_MEMBERS:
            raise InvalidRequestError(
                f"ملف zip يحتوي على أكثر من {MAX_BATCH_MEMBERS} ملف. قسّمه إلى أكثر من ملف."
            )
        total_limit = MAX_BATCH_TOTAL_MB * 1024 * 1024
        if sum(info.file_size for info in infos) > total_limit:
            raise InvalidRequestError(
                f"حجم الملفات داخل zip بعد فكّها أكبر من {MAX_BATCH_TOTAL_MB} ميجابايت."
            )
        unsafe = [info.filename for info in infos if _unsafe_member(info.filename)]
        members: list[tuple[str, bytes]] = []
        read_total = 0
        for info in sorted(infos, key=lambda item: item.filename):
            if info.filename in unsafe:
                continue
            if info.file_size > member_limit:
                raise _too_large(member_limit_mb)
            with archive.open(info) as handle:
                data = handle.read(member_limit + 1)
            if len(data) > member_limit:
                raise _too_large(member_limit_mb)
            read_total += len(data)
            if read_total > total_limit:
                raise InvalidRequestError(
                    f"حجم الملفات داخل zip بعد فكّها أكبر من {MAX_BATCH_TOTAL_MB} ميجابايت."
                )
            members.append((info.filename.replace("\\", "/"), data))
    return members, unsafe


@router.post(
    "/api/subjects/{subject_id}/materials/batch",
    response_model=BatchUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="رفع ملف zip أو عدة ملفات مرة واحدة",
    responses={
        400: {"model": ErrorResponse, "description": "zip تالف أو محمي أو أكبر من الحدود"},
        404: {"model": ErrorResponse, "description": "المادة غير موجودة"},
        413: {"model": ErrorResponse, "description": "ملف أكبر من الحد المسموح"},
    },
)
def upload_batch(
    subject_id: str,
    files: list[UploadFile] = File(..., description="ملف zip واحد، أو عدة ملفات"),
    vision: str | None = Form(default=None, description="off أو auto أو always لهذا الرفع"),
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> BatchUploadResponse:
    """Register every supported file as its own material, in name order.

    A zip is expanded in memory and checked before anything is stored: an
    encrypted archive, more than 100 files, more than 300 MB unpacked, or one
    file over the per-file cap is a 400 that names the limit. A file the app
    cannot read is listed under ``skipped`` with its reason, and the rest go on.
    """
    if context.repository.get_subject(student.id, subject_id) is None:
        raise SubjectNotFoundError()
    mode = _vision_mode(context, student.id, vision)
    member_limit_mb = context.settings.max_upload_mb
    member_limit = member_limit_mb * 1024 * 1024
    archive_limit = MAX_BATCH_TOTAL_MB * 1024 * 1024

    entries: list[tuple[str, bytes]] = []
    skipped: list[BatchSkippedView] = []
    for upload in files:
        name = (upload.filename or "").strip() or "file"
        content = upload.file.read(max(member_limit, archive_limit) + 1)
        if _is_archive(content, name):
            if len(content) > archive_limit:
                raise InvalidRequestError(
                    f"ملف zip أكبر من الحد المسموح ({MAX_BATCH_TOTAL_MB} ميجابايت)."
                )
            members, unsafe = _expand_archive(
                content, member_limit=member_limit, member_limit_mb=member_limit_mb
            )
            entries.extend(members)
            skipped.extend(BatchSkippedView(filename=item, reason="unsafe_path") for item in unsafe)
            continue
        if len(content) > member_limit:
            raise _too_large(member_limit_mb)
        entries.append((name, content))
    if len(entries) > MAX_BATCH_MEMBERS:
        raise InvalidRequestError(f"الحد الأقصى {MAX_BATCH_MEMBERS} ملف في الرفعة الواحدة.")

    accepted: list[tuple[str, bytes, DocumentKind]] = []
    for name, content in sorted(entries, key=lambda item: item[0]):
        if not content:
            skipped.append(BatchSkippedView(filename=name, reason="empty"))
            continue
        try:
            accepted.append((name, content, _sniff_kind(content, posixpath.basename(name))))
        except UnsupportedFileError as error:
            skipped.append(
                BatchSkippedView(filename=name, reason="unsupported", detail=error.message)
            )
    if not accepted:
        raise UnsupportedFileError(
            "لا يوجد في هذه الرفعة ملف مدعوم. الملفات المدعومة: PDF، صور JPG أو PNG أو WEBP، "
            "ومستندات md أو txt أو csv أو xlsx أو docx أو pptx."
        )

    created: list[BatchCreatedView] = []
    for name, content, document in accepted:
        try:
            material = context.ingest_upload(
                student_id=student.id,
                subject_id=subject_id,
                filename=name,
                content=content,
                document=document,
                vision_mode=mode,
            )
        except _BATCH_STOPPERS:
            raise
        except _MEMBER_FAILURES as error:
            reason = (
                "needs_model"
                if isinstance(error, (LLMNotConfiguredError, LLMRateLimitedError, LLMUpstreamError))
                else "unreadable"
            )
            skipped.append(BatchSkippedView(filename=name, reason=reason, detail=error.message))
            continue
        created.append(BatchCreatedView(filename=name, material=_to_response(material)))
    return BatchUploadResponse(created=created, skipped=skipped)


# --- a page from a link ------------------------------------------------------------


def _url_document(page) -> tuple[DocumentKind, str]:
    """The document kind and the name the classifier reads fetched bytes by."""
    if page.content_type in _HTML_TYPES:
        return DocumentKind("web", ".html"), "page.html"
    path = unquote(urlsplit(page.url).path).lower()
    name = _NAME_FOR_TYPE.get(page.content_type, "")
    if not name:
        name = next(("page" + suffix for suffix in _URL_SUFFIXES if path.endswith(suffix)), "")
    if not name and path.endswith((".html", ".htm")):
        return DocumentKind("web", ".html"), "page.html"
    if not name:
        raise UrlFetchError(URL_SUPPORTED_MESSAGE)
    try:
        document = classify_upload(page.content, name)
    except UnsupportedFileError:
        raise UrlFetchError(URL_SUPPORTED_MESSAGE) from None
    if document.kind not in ("pdf", "image", "text", "csv"):
        raise UrlFetchError(URL_SUPPORTED_MESSAGE)
    return document, name


def _url_material_name(page, document: DocumentKind) -> str:
    """``host/title · date``: enough to find the page again from a citation."""
    parts = urlsplit(page.url)
    host = (parts.hostname or "").removeprefix("www.")
    title = ""
    if document.kind == "web":
        try:
            title = extract_html(page.content, charset=page.charset).title or ""
        except AppError:
            title = ""
    if not title:
        segment = unquote(parts.path.rstrip("/").rsplit("/", 1)[-1]) if parts.path else ""
        title = segment
    title = " ".join(title.split())[:80].strip(" -·/")
    fetched = datetime.now(timezone.utc).date().isoformat()
    label = f"{host}/{title}" if title else host
    return f"{label} · {fetched}"


@router.post(
    "/api/subjects/{subject_id}/materials/url",
    response_model=MaterialResponse,
    status_code=status.HTTP_201_CREATED,
    summary="استيراد صفحة من رابط",
    responses={
        400: {"model": ErrorResponse, "description": "رابط غير مسموح أو تعذّر تحميله"},
        404: {"model": ErrorResponse, "description": "المادة غير موجودة"},
    },
)
def import_url(
    subject_id: str,
    payload: UrlImportRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> MaterialResponse:
    """Fetch a public page and register it as a material.

    Local and private addresses are refused before any request is made, on the
    first hop and on every redirect. The body is capped at ``TABSIT_URL_MAX_MB``.
    A web page is stored as fetched and read as one page; a PDF, an image, a
    text or a CSV link goes through the same path an upload of that file does.
    """
    if context.repository.get_subject(student.id, subject_id) is None:
        raise SubjectNotFoundError()
    settings = context.settings
    page = fetch_url(
        payload.url,
        max_bytes=settings.url_max_mb * 1024 * 1024,
        max_mb=settings.url_max_mb,
        timeout_s=settings.url_timeout_s,
        transport=context.url_transport,
        resolver=context.url_resolver or resolve_host,
    )
    if not page.content:
        raise UrlFetchError("الصفحة فارغة.")
    document, _name = _url_document(page)
    material = context.ingest_upload(
        student_id=student.id,
        subject_id=subject_id,
        filename=_url_material_name(page, document),
        content=page.content,
        document=document,
        vision_mode=_vision_mode(context, student.id, None),
        charset=page.charset,
    )
    return _to_response(material)
