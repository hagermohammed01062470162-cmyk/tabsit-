"""Everything the account owns, as one JSON file the student can keep.

The shape, top level:

* ``exported_at`` and ``version``;
* ``account``: name, email, created_at, timezone (never the password hash);
* ``subjects``: id, name, created_at;
* ``materials``: what each file is (name, kind, page_kind, pages, characters,
  passages, pages read from images, created_at), never its bytes;
* ``quizzes``: each with its questions, the answer key, the quote and page each
  question came from, and ``your_answer`` (or null);
* ``mastery``: per subject and topic, the current estimate;
* ``learning_profiles``: per topic and strategy, exposures and graded answers;
* ``planner``: tasks, exams, weekly availability, preferences and the approved
  schedule;
* ``activity``: every history line with what it stored.

No file bytes, no password hash, no model key.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Response

from app import __version__
from app.api.deps import current_student, get_context
from app.api.schemas import UNAUTHORIZED_RESPONSE
from app.context import AppContext
from app.storage.students import Student

router = APIRouter(prefix="/api", tags=["export"], responses=UNAUTHORIZED_RESPONSE)


@router.get(
    "/export",
    summary="نزّل بياناتي كملف JSON",
    response_class=Response,
    responses={200: {"content": {"application/json": {}}, "description": "ملف JSON للتنزيل"}},
)
def export_data(
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> Response:
    """One JSON download of everything the account owns (shape in this module's docs)."""
    now = datetime.now(timezone.utc)
    planner = context.planner.state(student_id=student.id)
    body = {
        "exported_at": now.isoformat(timespec="seconds"),
        "version": __version__,
        "account": {
            "name": student.display_name,
            "email": student.email,
            "created_at": student.created_at,
            "timezone": student.timezone,
        },
        **context.repository.export_rows(student.id),
        "learning_profiles": [asdict(record) for record in context.profiles.records(student.id)],
        "planner": {
            key: planner.get(key)
            for key in ("tasks", "exams", "availability", "preferences", "approved_schedule")
        },
    }
    content = json.dumps(body, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    return Response(
        content=content,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="tabsit-export-{now.date().isoformat()}.json"'
        },
    )
