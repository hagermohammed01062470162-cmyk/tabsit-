"""SQLite schema and connection handling.

One file, created on first run, no external database server. Foreign keys are
enabled on every connection so deleting a student, a subject or a material
removes everything under it in the same transaction.

Every row a student owns carries ``student_id``. That column is not decoration:
every repository query filters on it, so one student's subjects, files, chunks,
quizzes, answers, activity and mastery are unreachable from another's session.

The study planner has its own tables below the retrieval ones. They are written
whole per student, inside one transaction, by the only writer that
exists: :class:`app.storage.planner.SqlitePlannerStore`.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.core.errors import StorageError, StorageUnavailableError

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    """Now in UTC, truncated to the second, which is the precision every row stores."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def now_iso() -> str:
    """The timestamp format rows are written with."""
    return utc_now().isoformat(timespec="seconds")


#: The on-disk shape this build writes, in ``PRAGMA user_version``. A database
#: older than this predates accounts: its rows belong to nobody, so there is
#: nothing to migrate them into and it is reset instead of half-migrated.
SCHEMA_VERSION = 2

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS students (
    id            TEXT PRIMARY KEY,
    display_name  TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL,
    -- PBKDF2 hash; see app/core/passwords.py. NULL only on rows written before
    -- accounts had passwords, which therefore cannot sign in.
    password_hash TEXT,
    created_at    TEXT NOT NULL,
    -- IANA name, e.g. Africa/Cairo. The planner schedules in this zone.
    timezone      TEXT NOT NULL DEFAULT 'Africa/Cairo',
    -- Chosen in Settings. 'light' or 'dark'; the page applies it to every screen.
    theme         TEXT NOT NULL DEFAULT 'light',
    -- Per-student override of TABSIT_VISION_MODE. Empty follows the app default.
    read_images   TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_students_email ON students (email COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash   TEXT PRIMARY KEY,
    student_id   TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_student ON sessions (student_id);

CREATE TABLE IF NOT EXISTS subjects (
    id         TEXT PRIMARY KEY,
    student_id TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    version    INTEGER NOT NULL DEFAULT 0
);

-- One student may not repeat a subject name; two students may each have one.
CREATE UNIQUE INDEX IF NOT EXISTS idx_subjects_student_name
    ON subjects (student_id, name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS materials (
    id          TEXT PRIMARY KEY,
    student_id  TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    subject_id  TEXT NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    filename    TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    page_count  INTEGER NOT NULL,
    char_count  INTEGER NOT NULL,
    -- 'pdf' or 'image'. An image material is one page of transcription.
    kind        TEXT NOT NULL DEFAULT 'pdf',
    -- What a citation calls one unit of this file: page (PDF, image), slide
    -- (pptx), sheet (xlsx), table (csv) or file (md, txt, docx). The last two
    -- have no numbered unit, so the interface shows the file name alone.
    page_kind   TEXT NOT NULL DEFAULT 'page',
    -- How many pages the multimodal model transcribed, and how many it failed on.
    vision_pages  INTEGER NOT NULL DEFAULT 0,
    vision_failed INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    UNIQUE (subject_id, seq)
);

CREATE TABLE IF NOT EXISTS chunks (
    -- Chunk ids are readable and scoped to a subject: m1-p3-c2 is material 1,
    -- page 3, second chunk. The primary key is therefore the pair, so two
    -- subjects can both have an m1-p1-c1 without colliding.
    id            TEXT NOT NULL,
    student_id    TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    material_id   TEXT NOT NULL REFERENCES materials (id) ON DELETE CASCADE,
    subject_id    TEXT NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
    page          INTEGER NOT NULL,
    ordinal       INTEGER NOT NULL,
    heading       TEXT,
    text          TEXT NOT NULL,
    norm_text     TEXT NOT NULL,
    token_estimate INTEGER NOT NULL,
    -- "ok", "repaired" or "suspect": what extraction made of the page this
    -- chunk came from, so a citation can say when its text is not trustworthy.
    text_quality  TEXT NOT NULL DEFAULT 'ok',
    embedding     BLOB NOT NULL,
    PRIMARY KEY (subject_id, id)
);

CREATE INDEX IF NOT EXISTS idx_chunks_subject ON chunks (subject_id);
CREATE INDEX IF NOT EXISTS idx_chunks_material ON chunks (material_id);
CREATE INDEX IF NOT EXISTS idx_chunks_student ON chunks (student_id);

CREATE TABLE IF NOT EXISTS quizzes (
    id         TEXT PRIMARY KEY,
    student_id TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quiz_questions (
    id            TEXT NOT NULL,
    student_id    TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    quiz_id       TEXT NOT NULL REFERENCES quizzes (id) ON DELETE CASCADE,
    ordinal       INTEGER NOT NULL,
    question      TEXT NOT NULL,
    options       TEXT NOT NULL,
    -- -1 for the text types (fill_blank, short_answer), which have no index.
    correct_index INTEGER NOT NULL,
    explanation   TEXT NOT NULL,
    quote         TEXT NOT NULL,
    material      TEXT NOT NULL,
    page          INTEGER NOT NULL,
    chunk_id      TEXT NOT NULL,
    topic         TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'mcq',
    correct_bool  INTEGER,
    accepted      TEXT NOT NULL DEFAULT '[]',
    reference     TEXT NOT NULL DEFAULT '',
    language      TEXT NOT NULL DEFAULT 'ar',
    rubric        TEXT NOT NULL DEFAULT '',
    page_kind     TEXT NOT NULL DEFAULT 'page',
    PRIMARY KEY (quiz_id, id)
);

CREATE TABLE IF NOT EXISTS quiz_answers (
    quiz_id      TEXT NOT NULL REFERENCES quizzes (id) ON DELETE CASCADE,
    student_id   TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    question_id  TEXT NOT NULL,
    chosen_index INTEGER NOT NULL DEFAULT -1,
    correct      INTEGER NOT NULL,
    answered_at  TEXT NOT NULL,
    answer_text  TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL DEFAULT 'mcq',
    PRIMARY KEY (quiz_id, question_id)
);

CREATE TABLE IF NOT EXISTS activity_events (
    id         TEXT PRIMARY KEY,
    student_id TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    subject_id TEXT REFERENCES subjects (id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    -- What the line points at: the quiz id for a quiz; empty for a question.
    ref_id     TEXT,
    -- What it showed then, as JSON: a question's answer and its quotes.
    detail     TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_events (student_id, created_at DESC);
-- History filtered to one kind (questions, quizzes, planner), newest first.
CREATE INDEX IF NOT EXISTS idx_activity_kind ON activity_events (student_id, kind, created_at DESC);

-- Which teaching strategy was used on which topic, and how the answers that
-- followed went. The mastery table says what the student knows; this says what
-- worked when explaining it.
CREATE TABLE IF NOT EXISTS learning_profiles (
    student_id  TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    subject_id  TEXT NOT NULL DEFAULT '',
    topic       TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    exposures   INTEGER NOT NULL DEFAULT 0,
    attempts    INTEGER NOT NULL DEFAULT 0,
    correct     INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (student_id, subject_id, topic, strategy_id)
);

CREATE TABLE IF NOT EXISTS mastery (
    student_id TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
    topic      TEXT NOT NULL,
    value      REAL NOT NULL,
    attempts   INTEGER NOT NULL,
    correct    INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (subject_id, topic)
);

-- --------------------------------------------------------------------------
-- Study planner.
--
-- One document per student (tasks, exams, availability, preferences, the
-- approved schedule and the pending proposal), written by the planner as a
-- whole inside one transaction. The rows are normalized so they can be read
-- and joined, not because anything writes them piecemeal.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS planner_tasks (
    student_id        TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    id                TEXT NOT NULL,
    seq               INTEGER NOT NULL,
    title             TEXT NOT NULL,
    task_type         TEXT NOT NULL,
    deadline          TEXT NOT NULL,
    duration_minutes  INTEGER NOT NULL,
    completed_minutes INTEGER NOT NULL DEFAULT 0,
    priority          TEXT NOT NULL,
    status            TEXT NOT NULL,
    notes             TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (student_id, id)
);

CREATE TABLE IF NOT EXISTS planner_exams (
    student_id                     TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    id                             TEXT NOT NULL,
    seq                            INTEGER NOT NULL,
    title                          TEXT NOT NULL,
    exam_at                        TEXT NOT NULL,
    exam_duration_minutes          INTEGER NOT NULL,
    preparation_minutes            INTEGER NOT NULL,
    completed_preparation_minutes  INTEGER NOT NULL DEFAULT 0,
    topics                         TEXT NOT NULL DEFAULT '[]',
    priority                       TEXT NOT NULL,
    notes                          TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (student_id, id)
);

CREATE TABLE IF NOT EXISTS planner_availability (
    student_id TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    weekday    TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL,
    PRIMARY KEY (student_id, weekday, seq)
);

CREATE TABLE IF NOT EXISTS planner_preferences (
    student_id        TEXT PRIMARY KEY REFERENCES students (id) ON DELETE CASCADE,
    session_minutes   INTEGER NOT NULL,
    break_minutes     INTEGER NOT NULL,
    max_daily_minutes INTEGER NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS planner_proposals (
    student_id  TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    id          TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    feasible    INTEGER NOT NULL,
    unscheduled TEXT NOT NULL DEFAULT '[]',
    -- Everything else the proposal says about itself, as one JSON object:
    -- trimmed remainders, conflicts, and the items the student deferred.
    details     TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (student_id, id)
);

-- A student has at most one pending proposal at a time. The planner refuses to
-- build a second one without replacing the first, and the schema says so too.
CREATE UNIQUE INDEX IF NOT EXISTS idx_planner_one_pending
    ON planner_proposals (student_id);

CREATE TABLE IF NOT EXISTS planner_sessions (
    student_id       TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    id               TEXT NOT NULL,
    -- 'approved' (the active schedule) or 'pending' (inside the proposal above).
    scope            TEXT NOT NULL CHECK (scope IN ('approved', 'pending')),
    proposal_id      TEXT,
    seq              INTEGER NOT NULL,
    item_id          TEXT NOT NULL,
    title            TEXT NOT NULL,
    kind             TEXT NOT NULL,
    start            TEXT NOT NULL,
    end              TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    status           TEXT NOT NULL,
    priority         TEXT NOT NULL,
    topics           TEXT NOT NULL DEFAULT '[]',
    topic            TEXT,
    PRIMARY KEY (student_id, id)
);

CREATE INDEX IF NOT EXISTS idx_planner_sessions_scope
    ON planner_sessions (student_id, scope);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    """Open a connection with the pragmas this schema relies on.

    A database that cannot be opened for writing is reported as an unwritable
    data directory. The pragma below is the first write, so a read-only folder, a
    full disk or another account's file fails here, before any request has done
    anything: the person running the app needs the folder named, not a traceback.
    """
    try:
        connection = sqlite3.connect(db_path, timeout=15.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
    except (sqlite3.Error, OSError) as exc:
        raise StorageUnavailableError() from exc
    return connection


@contextmanager
def session(db_path: Path) -> Iterator[sqlite3.Connection]:
    """One connection, committed on success, closed either way.

    Storage failures become :class:`StorageError`, so no caller has to know that
    the database is SQLite or that a write can conflict.
    """
    connection = connect(db_path)
    try:
        with connection:
            yield connection
    except sqlite3.IntegrityError as exc:
        raise StorageError("تعذّر حفظ البيانات بسبب تعارض في السجلات.") from exc
    except sqlite3.Error as exc:  # pragma: no cover - defensive
        raise StorageError() from exc
    finally:
        connection.close()


# Columns added after an earlier release. ``executescript`` only creates missing
# tables, so an existing data/ directory gets these with ALTER TABLE. A table can
# appear more than once; each entry is applied in order.
_ADDED_COLUMNS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "chunks",
        (("text_quality", "TEXT NOT NULL DEFAULT 'ok'"),),
    ),
    (
        "students",
        (
            ("timezone", "TEXT NOT NULL DEFAULT 'Africa/Cairo'"),
            ("theme", "TEXT NOT NULL DEFAULT 'light'"),
            ("read_images", "TEXT NOT NULL DEFAULT ''"),
        ),
    ),
    (
        "quiz_questions",
        (
            ("kind", "TEXT NOT NULL DEFAULT 'mcq'"),
            ("correct_bool", "INTEGER"),
            ("accepted", "TEXT NOT NULL DEFAULT '[]'"),
            ("reference", "TEXT NOT NULL DEFAULT ''"),
            ("language", "TEXT NOT NULL DEFAULT 'ar'"),
            ("rubric", "TEXT NOT NULL DEFAULT ''"),
        ),
    ),
    (
        "quiz_answers",
        (
            ("answer_text", "TEXT NOT NULL DEFAULT ''"),
            ("kind", "TEXT NOT NULL DEFAULT 'mcq'"),
        ),
    ),
    (
        "materials",
        (
            ("kind", "TEXT NOT NULL DEFAULT 'pdf'"),
            ("vision_pages", "INTEGER NOT NULL DEFAULT 0"),
            ("vision_failed", "INTEGER NOT NULL DEFAULT 0"),
        ),
    ),
    ("materials", (("page_kind", "TEXT NOT NULL DEFAULT 'page'"),)),
    ("quiz_questions", (("page_kind", "TEXT NOT NULL DEFAULT 'page'"),)),
    ("planner_proposals", (("details", "TEXT NOT NULL DEFAULT '{}'"),)),
    (
        "activity_events",
        (("ref_id", "TEXT"), ("detail", "TEXT NOT NULL DEFAULT '{}'")),
    ),
    # Accounts arrived after the first release. The column is added nullable
    # because SQLite can only add a foreign key this way; rows written before
    # accounts existed keep a NULL owner and belong to nobody.
    (
        "students",
        (
            ("email", "TEXT NOT NULL DEFAULT ''"),
            ("password_hash", "TEXT"),
        ),
    ),
    ("subjects", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
    ("materials", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
    ("chunks", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
    ("quizzes", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
    ("quiz_questions", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
    ("quiz_answers", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
    ("activity_events", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
    ("mastery", (("student_id", "TEXT REFERENCES students (id) ON DELETE CASCADE"),)),
)

#: Tables whose ``student_id`` column arrived with accounts.
_OWNED_TABLES = (
    "subjects",
    "learning_profiles",
    "materials",
    "chunks",
    "quizzes",
    "quiz_questions",
    "quiz_answers",
    "activity_events",
    "mastery",
)


def _migrate(connection: sqlite3.Connection) -> None:
    """Add the columns a database created by an older build is missing."""
    for table, columns in _ADDED_COLUMNS:
        existing = {
            row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for column, definition in columns:
            if column not in existing:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    # A subject name used to be unique across the whole database; it is now
    # unique per student, so the old global index has to go.
    connection.execute("DROP INDEX IF EXISTS idx_subjects_name")
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(subjects)").fetchall()}
    if "student_id" in columns:
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_subjects_student_name "
            "ON subjects (student_id, name COLLATE NOCASE)"
        )
    # learning_profiles became per subject: a strategy that worked in one
    # subject is not evidence for another. An older table is rebuilt in place,
    # and its rows keep an empty subject, which reads as the student-wide
    # fallback the selector already falls back to when a subject has no data.
    profile_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(learning_profiles)").fetchall()
    }
    if profile_columns and "subject_id" not in profile_columns:
        connection.execute("ALTER TABLE learning_profiles RENAME TO learning_profiles_v2")
        connection.execute(
            """
            CREATE TABLE learning_profiles (
                student_id  TEXT NOT NULL REFERENCES students (id) ON DELETE CASCADE,
                subject_id  TEXT NOT NULL DEFAULT '',
                topic       TEXT NOT NULL,
                strategy_id TEXT NOT NULL,
                exposures   INTEGER NOT NULL DEFAULT 0,
                attempts    INTEGER NOT NULL DEFAULT 0,
                correct     INTEGER NOT NULL DEFAULT 0,
                updated_at  TEXT NOT NULL,
                PRIMARY KEY (student_id, subject_id, topic, strategy_id)
            )
            """
        )
        connection.execute(
            "INSERT INTO learning_profiles "
            "(student_id, subject_id, topic, strategy_id, exposures, attempts, correct, updated_at) "
            "SELECT student_id, '', topic, strategy_id, exposures, attempts, correct, updated_at "
            "FROM learning_profiles_v2"
        )
        connection.execute("DROP TABLE learning_profiles_v2")
        # A student with exactly one subject wrote every one of those rows under
        # that subject, so they are attributed to it instead of staying in the
        # student-wide tier. With several subjects there is nothing to guess from.
        connection.execute(
            "UPDATE learning_profiles SET subject_id = ("
            "  SELECT s.id FROM subjects s WHERE s.student_id = learning_profiles.student_id"
            ") WHERE subject_id = '' AND ("
            "  SELECT COUNT(*) FROM subjects s2 WHERE s2.student_id = learning_profiles.student_id"
            ") = 1"
        )

    for table in _OWNED_TABLES:
        columns = {
            row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if "student_id" in columns:
            connection.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_student ON {table} (student_id)"
            )


def _table_names(connection: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]


def _drop_everything(connection: sqlite3.Connection) -> None:
    """Remove every table, constraints included.

    Used only for a database from before accounts: the tables there have shapes
    this build cannot add to (a chunk id that is unique across the whole file,
    an activity table with no owner), and every row in them is unreachable, so
    the honest reset is a clean one.
    """
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        for table in _table_names(connection):
            connection.execute(f'DROP TABLE IF EXISTS "{table}"')
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def initialize(db_path: Path) -> None:
    """Create the database file and schema, and start clean over an older build.

    A database written before accounts existed has no owners for its rows and
    constraints this build cannot work with, so it is reset once and a warning
    is logged. Every later start finds ``user_version`` current and does nothing.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION and _table_names(connection):
            logger.warning(
                "The database at %s was written by a build before accounts (schema %s). "
                "Its rows belong to nobody, so it is being reset: re-upload your files.",
                db_path,
                version,
            )
            _drop_everything(connection)
        connection.executescript(SCHEMA)
        _migrate(connection)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
