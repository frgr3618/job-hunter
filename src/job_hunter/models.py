"""The core data structures the whole pipeline passes around.

Everything in job-hunter revolves around one shape: `Job`. Each source adapter
converts its own results into a list of `Job` objects, so the rest of the code
never has to care where a job came from.

We use pydantic's `BaseModel`: we declare the fields and their types, and
pydantic validates incoming data and gives us clean attribute access
(`job.title`) plus easy JSON conversion (`job.model_dump()`).
"""

from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, Field, computed_field

# Collapses any run of whitespace into a single space; used to normalize the
# title/company text before we build a job's identity key.
_WHITESPACE = re.compile(r"\s+")


def normalize_key_part(text: str) -> str:
    """Lowercase, strip, and collapse inner whitespace — for stable matching."""
    return _WHITESPACE.sub(" ", text).strip().lower()


class Job(BaseModel):
    """One normalized job posting, shared across all sources and the ML layer."""

    # --- where it came from ---
    source: str  # "platsbanken" | "linkedin" | "indeed" | "google"
    source_id: str  # the id this source assigned the posting

    # --- the posting itself ---
    title: str
    company: str
    location: str = ""  # human-readable "city, region" string
    remote: bool = False
    url: str
    description: str = ""
    posted_at: datetime | None = None
    salary: str | None = None  # free-text, only some sources provide it

    # --- tracking: filled in by the dedupe / "what's new" step ---
    first_seen: date | None = None
    is_new: bool = False

    # --- final ranking, filled in by rank.py ---
    score: float = 0.0
    score_reasons: list[str] = Field(default_factory=list)

    # --- individual ML signals that get blended into `score` ---
    # Each is optional so the system still works before the CV/model exist.
    keyword_score: float | None = None  # from hand-tuned keyword rules (raw)
    semantic_score: float | None = None  # TF-IDF cosine similarity to the CV (raw)
    relevance_prob: float | None = None  # trained classifier probability
    # Each raw signal rescaled to a 0-100 percentile within the day's batch, so
    # the blend weights control real influence. These are what get blended.
    keyword_norm: float | None = None
    semantic_norm: float | None = None
    # Years of experience the ad asks for, extracted from its text (None = unstated).
    # Shown in the viewer so you can judge the stretch yourself.
    years_required: int | None = None
    # True if years_required exceeds max_years_experience — the viewer uses this
    # instead of re-deriving the cap. (With drop_over_experience on, such jobs
    # are removed, so this only shows up when that setting is off.)
    experience_stretch: bool = False
    # True if the ad or company reads as a consultancy/staffing role — shown and
    # scored like any other job, only tagged in the viewer for information.
    is_consultancy: bool = False
    # True if the ad is written in Swedish (text or title) but was kept because
    # it never states Swedish as a requirement; pushed down, badged in the viewer.
    is_swedish_ad: bool = False
    # True if the ad has no location AND no text, so the city can't be checked
    # (LinkedIn ads on GitHub often come without text); kept, badged in the viewer.
    city_unknown: bool = False
    skills: list[str] = Field(default_factory=list)  # extracted skill tags
    fit_summary: str | None = None  # optional LLM fit/gap note

    @computed_field  # type: ignore[prop-decorator]
    @property
    def job_key(self) -> str:
        """Identity used for dedupe and 'new since last run' tracking.

        Declared as a computed_field (not a plain property) so it's included in
        model_dump()/jobs.json, so each job there carries a stable ID.

        Two postings of the same role at the same company collapse to one key,
        even across sources or with minor whitespace/casing differences.
        """
        return f"{normalize_key_part(self.title)}|{normalize_key_part(self.company)}"
