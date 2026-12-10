"""Single source of configuration for the Tabsit RAG service.

Every tunable lives here and can be overridden from the environment or from a
`.env` file next to the process working directory. Nothing else in the code
base reads `os.environ`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration."""

    model_config = SettingsConfigDict(
        env_prefix="TABSIT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- service -----------------------------------------------------------
    app_name: str = "Tabsit RAG API"
    data_dir: Path = Path("data")
    max_upload_mb: int = 50
    # Importing a page from a URL: the most body bytes read, and the time allowed.
    url_max_mb: int = 10
    url_timeout_s: float = 15.0
    # The approved static frontend, served at "/" by the same process.
    static_dir: Path = Path("frontend")
    # Empty means same-origin only, which is how the app is served. Set it (JSON
    # list) when the frontend is hosted on another origin.
    cors_allow_origins: list[str] = []

    # --- accounts ----------------------------------------------------------
    # The session is a random token in an HttpOnly cookie; the database keeps
    # only its hash. Set `session_cookie_secure` to true behind HTTPS (any
    # deployment); it is false so a local http://127.0.0.1 run keeps working.
    session_cookie_name: str = "tabsit_session"
    session_ttl_days: int = 30
    session_cookie_secure: bool = False
    # PBKDF2 rounds for a new password hash. Each stored hash carries its own
    # count, so raising this rehashes an account the next time it signs in.
    # Tests lower it: the value only has to be expensive in production.
    password_iterations: int = 210_000

    # --- language model (Groq, OpenAI-compatible endpoint) -----------------
    # `groq` calls Groq. `echo` is an offline mode that answers from the best
    # retrieved passage without any network call; it exists so the service can
    # be demonstrated without a key. Never used when llm_backend="groq".
    llm_backend: Literal["groq", "echo"] = "groq"
    groq_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GROQ_API_KEY", "TABSIT_GROQ_API_KEY"),
    )
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "qwen/qwen3.8-27b"
    llm_timeout_s: float = 45.0
    llm_max_retries: int = 3
    llm_backoff_base_s: float = 0.8
    llm_temperature: float = 0.1
    llm_max_completion_tokens: int = 1024
    # Groq accepts none|default|low|medium|high for Qwen 3.8 27B. `none` turns
    # reasoning tokens off, which is what grounded extraction wants.
    llm_reasoning_effort: str = "none"
    # JSON mode requires an explicit reasoning_format on Groq.
    llm_reasoning_format: str = "hidden"
    llm_json_mode: bool = True

    # --- external search (off by default: a button, never automatic) -------
    # The grounded answer always runs first and keeps saying "not in your
    # material". This second mode only runs when the student presses a button.
    external_search_enabled: bool = False
    external_search_provider: Literal["brave", "tavily"] = "brave"
    brave_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("BRAVE_API_KEY", "TABSIT_BRAVE_API_KEY"),
    )
    tavily_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("TAVILY_API_KEY", "TABSIT_TAVILY_API_KEY"),
    )
    # Results handed to the answer prompt, and therefore the numbered sources.
    external_search_results: int = 5
    external_search_timeout_s: float = 15.0

    # --- embeddings --------------------------------------------------------
    embedder: Literal["sentence-transformers", "hash"] = "sentence-transformers"
    embedding_model: str = "intfloat/multilingual-e5-base"
    embedding_device: str = "cpu"
    embedding_batch_size: int = 16
    # Prefix convention required by the multilingual-e5 model card.
    embedding_query_prefix: str = "query: "
    embedding_passage_prefix: str = "passage: "

    # --- chunking ----------------------------------------------------------
    # One token is approximated as `chars_per_token` characters of whitespace
    # collapsed text. Measured on Arabic with the XLM-R tokenizer that
    # multilingual-e5 uses (see README-RAG.md).
    chunk_target_tokens: int = 300
    chunk_overlap_tokens: int = 40
    chunk_max_tokens: int = 500
    chars_per_token: float = 3.0

    # --- retrieval ---------------------------------------------------------
    retrieval_top_k: int = 5
    retrieval_candidates: int = 20
    mmr_lambda: float = 0.7
    dense_weight: float = 0.6
    lexical_weight: float = 0.4
    # Fused score below which the service refuses without calling the model.
    # Measured on the Arabic verification corpus with multilingual-e5-base:
    # in-domain questions scored 0.579-0.630, out-of-domain 0.410-0.456.
    # Re-measure this on real material before trusting it (see README section 6)
    # on a new corpus.
    min_relevance: float = 0.52
    # The hash embedder, the offline fallback (TABSIT_EMBEDDER=hash), cannot
    # separate in-domain from out-of-domain by score: on the demo files and the
    # question bank, in-domain questions scored 0.021-0.314 and out-of-domain
    # ones 0.000-0.107, so the ranges overlap. The threshold only drops
    # near-zero matches; the model's own refusal carries the rest.
    min_relevance_hash: float = 0.02
    bm25_k1: float = 1.5
    bm25_b: float = 0.75

    @property
    def relevance_threshold(self) -> float:
        """The score below which a question is refused without calling the model.

        ``min_relevance`` wins whenever it was set on purpose, so a deployment
        or a test that picks its own threshold keeps it. Otherwise the value
        follows the embedder, because a threshold tuned for e5 refuses every
        in-domain question once the hash fallback is in use.
        """
        if self.embedder == "hash" and "min_relevance" not in self.model_fields_set:
            return self.min_relevance_hash
        return self.min_relevance

    # --- quiz --------------------------------------------------------------
    quiz_default_count: int = 5
    quiz_max_count: int = 10
    # Chunks offered to the model as question sources.
    quiz_candidate_chunks: int = 8
    # Chunks shorter than this (in words) are too thin to write a question from.
    quiz_min_chunk_words: int = 15
    # One retry with the validation errors fed back to the model.
    quiz_max_attempts: int = 2
    # Which question types the default quiz mixes. Any of: mcq, true_false,
    # fill_blank, short_answer. A request may name its own subset.
    quiz_types: str = "mcq,true_false,fill_blank,short_answer"
    # auto | ar | fr | en. "auto" follows the language of the source chunk.
    quiz_language: str = "auto"
    # Mastery step. Simplified estimate, documented in app/core/mastery.py.
    mastery_alpha: float = 0.3
    mastery_initial: float = 0.0

    # --- vision (pages the text layer cannot read) -------------------------
    # off   never call the multimodal model;
    # auto  only pages whose text layer is thin and whose picture covers the page;
    # always every page that carries a raster image.
    vision_mode: Literal["off", "auto", "always"] = "auto"
    # A page goes to vision when its extracted text is shorter than this many
    # characters AND its raster covers at least `vision_min_image_ratio` of the
    # page. Both numbers are the whole cost rule; change them, not the code.
    vision_min_chars: int = 200
    vision_min_image_ratio: float = 0.35
    # A second way in, for a diagram drawn as vector paths (no picture to find):
    # a PDF page with at least this many non-empty lines, of which at least this
    # share are shorter than 40 characters, reads as a diagram's labels and is
    # rendered and transcribed. Measured from the text layer alone.
    vision_min_label_lines: int = 6
    vision_min_label_share: float = 0.6
    # Hard cap per upload, so a 100-page scan cannot become 100 model calls.
    vision_max_pages: int = 20
    # The model id for image input. Empty means `llm_model`, which is multimodal
    # (qwen/qwen3.8-27b accepts text and images on Groq).
    vision_model: str = ""
    vision_max_tokens: int = 1500
    # Images are re-encoded to JPEG before sending, capped on the long side.
    vision_max_image_side: int = 2048
    vision_jpeg_quality: int = 90
    # Language hint for the transcription prompt; "auto" asks for the page's own
    # language, which is what a student's material needs.
    vision_language: str = "auto"

    # --- Arabic matching ---------------------------------------------------
    # Applied to matching copies only; stored and displayed text is untouched.
    normalize_hamza: bool = True
    normalize_taa_marbuta: bool = True
