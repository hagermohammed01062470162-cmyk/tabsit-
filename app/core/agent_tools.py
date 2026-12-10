"""The tools the explanation layer is allowed to call, and the check on each call.

The schemas are strict on purpose: every object says ``additionalProperties:
false``, every enum is closed, and every bound is written down. A model that
invents a field or a tool name gets a validation error it can correct, instead of
a hand-written regex somewhere guessing what it probably meant.

:func:`validate_arguments` is the only place that decides whether a call is
acceptable. It is a small, explicit subset of JSON Schema, so the rules a call
must satisfy are readable in one screen.
"""

from __future__ import annotations

from typing import Any

SEARCH_TOOL = "search_material"
STRATEGY_TOOL = "select_teaching_strategy"
QUIZ_TOOL = "create_quiz"
SCHEDULE_TOOL = "manage_schedule"
PROFILE_TOOL = "get_learning_profile"

PLANNER_ACTIONS = (
    "add_task",
    "add_exam",
    "set_availability",
    "set_preferences",
    "propose_schedule",
    "assign_exam_topics",
    "approve_schedule",
    "reject_schedule",
    "list_schedule",
    "complete_item",
    "update_item",
    "move_session",
    "recover_schedule",
)

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": SEARCH_TOOL,
            "description": (
                "Search this student's own uploaded material. Returns citation-ready "
                "records: source_id, material, page, span, text."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 500},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": STRATEGY_TOOL,
            "description": (
                "Choose the teaching strategy for this topic. Returns the ordered steps "
                "the explanation must follow."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "content": {"type": "string", "minLength": 1, "maxLength": 6000},
                    "topic_type": {"type": "string", "maxLength": 60},
                    "difficulty": {
                        "type": "string",
                        "enum": ["beginner", "intermediate", "advanced", "unknown"],
                    },
                    "prior_knowledge": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 120},
                        "maxItems": 10,
                    },
                },
                "required": ["title", "content"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": QUIZ_TOOL,
            "description": (
                "Create a quiz from the student's own material, when they ask to be tested."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "minLength": 1, "maxLength": 200},
                    "count": {"type": "integer", "minimum": 1, "maximum": 10},
                    "kinds": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["mcq", "true_false", "fill_blank", "short_answer"],
                        },
                        "minItems": 1,
                        "maxItems": 4,
                    },
                },
                "required": ["topic"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": SCHEDULE_TOOL,
            "description": (
                "Manage tasks, exams, availability, the study plan and progress. Never "
                "invent dates, durations or free hours: ask. approve_schedule only after the "
                "student approves."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": list(PLANNER_ACTIONS)},
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "deadline": {"type": "string", "maxLength": 40},
                    "duration_minutes": {"type": "integer", "minimum": 1, "maximum": 100000},
                    "priority": {
                        "type": "string",
                        "enum": ["low", "medium", "high", "critical"],
                    },
                    "task_type": {"type": "string", "maxLength": 40},
                    "notes": {"type": "string", "maxLength": 2000},
                    "exam_at": {"type": "string", "maxLength": 40},
                    "exam_duration_minutes": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 1440,
                    },
                    "preparation_minutes": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100000,
                    },
                    "topics": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 200},
                        "maxItems": 30,
                    },
                    "weekly": {"type": "object"},
                    "session_minutes": {"type": "integer", "minimum": 15, "maximum": 180},
                    "break_minutes": {"type": "integer", "minimum": 0, "maximum": 60},
                    "max_daily_minutes": {"type": "integer", "minimum": 30, "maximum": 720},
                    "start_date": {"type": "string", "maxLength": 40},
                    "horizon_days": {"type": "integer", "minimum": 1, "maximum": 120},
                    "proposal_id": {"type": "string", "maxLength": 80},
                    "item_id": {"type": "string", "maxLength": 80},
                    "session_topics": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 200},
                        "maxItems": 30,
                    },
                    "completed_minutes": {"type": "integer", "minimum": 1},
                    "changes": {"type": "object"},
                    "session_id": {"type": "string", "maxLength": 80},
                    "new_start": {"type": "string", "maxLength": 40},
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": PROFILE_TOOL,
            "description": (
                "The student's mastery per topic and how each strategy has worked. No arguments."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    },
]

TOOL_NAMES: tuple[str, ...] = tuple(schema["function"]["name"] for schema in TOOL_SCHEMAS)
_SCHEMAS_BY_NAME = {
    schema["function"]["name"]: schema["function"]["parameters"] for schema in TOOL_SCHEMAS
}

_TYPE_CHECKS = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
}


def schema_for(name: str) -> dict[str, Any]:
    """The parameters schema for one tool, or a ``KeyError`` for an unknown name."""
    if name not in _SCHEMAS_BY_NAME:
        raise KeyError(f"Unknown tool: {name}")
    return _SCHEMAS_BY_NAME[name]


def validate_arguments(name: str, arguments: Any) -> list[str]:
    """Every reason this call is not acceptable. Empty means it is.

    The messages are for the model, not the student: they name the field and the
    rule, so the next attempt can be right instead of a guess.
    """
    if name not in _SCHEMAS_BY_NAME:
        return [f"unknown tool {name!r}; allowed tools are {', '.join(TOOL_NAMES)}"]
    if not isinstance(arguments, dict):
        return [f"arguments for {name} must be a JSON object"]
    return _check_object(arguments, schema_for(name), path="")


def _check_object(value: dict[str, Any], schema: dict[str, Any], *, path: str) -> list[str]:
    problems: list[str] = []
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    where = path or "arguments"

    for key in required:
        if key not in value:
            problems.append(f"{where}: missing required field {key!r}")

    if schema.get("additionalProperties") is False:
        for key in value:
            if key not in properties:
                allowed = ", ".join(sorted(properties)) or "none"
                problems.append(f"{where}: unexpected field {key!r} (allowed: {allowed})")

    for key, item in value.items():
        if key not in properties:
            continue
        problems.extend(_check_value(item, properties[key], path=f"{where}.{key}" if path else key))
    return problems


def _check_value(value: Any, schema: dict[str, Any], *, path: str) -> list[str]:
    problems: list[str] = []
    expected = schema.get("type")
    if expected and expected in _TYPE_CHECKS and not _TYPE_CHECKS[expected](value):
        return [f"{path}: expected {expected}, got {type(value).__name__}"]

    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path}: {value!r} is not one of {schema['enum']}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            problems.append(f"{path}: shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            problems.append(f"{path}: longer than {schema['maxLength']} characters")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append(f"{path}: below the minimum of {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            problems.append(f"{path}: above the maximum of {schema['maximum']}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            problems.append(f"{path}: needs at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            problems.append(f"{path}: allows at most {schema['maxItems']} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for position, item in enumerate(value):
                problems.extend(_check_value(item, item_schema, path=f"{path}[{position}]"))

    if isinstance(value, dict) and schema.get("type") == "object" and "properties" in schema:
        problems.extend(_check_object(value, schema, path=path))
    return problems
