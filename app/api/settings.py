"""The Settings screen: appearance, image reading, the account, and its data.

Every value on this screen is one of three things. A choice stored on the
student's own row: appearance and the read-images mode. A fact the running
service already knows and only reports: the account, whether a model key is
configured, and which folder the data lives in. Or an action: delete everything
she made, which keeps the account and the password.

Nothing here is speculative. Each control maps to one field or one call, and
each field is read back by the screen so a restart shows the same state.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    AccountView,
    AppSettingsView,
    DeleteDataRequest,
    SettingsUpdate,
)
from app.context import AppContext
from app.core.errors import InvalidRequestError
from app.core.vision import preferred_mode
from app.storage.students import Student

router = APIRouter(prefix="/api", tags=["settings"], responses=UNAUTHORIZED_RESPONSE)

#: What the student types before her data is deleted. An instruction rather than
#: a button, so a stray click cannot take a term's work with it.
DELETE_CONFIRMATION = "احذف بياناتي"


def _view(student: Student, context: AppContext) -> AppSettingsView:
    """The screen's state: two stored choices, three reported facts."""
    preferences = context.repository.get_preferences(student.id)
    return AppSettingsView(
        appearance="dark" if preferences["theme"] == "dark" else "light",
        read_images=preferred_mode(preferences["read_images"], context.settings.vision_mode),
        account=AccountView(name=student.display_name, email=student.email),
        model_key_configured=bool(context.settings.groq_api_key),
        data_dir=str(context.settings.data_dir),
    )


@router.get("/settings", response_model=AppSettingsView, summary="إعدادات الحساب")
def read_settings(
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> AppSettingsView:
    """What the Settings screen shows for the signed-in student."""
    return _view(student, context)


@router.patch("/settings", response_model=AppSettingsView, summary="تغيير الإعدادات")
def update_settings(
    update: SettingsUpdate,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> AppSettingsView:
    """Store the choices that were sent; the ones left out keep their value."""
    context.repository.set_preferences(
        student.id, theme=update.appearance, read_images=update.read_images
    )
    return _view(student, context)


@router.delete(
    "/settings/data",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="حذف كل بياناتي",
)
def delete_all_data(
    request: DeleteDataRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> Response:
    """Delete every subject, file, quiz, plan and activity row she owns.

    The account, the password and the settings survive, so she stays signed in
    and can start again. The confirmation has to be typed in full.
    """
    if request.confirm.strip() != DELETE_CONFIRMATION:
        raise InvalidRequestError(f"اكتب «{DELETE_CONFIRMATION}» في خانة التأكيد قبل الحذف، حرفيًا.")
    for subject in context.repository.list_subjects(student.id):
        for material in context.repository.list_materials(student.id, subject.id):
            context.delete_material(student.id, material.id)
        for path in context.repository.delete_subject(student.id, subject.id):
            Path(path).unlink(missing_ok=True)
    context.repository.clear_student_data(student.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
