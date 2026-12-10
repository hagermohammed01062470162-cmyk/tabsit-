"""Shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Depends, Request

from app.context import AppContext
from app.core.errors import UnauthorizedError
from app.storage.students import Student


def get_context(request: Request) -> AppContext:
    return request.app.state.context


def current_student(request: Request, context: AppContext = Depends(get_context)) -> Student:
    """The signed-in student, or 401.

    Every endpoint that reads or writes a student's data depends on this, and
    every repository call takes the id it returns. That is the whole isolation
    mechanism: there is no endpoint that can reach a row without naming its
    owner.
    """
    token = request.cookies.get(context.settings.session_cookie_name)
    student = context.auth.resolve(token) if token else None
    if student is None:
        raise UnauthorizedError()
    return student
