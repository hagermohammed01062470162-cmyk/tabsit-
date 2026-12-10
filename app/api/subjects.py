"""Subject endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import current_student, get_context
from app.api.schemas import UNAUTHORIZED_RESPONSE, SubjectCreate, SubjectResponse
from app.context import AppContext
from app.core.errors import SubjectNotFoundError
from app.storage.students import Student

router = APIRouter(prefix="/api/subjects", tags=["subjects"], responses=UNAUTHORIZED_RESPONSE)


@router.get("", response_model=list[SubjectResponse], summary="قائمة المواد")
def list_subjects(
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> list[SubjectResponse]:
    """Every subject this student owns, with its material and chunk counts."""
    return [
        SubjectResponse(
            id=subject.id,
            name=subject.name,
            created_at=subject.created_at,
            material_count=subject.material_count,
            chunk_count=subject.chunk_count,
        )
        for subject in context.repository.list_subjects(student.id)
    ]


@router.post(
    "",
    response_model=SubjectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="إنشاء مادة",
)
def create_subject(
    payload: SubjectCreate,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> SubjectResponse:
    """Create a subject. Names are unique per student, case-insensitively."""
    subject = context.repository.create_subject(student.id, payload.name)
    return SubjectResponse(
        id=subject.id,
        name=subject.name,
        created_at=subject.created_at,
        material_count=0,
        chunk_count=0,
    )


@router.delete(
    "/{subject_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="حذف مادة وكل ملفاتها",
)
def delete_subject(
    subject_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> Response:
    """Delete a subject, its materials, its chunks and its stored files."""
    if not context.delete_subject(student.id, subject_id):
        raise SubjectNotFoundError()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
