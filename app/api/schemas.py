"""Request and response models. These are the shapes shown in /docs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.passwords import MAX_PASSWORD_LENGTH


class HealthResponse(BaseModel):
    status: str = Field(examples=["ok"])
    version: str
    llm_backend: str
    llm_configured: bool
    llm_model: str
    embedder: str
    #: {"enabled": bool, "provider": "brave"|"tavily", "configured": bool}
    external_search: dict[str, object] = Field(default_factory=dict)
    #: The per-file upload cap, so the page can refuse a file before sending it.
    max_upload_mb: int = 50


class SubjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, examples=["شبكات عصبية"])


class SubjectResponse(BaseModel):
    id: str
    name: str
    created_at: str
    material_count: int
    chunk_count: int


class MaterialResponse(BaseModel):
    id: str
    subject_id: str
    filename: str
    page_count: int
    char_count: int
    chunk_count: int
    created_at: str
    #: "pdf" or "image".
    kind: str = "pdf"
    #: Pages whose text came at least partly from the multimodal model.
    vision_pages: int = 0
    #: Pages where the model call failed; they kept their plain text.
    vision_failed: int = 0
    #: What a citation calls one unit of this file: page (pdf, image), slide
    #: (pptx), sheet (xlsx), table (csv) or file (md, txt, docx).
    page_kind: str = "page"


class BatchCreatedView(BaseModel):
    """One file from a batch that became a material."""

    filename: str
    material: MaterialResponse


class BatchSkippedView(BaseModel):
    """One file from a batch that did not, and why."""

    filename: str
    #: unsupported, unreadable, needs_model, empty or unsafe_path.
    reason: str
    #: The Arabic sentence the student reads for it, when there is one.
    detail: str | None = None


class BatchUploadResponse(BaseModel):
    created: list[BatchCreatedView] = Field(default_factory=list)
    skipped: list[BatchSkippedView] = Field(default_factory=list)


class UrlImportRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048, examples=["https://example.com/lecture-3"])


class AskRequest(BaseModel):
    subject_id: str = Field(min_length=1, examples=["0f1c9d2e..."])
    question: str = Field(min_length=1, max_length=2000, examples=["ما هو معدل التعلم المستخدم؟"])
    top_k: int | None = Field(default=None, ge=1, le=10)


class CitationResponse(BaseModel):
    material: str
    page: int
    chunk_id: str
    quote: str
    score: float
    #: ok, repaired or suspect. Anything but ok is worth saying next to the quote.
    text_quality: str = "ok"
    #: page, slide, sheet, table or file. ``page`` is a real number for the first
    #: three; for table and file the interface shows the file name alone.
    page_kind: str = "page"


class AnswerNotice(BaseModel):
    """What is wrong with an answer that is served anyway.

    The answer stays visible, because the student can open the page and check it.
    The code is stable for a client; the message is the sentence shown beside it.
    """

    code: str = Field(examples=["answer_unverified"])
    message: str
    #: The values that appear in the answer and in none of the pages it cites.
    numbers: list[str] = Field(default_factory=list)


class AskResponse(BaseModel):
    answer: str
    found: bool
    citations: list[CitationResponse]
    latency_ms: int
    llm_called: bool
    model: str | None
    #: False when a number in the answer is in none of the pages it cites.
    verified: bool = True
    notice: AnswerNotice | None = None
    #: Whether outside search is configured, so the button is only offered when it works.
    external_available: bool = False
    #: The subject the answer came from, so a screenshot of it says which one.
    subject_name: str = ""


class AskAllRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000, examples=["ما هو التطبيع؟"])


class AskAllAnswer(BaseModel):
    """One subject's answer to a question asked across every subject."""

    subject_id: str
    subject_name: str
    found: bool
    #: The answer, or this subject's refusal when the material does not hold it.
    answer: str
    citations: list[CitationResponse] = Field(default_factory=list)
    notice: AnswerNotice | None = None


class AskAllResponse(BaseModel):
    question: str
    #: One entry per subject searched, in the student's subject order.
    answers: list[AskAllAnswer] = Field(default_factory=list)
    #: False only when every subject refused.
    found_any: bool
    #: Offered only when nothing was found and outside search is configured.
    external_available: bool = False
    #: Subjects past the first 12, which were not searched.
    omitted_subjects: list[str] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    detail: str
    code: str


#: The 401 every protected route can answer. It is attached at router level, so
#: /docs shows it on every endpoint that needs a session instead of only on the
#: ones where someone remembered to add it.
UNAUTHORIZED_RESPONSE: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "لا توجد جلسة صالحة"}
}


class QuizGenerateRequest(BaseModel):
    count: int | None = Field(default=None, ge=1, examples=[5])
    material_id: str | None = Field(default=None, examples=[None])
    # Any of mcq, true_false, fill_blank, short_answer. Omit for the default mix.
    types: list[str] | None = Field(default=None, examples=[["mcq", "fill_blank", "short_answer"]])
    #: One part of a topic. Every question is written about it and carries it as
    #: its topic, so answering moves mastery for that part.
    focus: str | None = Field(default=None, max_length=200, examples=[None])


class QuizQuestionView(BaseModel):
    """A question as the student sees it: no answer, no explanation."""

    id: str
    ordinal: int
    type: str = Field(examples=["mcq"])
    question: str
    options: list[str]
    topic: str
    material: str
    page: int
    chunk_id: str
    language: str = Field(default="ar", examples=["ar"])
    page_kind: str = "page"


class QuizView(BaseModel):
    id: str
    subject_id: str
    created_at: str
    question_count: int
    answered_count: int
    questions: list[QuizQuestionView]


class QuizAnswerRequest(BaseModel):
    """One answer. Choice types send ``chosen_index``, text types send ``answer_text``."""

    question_id: str = Field(min_length=1, examples=["q1"])
    chosen_index: int | None = Field(default=None, ge=0, le=3, examples=[2])
    answer_text: str | None = Field(default=None, max_length=2000, examples=["معدل التعلم"])


class QuizScoreView(BaseModel):
    answered: int
    correct: int
    total: int


class MasteryDeltaView(BaseModel):
    topic: str
    previous: float
    current: float
    label: str


class QuizAnswerResponse(BaseModel):
    question_id: str
    kind: str = Field(default="mcq", examples=["fill_blank"])
    correct: bool
    # -1 for the text types, which have no option index.
    correct_index: int
    correct_answer: str = Field(default="", examples=["معدل التعلم"])
    justification: str | None = Field(default=None, examples=["الإجابة تتفق مع المقطع."])
    explanation: str
    quote: str
    material: str
    page: int
    chunk_id: str
    topic: str
    score: QuizScoreView
    mastery: MasteryDeltaView
    page_kind: str = "page"


class MasteryView(BaseModel):
    topic: str
    value: float
    label: str
    attempts: int
    correct: int
    updated_at: str


class ActivityView(BaseModel):
    id: str
    type: str
    text: str
    at: str
    subject: str | None = None
    action: str | None = None
    subject_id: str | None = None


class ActivityDetailView(ActivityView):
    """One history line opened: what it showed then.

    A question: ``answer``, ``found`` and ``citations`` [{material, page, quote,
    page_kind}] as they were shown; a question asked in every subject carries
    ``answers``, one per subject. A quiz: ``quiz_id``, ``quiz_exists``,
    ``question_count``, ``answered``, ``correct`` and ``topics``, read now.
    """

    detail: dict[str, Any] = Field(default_factory=dict)


class MasteryHistoryPoint(BaseModel):
    #: The day, in the student's own time zone.
    date: str
    answered: int
    correct: int
    accuracy: float


class MasteryHistoryResponse(BaseModel):
    subject_id: str
    #: Oldest day first; days with no answers are absent.
    points: list[MasteryHistoryPoint] = Field(default_factory=list)


class MasteryResetRequest(BaseModel):
    #: One topic, or null for every topic of the subject.
    topic: str | None = Field(default=None, max_length=200, examples=[None])


class ExternalAskRequest(BaseModel):
    """The same question, asked in the explicit outside-your-material mode."""

    subject_id: str = Field(min_length=1, examples=["0f1c9d2e..."])
    question: str = Field(min_length=1, max_length=2000, examples=["ما هي خوارزمية التراجع؟"])


class ExternalSource(BaseModel):
    """One web source. A link, never a page of the student's file."""

    title: str
    url: str


class ExternalAnswerResponse(BaseModel):
    """An answer from outside the material, and unmistakably labeled as such."""

    #: Always true: this shape never describes a grounded answer.
    outside_material: bool = True
    answer: str
    sources: list[ExternalSource] = Field(default_factory=list)
    #: True when the study gate refused to search at all.
    refused: bool = False
    #: not_study | no_results | empty_answer
    reason: str | None = None
    provider: str | None = None


# --- accounts ---------------------------------------------------------------

#: Deliberately permissive: an address is checked for shape, not for existence.
#: Requiring more than this rejects valid addresses, and a real check belongs in
#: a verification email, not in a regex.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class AgentMessage(BaseModel):
    """One earlier turn. Only the student's and the tutor's own words."""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class AgentChatRequest(BaseModel):
    subject_id: str = Field(min_length=1, max_length=64, examples=["3f9c1a2b"])
    message: str = Field(min_length=1, max_length=4000, examples=["اشرحلي الـ backpropagation"])
    history: list[AgentMessage] = Field(default_factory=list, max_length=20)
    #: A strategy the student asked for ("explain it another way"). Unknown ids
    #: are a 400. Omit it and the selector chooses, as before.
    strategy_id: str | None = Field(default=None, max_length=64, examples=[None])


class AgentSourceView(BaseModel):
    """One passage the answer is built on, with the span that was quoted."""

    source_id: str
    material: str
    page: int
    #: ok, repaired or suspect: what extraction made of this passage's page.
    text_quality: str = "ok"
    #: page, slide, sheet, table or file: how the interface names ``page``.
    page_kind: str = "page"
    #: Character range inside that page's text.
    start: int
    end: int
    quote: str


class StrategyStepView(BaseModel):
    """One strategy in the plan for this topic, and why it is there."""

    id: str
    name: str
    #: comprehension, retention, application, diagnosis or representation.
    family: str
    reason: str


class AgentPartView(BaseModel):
    """One part of the topic, and the strategy chosen to explain it."""

    title: str
    one_line: str = ""
    strategy_id: str
    strategy_name: str
    reason: str


class AgentAnswerView(BaseModel):
    answer: str
    sources: list[AgentSourceView] = Field(default_factory=list)
    #: The strategy that shaped the explanation, and the steps it consists of.
    strategy_id: str | None = None
    strategy_name: str | None = None
    #: Its family, in English and in the interface's own language.
    strategy_family: str | None = None
    strategy_family_label: str | None = None
    #: Why this plan was chosen, and the one to three strategies it consists of.
    strategy_reason: str = ""
    plan: list[StrategyStepView] = Field(default_factory=list)
    #: The shape the answer was asked for (prose, tree, flow, labels or a second
    #: representation), and whether it kept it.
    structure: str = "prose"
    structure_missing: bool = False
    #: Numbers in the answer that appear in none of the passages it was given.
    unsourced_numbers: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    language: str = "ar"
    #: The parts the topic breaks into, each with its own strategy. Empty when
    #: the answer named none.
    parts: list[AgentPartView] = Field(default_factory=list)
    #: What "explain it another way" would use next.
    alternative_strategy_id: str | None = None


class SignUpRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80, examples=["Hager"])
    email: str = Field(
        min_length=3, max_length=254, pattern=EMAIL_PATTERN, examples=["you@example.com"]
    )
    #: IANA zone the planner schedules in. Cairo is the default, not the rule.
    timezone: str = Field(
        default="Africa/Cairo", max_length=64, examples=["Africa/Cairo", "Europe/London"]
    )
    #: At least 8 characters. The length rule is enforced in the auth service so
    #: a short password is refused with its own Arabic sentence, not the generic
    #: "the request is invalid" message.
    password: str = Field(
        min_length=1,
        max_length=MAX_PASSWORD_LENGTH,
        examples=["lecture-notes-2026"],
        description="8 أحرف على الأقل.",
    )


class SignInRequest(BaseModel):
    email: str = Field(
        min_length=3, max_length=254, pattern=EMAIL_PATTERN, examples=["you@example.com"]
    )
    password: str = Field(
        min_length=1, max_length=MAX_PASSWORD_LENGTH, examples=["lecture-notes-2026"]
    )


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    #: At least 8 characters, checked with the same Arabic sentence sign-up uses.
    new_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class EmailChangeRequest(BaseModel):
    #: The password, because a stolen session alone must not move the account.
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)


class AccountDeleteRequest(BaseModel):
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    #: Typed by hand: «احذف حسابي».
    confirm: str = Field(max_length=100)


class SessionView(BaseModel):
    """The signed-in student, as the frontend greets them."""

    id: str
    name: str
    email: str
    #: When the account was created (ISO 8601, UTC).
    since: str


# --- students and the study planner -----------------------------------------
#
# The planner's own shapes. They mirror the state the engine works on, so a
# client never has to know which field belongs to a task and which to an exam.


class PlannerTaskView(BaseModel):
    id: str
    title: str
    task_type: str
    #: ISO datetime; a date-only value means the end of that day.
    deadline: str
    duration_minutes: int
    completed_minutes: int
    priority: str
    #: not_started, in_progress or completed.
    status: str
    notes: str = ""


class PlannerExamView(BaseModel):
    id: str
    title: str
    #: The fixed exam start. Preparation is scheduled before it, never across it.
    exam_at: str
    exam_duration_minutes: int
    preparation_minutes: int
    completed_preparation_minutes: int
    topics: list[str] = Field(default_factory=list)
    priority: str
    notes: str = ""


class PlannerSessionView(BaseModel):
    id: str
    item_id: str
    title: str
    #: task or exam_prep.
    kind: str
    start: str
    end: str
    date: str
    weekday: str
    start_time: str
    end_time: str
    duration_minutes: int
    #: planned, completed or missed.
    status: str
    priority: str
    topics: list[str] = Field(default_factory=list)
    #: Set when the student labeled an exam-preparation session.
    topic: str | None = None


class PlannerUnscheduledView(BaseModel):
    """Work the horizon could not hold. Shown honestly, never silently dropped."""

    item_id: str
    title: str
    remaining_minutes: int
    deadline: str
    priority: str


class PlannerTrimmedView(BaseModel):
    """Minutes left over after an item's sessions, too few for a session of
    their own (under the 15-minute minimum). The item counts as planned."""

    item_id: str
    title: str
    minutes: int
    #: The sentence the screen shows for it, with the noun agreeing with the count.
    message: str = ""


class PlannerWindowView(BaseModel):
    start: str
    end: str


class PlannerLosingItemView(BaseModel):
    id: str
    title: str
    remaining_minutes: int
    deadline: str


class PlannerWinningItemView(BaseModel):
    id: str
    title: str
    #: Minutes of its sessions inside the contested window.
    minutes: int
    #: The whole work it needed, and when it is due.
    remaining_minutes: int = 0
    deadline: str = ""


class PlannerConflictView(BaseModel):
    """Two items wanted the same hours; the first placed took them."""

    id: str = Field(examples=["c1"])
    window: PlannerWindowView
    losing_item: PlannerLosingItemView
    winning_items: list[PlannerWinningItemView] = Field(default_factory=list)
    #: priority, deadline, weak_topic or exam_fixed.
    reason: Literal["priority", "deadline", "weak_topic", "exam_fixed"]
    #: The reason as one sentence for the screen.
    message: str = ""


class PlannerDeferredView(BaseModel):
    """Left out of this proposal by the student's choice. The task is unchanged."""

    item_id: str
    title: str
    remaining_minutes: int


class PlannerProposalView(BaseModel):
    id: str
    created_at: str
    feasible: bool
    sessions: list[PlannerSessionView] = Field(default_factory=list)
    unscheduled: list[PlannerUnscheduledView] = Field(default_factory=list)
    trimmed: list[PlannerTrimmedView] = Field(default_factory=list)
    conflicts: list[PlannerConflictView] = Field(default_factory=list)
    deferred: list[PlannerDeferredView] = Field(default_factory=list)


class PlannerStateView(BaseModel):
    """Everything the planner holds for one student."""

    student_id: str
    tasks: list[PlannerTaskView] = Field(default_factory=list)
    exams: list[PlannerExamView] = Field(default_factory=list)
    #: weekday name -> [{start, end}] in HH:MM.
    availability: dict[str, list[dict[str, str]]] = Field(default_factory=dict)
    preferences: dict[str, int] = Field(default_factory=dict)
    approved_schedule: list[PlannerSessionView] = Field(default_factory=list)
    pending_proposal: PlannerProposalView | None = None


class PlannerProposalResponse(BaseModel):
    status: str = Field(default="proposal_pending_approval")
    proposal: PlannerProposalView


class PlannerScheduleResponse(BaseModel):
    proposal_id: str
    approved_at: str
    sessions: list[PlannerSessionView] = Field(default_factory=list)


class PlannerDecisionResponse(BaseModel):
    ok: bool = True
    message: str
    proposal_id: str | None = None


class PlannerProposeRequest(BaseModel):
    #: ISO date the plan may start on. Omitted means now.
    start_date: str | None = Field(default=None, examples=[None])
    horizon_days: int = Field(default=30, ge=1, le=120)


class PlannerApproveRequest(BaseModel):
    #: Omit to approve the one pending proposal.
    proposal_id: str | None = Field(default=None, examples=[None])


class PlannerResolveRequest(BaseModel):
    proposal_id: str = Field(min_length=1)
    conflict_id: str = Field(min_length=1, examples=["c1"])
    #: The item that keeps its time; the other side of the conflict is deferred.
    keep_item_id: str = Field(min_length=1)


class PlannerMoveRequest(BaseModel):
    session_id: str = Field(min_length=1)
    #: The new start, in the planner's own zone when no offset is given.
    start: str = Field(min_length=10, max_length=40, examples=["2026-12-11T19:00"])


class PlannerRejectRequest(BaseModel):
    proposal_id: str | None = Field(default=None, examples=[None])


class PlannerTaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200, examples=["واجب قواعد البيانات"])
    deadline: str = Field(examples=["2026-12-12"], description="ISO date or datetime")
    duration_minutes: int = Field(ge=1, le=100000, examples=[120])
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    task_type: str = Field(default="assignment", max_length=40)
    notes: str = Field(default="", max_length=2000)


class PlannerExamCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200, examples=["امتحان تعلم الآلة"])
    exam_at: str = Field(examples=["2026-12-17T18:00"], description="ISO date or datetime")
    preparation_minutes: int = Field(ge=0, le=100000, examples=[180])
    exam_duration_minutes: int = Field(default=60, ge=1, le=1440)
    topics: list[str] = Field(default_factory=list)
    priority: Literal["low", "medium", "high", "critical"] = "high"
    notes: str = Field(default="", max_length=2000)


class PlannerInterval(BaseModel):
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", examples=["18:00"])
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", examples=["22:00"])


class PlannerAvailabilityUpdate(BaseModel):
    """Weekday names in English, lowercase; intervals in 24-hour HH:MM."""

    weekly: dict[str, list[PlannerInterval]] = Field(
        examples=[{"monday": [{"start": "18:00", "end": "22:00"}]}]
    )


class PlannerPreferencesUpdate(BaseModel):
    session_minutes: int = Field(default=60, ge=15, le=180)
    break_minutes: int = Field(default=15, ge=0, le=60)
    max_daily_minutes: int = Field(default=240, ge=30, le=720)


class PlannerAvailabilityResponse(BaseModel):
    availability: dict[str, list[dict[str, str]]] = Field(default_factory=dict)


class PlannerPreferencesResponse(BaseModel):
    preferences: dict[str, int] = Field(default_factory=dict)


class PlannerCompleteRequest(BaseModel):
    """A task id or a scheduled session id; the planner accepts either."""

    item_id: str = Field(min_length=1)
    #: Omit to mark the whole task or session done.
    completed_minutes: int | None = Field(default=None, ge=1)


class PlannerCompleteResponse(BaseModel):
    ok: bool = True
    message: str
    session: PlannerSessionView | None = None
    task: PlannerTaskView | None = None


# --- the settings screen ----------------------------------------------------


class AccountView(BaseModel):
    """The read-only identity block: who is signed in."""

    name: str
    email: str


class AppSettingsView(BaseModel):
    """Everything the Settings screen shows, and nothing else."""

    #: 'light' or 'dark'. The page applies it to every screen.
    appearance: Literal["light", "dark"]
    #: The read-images mode in force for this student's next upload.
    read_images: Literal["off", "auto", "always"]
    account: AccountView
    #: Whether a model key is configured. The key itself is never sent.
    model_key_configured: bool
    #: The folder the service is storing data in, for a bug report.
    data_dir: str


class SettingsUpdate(BaseModel):
    """The two choices the screen can change; the rest is reported only."""

    appearance: Literal["light", "dark"] | None = None
    read_images: Literal["off", "auto", "always"] | None = None


class DeleteDataRequest(BaseModel):
    """The typed confirmation that guards deleting everything the student made."""

    confirm: str
