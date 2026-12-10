"""Swedish detection used by two filters.

- `requires_swedish` (for `drop_if_swedish_required`): an ad that *states*
  Swedish as a requirement. "Svenska är meriterande" means a plus, not a demand.
- `is_swedish_written` (for `drop_swedish_written`, his rule since 2026-12-07):
  an ad *written* in Swedish, which he treats as requiring Swedish even when it
  never says so.
"""

from __future__ import annotations

import pytest

from job_hunter.language import has_swedish_title, is_swedish_written, requires_swedish

# --- is the ad written in Swedish? (restored from pre-4f98820 is_english) -----

ENGLISH_AD = """
We are looking for a data scientist to join our team in Stockholm. You will
work with machine learning models and you will be responsible for the whole
pipeline. This is a great opportunity for you to grow with us and our clients.
"""

SWEDISH_AD = """
Vi söker en dataanalytiker som vill arbeta med maskininlärning hos oss i
Stockholm. Du kommer att arbeta med hela kedjan och det är en stor fördel om du
har erfarenhet av Python. Vi erbjuder dig en trygg anställning och bra förmåner.
"""


def test_detects_a_swedish_written_ad() -> None:
    assert is_swedish_written(SWEDISH_AD) is True


def test_english_ad_is_not_swedish_written() -> None:
    assert is_swedish_written(ENGLISH_AD) is False


def test_english_ad_with_a_swedish_sign_off_stays_english() -> None:
    """Platsbanken ads often end with one Swedish line; the bulk decides."""
    assert is_swedish_written(ENGLISH_AD + " Välkommen med din ansökan!") is False


def test_short_text_is_not_judged() -> None:
    """Under the word threshold we can't tell, so we don't drop a real job on a
    coin flip."""
    assert is_swedish_written("Vi söker en utvecklare") is False


def test_empty_text_is_not_swedish_written() -> None:
    assert is_swedish_written("") is False


def test_swedish_letters_do_not_break_tokenizing() -> None:
    """å/ä/ö must count as word characters, or Swedish stopwords never match."""
    assert is_swedish_written("är för på av det " * 10) is True


# --- is the TITLE Swedish? (2026-12-10) ---------------------------------------
# LinkedIn ads arrive with no text at all, so the title is all there is. His
# rule: "if the title is in swedish, the ad is in swedish".


@pytest.mark.parametrize(
    "title",
    [
        # The bottom of his live list on 2026-12-10, all LinkedIn, no text.
        "AI-Utvecklare",
        "Projektkoordinator inom industri",
        "Projektkoordinator till nytt Centrum för medicinsk strålning",
        "Kvalitetssamordnare Projekt till Cramo",
        "Projektledare",
        "Kund- och affärssamordnare till Södertörns Fjärrvärme",
        "Projektledare Innovation & Portfolio",
        # English job name, Swedish wording (how Swedish recruiters write titles).
        "Data Scientist till Olink",
        "Data Engineer inom Data & AI",
        # Missed by the first test word list, added after the history check.
        "Cybersäkerhetsrådgivare – Cybersäkerhet & kommunikation",
        "Postdoktor i AI-driven spatial biologi i den mänskliga tarmen",
        "Prisaktuarie, Företagsmarknad",
        # Slipped through the first live stats run (2026-12-10).
        "Bioinformatiker, tidsbegränsad",
        "Statistiker",
        "Analyst, vikariat",
    ],
)
def test_swedish_titles_are_detected(title: str) -> None:
    assert has_swedish_title(title) is True


@pytest.mark.parametrize(
    "title",
    [
        "Applied AI Engineer",
        "Data Scientist",
        "Machine Learning Engineer, Malmö",  # å/ä/ö in a city name is not Swedish
        "AI Engineer, Södertälje",
        "Medical Data Scientist",  # "med" only counts as a whole word
        "Software Engineer - Machine Learning or Computer Vision",
        "Junior Cloud RAN Layer 1 SW Developer",
        "Research Engineer in Robotics, Perception and Learning",
        "Associate Project Manager",
        "Project Coordinator",
    ],
)
def test_english_titles_are_not_flagged(title: str) -> None:
    assert has_swedish_title(title) is False


# --- does the ad state Swedish as a requirement? -------------------------------

# --- ads that genuinely rule you out -----------------------------------------

DEMANDS = [
    "Du behärskar svenska i tal och skrift.",
    "Vi söker dig som talar flytande svenska och engelska.",
    "Krav: goda kunskaper i svenska.",
    "Svenska språket är ett krav för tjänsten.",
    "You must be fluent in Swedish and English.",
    "Fluency in Swedish is required for this role.",
    "Professional proficiency in Swedish.",
    "Swedish is a must — you will work with local customers.",
    "We are looking for a native Swedish speaker.",
]

# --- ads that are still open to you ------------------------------------------

OPEN = [
    # Swedish-written, but never asks for the language.
    "Vi söker en dataanalytiker som vill arbeta med maskininlärning hos oss i "
    "Stockholm. Du kommer att arbeta med hela kedjan och det är en stor fördel "
    "om du har erfarenhet av Python.",
    # Explicitly a plus, not a requirement.
    "Svenska är meriterande men inget krav.",
    "Kunskaper i svenska är meriterande.",
    "Swedish is a plus but not required.",
    "Knowledge of Swedish is an advantage.",
    "Det är en fördel om du talar svenska.",
    # "svenska" as a nationality/market word, not a language skill.
    "Vi levererar lösningar till svenska kunder över hela landet.",
    "We are a Swedish company headquartered in Uppsala.",
    "You will analyse data from the Swedish market.",
    # Plain English ad with no mention at all.
    "We are looking for a data scientist to join our team in Stockholm.",
]


@pytest.mark.parametrize("text", DEMANDS)
def test_detects_a_stated_requirement(text: str) -> None:
    assert requires_swedish(text) is True


@pytest.mark.parametrize("text", OPEN)
def test_keeps_ads_that_do_not_demand_swedish(text: str) -> None:
    assert requires_swedish(text) is False


def test_requirement_elsewhere_still_counts() -> None:
    """A softener attached to some *other* perk must not excuse a real demand
    further down the ad."""
    text = (
        "Erfarenhet av Kubernetes är meriterande. "
        "Vi erbjuder flexibla arbetstider och friskvårdsbidrag. "
        "Du talar och skriver obehindrat på svenska."
    )
    assert requires_swedish(text) is True


def test_empty_text_is_not_a_requirement() -> None:
    assert requires_swedish("") is False


def test_softener_in_a_list_heading_still_counts() -> None:
    """Swedish ads often soften a whole bullet list from its heading."""
    text = "Meriterande:\n• Erfarenhet av Azure\n• Svenska i tal och skrift"
    assert requires_swedish(text) is False


# Phrasings found in real Platsbanken ads that earlier versions of the pattern
# missed — each one genuinely rules you out.
@pytest.mark.parametrize(
    "text",
    [
        "Kommunicerar väl på svenska och engelska",
        "Då våra kunder pratar svenska behöver du behärska båda språken i tal och skrift",
        "Ability to communicate confidently in Swedish",
    ],
)
def test_real_ad_phrasings_are_caught(text: str) -> None:
    assert requires_swedish(text) is True
