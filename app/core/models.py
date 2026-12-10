"""Small data contracts shared by the agent, the API and the tests.

They carry no behavior: a turn from the model, a tool call it asked for, one
citation-ready record from the student's own material, and the answer the agent
returns.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.tables import has_pipe_table


@dataclass
class ToolCall:
    """One function call the model asked for."""

    id: str
    name: str
    arguments: dict


@dataclass
class ModelTurn:
    """One assistant turn: text, tool calls, or both."""

    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass(frozen=True)
class AgentSource:
    """One passage the answer may cite.

    ``source_id`` is what the answer refers to, ``page`` is where it is in the
    file, and ``span`` is the character range inside that page's text, so a
    citation can be highlighted exactly instead of pointing at a whole page.
    """

    source_id: str
    material: str
    page: int
    span: tuple[int, int]
    quote: str
    score: float = 0.0
    #: ok, repaired or suspect: whether the passage's page reads cleanly.
    text_quality: str = "ok"
    #: What the material calls ``page``: page, slide, sheet, table or file.
    page_kind: str = "page"

    def as_record(self) -> dict:
        """The shape the model sees: no internal ids beyond the citation handle."""
        return {
            "source_id": self.source_id,
            "material": self.material,
            "page": self.page,
            "span": {"start": self.span[0], "end": self.span[1]},
            # A passage that is a table can be restated as one; the model is told
            # so instead of having to guess from the text.
            "has_table": has_pipe_table(self.quote),
            "text": self.quote,
        }


@dataclass
class AgentAnswer:
    """What the agent answers, and where every part of it came from."""

    answer: str
    sources: list[AgentSource] = field(default_factory=list)
    strategy_id: str | None = None
    strategy_name: str | None = None
    #: The family the primary strategy belongs to, and its Arabic label.
    strategy_family: str | None = None
    strategy_family_label: str | None = None
    #: Why this plan was chosen, and the one to three steps it consists of.
    strategy_reason: str = ""
    plan: list[dict] = field(default_factory=list)
    #: The shape the answer was asked to take, and whether it kept it.
    structure: str = "prose"
    structure_missing: bool = False
    #: Numbers in the answer that appear in none of the passages it was given.
    unsourced_numbers: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    language: str = "ar"
    tool_calls: list[str] = field(default_factory=list)
    reasks: int = 0
    #: The parts the topic breaks into, each with the strategy chosen for it:
    #: {title, one_line, strategy_id, strategy_name, reason}.
    parts: list[dict] = field(default_factory=list)
    #: The strategy "explain it another way" would use next.
    alternative_strategy_id: str | None = None
