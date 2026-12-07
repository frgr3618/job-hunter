"""Work out how many years of experience an ad is asking for.

Job ads bury this in prose ("At least 3 years of experience in a similar role"),
so we pull it out with a small set of patterns rather than a model — it's a
narrow, well-defined extraction and a regex is honest about what it does.

His rules (2026-12-07), which replaced a more lenient August design:

1. When an ad names several figures the **largest** counts, even a "nice to
   have": "5+ years in software, including 2-3 years with LLMs" means 5. A
   range counts by its low end, so "0-3 years" and "2-4 years" stay open.
2. A figure counts whether or not the word "experience" is nearby ("5+ years
   in software", "Minimum 4 years as a data scientist"). Until 2026-12-07 it
   needed such a word, and those ads slipped through. What is skipped instead
   is a figure that is clearly about something else: the contract or position
   length, company history, growth, awards, age.
3. Vague amounts that clearly mean more than a couple of years ("several
   years", "many years", "flera års") count as 3. "A few years" does not count:
   he keeps those.
4. Company self-description ("we have 10 years of experience in the industry")
   is skipped: a boast about them, not a requirement on you. A "we" sentence
   that also says "you" ("We believe you have 5+ years") is about you.
"""

from __future__ import annotations

import re

# A figure followed by a years unit: "3 years", "3+ years", "2-4 years", "3 år".
_YEARS = re.compile(
    # "års" is the Swedish genitive ("3 års erfarenhet"), hence the optional s.
    r"(\d{1,2})\s*(?:\+|\s*[-–]\s*\d{1,2})?\s*\+?\s*(?:years?|yrs?|års?)\b",
    re.IGNORECASE,
)

# Vague amounts that mean more than a couple of years. Read as _VAGUE_YEARS.
_VAGUE_MANY = re.compile(
    r"\b(?:several|many|multiple|numerous|a\s+number\s+of)\s+years?\b"
    r"|\b(?:flera|många)\s+års?\b|\bflerårig",
    re.IGNORECASE,
)
_VAGUE_YEARS = 3

# The company describing itself: "we/our/company ..." shortly before the figure,
# unless the same stretch says "you" ("We believe you have 5+ years").
_ABOUT_THE_COMPANY = re.compile(
    r"\b(?:we|our|us|company|team)\b(?:(?!\byou|\bdu\b|\bdig\b)[^.]){0,30}$"
    r"|\b(?:founded|established|since|in business)\b",
    re.IGNORECASE,
)

# Anywhere in the same sentence: the figure is about the job's length.
_ABOUT_THE_JOB_LENGTH = re.compile(
    r"contract|fixed[- ]term|temporary|position is for|employed for|employment period"
    r"|duration|doctoral studies|visstid|tidsbegränsad|anställningen är",
    re.IGNORECASE,
)
# Right before the figure: a point in time, an age, or a degree's length
# ("over the past 3 years", "aged 3", "Bachelor's degree (3 years)").
_TIME_OR_DEGREE_BEFORE = re.compile(
    r"\b(?:past|last|next|coming|first|aged?|in)\s*$|(?:degree|programme|program)\s*\(?\s*$",
    re.IGNORECASE,
)
# Right after the figure: not experience ("3 years ago", "5 years of growth",
# "3 years in a row", "3 years of university studies").
_NOT_EXPERIENCE_AFTER = re.compile(
    r"^\s*(?:ago|old|in a row|running|from now|of (?:growth|history|operations?\b)"
    r"|of (?:university |college |academic |higher )?(?:studies|study|education))",
    re.IGNORECASE,
)

# A sentence (or bullet) boundary: the checks above stay inside one sentence.
_SENTENCE_END = re.compile(r"[.!?;\n•]")

# How much text either side of the figure we read for those checks.
_WINDOW = 120

# Anything outside this range is a date, a headcount, or a typo — not a
# requirement. ("100 years of combined experience", "20 years" for a junior role.)
_MIN_PLAUSIBLE = 1
_MAX_PLAUSIBLE = 15


def required_years(text: str) -> int | None:
    """Largest years-of-experience figure the ad asks for, or None if unstated."""
    if not text:
        return None
    found: list[int] = []
    for match in _YEARS.finditer(text):
        years = int(match.group(1))  # a range's low end
        if _MIN_PLAUSIBLE <= years <= _MAX_PLAUSIBLE and _is_requirement(text, match):
            found.append(years)
    for match in _VAGUE_MANY.finditer(text):
        if _is_requirement(text, match):
            found.append(_VAGUE_YEARS)
    return max(found) if found else None


def _is_requirement(text: str, match: re.Match[str]) -> bool:
    """False when the figure's own sentence shows it isn't asked of you."""
    start, end = match.start(), match.end()
    lo = max(0, start - _WINDOW)
    boundaries = [m.end() for m in _SENTENCE_END.finditer(text, lo, start)]
    before = text[boundaries[-1] if boundaries else lo : start]
    stop = _SENTENCE_END.search(text, end, end + _WINDOW)
    after = text[end : stop.start() if stop else end + _WINDOW]
    if _ABOUT_THE_COMPANY.search(before):
        return False
    if _ABOUT_THE_JOB_LENGTH.search(before + after):
        return False
    if _TIME_OR_DEGREE_BEFORE.search(before):
        return False
    return not _NOT_EXPERIENCE_AFTER.search(after)


def seniority_gap(years_required: int | None, max_years: int) -> int:
    """How many years beyond `max_years` the ad demands (0 if it's within reach).

    `max_years` is what you can credibly claim. A gap of 0 means the ad is fair
    game; a gap of 3 means it's asking for meaningfully more than you have.
    """
    if years_required is None or max_years < 0:
        return 0
    return max(0, years_required - max_years)
