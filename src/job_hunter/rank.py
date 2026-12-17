"""Score and order jobs by how well they match what you want.

Today this computes the *keyword* score from your `config.yaml` rules. The final
`Job.score` is set to that keyword score for now; later we'll blend in the
semantic (CV similarity) and relevance (trained classifier) signals. Keeping the
scoring here in one place makes that extension a small change.

Every job also gets `score_reasons` — short strings like "title: python +30" —
so the report can explain *why* a job ranked where it did.
"""

from __future__ import annotations

import bisect
import re
from datetime import UTC, datetime
from functools import lru_cache

from .config import Blend, Config
from .experience import required_years, seniority_gap
from .language import has_swedish_title, is_swedish_written, requires_swedish
from .models import Job

# Terms that flag a consultancy/staffing role. Matched anywhere in title,
# description, or company name (a company literally named "... Consulting AB"
# counts even if the ad text itself never uses the word).
_CONSULTANCY_TERMS = ("consultant", "consulting")

# Internships are wanted only when paid (his rule, 2026-10-21). Ads rarely say
# so, and Platsbanken's salary *type* is filled in on every ad, unpaid ones
# included, so it proves nothing. We trust explicit wording or a real salary
# text, and an unpaid cue always wins. "LIA" is a vocational-school placement.
_INTERNSHIP_TERMS = ("internship", "praktik")
_PAID_TERMS = ("paid internship", "paid traineeship", "betald praktik")
_UNPAID_TERMS = ("unpaid", "obetald", "lia")

# How many points a fresh-vs-old posting and a location match are worth.
RECENCY_MAX = 10.0
LOCATION_BOOST = 8.0


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern[str]:
    """Compile a whole-word matcher for `term` (cached; terms repeat every run).

    We treat letters/digits as 'word' characters, so `ai` matches the word "AI"
    but not the "ai" inside "available" or "training". Multi-word terms like
    "machine learning" and punctuated ones like ".net" work too.
    """
    return re.compile(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])")


def _contains(term: str, text: str) -> bool:
    """True if `term` appears as a whole word in the already-lowercased `text`."""
    return _term_pattern(term).search(text) is not None


def rank(jobs: list[Job], config: Config) -> list[Job]:
    """Filter out unwanted jobs, score the rest, and return them best-first."""
    ranking = config.ranking
    kept: list[Job] = []
    for job in jobs:
        if _is_excluded(job, config):
            continue
        if _is_unpaid_internship(job):
            continue
        if _too_old(job, ranking.max_age_days):
            continue
        if ranking.drop_if_swedish_required and requires_swedish(
            f"{job.title} {job.description}"
        ):
            continue
        # Swedish ad text, or a Swedish title (LinkedIn ads have no text at all).
        if ranking.drop_swedish_written and (
            is_swedish_written(f"{job.title} {job.description}")
            or has_swedish_title(job.title)
        ):
            continue
        if ranking.location_filter and _wrong_location(job, config):
            continue
        job.is_swedish_ad = is_swedish_written(
            f"{job.title} {job.description}"
        ) or has_swedish_title(job.title)
        job.city_unknown = _city_unknown(job)
        job.years_required = required_years(f"{job.title} {job.description}")
        gap = _experience_gap(job, config)
        if gap and ranking.drop_over_experience:
            continue
        job.experience_stretch = gap > 0
        job.is_consultancy = _is_consultancy(job)
        job.keyword_score = _keyword_score(job, config)  # also fills score_reasons
        kept.append(job)

    # Rescale each raw signal to a 0-100 percentile within this batch, so the
    # blend weights control real influence regardless of the signals' raw scales.
    _assign_norms(kept)
    for job in kept:
        job.score = _blend(job, config.blend)
        if job.is_swedish_ad and ranking.swedish_ad_penalty:
            job.score = max(0.0, job.score - ranking.swedish_ad_penalty)
            job.score_reasons.append(f"swedish ad -{ranking.swedish_ad_penalty:g}")
    kept.sort(key=lambda j: j.score, reverse=True)
    return kept


def _assign_norms(jobs: list[Job]) -> None:
    """Set keyword_norm / semantic_norm as within-batch percentiles (0-100)."""
    if not jobs:
        return
    keyword_pct = _percentiles([j.keyword_score or 0.0 for j in jobs])
    has_semantic = any(j.semantic_score is not None for j in jobs)
    semantic_pct = _percentiles([j.semantic_score or 0.0 for j in jobs]) if has_semantic else None
    for i, job in enumerate(jobs):
        job.keyword_norm = keyword_pct[i]
        job.semantic_norm = semantic_pct[i] if semantic_pct is not None else None
        if job.semantic_norm is not None:
            job.score_reasons.append(f"cv match {job.semantic_norm:.0f}th pct")


def _percentiles(values: list[float]) -> list[float]:
    """Map each value to its percentile rank (0-100) among all values.

    Ties share the average rank; the min maps to 0 and the max to 100. This
    makes the semantic signal (tiny cosine numbers) comparable to the keyword
    signal (tens of points) before they're blended.
    """
    n = len(values)
    if n == 1:
        return [100.0]
    ordered = sorted(values)
    out: list[float] = []
    for value in values:
        low = bisect.bisect_left(ordered, value)   # count strictly less
        high = bisect.bisect_right(ordered, value)  # count <= value
        midrank = (low + high - 1) / 2               # average 0-based rank for ties
        out.append(midrank / (n - 1) * 100)
    return out


def _blend(job: Job, blend: Blend) -> float:
    """Combine the available normalized (0-100) signals using config weights.

    Keyword is always present. Semantic (CV similarity) and relevance join only
    when available. Weights are renormalized over whatever's present, so dropping
    a signal shifts its share to the others rather than shrinking the score.
    """
    parts: list[tuple[float, float]] = [(blend.keyword, job.keyword_norm or 0.0)]
    if job.semantic_norm is not None:
        parts.append((blend.semantic, job.semantic_norm))
    if job.relevance_prob is not None:
        parts.append((blend.relevance, job.relevance_prob * 100))

    total_weight = sum(weight for weight, _ in parts)
    if total_weight <= 0:
        return job.keyword_norm or 0.0
    return sum(weight * value for weight, value in parts) / total_weight


def _experience_gap(job: Job, config: Config) -> int:
    """Years demanded beyond what you have (0 when within reach or disabled).

    `max_years_experience: 0` turns the whole thing off, matching how
    `max_age_days: 0` disables the age cutoff.
    """
    max_years = config.ranking.max_years_experience
    if max_years <= 0:
        return 0
    return seniority_gap(job.years_required, max_years)


def _wrong_location(job: Job, config: Config) -> bool:
    """True if taking this job would mean showing up at an office you can't reach.

    The rule: a wanted city (on-site or hybrid, doesn't matter), or fully remote
    with no office anywhere, but remote only when "Remote" is in `locations`
    (he removed it 2026-12-10: Stockholm or Uppsala only). Everything else goes:
    a hybrid role in Göteborg is a Göteborg job however few days it asks for.

    When the location field is blank we read the ad text instead of guessing;
    an unnamed city is not an excuse to show a job you can't take. But when
    there is no text either (LinkedIn ads on GitHub, 2026-12-17) there is
    nothing to judge, so the job stays and is badged `city_unknown`.
    """
    if job.remote and _wants_remote(config):  # remote.py rejects hybrid wording
        return False
    if job.location.strip():
        return not _matches_location(job, config)
    if _city_unknown(job):
        return False
    return not _mentions_wanted_location(job, config)


def _city_unknown(job: Job) -> bool:
    """True when neither the location field nor any ad text can tell the city."""
    return not job.location.strip() and not job.description.strip()


def _wants_remote(config: Config) -> bool:
    """True if "Remote" is one of the configured locations."""
    return any(wanted.lower() == "remote" for wanted in config.locations)


def _mentions_wanted_location(job: Job, config: Config) -> bool:
    """True if the ad's text names one of your cities (used when there's no
    location field — plenty of ads say 'based in Stockholm' in the body)."""
    text = f"{job.title} {job.description}".lower()
    return any(
        _contains(wanted.lower(), text)
        for wanted in config.locations
        if wanted.lower() != "remote"
    )


def _searchable_text(job: Job) -> tuple[str, str]:
    """Return (title_text, body_text), both lowercased, for term matching."""
    title = job.title.lower()
    body = f"{job.description} {job.location}".lower()
    return title, body


def _full_haystack(job: Job) -> str:
    """Title + description + location + company, lowercased, all in one string.

    Company name is included so a term like "consulting" also catches
    consultancy firms by name, not just ads that use the word in their text.
    """
    title, body = _searchable_text(job)
    return f"{title} {body} {job.company.lower()}"


def _is_consultancy(job: Job) -> bool:
    """True if the ad or company reads as a consultancy/staffing role."""
    haystack = _full_haystack(job)
    return any(_contains(term, haystack) for term in _CONSULTANCY_TERMS)


def _is_unpaid_internship(job: Job) -> bool:
    """True for an internship that doesn't clearly say it is paid."""
    haystack = _full_haystack(job)
    if not any(_contains(term, haystack) for term in _INTERNSHIP_TERMS):
        return False
    salary = (job.salary or "").lower()
    if any(_contains(term, f"{haystack} {salary}") for term in _UNPAID_TERMS):
        return True
    return not (salary.strip() or any(_contains(term, haystack) for term in _PAID_TERMS))


def _is_excluded(job: Job, config: Config) -> bool:
    """Drop rules: excluded term anywhere, excluded term in the title, or no
    required term present."""
    ranking = config.ranking
    title, _ = _searchable_text(job)
    haystack = _full_haystack(job)
    # Senior words that no early-career word can rescue ("Associate Director").
    if any(_contains(term, title) for term in ranking.always_excluded_titles):
        return True
    # Title-only exclusion — the right tool for seniority filtering — unless
    # the title also marks the role as early-career.
    if any(_contains(term, title) for term in ranking.excluded_titles) and not any(
        _contains(term, title) for term in ranking.excluded_title_exceptions
    ):
        return True
    # Unwanted roles at any level, unless the title also names a wanted role.
    if any(_contains(term, title) for term in ranking.excluded_roles) and not any(
        _contains(term, title) for term in ranking.excluded_role_exceptions
    ):
        return True
    # Gated titles (e.g. coordinator) stay only when the ad is on-topic.
    if any(_contains(term, title) for term in ranking.titles_needing_topic) and not any(
        _contains(term, haystack) for term in ranking.topic_terms
    ):
        return True
    if any(_contains(term, haystack) for term in ranking.excluded):
        return True
    # Drop when required terms are configured but none is present.
    # bool(...) keeps the return type a plain bool (an empty list is falsy but not False).
    return bool(ranking.required) and not any(
        _contains(term, haystack) for term in ranking.required
    )


def _keyword_score(job: Job, config: Config) -> float:
    """Compute a 0-100 keyword score and populate `job.score_reasons`."""
    ranking = config.ranking
    title, body = _searchable_text(job)
    reasons: list[str] = []
    score = 0.0

    # Positive terms: a match in the title counts double (it's a stronger signal).
    for term, weight in ranking.positive.items():
        if _contains(term, title):
            score += weight * 2
            reasons.append(f"title: {term} +{weight * 2:g}")
        elif _contains(term, body):
            score += weight
            reasons.append(f"{term} +{weight:g}")

    # Negative terms: subtract wherever they appear (title, description, or
    # company name — see _full_haystack).
    haystack = _full_haystack(job)
    for term, weight in ranking.negative.items():
        if _contains(term, haystack):
            score -= weight
            reasons.append(f"{term} -{weight:g}")

    # Recency: linearly more points the fresher the posting is.
    recency = _recency_boost(job, ranking.recency_days)
    if recency:
        score += recency
        reasons.append(f"recent +{recency:.0f}")

    # Remote and preferred-location boosts.
    if job.remote and ranking.remote_boost:
        score += ranking.remote_boost
        reasons.append(f"remote +{ranking.remote_boost:g}")
    if _matches_location(job, config):
        score += LOCATION_BOOST
        reasons.append(f"location +{LOCATION_BOOST:g}")

    # Over-experienced ads sink rather than disappear: you'd still apply to a
    # great role asking for one more year than you have.
    gap = _experience_gap(job, config)
    if gap:
        penalty = gap * ranking.experience_penalty
        score -= penalty
        reasons.append(f"wants {job.years_required}y exp -{penalty:g}")

    job.score_reasons = reasons
    return _clamp(score, 0.0, 100.0)


def _too_old(job: Job, max_age_days: int) -> bool:
    """True if the posting is older than `max_age_days` (0 disables the filter).

    Jobs with no posting date are kept — we don't drop what we can't measure.
    """
    if max_age_days <= 0 or job.posted_at is None:
        return False
    posted = job.posted_at
    if posted.tzinfo is None:  # treat naive timestamps as UTC
        posted = posted.replace(tzinfo=UTC)
    age_days = (datetime.now(UTC) - posted).total_seconds() / 86400
    return age_days > max_age_days


def _recency_boost(job: Job, recency_days: int) -> float:
    """Full RECENCY_MAX for a brand-new post, fading to 0 at `recency_days`."""
    if job.posted_at is None or recency_days <= 0:
        return 0.0
    now = datetime.now(UTC)
    posted = job.posted_at
    if posted.tzinfo is None:  # treat naive timestamps as UTC
        posted = posted.replace(tzinfo=UTC)
    age_days = (now - posted).total_seconds() / 86400
    if age_days < 0 or age_days > recency_days:
        return 0.0
    return RECENCY_MAX * (1 - age_days / recency_days)


# Indeed names the county by its letter code, not its name: "Solna, AB, SE"
# is Solna in Stockholms län. Found 2026-12-17: Saab and SEB ads in Solna were
# dropped as "wrong city". Codes are the official Swedish county letters.
# On GitHub the country comes as "Sweden" instead ("Solna, AB, Sweden"),
# so both endings are accepted.
_INDEED_COUNTY_CODES = {"stockholm": "AB", "uppsala": "C"}


def _matches_location(job: Job, config: Config) -> bool:
    """True if any configured non-remote location appears in the job's location."""
    location = job.location.lower()
    for wanted in config.locations:
        w = wanted.lower()
        if w == "remote":
            continue
        if w in location:
            return True
        code = _INDEED_COUNTY_CODES.get(w)
        if (
            code
            and job.source == "indeed"
            and re.search(rf"(?:^|,\s*){code},\s*(?:SE|Sweden)$", job.location.strip())
        ):
            return True
    return False


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
