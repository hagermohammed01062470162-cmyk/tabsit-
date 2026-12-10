"""Application errors carrying Arabic, student-facing messages.

Every failure the API can produce is one of these, so the client always gets a
readable Arabic sentence and a stable machine code instead of a traceback.
"""

from __future__ import annotations


class AppError(Exception):
    """Base class for expected failures."""

    code = "app_error"
    status_code = 400
    default_message = "حدث خطأ غير متوقع. جرّب مرة أخرى."

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class InvalidRequestError(AppError):
    code = "invalid_request"
    status_code = 400
    default_message = "البيانات المرسلة غير صحيحة."


class SubjectNotFoundError(AppError):
    code = "subject_not_found"
    status_code = 404
    default_message = "هذه المادة غير موجودة."


class MaterialNotFoundError(AppError):
    code = "material_not_found"
    status_code = 404
    default_message = "هذا الملف غير موجود."


class ConflictError(AppError):
    code = "conflict"
    status_code = 409
    default_message = "يوجد عنصر بنفس الاسم بالفعل."


class UnsupportedFileError(AppError):
    code = "unsupported_file"
    status_code = 415
    default_message = (
        "الملف يجب أن يكون PDF أو صورة JPG أو PNG أو WEBP، "
        "أو مستند md أو txt أو csv أو xlsx أو docx أو pptx."
    )


class FileTooLargeError(AppError):
    code = "file_too_large"
    status_code = 413
    default_message = "حجم الملف أكبر من الحد المسموح."


class UrlNotAllowedError(AppError):
    """A link the importer will not open: not http(s), or an address on this
    machine or its local network, which a page must never be able to reach."""

    code = "url_not_allowed"
    status_code = 400
    default_message = "هذا الرابط غير مسموح. استخدم رابطًا عامًا يبدأ بـ http أو https."


class UrlFetchError(AppError):
    """The link was allowed but its page could not be brought in."""

    code = "url_fetch_failed"
    status_code = 400
    default_message = "تعذّر تحميل هذا الرابط. تأكد أنه يفتح في المتصفح ثم جرّب مرة أخرى."


class UnreadableDocumentError(AppError):
    code = "unreadable_document"
    status_code = 422
    default_message = "تعذّر استخراج نص من هذا الملف. تأكد أنه ملف PDF يحتوي نصًا، وليس صورة ممسوحة."


class LLMNotConfiguredError(AppError):
    code = "llm_not_configured"
    status_code = 503
    default_message = (
        "خدمة الإجابة غير مهيأة: مفتاح GROQ_API_KEY غير موجود. "
        "أضِف المفتاح في ملف .env ثم أعد تشغيل الخادم."
    )


class LLMRateLimitedError(AppError):
    code = "llm_rate_limited"
    status_code = 429
    default_message = "خدمة الإجابة مشغولة الآن (تم تجاوز حد الطلبات). انتظر قليلًا ثم جرّب مرة أخرى."


class LLMUpstreamError(AppError):
    code = "llm_upstream_error"
    status_code = 502
    default_message = "تعذّر الحصول على إجابة من النموذج الآن. جرّب مرة أخرى بعد قليل."


class EmbeddingModelMissingError(AppError):
    """The sentence-transformers model is not on disk and cannot be fetched.

    A fresh Windows install with no internet reaches this on the first upload,
    which is the worst possible moment, so the message names both ways out.
    """

    code = "embedding_model_missing"
    status_code = 503
    default_message = (
        "نموذج التضمين غير موجود: الحزمة intfloat/multilingual-e5-base لم تُنزَّل بعد. "
        "وصّل الإنترنت وأعد تشغيل التطبيق لتنزيلها، أو شغّل التطبيق بمتغيّر "
        "TABSIT_EMBEDDER=hash للعمل بدون تنزيل."
    )


class TimeZoneDataMissingError(AppError):
    """No IANA database is installed, so no time zone can be resolved.

    Windows ships none of its own; there the data comes from the ``tzdata``
    package that ``requirements.txt`` pins.
    """

    code = "timezone_data_missing"
    status_code = 503
    default_message = (
        "قاعدة بيانات المناطق الزمنية غير مثبتة: الحزمة tzdata غير موجودة. "
        "ثبّتها بالأمر pip install tzdata ثم أعد تشغيل التطبيق."
    )


class ActivityNotFoundError(AppError):
    """The id is not one of this student's history lines. A foreign id reads as missing."""

    code = "activity_not_found"
    status_code = 404
    default_message = "السطر ده مش موجود في سجلك."


class QuizNotFoundError(AppError):
    code = "quiz_not_found"
    status_code = 404
    default_message = "هذا الاختبار غير موجود."


class QuestionNotFoundError(AppError):
    code = "question_not_found"
    status_code = 404
    default_message = "هذا السؤال غير موجود في الاختبار."


class QuizGenerationError(AppError):
    code = "quiz_generation_failed"
    status_code = 502
    default_message = (
        "تعذّر إنشاء اختبار صالح من مواد هذه المادة الآن. جرّب مرة أخرى، أو أضِف ملفًا يحتوي نصًا أوضح."
    )


class UnauthorizedError(AppError):
    code = "not_signed_in"
    status_code = 401
    default_message = "سجّل الدخول الأول عشان تشوف موادك واختباراتك."


class InvalidCredentialsError(AppError):
    """A wrong email or a wrong password. Deliberately the same answer for both."""

    code = "invalid_credentials"
    status_code = 401
    default_message = "البريد الإلكتروني أو كلمة المرور غير صحيحة."


class StudentNotFoundError(AppError):
    code = "student_not_found"
    status_code = 404
    default_message = "هذا الطالب غير موجود."


class PlannerValidationError(AppError, ValueError):
    """A planner action was given something it cannot accept.

    It is both an :class:`AppError` (so the API answers 400 with an Arabic
    message through the one error handler) and a :class:`ValueError` (so the
    engine reads like ordinary validation code at every call site). The
    ``code`` is per instance: every refusal carries its own stable identifier.
    """

    code = "planner_invalid"
    status_code = 400
    default_message = "بيانات الخطة غير صحيحة."

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class PlannerNeedsInformationError(AppError):
    code = "planner_needs_information"
    status_code = 409
    default_message = "محتاج تفاصيل إضافية قبل ما أبني الجدول."


class PlannerProposalNotFoundError(AppError):
    code = "proposal_not_found"
    status_code = 404
    default_message = "لا يوجد اقتراح جدول مطابق لهذا المعرّف. اطلب اقتراحًا جديدًا."


class PlannerItemNotFoundError(AppError):
    """The id is not in this student's plan. A foreign id reads as missing."""

    code = "planner_item_not_found"
    status_code = 404
    default_message = "لم أجد هذه المهمة أو هذه الجلسة في جدولك."


class PlannerProposalExpiredError(AppError):
    code = "proposal_expired"
    status_code = 409
    default_message = (
        "هذا الاقتراح فيه جلسات بدأت بالفعل، فلم يُعتمد. اطلب اقتراحًا جديدًا من أوقاتك المتاحة الآن."
    )


class PlannerMoveRefusedError(AppError):
    """Moving a session was refused. The code is the engine's own reason
    (outside_availability, overlaps_session, after_deadline, after_exam,
    overlaps_exam), so a client can tell the cases apart."""

    code = "planner_move_refused"
    status_code = 409
    default_message = "مقدرتش أنقل الجلسة للوقت ده."

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class PlannerConflictError(AppError):
    code = "planner_conflict"
    status_code = 409
    default_message = "الخطة في حالة لا تسمح بهذه الخطوة الآن."


class StorageError(AppError):
    code = "storage_error"
    status_code = 500
    default_message = "تعذّر الوصول إلى مخزن البيانات. جرّب مرة أخرى."


class StorageUnavailableError(AppError):
    """The data directory exists but cannot be written.

    A full disk, a read-only folder, or a data directory owned by another
    account. The message says what to fix, because this is the first thing a new
    install hits and nothing else in the app can explain it.
    """

    code = "storage_unavailable"
    status_code = 500
    default_message = (
        "مجلد البيانات غير قابل للكتابة: التطبيق لا يستطيع الحفظ فيه. "
        "صحّح صلاحيات مجلد data أو حدّد مجلدًا آخر بمتغيّر TABSIT_DATA_DIR "
        "ثم أعد تشغيل التطبيق."
    )


class VisionUnavailableError(AppError):
    code = "vision_unavailable"
    status_code = 503
    default_message = (
        "تحويل الصور إلى نص يحتاج النموذج المرئي، وهو غير متاح الآن. "
        "حُفظ النص العادي من الملف وتُركت الصفحات المصوّرة كما هي."
    )


class ExternalSearchDisabledError(AppError):
    code = "external_search_disabled"
    status_code = 403
    default_message = (
        "البحث خارج موادك غير مفعّل. أضِف السطر TABSIT_EXTERNAL_SEARCH_ENABLED=true "
        "في ملف .env ثم أعد تشغيل الخادم."
    )


class ExternalSearchNotConfiguredError(AppError):
    code = "external_search_not_configured"
    status_code = 503
    default_message = (
        "البحث الخارجي يحتاج مفتاح خدمة بحث. أضِف BRAVE_API_KEY أو TAVILY_API_KEY "
        "في ملف .env ثم أعد تشغيل الخادم."
    )


class ExternalSearchError(AppError):
    code = "external_search_failed"
    status_code = 502
    default_message = "تعذّر إكمال البحث الخارجي الآن. جرّب مرة أخرى بعد قليل."
