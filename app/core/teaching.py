"""The teaching-strategy catalog.

Twenty-one explanation strategies, grouped into five families, each with the
steps it actually consists of. The catalog is data, not behavior: a plan of
one to three strategies is chosen for one topic, their procedures are handed to
the answer prompt, and the explanation follows those steps. Nothing here decides
anything on its own.

A family is what a strategy is *for*:

* **comprehension** - build the idea in the student's head;
* **retention** - make it stay and make the gaps visible;
* **application** - turn it into something the student can do;
* **diagnosis** - find and correct what is already wrong;
* **representation** - give the idea a shape (a tree, a flow, a labeled
  structure, a second representation) instead of a paragraph.

Every strategy here is text-only: this build writes text, and the representation
family writes text *structures* (an indented tree, a numbered flow with its
branches, a labeled component list, a table), which the interface renders as
such. No strategy produces an image.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TeachingFamily:
    """What one group of strategies is for."""

    id: str
    label: str
    label_ar: str
    purpose: str


@dataclass(frozen=True)
class TeachingStrategy:
    """One strategy: what it is for, and the steps it consists of."""

    id: str
    name: str
    family: str
    purpose: str
    best_for: tuple[str, ...]
    procedure: tuple[str, ...]
    #: The shape the answer must take: ``prose``, ``tree``, ``flow``, ``labels``
    #: or ``second_representation``.
    structure: str = "prose"


FAMILIES: tuple[TeachingFamily, ...] = (
    TeachingFamily(
        "comprehension",
        "Comprehension",
        "الفهم",
        "Build the idea from plain language up to the source's own level.",
    ),
    TeachingFamily(
        "retention",
        "Retention",
        "التثبيت",
        "Make the idea stay, and make the gaps in it visible.",
    ),
    TeachingFamily(
        "application",
        "Application",
        "التطبيق",
        "Turn the idea into something the student can do with it.",
    ),
    TeachingFamily(
        "diagnosis",
        "Diagnosis",
        "التشخيص",
        "Find the wrong model the student already holds, and correct it.",
    ),
    TeachingFamily(
        "representation",
        "Representation",
        "التمثيل",
        "Give the idea a structure: a tree, a flow, labeled parts, or a second form.",
    ),
)


STRATEGIES: tuple[TeachingStrategy, ...] = (
    TeachingStrategy(
        "simplification",
        "Plain-language simplification",
        "comprehension",
        "Reduce language and prerequisite load.",
        ("beginner", "dense_theory"),
        (
            "Define the idea in plain language",
            "Introduce essential terms",
            "Add one concrete example",
        ),
    ),
    TeachingStrategy(
        "feynman",
        "Feynman technique",
        "comprehension",
        "Expose gaps by rebuilding the idea simply.",
        ("conceptual", "deep_understanding"),
        (
            "Explain simply",
            "Identify what remains unclear",
            "Re-explain the gap with a simpler model",
        ),
    ),
    TeachingStrategy(
        "chunking",
        "Chunking and decomposition",
        "comprehension",
        "Break a complex topic into manageable parts.",
        ("complex", "multi_step"),
        ("Split into meaningful subtopics", "Explain each part", "Connect the parts"),
    ),
    TeachingStrategy(
        "progressive",
        "Progressive explanation",
        "comprehension",
        "Move from foundational intuition to academic detail.",
        ("mixed_ability", "advanced"),
        (
            "Start with intuition",
            "Add formal terminology",
            "Reach the source's full level of detail",
        ),
    ),
    TeachingStrategy(
        "analogy",
        "Analogy-based explanation",
        "comprehension",
        "Map an unfamiliar idea to a familiar system.",
        ("abstract", "conceptual"),
        (
            "Choose a structurally accurate analogy",
            "Map each element",
            "State where the analogy stops working",
        ),
    ),
    TeachingStrategy(
        "storytelling",
        "Storytelling",
        "comprehension",
        "Present concepts as a coherent narrative.",
        ("historical", "sequential", "abstract"),
        ("Set context", "Introduce the challenge", "Explain events and outcome"),
    ),
    TeachingStrategy(
        "example_first",
        "Example-first explanation",
        "comprehension",
        "Start concrete, then derive the general rule.",
        ("abstract", "beginner"),
        ("Show a representative example", "Analyze its pattern", "Derive the general principle"),
    ),
    TeachingStrategy(
        "comparative",
        "Comparative explanation",
        "comprehension",
        "Clarify a concept by contrasting related ideas.",
        ("classification", "similar_concepts"),
        ("Define both concepts", "Compare on meaningful dimensions", "Explain when each applies"),
    ),
    TeachingStrategy(
        "active_recall",
        "Active recall",
        "retention",
        "Strengthen retrieval and reveal knowledge gaps.",
        ("retention", "revision"),
        ("Ask a closed-book question", "Wait for an attempt", "Give targeted feedback"),
    ),
    TeachingStrategy(
        "teach_back",
        "Teach-back",
        "retention",
        "Check whether the student can explain the idea.",
        ("mastery_check", "conceptual"),
        (
            "Ask for an explanation in the student's words",
            "Find omissions or misconceptions",
            "Give corrective feedback",
        ),
    ),
    TeachingStrategy(
        "real_world",
        "Real-world application",
        "application",
        "Connect theory to practical use.",
        ("applied", "professional"),
        (
            "State a real use case",
            "Map theory to the use case",
            "Explain the practical consequence",
        ),
    ),
    TeachingStrategy(
        "case_based",
        "Case-based explanation",
        "application",
        "Teach through a realiztic case.",
        ("applied", "decision_making"),
        ("Present a case", "Identify relevant concepts", "Analyze the case"),
    ),
    TeachingStrategy(
        "worked_examples",
        "Worked examples",
        "application",
        "Model a solution with explicit reasoning.",
        ("math", "programming", "technical"),
        ("Show the problem", "Explain each step and why", "Verify the result"),
    ),
    TeachingStrategy(
        "problem_based",
        "Problem-based learning",
        "application",
        "Use a problem to motivate and apply knowledge.",
        ("applied", "analytical"),
        (
            "Introduce a meaningful problem",
            "Identify required concepts",
            "Guide solution and reflection",
        ),
    ),
    TeachingStrategy(
        "guided_discovery",
        "Guided discovery",
        "application",
        "Let the student infer a rule from evidence.",
        ("problem_solving", "inquiry"),
        ("Present evidence or clues", "Ask the student to infer", "Confirm and formalize the rule"),
    ),
    TeachingStrategy(
        "socratic",
        "Socratic questioning",
        "diagnosis",
        "Build understanding through guided questions.",
        ("critical_thinking", "conceptual"),
        (
            "Ask a diagnostic question",
            "Use follow-up questions",
            "Summarize the discovered principle",
        ),
    ),
    TeachingStrategy(
        "misconception",
        "Misconception-based teaching",
        "diagnosis",
        "Correct a specific incorrect mental model.",
        ("known_misconception", "diagnostic"),
        ("State the common misconception", "Show why it fails", "Build the correct model"),
    ),
    TeachingStrategy(
        "concept_map",
        "Concept mapping",
        "representation",
        "Make relationships between ideas explicit.",
        ("interconnected", "large_topic"),
        ("Identify key concepts", "Connect relationships", "Explain the resulting structure"),
        structure="tree",
    ),
    TeachingStrategy(
        "flowchart",
        "Flowchart explanation",
        "representation",
        "Represent a process as ordered steps and decisions.",
        ("procedural", "algorithmic"),
        ("Identify start and end", "Lay out steps and branches", "Walk through an example"),
        structure="flow",
    ),
    TeachingStrategy(
        "diagram",
        "Diagram-based explanation",
        "representation",
        "Explain structure and spatial relationships in words and labels.",
        ("structural", "anatomy", "engineering"),
        ("Identify components", "Label relationships", "Explain how the structure works"),
        structure="labels",
    ),
    TeachingStrategy(
        "multi_representation",
        "Multi-representation",
        "representation",
        "Explain using complementary text, tables, equations, or diagrams.",
        ("math", "scientific", "abstract"),
        (
            "Give a verbal explanation",
            "Add a second representation",
            "Connect both representations",
        ),
        structure="second_representation",
    ),
)


@dataclass(frozen=True)
class StrategyStep:
    """One step of a plan: a strategy and the reason it is there."""

    strategy: TeachingStrategy
    reason: str


@dataclass(frozen=True)
class StrategyPlan:
    """One to three strategies for one topic, primary first."""

    steps: tuple[StrategyStep, ...]

    @property
    def primary(self) -> TeachingStrategy:
        return self.steps[0].strategy

    @property
    def reason(self) -> str:
        return self.steps[0].reason

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(step.strategy.id for step in self.steps)

    def as_records(self) -> list[dict[str, str]]:
        """The shape the model, the API and the interface all read."""
        return [
            {
                "id": step.strategy.id,
                "name": step.strategy.name,
                "family": step.strategy.family,
                "reason": step.reason,
            }
            for step in self.steps
        ]


#: What to add after a primary strategy, and why. One follow-up at most, so a
#: topic gets a short sequence rather than a lesson plan.
_FOLLOW_UPS: dict[str, tuple[str, str]] = {
    "comprehension": ("active_recall", "Then check it landed: one closed-book question."),
    "retention": ("teach_back", "Then have the student explain it back in their own words."),
    "application": ("worked_examples", "Then walk one worked example through the same idea."),
    "diagnosis": ("misconception", "Then replace the wrong model with the right one."),
    "representation": ("active_recall", "Then recall the structure without looking at it."),
}


def get_strategy(strategy_id: str) -> TeachingStrategy:
    """One strategy by id, or a ``KeyError`` naming the id that was not found."""
    for strategy in STRATEGIES:
        if strategy.id == strategy_id:
            return strategy
    raise KeyError(f"Unknown teaching strategy: {strategy_id}")


def get_family(family_id: str) -> TeachingFamily:
    """One family by id, or a ``KeyError`` naming the id that was not found."""
    for family in FAMILIES:
        if family.id == family_id:
            return family
    raise KeyError(f"Unknown teaching family: {family_id}")


def strategies_in(family_id: str) -> tuple[TeachingStrategy, ...]:
    """The strategies of one family, in catalog order."""
    return tuple(strategy for strategy in STRATEGIES if strategy.family == family_id)


def primary_strategy(
    *,
    topic_type: str = "unknown",
    difficulty: str = "unknown",
    misconceptions: bool = False,
    performance: dict[str, dict[str, float]] | None = None,
) -> tuple[TeachingStrategy, str]:
    """Pick the first strategy for one topic, and say why.

    Measured evidence comes first: a strategy that has actually worked for this
    student is worth more than a heuristic about topic types. When there is no
    evidence yet, the topic's shape decides, and the reason names the rule.
    """
    kind = (topic_type or "unknown").strip().lower()
    level = (difficulty or "unknown").strip().lower()

    scored = [
        (bucket.get("accuracy", 0.0), strategy_id)
        for strategy_id, bucket in (performance or {}).items()
        if bucket.get("attempts", 0) >= 2
    ]
    if scored:
        scored.sort(reverse=True)
        accuracy, strategy_id = scored[0]
        try:
            return (
                get_strategy(strategy_id),
                f"Measured: this student answered {accuracy:.0%} correctly after "
                f"{strategy_id} explanations.",
            )
        except KeyError:  # a strategy that no longer exists in the catalog
            pass

    if misconceptions:
        return get_strategy("misconception"), "The student's answers show a wrong model to correct."
    if kind in {"math", "programming", "technical"}:
        return get_strategy("worked_examples"), f"{kind} topic: worked steps first."
    if kind in {"complex", "multi_step"}:
        return get_strategy("chunking"), "The topic has several parts; split it."
    if kind in {"abstract", "conceptual"}:
        return get_strategy("analogy"), "An abstract idea needs something familiar to map onto."
    if kind in {"procedural", "algorithmic"}:
        return get_strategy("flowchart"), "A process reads best as ordered steps."
    if kind in {"classification", "similar_concepts"}:
        return get_strategy(
            "comparative"
        ), "Two similar ideas are easiest to separate side by side."
    if kind in {"applied", "professional"}:
        return get_strategy("real_world"), "An applied topic needs a use case."
    if kind in {"revision", "retention"}:
        return get_strategy("active_recall"), "Revision needs retrieval, not re-reading."
    if level == "beginner":
        return get_strategy("simplification"), "Start from plain language at this level."
    return get_strategy("progressive"), "No stronger signal yet: intuition, then detail."


#: Words that name the shape of a topic, so a plan can be chosen without a model
#: round trip. Checked in this order, and the first match wins.
_TOPIC_SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "procedural",
        (
            "خطوات",
            "خطوة",
            "مراحل",
            "steps",
            "step by step",
            "algorithm",
            "procedure",
            "process",
            "pipeline",
            "workflow",
        ),
    ),
    (
        "math",
        (
            "معادلة",
            "اشتقاق",
            "مشتقة",
            "تدرج",
            "الأوزان",
            "gradient",
            "derivative",
            "equation",
            "integral",
            "matrix",
            "احتمال",
        ),
    ),
    ("classification", ("الفرق بين", "الفرق", "difference between", "vs.")),
    ("complex", ("طبقات", "مكونات", "أجزاء", "components", "layers")),
    ("applied", ("تطبيق", "في الواقع", "use case", "real world", "practical")),
    ("revision", ("مراجعة", "revision", "revise", "امتحان")),
    ("abstract", ("ليه", "مفهوم", "فكرة", "المعنى", "why", "concept", "intuition")),
)


def classify_topic(text: str) -> str:
    """The shape of a topic, read from the student's own words.

    A heuristic, not a measurement. It exists so the plan can be chosen without
    a model round trip, and measured performance still outranks it in
    :func:`primary_strategy`. A message that names no shape stays ``unknown``,
    which is a real answer rather than a guess.
    """
    lowered = (text or "").casefold()
    for topic_type, signals in _TOPIC_SIGNALS:
        if any(signal in lowered for signal in signals):
            return topic_type
    return "unknown"


def plan_strategies(
    *,
    topic_type: str = "unknown",
    difficulty: str = "unknown",
    misconceptions: bool = False,
    performance: dict[str, dict[str, float]] | None = None,
    has_table: bool = False,
    has_figure: bool = False,
    max_steps: int = 3,
) -> StrategyPlan:
    """A short sequence of strategies for one topic, with the reason for each.

    The primary strategy keeps the measured-evidence rule. A source passage that
    is a table or a figure adds multi-representation, because a second
    representation can then be drawn from the source itself. The primary's family
    decides one follow-up. Never more than ``max_steps``, never the same strategy
    twice.
    """
    primary, reason = primary_strategy(
        topic_type=topic_type,
        difficulty=difficulty,
        misconceptions=misconceptions,
        performance=performance,
    )
    steps: list[StrategyStep] = [StrategyStep(primary, reason)]
    limit = max(1, max_steps)

    if (has_table or has_figure) and primary.id != "multi_representation" and len(steps) < limit:
        source = "a table" if has_table else "a figure"
        steps.append(
            StrategyStep(
                get_strategy("multi_representation"),
                f"The passage is {source}, so a second representation can be drawn from the source.",
            )
        )

    follow_up = _FOLLOW_UPS.get(primary.family)
    if follow_up is not None and len(steps) < limit:
        follow_up_id, follow_up_reason = follow_up
        if all(step.strategy.id != follow_up_id for step in steps):
            steps.append(StrategyStep(get_strategy(follow_up_id), follow_up_reason))

    return StrategyPlan(tuple(steps[:limit]))


def next_strategy(strategy_id: str) -> TeachingStrategy:
    """The strategy a "explain it another way" request moves to.

    The next one in the same family, in catalog order; after a family's last
    strategy, the first of the next family; after the last family, the first.
    """
    current = get_strategy(strategy_id)
    family = strategies_in(current.family)
    position = family.index(current)
    if position + 1 < len(family):
        return family[position + 1]
    family_ids = [item.id for item in FAMILIES]
    following = family_ids[(family_ids.index(current.family) + 1) % len(family_ids)]
    return strategies_in(following)[0]


def requested_plan(strategy_id: str) -> StrategyPlan:
    """A one-step plan for a strategy the student asked for, saying so.

    The reason never claims the selector chose it: it reads "بطلب منك: <name>".
    """
    strategy = get_strategy(strategy_id)
    return StrategyPlan((StrategyStep(strategy, f"بطلب منك: {strategy.name}"),))


def prefixed_plan(plan: StrategyPlan, prefix: str) -> StrategyPlan:
    """The same plan with every reason prefixed, e.g. for the offline path."""
    return StrategyPlan(
        tuple(StrategyStep(step.strategy, f"{prefix}{step.reason}") for step in plan.steps)
    )


def guidance_prompt(plan: StrategyPlan, *, shape: str) -> str:
    """What the answer call is told about the plan, and how far it may deviate.

    The shape comes from the student's words, not from the material, so it is
    handed over as a starting point the model may correct rather than a verdict.
    """
    primary = plan.primary
    family = get_family(primary.family)
    return (
        "How this question looked before the material was read: "
        f"{shape}. The teaching strategy chosen for it: {primary.name} ({primary.id}), "
        f"from the {family.label} family. Treat both as a starting point, not a verdict: "
        "if the passages show the question is really about something else, say so in one "
        "short line and explain what the material actually covers, keeping the required "
        "answer shape and the citation rule."
    )


def procedure_prompt(strategy: TeachingStrategy) -> str:
    """The instruction block that makes the strategy execute, not decorate.

    This text goes into the system prompt of the answer call, so the model
    follows these steps instead of mentioning the strategy's name.
    """
    steps = "\n".join(
        f"{position}. {step}" for position, step in enumerate(strategy.procedure, start=1)
    )
    family = get_family(strategy.family)
    return (
        f"Teaching strategy for this answer: {strategy.name} ({strategy.id}), "
        f"from the {family.label} family ({family.label_ar}).\n"
        f"Purpose: {strategy.purpose}\n"
        "Follow these steps, in this order, and let the answer show them:\n"
        f"{steps}"
    )


#: The required output shape for each structure, as prompt text.
_STRUCTURE_PROMPTS: dict[str, str] = {
    "tree": (
        "Answer shape for this strategy: a labeled tree, not a paragraph.\n"
        "- One concept per line; put each child on its own line, indented by two spaces and "
        'starting with "- ".\n'
        "- Write the relation as a word and a colon on the child line, e.g. "
        '"  - تحتوي على: 64 وحدة". Never use a drawn arrow: in a right-to-left line it '
        "mirrors and reads backwards.\n"
        "- Give at least three concepts and at least two branches or three levels.\n"
        "- After the tree, add one short paragraph explaining the structure."
    ),
    "flow": (
        "Answer shape for this strategy: a numbered flow with its branches, not a paragraph.\n"
        '- One step per line, numbered "1.", "2.", "3." in order.\n'
        "- A decision is a step that ends with its condition, and its branches are numbered "
        '"2.1" and "2.2" on their own lines, each saying what leads to it and where it '
        "rejoins. Use plain numbers, never a number joined to a letter.\n"
        "- At least four steps; include the branch when the process has a decision.\n"
        "- After the flow, walk through one concrete example in a short paragraph."
    ),
    "labels": (
        "Answer shape for this strategy: a labeled component list, not a paragraph.\n"
        '- One line per component: "المكوّن: وظيفته" (component: its role).\n'
        '- Then one line per connection, in words: "الطبقة المخفية تُغذّي طبقة المخرجات: '
        'الناتج بعد التنشيط". Never use a drawn arrow.\n'
        "- At least three components and at least two connections.\n"
        "- After the list, one short paragraph on how the structure works."
    ),
    "second_representation": (
        "Answer shape for this strategy: two representations of the same passage, both from "
        "the source, then the link between them.\n"
        "- Start with the verbal explanation, in one short paragraph.\n"
        '- Then a line "التمثيل الثاني:" and the second representation: if the passage is a '
        "table, restate it as the rule or relation it encodes; if it is prose with numbers or "
        'labels, build the table they describe as pipe rows ("| عمود | عمود |"); if it is a '
        "figure description, restate it as an ordered list of what happens.\n"
        "- Then one line connecting the two representations.\n"
        "- Use only facts, numbers and labels that appear in the passage."
    ),
}


def structure_prompt(strategy: TeachingStrategy) -> str:
    """The shape the answer must take, or "" for a strategy that writes prose."""
    return _STRUCTURE_PROMPTS.get(strategy.structure, "")


_NUMBERED = re.compile(r"^\s*\d+[.)]|^\s*\d+[\u0621-\u064A][.)]", re.MULTILINE)
#: A branch under a numbered step: "3.1 نعم" or "3.1)".
_BRANCH = re.compile(r"^\s*\d+[.)]\d+", re.MULTILINE)
#: The line that names the second representation, in either language.
_SECOND_LABEL = re.compile(r"(التمثيل الثاني|second representation)", re.IGNORECASE)
_TREE_MARK = re.compile(r"^\s{2,}\S|[\u2514\u251C\u2502]|->|\u2192", re.MULTILINE)
_LABEL_MARK = re.compile(r"[:：]|->|\u2192|\u2014", re.MULTILINE)
_PIPE_LINE = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)


def has_structure(text: str, structure: str) -> bool:
    """True when ``text`` really carries the shape ``structure`` asks for.

    This is what stops a "diagram" answer from being a paragraph with a heading:
    the answer is checked for the shape the strategy promised, and the agent asks
    for it again when it is missing.
    """
    body = text or ""
    lines = [line for line in body.split("\n") if line.strip()]
    if structure == "prose":
        return True
    if structure == "tree":
        marked = len(_TREE_MARK.findall(body))
        return len(lines) >= 3 and marked >= 2
    if structure == "flow":
        # Four numbered steps, or three with a branch under one of them: three
        # numbered sentences are a list, not a flow.
        steps = len(_NUMBERED.findall(body))
        return steps >= 4 or (steps >= 3 and bool(_BRANCH.search(body)))
    if structure == "labels":
        return len(lines) >= 3 and len(_LABEL_MARK.findall(body)) >= 2
    if structure == "second_representation":
        # A real second representation is a table of its own, or a list the
        # answer labels as the second representation. Three numbered sentences
        # with no label are an answer, not a second representation.
        has_table = len(_PIPE_LINE.findall(body)) >= 3
        has_list = len(_NUMBERED.findall(body)) >= 3 and bool(_SECOND_LABEL.search(body))
        return len(lines) >= 3 and (has_table or has_list)
    return True


#: Strategy ids in catalog order, for validation and for the selector prompt.
STRATEGY_IDS: tuple[str, ...] = tuple(strategy.id for strategy in STRATEGIES)
#: Family ids, for the docs and for validation.
FAMILY_IDS: tuple[str, ...] = tuple(family.id for family in FAMILIES)
