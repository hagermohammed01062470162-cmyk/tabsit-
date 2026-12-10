"""Accounts: sign up, sign in, sign out, and who am I.

The cookie is the only thing these endpoints share with the rest of the API. It
is HttpOnly, so page scripts cannot read it, and SameSite=Lax, so another site
cannot make the browser act as the student.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    AccountDeleteRequest,
    EmailChangeRequest,
    ErrorResponse,
    PasswordChangeRequest,
    SessionView,
    SignInRequest,
    SignUpRequest,
)
from app.context import AppContext
from app.core.errors import InvalidRequestError
from app.services.ingest import remove_files
from app.settings import Settings
from app.storage.students import Student

router = APIRouter(prefix="/api/auth", tags=["auth"], responses=UNAUTHORIZED_RESPONSE)

ERROR_RESPONSES = {
    400: {"model": ErrorResponse, "description": "بيانات الحساب غير صحيحة"},
    401: {"model": ErrorResponse, "description": "البريد الإلكتروني أو كلمة المرور غير صحيحة"},
    409: {"model": ErrorResponse, "description": "يوجد حساب بهذا البريد بالفعل"},
}


def _view(student: Student) -> SessionView:
    return SessionView(
        id=student.id,
        name=student.display_name,
        email=student.email,
        since=student.created_at,
    )


def _start_session(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=int(settings.session_ttl_days * 86400),
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
        path="/",
    )


@router.post(
    "/signup",
    response_model=SessionView,
    status_code=status.HTTP_201_CREATED,
    summary="أنشئ حسابًا وابدأ جلسة",
    responses=ERROR_RESPONSES,
)
def sign_up(
    payload: SignUpRequest,
    response: Response,
    context: AppContext = Depends(get_context),
) -> SessionView:
    """Create an account and sign it in.

    The email is the account key: signing up with an address that already has an
    account is a 409, so a typo cannot quietly land a student inside someone
    else's material.
    """
    student, token = context.auth.sign_up(
        name=payload.name,
        email=payload.email,
        password=payload.password,
        timezone_name=payload.timezone,
    )
    _start_session(response, token, context.settings)
    return _view(student)


@router.post(
    "/signin",
    response_model=SessionView,
    summary="ادخل بحساب موجود",
    responses=ERROR_RESPONSES,
)
def sign_in(
    payload: SignInRequest,
    response: Response,
    context: AppContext = Depends(get_context),
) -> SessionView:
    """Open a session for an existing account.

    A wrong password and an unknown address answer the same 401 with the same
    sentence, so this form cannot be used to discover who has an account.
    """
    student, token = context.auth.sign_in(email=payload.email, password=payload.password)
    _start_session(response, token, context.settings)
    return _view(student)


@router.post(
    "/signout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="اخرج من الحساب",
)
def sign_out(
    request: Request,
    response: Response,
    context: AppContext = Depends(get_context),
) -> Response:
    """Revoke this session in the database and clear the cookie."""
    context.auth.sign_out(request.cookies.get(context.settings.session_cookie_name))
    return _ended(context.settings)


def _ended(settings: Settings) -> Response:
    """A 204 that clears the session cookie."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
    )
    return response


#: What the student types before the account is deleted. Different words from
#: «احذف بياناتي», which keeps the account, so the two cannot be confused.
ACCOUNT_DELETE_CONFIRMATION = "احذف حسابي"


@router.post(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="غيّر كلمة المرور",
    responses=ERROR_RESPONSES,
)
def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> Response:
    """Replace the password and sign every other device out; this one stays in.

    A wrong current password is the same 401, with the same sentence, as a
    failed sign-in.
    """
    context.auth.change_password(
        student,
        current=payload.current_password,
        new=payload.new_password,
        keep_token=request.cookies.get(context.settings.session_cookie_name),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/email",
    response_model=SessionView,
    summary="غيّر البريد الإلكتروني",
    responses=ERROR_RESPONSES,
)
def change_email(
    payload: EmailChangeRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> SessionView:
    """Move the account to another address. It needs the password, because the
    address is the account key; an address already in use is a 409."""
    return _view(context.auth.change_email(student, password=payload.password, email=payload.email))


@router.delete(
    "/account",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="احذف الحساب نهائيًا",
    responses=ERROR_RESPONSES,
)
def delete_account(
    payload: AccountDeleteRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> Response:
    """Delete the account and everything it owns, after the password and the
    typed phrase. The stored files go too, and the cookie is cleared."""
    if payload.confirm.strip() != ACCOUNT_DELETE_CONFIRMATION:
        raise InvalidRequestError(
            f"اكتب «{ACCOUNT_DELETE_CONFIRMATION}» في خانة التأكيد قبل الحذف، حرفيًا."
        )
    stored = context.repository.stored_paths(student.id)
    subjects = [subject.id for subject in context.repository.list_subjects(student.id)]
    context.auth.delete_account(student, password=payload.password)
    remove_files(context.data_dir, stored)
    for subject_id in subjects:
        context.invalidate(subject_id)
    return _ended(context.settings)


@router.get(
    "/me",
    response_model=SessionView,
    summary="الحساب الحالي",
    responses=ERROR_RESPONSES,
)
def read_me(student: Student = Depends(current_student)) -> SessionView:
    """The signed-in student. 401 when there is no usable session."""
    return _view(student)
