"""Pulling a years-of-experience requirement out of ad prose."""

from __future__ import annotations

import pytest

from job_hunter.experience import required_years, seniority_gap


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("At least 3 years of experience in a similar role", 3),
        ("Minimum 5 years of experience in software engineering", 5),
        ("3+ years of hands-on experience with deep learning", 3),
        ("2-4 years of experience working with deep learning", 2),  # ranges: take the floor
        ("2–4 years of experience", 2),  # en dash
        ("You have 4 yrs experience building data pipelines", 4),
        ("Vi söker dig med 3 års erfarenhet av Python", 3),
        ("At least 2-3 years of work experience as a data scientist", 2),
    ],
)
def test_extracts_the_requirement(text: str, expected: int) -> None:
    assert required_years(text) == expected


def test_largest_figure_wins() -> None:
    """His rule (2026-12-07, replacing 'lowest figure wins'): any stated figure
    above his cap rules the ad out, even a 'nice to have'."""
    ad = (
        "Required: 2 years of experience with Python. "
        "Nice to have: 8 years of Kubernetes experience."
    )
    assert required_years(ad) == 8


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Real ads that slipped through on 2026-12-07.
        ("5+ years in software and/or ML engineering, including at least 2–3 years "
         "working with LLM/GenAI systems in production.", 5),  # Sambla, live #1
        ("5+ years in HR, ideally in HR operations, HR systems, or HR technology", 5),  # Tacton
        ("Several years of experience in software and backend development, "
         "preferably with Python.", 3),  # Veritaz
        ("Several years of experience as a DevOps Engineer, Cloud Engineer", 3),  # Veritaz
        # Same patterns, other wordings: no word "experience" near the figure.
        ("Minimum 4 years as a data scientist.", 4),
        ("At least 5 years of professional Python development.", 5),
        ("You have 3+ years in a similar role.", 3),
        ("Many years of hands-on work with Kubernetes.", 3),
        ("Multiple years in a product team.", 3),
        ("Flera års erfarenhet av Python.", 3),
        # Ranges still count by their low end: "0 to 3 is ok".
        ("0-3 years of experience with Python.", None),
        ("2-4 years in a similar role.", 2),
    ],
)
def test_requirements_without_the_word_experience_are_read(
    text: str, expected: int | None
) -> None:
    assert required_years(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "This is a 3 year fixed-term contract.",
        "The position is for 4 years of full-time doctoral studies.",
        "The team has grown fivefold over the past 3 years.",
        "Named one of Sweden's best workplaces 3 years in a row.",
        "5 years of growth in the Nordic market.",
        # His decision (2026-12-07): "a few years" is kept (Lidl Data Scientist).
        "You also have a few years of experience in a similar role.",
    ],
)
def test_figures_that_are_not_a_requirement_on_you(text: str) -> None:
    assert required_years(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "We are looking for a curious data scientist to join us.",
        "A degree in computer science or equivalent.",
    ],
)
def test_no_requirement_stated(text: str) -> None:
    assert required_years(text) is None


def test_company_boasting_is_not_a_requirement() -> None:
    """'We have 10 years of experience' says nothing about what they want."""
    assert required_years("We have 10 years of experience serving Nordic retailers.") is None


def test_contract_length_is_not_a_requirement() -> None:
    """Since 2026-12-07 a figure counts without the word 'experience' nearby,
    so contract wording has to be recognised explicitly."""
    assert required_years("This is a 3 year fixed-term contract.") is None


def test_implausible_figures_are_ignored() -> None:
    assert required_years("Our team has 100 years of combined experience") is None
    assert required_years("0 years of experience needed") is None


# --- the gap -----------------------------------------------------------------


def test_gap_is_zero_when_within_reach() -> None:
    assert seniority_gap(2, 2) == 0
    assert seniority_gap(1, 2) == 0


def test_gap_counts_only_the_excess() -> None:
    assert seniority_gap(5, 2) == 3


def test_unstated_requirement_is_no_gap() -> None:
    """Silence isn't a barrier — plenty of junior-friendly ads never say."""
    assert seniority_gap(None, 2) == 0

