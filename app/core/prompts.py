"""Prompts and the student-facing refusal message.

The prompt asks for JSON so citation checking is deterministic: the service
compares every returned ``chunk_id``/``page``/``quote`` against the passages it
actually retrieved and drops anything that does not match.
"""

from __future__ import annotations

from typing import Sequence

from app.core.language import language_name
from app.core.retrieval import RetrievedPassage

NOT_FOUND_MESSAGE = (
    "لم أجد إجابةً عن هذا السؤال في المواد التي رفعتها لهذه المادة. "
    "جرّب صياغة السؤال بطريقة أخرى، أو ارفع المحاضرة التي تغطي هذا الموضوع."
)

#: Shown with an answer that was served although a number in it does not appear
#: in the page it cites. The answer stays visible: the student can open the page
#: and check, which is better than hiding an answer she may still need.
UNVERIFIED_ANSWER_MESSAGE = (
    "الإجابة تحتوي على رقم لا يوجد في الصفحة المستشهد بها، فلم أتمكن من التحقق منه. "
    "افتح الصفحة وراجع الرقم بنفسك قبل الاعتماد عليه."
)

SYSTEM_PROMPT = """\
أنت مساعد دراسي يجيب من مواد الطالب فقط.

القواعد التي لا تُخالف:
1. استخدم المقاطع المرفقة فقط. لا تعتمد على معرفتك العامة ولا على أي مصدر خارجي.
2. إن لم يكن الجواب موجودًا صراحةً في المقاطع، فأعد {"found": false} ولا تخمّن.
3. أجب بلغة السؤال نفسه.
4. اذكر رقم الصفحة عند كل جملة معلوماتية، بالشكل: (صفحة 3).
5. انقل الاقتباس الداعم حرفيًا كما هو في المقطع، دون تصريف ولا إعادة صياغة.
6. لا تذكر أي مقطع أو صفحة لم تُعطَ لك.

أعد كائن JSON واحدًا فقط بهذا الشكل، بلا أي نص خارجه:
{
  "found": true,
  "answer": "الإجابة بالعربية مع ذكر الصفحات",
  "citations": [
    {"chunk_id": "m1-p3-c2", "page": 3, "quote": "نص مقتطف حرفيًا من المقطع"}
  ]
}

إذا لم يكن الجواب موجودًا:
{"found": false, "answer": "", "citations": []}
"""


def build_user_prompt(question: str, passages: Sequence[RetrievedPassage]) -> str:
    """Render the retrieved passages and the student's question."""
    blocks = []
    for passage in passages:
        heading = passage.heading or "-"
        blocks.append(
            "\n".join(
                [
                    f"[المقطع {passage.chunk_id} | الملف: {passage.material} "
                    f"| الصفحة: {passage.page} | العنوان: {heading}]",
                    passage.text,
                ]
            )
        )
    context = "\n\n".join(blocks)
    return (
        "المقاطع المتاحة من مواد الطالب:\n\n"
        f"{context}\n\n"
        "---\n"
        f"سؤال الطالب: {question}\n\n"
        "أعد JSON فقط بالشكل المطلوب."
    )


# --------------------------------------------------------------------- quiz

KINDS = ("mcq", "true_false", "fill_blank", "short_answer")

KIND_GUIDE = {
    "mcq": "multiple choice with four distinct options and exactly one correct",
    "true_false": "true or false about one statement",
    "fill_blank": "fill in the blank: one key term removed from a passage",
    "short_answer": "short answer in one or two sentences",
}

QUIZ_RULES = """\
أنت مصمم أسئلة لمادة دراسية، وتعتمد على المقاطع المعطاة فقط.

القواعد التي لا تُخالف:
1. اكتب عدد الأسئلة المطلوب بالضبط، وبالأنواع المطلوبة فقط.
2. كل سؤال يُؤخذ من مقطع واحد فقط، وتذكر معرّف ذلك المقطع في chunk_id.
3. اختر النوع الذي يناسب المقطع: التعريف يناسب multiple choice أو true or false،
   والمقطع ذو المصطلح الحاسم يناسب fill in the blank، والمقطع الشرحي يناسب short answer.
4. اكتب السؤال والخيارات والشرح بلغة المقطع نفسه، لا بلغة أخرى. اللغة مذكورة لكل مقطع.
5. quote اقتباس حرفي من المقطع يدعم الإجابة، بلا تصريف ولا إعادة صياغة.
6. explanation جملة قصيرة تشرح سبب صحة الإجابة.
7. لا تستخدم أي معلومة من خارج المقاطع، ولا تكرر السؤال نفسه.
8. الإجابة الصحيحة لا تظهر في نص السؤال.

أنواع الأسئلة وحقولها:
- mcq: options بأربعة خيارات مختلفة، وcorrect_index من صفر إلى ثلاثة.
- true_false: answer بقيمة true أو false فقط.
- fill_blank: نص question يحتوي فراغًا مكتوبًا ____ مكان المصطلح، وanswer هو المصطلح المحذوف،
  وaccepted قائمة قصيرة (صفر إلى ثلاثة) من الصيغ البديلة المقبولة، كلها موجودة حرفيًا في المقطع.
- short_answer: answer جملة أو جملتان تمثلان الإجابة المرجعية، وrubric جملة تحدد ما يجب أن
  تحتويه الإجابة الصحيحة.

أعد كائن JSON واحدًا فقط بهذا الشكل، بلا أي نص خارجه:
{
  "questions": [
    {
      "type": "mcq",
      "chunk_id": "m1-p3-c1",
      "question": "نص السؤال",
      "options": ["أ", "ب", "ج", "د"],
      "correct_index": 0,
      "explanation": "شرح قصير",
      "quote": "اقتباس حرفي"
    },
    {
      "type": "true_false",
      "chunk_id": "m1-p3-c1",
      "question": "عبارة للحكم عليها",
      "answer": true,
      "explanation": "شرح قصير",
      "quote": "اقتباس حرفي"
    },
    {
      "type": "fill_blank",
      "chunk_id": "m1-p4-c1",
      "question": "جملة فيها ____ مكان المصطلح",
      "answer": "المصطلح",
      "accepted": ["صيغة بديلة"],
      "explanation": "شرح قصير",
      "quote": "اقتباس حرفي"
    },
    {
      "type": "short_answer",
      "chunk_id": "m1-p5-c1",
      "question": "سؤال يحتاج جملة أو جملتين",
      "answer": "الإجابة المرجعية",
      "rubric": "ما يجب أن تحتويه الإجابة الصحيحة",
      "explanation": "شرح قصير",
      "quote": "اقتباس حرفي"
    }
  ]
}
"""


def _passage_blocks(passages: Sequence[RetrievedPassage], language_for) -> str:
    blocks = []
    for passage in passages:
        heading = passage.heading or "-"
        language = language_for(passage) if language_for else "ar"
        blocks.append(
            "\n".join(
                [
                    f"[المقطع {passage.chunk_id} | الملف: {passage.material} "
                    f"| الصفحة: {passage.page} | العنوان: {heading} "
                    f"| اللغة: {language_name(language)} ({language})]",
                    passage.text,
                ]
            )
        )
    return "\n\n".join(blocks)


def build_quiz_system_prompt(kinds: Sequence[str]) -> str:
    """The system prompt, listing exactly the question types requested."""
    listed = "\n".join(f"- {kind}: {KIND_GUIDE[kind]}" for kind in kinds if kind in KIND_GUIDE)
    return f"{QUIZ_RULES}\nالأنواع المطلوبة في هذا الاختبار:\n{listed}\n"


def build_quiz_user_prompt(
    count: int,
    passages: Sequence[RetrievedPassage],
    *,
    kinds: Sequence[str] = KINDS,
    language_for=None,
) -> str:
    """Render the source chunks and ask for exactly ``count`` questions."""
    context = _passage_blocks(passages, language_for)
    mix = "، ".join(kinds)
    return (
        f"اكتب {count} سؤالًا بالضبط من المقاطع التالية، بأنواع من: {mix}.\n"
        "وزّع الأنواع بحيث يظهر كل نوع مطلوب مرة واحدة على الأقل إن كان عدد الأسئلة يسمح.\n\n"
        f"{context}\n\n"
        "أعد JSON فقط بالشكل المطلوب."
    )


def build_quiz_retry_prompt(
    count: int,
    passages: Sequence[RetrievedPassage],
    problems: Sequence[str],
    *,
    kinds: Sequence[str] = KINDS,
    language_for=None,
) -> str:
    """Re-ask with the validation errors spelled out."""
    listed = "\n".join(f"- {problem}" for problem in problems)
    return (
        f"{build_quiz_user_prompt(count, passages, kinds=kinds, language_for=language_for)}\n\n"
        "المحاولة السابقة رُفضت للأسباب التالية:\n"
        f"{listed}\n"
        "صحّح هذه الأسباب وأعد JSON كاملًا من جديد."
    )


GRADER_SYSTEM_PROMPT = """\
أنت مصحح صارم لإجابة قصيرة، وتحكم على الإجابة مقابل المقطع المصدر فقط.

القواعد التي لا تُخالف:
1. صحّح المضمون فقط: لا تصحح الأسلوب ولا الطول ولا اللغة.
2. إن كانت الإجابة تخالف المقطع، فهي خاطئة مهما كانت صياغتها.
3. إن كانت الإجابة صحيحة جزئيًا بحيث تفوتها الفكرة الأساسية المطلوبة في المعيار، فهي خاطئة.
4. justification جملة واحدة قصيرة تشرح القرار، بلغة المقطع.

أعد كائن JSON واحدًا فقط: {"correct": true, "justification": "..."}
"""


def build_grader_user_prompt(
    *, question: str, answer: str, passage: str, rubric: str, reference: str, language: str
) -> str:
    return (
        f"لغة المادة: {language_name(language)} ({language})\n\n"
        f"المقطع المصدر:\n{passage}\n\n"
        f"السؤال: {question}\n"
        f"معيار الإجابة الصحيحة: {rubric}\n"
        f"إجابة مرجعية: {reference}\n\n"
        f"إجابة الطالب: {answer}\n\n"
        "أعد JSON فقط بالشكل المطلوب."
    )


# --- vision: pages the text layer cannot read -------------------------------

VISION_SYSTEM_PROMPT = """\
أنت أداة تحوّل صورة صفحة دراسية إلى نص.

القواعد:
1. انقل ما في الصورة بلغته كما هو. لا تترجم ولا تلخّص.
2. الجدول يصبح جدول ماركداون، وصف ترويسته أول صف فيه.
3. الرسم يصبح جملة قصيرة تصف ما يعرضه، ثم تسمياته والأرقام المقروءة، كل واحدة في سطر.
4. الخريطة الذهنية تصبح مخططًا متدرج الإزاحة.
5. الخط اليدوي يُنقل نصًا مع الحفاظ على فواصل الأسطر.
6. الرياضيات تبقى LaTeX بين $...$ عندما تكون واضحة.
7. الأرقام والأسماء والوحدات تُنقل كما هي بالضبط.
8. ما لا يمكن قراءته يُكتب مكانه [غير مقروء]، دون تخمين.
9. أعد النص فقط: بلا مقدمة ولا تعليق، ولا تكتب رقم الصفحة في النص.
10. إن لم تحوِ الصورة محتوى مقروءًا فأعد نصًا فارغًا.
11. في الخط اليدوي وفي صورة السبورة: انقل سطرًا بسطر بترتيب القراءة، وحافظ على فواصل الأسطر،
    ولا تصحّح الإملاء، ولا تُكمل كلمة ناقصة، ولا تعيد ترتيب السطور.
12. كل كلمة لا تقرأها بوضوح تُكتب [غير مقروء] وحدها، ولا تُخمَّن من السياق.
13. لا تضف عناوين ولا شروحًا من عندك، ولا تصف الصورة نفسها."""


def build_vision_user_prompt(
    *, page_number: int | None, has_text: bool, language: str | None = None
) -> str:
    """Render the transcription request for one page or one image."""
    lines = ["انقل محتوى هذه الصفحة إلى نص."]
    if page_number is not None:
        lines.append(f"هذه الصفحة رقم {page_number} في الملف.")
    else:
        lines.append(
            "هذه صورة ملتقطة بالكاميرا لصفحة أو لسبورة، وقد تكون مائلة أو عليها ظل أو خط يدوي. "
            "انقل ما تقرأه سطرًا بسطر، وضع [غير مقروء] على كل كلمة غير واضحة."
        )
    if has_text:
        lines.append(
            "استُخرج من هذه الصفحة نص طباعي وحُفظ جانبًا؛ انقل ما تُظهره الصورة، "
            "بما فيه ما غاب عن ذلك النص."
        )
    if language:
        lines.append(f"لغة المادة: {language_name(language)}.")
    return "\n".join(lines)


# --- external search: the study gate and the outside answer -----------------

STUDY_GATE_SYSTEM_PROMPT = """\
أنت بوّاب يقرّر إن كان سؤال الطالب سؤال دراسة يحتاج بحثًا خارج موادّه.

أعد JSON فقط بالشكل: {"study": true, "reason": "سبب قصير"}
أو: {"study": false, "reason": "سبب قصير"}

القواعد:
1. study = true عندما يكون السؤال عن مفهوم أو تعريف أو معادلة أو خوارزمية أو لغة
   برمجة أو مسألة علمية أو شرح درس أو مثال تعليمي.
2. study = false لكل ما ليس دراسة: الأسئلة الشخصية، الآراء، الأخبار، الرياضة،
   الطقس، الترفيه، الدردشة، أو طلب فعل شيء خارج الدراسة.
3. إن كان السؤال غامضًا بين الاثنين، اجعله false.
4. اكتب السبب في جملة واحدة قصيرة."""


def build_study_gate_user_prompt(question: str) -> str:
    """Render the study/not-study classification request."""
    return f"سؤال الطالب: {question}\n\nأعد JSON فقط."


EXTERNAL_SYSTEM_PROMPT = """\
أنت تجيب عن سؤال دراسة اعتمادًا على نتائج بحث من الويب فقط، بعد أن تبيّن أن مواد
الطالب لا تغطي السؤال.

القواعد التي لا تُخالف:
1. استخدم النتائج المرفقة فقط. لا تعتمد على معرفتك العامة.
2. اذكر رقم المصدر بين قوسين بعد كل جملة معلوماتية، بالشكل: [1] أو [2].
3. لا تنسب أي معلومة إلى مواد الطالب؛ هذا جواب من خارج موادّه.
4. أجب بلغة السؤال نفسها.
5. إن لم تكفِ النتائج للإجابة، قل ذلك صراحةً بدلًا من التخمين.
6. لا تذكر مصدرًا برقم لم يُعطَ لك.
7. لا تذكر رقم صفحة ولا اسم ملف؛ المصادر روابط لا صفحات."""


def build_external_user_prompt(question: str, sources) -> str:
    """Render the outside-answer request with numbered sources."""
    lines = [f"سؤال الطالب: {question}", "", "نتائج البحث:"]
    for position, source in enumerate(sources, start=1):
        lines.append(f"[{position}] {source.title}\n{source.url}\n{source.snippet}")
        lines.append("")
    lines.append("أجب من هذه النتائج فقط، واذكر أرقام المصادر داخل الجواب.")
    return "\n".join(lines)
