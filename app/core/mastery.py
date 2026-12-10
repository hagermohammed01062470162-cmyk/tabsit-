"""Per-topic mastery estimate.

This is a deliberately simple moving estimate, not a psychometric model:

* a correct answer moves mastery up by ``alpha * (1 - mastery)``;
* a wrong answer moves it down by ``alpha * mastery``;
* the value is clamped to [0, 1] and starts at ``mastery_initial`` (0 by default).

So a topic you keep getting right approaches 1 and never overshoots it, a topic you
keep getting wrong approaches 0, and the first correct answer on an untouched topic
moves it to ``alpha``. It is meant to show a student which topics are weak, not to
grade them.
"""

from __future__ import annotations


def update_mastery(
    current: float,
    *,
    correct: bool,
    alpha: float = 0.3,
    initial: float = 0.0,
) -> float:
    """Return the mastery value after one answer."""
    if not 0 < alpha <= 1:
        raise ValueError("alpha must be in (0, 1]")
    value = max(0.0, min(1.0, current if current else initial))
    updated = value + alpha * (1.0 - value) if correct else value - alpha * value
    return round(max(0.0, min(1.0, updated)), 6)


def mastery_label(value: float) -> str:
    """A short Arabic label for the stored value, for the student-facing summary."""
    if value < 0.34:
        return "ضعيف"
    if value < 0.67:
        return "متوسط"
    return "جيد"
