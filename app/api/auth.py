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
    ErrorResponse,
    SessionView,
    SignInRequest,
    SignUpRequest,
)
from app.context import AppContext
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
    response.delete_cookie(
        key=context.settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=context.settings.session_cookie_secure,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    response_model=SessionView,
    summary="الحساب الحالي",
    responses=ERROR_RESPONSES,
)
def read_me(student: Student = Depends(current_student)) -> SessionView:
    """The signed-in student. 401 when there is no usable session."""
    return _view(student)
