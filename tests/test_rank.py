"""Filtering, keyword scoring, percentile normalization, and the blend.

This is the heart of the project — the part that decides what you actually see
each morning — so it gets the most coverage.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from conftest import days_ago, make_job
from job_hunter.config import Blend, Config, Ranking
from job_hunter.rank import _blend, _percentiles, rank


def cfg(locations: list[str] | None = None, **ranking: Any) -> Config:
    """A Config with only the ranking rules a given test cares about."""
    return Config(locations=locations or [], ranking=Ranking(**ranking))


# --- filters -----------------------------------------------------------------


def test_excluded_title_drops_the_job() -> None:
    jobs = [make_job(title="Senior Data Scientist")]
    assert rank(jobs, cfg(excluded_titles=["senior"])) == []


def test_title_exception_overrides_an_excluded_title_word() -> None:
    """'manager' is excluded, but an early-career programme with 'manager' in
    its title is exactly the kind of job he wants, so it survives."""
    rules = cfg(excluded_titles=["manager"], excluded_title_exceptions=["early career"])
    kept = make_job(title="Product Manager, Early Career Program")
    dropped = make_job(title="Data Science Manager")
    assert rank([kept, dropped], rules) == [kept]


@pytest.mark.parametrize(
    ("title", "kept"),
    [
        # "manager" freed 2026-12-17 (his words: platforms match title words
        # literally, many entry-level project manager ads have no junior word).
        ("Data Science Manager", True),
        ("Chef för AI och data", False),
        ("AI Architect", False),
        ("Director of Data", False),
        ("Senior Data Scientist", False),
        ("Product Manager, Early Career Program", True),
        ("Junior Data Manager", True),
        ("Data Scientist", True),
    ],
)
def test_shipped_config_title_rules(title: str, kept: bool) -> None:
    """His rule (2026-10-21): seniority words in the title remove the ad even
    when no years are stated, unless the title also marks it as early-career."""
    config = Config.load(Path("config.yaml"))
    job = make_job(title=title, location="Stockholm")
    assert (len(rank([job], config)) == 1) is kept


@pytest.mark.parametrize(
    ("title", "description", "salary", "kept"),
    [
        ("Data Science Internship", "Join our team.", None, False),
        ("Data Science Internship", "This is a paid internship.", None, True),
        # English title: since 2026-12-10 a Swedish title ("Praktik inom data") is
        # dropped by the Swedish rule before the pay check even runs.
        ("Data Science Internship", "Betald praktik i sex månader.", None, True),
        ("Data Science Internship", "Join our team.", "30 000 SEK/month", True),
        ("Praktik inom AI", "Obetald praktik under våren.", None, False),
        ("Data Science Internship", "Paid internship.", "Unpaid", False),
        ("Data Science Internship", "Paid internship, unpaid the first month.", None, False),
        ("AI-praktik", "LIA-praktik för YH-studenter, betald praktik.", None, False),
        ("Data Scientist", "Python and SQL.", None, True),  # not an internship
    ],
)
def test_shipped_config_keeps_only_paid_internships(
    title: str, description: str, salary: str | None, kept: bool
) -> None:
    """His rule (2026-10-21): internships only if paid. A paid cue keeps one;
    an unpaid cue always wins, even when a paid cue is there too."""
    config = Config.load(Path("config.yaml"))
    job = make_job(title=title, location="Stockholm", description=description, salary=salary)
    assert (len(rank([job], config)) == 1) is kept


@pytest.mark.parametrize(
    ("location", "kept"),
    [
        ("Göteborg, Västra Götalands län", False),  # removed 2026-12-07
        ("Gothenburg, Västra Götaland County, Sweden", False),  # LinkedIn spelling
        ("Solna, Stockholms län", True),
        ("Uppsala", True),
        ("Mölndal, Västra Götalands län", False),  # known limit: suburb not named
        ("Malmö, Skåne län", False),
    ],
)
def test_shipped_config_locations(location: str, kept: bool) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(location=location)
    assert (len(rank([job], config)) == 1) is kept


def test_excluded_title_ignores_the_description() -> None:
    """A junior role that merely mentions a senior colleague must survive — this
    is exactly why excluded_titles is separate from excluded."""
    jobs = [make_job(title="Data Scientist", description="You report to a senior lead.")]
    assert len(rank(jobs, cfg(excluded_titles=["senior", "lead"]))) == 1


def test_excluded_term_matches_the_company_name() -> None:
    """Excluding 'consulting' should drop consultancy firms, not just ads that
    happen to use the word."""
    jobs = [make_job(company="Nordic Consulting AB")]
    assert rank(jobs, cfg(excluded=["consulting"])) == []


def test_consultancy_term_no_longer_drops_the_job() -> None:
    """consultant/consulting used to be a hard exclude; now it's a soft penalty
    only — the job must survive filtering."""
    jobs = [make_job(description="We are a leading IT consulting firm.")]
    assert len(rank(jobs, cfg(negative={"consulting": 20}))) == 1


def test_consultancy_term_is_penalized() -> None:
    job = make_job(description="Looking for a data consultant.")
    ranked = rank([job], cfg(negative={"consultant": 20}))
    assert ranked[0].keyword_score == 0
    assert "consultant -20" in ranked[0].score_reasons


def test_consultancy_flag_set_from_description() -> None:
    job = make_job(description="Looking for a data consultant.")
    ranked = rank([job], cfg())
    assert ranked[0].is_consultancy is True


def test_consultancy_flag_matches_company_name() -> None:
    """Flag a consultancy by company name too, same as the old excluded-term
    behaviour — an ad whose text never says "consulting" but whose employer
    is one should still be flagged."""
    job = make_job(company="Nordic Consulting AB", description="We build things.")
    ranked = rank([job], cfg())
    assert ranked[0].is_consultancy is True


def test_non_consultancy_flag_is_false() -> None:
    job = make_job(company="Acme AB", description="We build things.")
    ranked = rank([job], cfg())
    assert ranked[0].is_consultancy is False


def test_required_term_missing_drops_the_job() -> None:
    jobs = [make_job(description="We use Java and Spring.")]
    assert rank(jobs, cfg(required=["python"])) == []


def test_required_term_present_keeps_the_job() -> None:
    jobs = [make_job(description="We use Python daily.")]
    assert len(rank(jobs, cfg(required=["python"]))) == 1


def test_empty_required_list_keeps_everything() -> None:
    assert len(rank([make_job()], cfg(required=[]))) == 1


def test_swedish_ad_without_a_language_demand_is_kept() -> None:
    """The requirement filter on its own only reacts to a *stated* demand. (Since
    2026-12-07 the shipped config also drops Swedish-written ads, but through the
    separate `drop_swedish_written` setting, tested further down.)"""
    swedish = make_job(
        description=(
            "Vi söker en analytiker som vill arbeta med maskininlärning hos oss. "
            "Du kommer att arbeta med hela kedjan och det är en fördel om du har "
            "erfarenhet av Python. Vi erbjuder dig en trygg anställning."
        )
    )
    assert len(rank([swedish], cfg(drop_if_swedish_required=True))) == 1


def test_stated_swedish_requirement_drops_the_job() -> None:
    demanding = make_job(description="Du behärskar svenska i tal och skrift.")
    assert rank([demanding], cfg(drop_if_swedish_required=True)) == []


def test_old_postings_are_dropped() -> None:
    jobs = [make_job(posted_at=days_ago(45))]
    assert rank(jobs, cfg(max_age_days=30)) == []


def test_max_age_zero_disables_the_filter() -> None:
    jobs = [make_job(posted_at=days_ago(400))]
    assert len(rank(jobs, cfg(max_age_days=0))) == 1


def test_undated_postings_are_kept() -> None:
    """We don't drop what we can't measure."""
    jobs = [make_job(posted_at=None)]
    assert len(rank(jobs, cfg(max_age_days=30))) == 1


# --- keyword scoring ---------------------------------------------------------


def test_short_terms_match_whole_words_only() -> None:
    """The bug this guards: 'ai' scoring inside 'available' or 'training'."""
    job = make_job(title="Data Scientist", description="Several positions available.")
    ranked = rank([job], cfg(positive={"ai": 20}))
    assert ranked[0].keyword_score == 0


def test_short_terms_still_match_when_standalone() -> None:
    job = make_job(title="Data Scientist", description="Work on AI systems.")
    ranked = rank([job], cfg(positive={"ai": 20}))
    assert ranked[0].keyword_score == 20


def test_multi_word_terms_match() -> None:
    job = make_job(description="Applied machine learning work.")
    ranked = rank([job], cfg(positive={"machine learning": 12}))
    assert ranked[0].keyword_score == 12


def test_title_matches_count_double() -> None:
    in_title = rank([make_job(title="Python Developer")], cfg(positive={"python": 15}))
    in_body = rank([make_job(description="We use python")], cfg(positive={"python": 15}))
    assert in_title[0].keyword_score == 30
    assert in_body[0].keyword_score == 15


def test_title_match_does_not_double_count_the_body() -> None:
    """A term in both title and body scores the title value once, not both."""
    job = make_job(title="Python Developer", description="python python python")
    ranked = rank([job], cfg(positive={"python": 15}))
    assert ranked[0].keyword_score == 30


def test_negative_terms_subtract() -> None:
    job = make_job(description="Requires a security clearance.")
    ranked = rank([job], cfg(positive={"security": 30}, negative={"clearance": 10}))
    assert ranked[0].keyword_score == 20


def test_score_never_goes_negative() -> None:
    job = make_job(description="legacy php codebase")
    ranked = rank([job], cfg(negative={"php": 500}))
    assert ranked[0].keyword_score == 0


def test_score_is_capped_at_100() -> None:
    job = make_job(title="Python Python", description="python")
    ranked = rank([job], cfg(positive={"python": 90}))
    assert ranked[0].keyword_score == 100


def test_remote_boost_applies() -> None:
    ranked = rank([make_job(remote=True)], cfg(remote_boost=10))
    assert ranked[0].keyword_score == 10


def test_location_boost_applies() -> None:
    job = make_job(location="Stockholm, Stockholms län")
    ranked = rank([job], cfg(locations=["Stockholm", "Remote"]))
    assert ranked[0].keyword_score == 8  # LOCATION_BOOST


def test_remote_pseudo_location_is_not_matched_as_text() -> None:
    """'Remote' in locations is a preference, not a city — it must not award the
    location boost to an on-site job whose address contains the word."""
    job = make_job(location="Stockholm")
    ranked = rank([job], cfg(locations=["Remote"]))
    assert ranked[0].keyword_score == 0


def test_fresher_postings_score_higher() -> None:
    fresh = rank([make_job(posted_at=days_ago(0))], cfg(recency_days=30))
    stale = rank([make_job(posted_at=days_ago(25))], cfg(recency_days=30))
    assert fresh[0].keyword_score > stale[0].keyword_score


def test_recency_boost_expires() -> None:
    ranked = rank([make_job(posted_at=days_ago(60))], cfg(recency_days=30))
    assert ranked[0].keyword_score == 0


def test_score_reasons_explain_the_score() -> None:
    """The tooltip in the viewer reads these, so an unexplained score is a bug."""
    job = make_job(title="Python Developer", remote=True)
    ranked = rank([job], cfg(positive={"python": 15}, remote_boost=10))
    assert "title: python +30" in ranked[0].score_reasons
    assert "remote +10" in ranked[0].score_reasons


# --- percentile normalization ------------------------------------------------


def test_percentiles_span_the_full_range() -> None:
    assert _percentiles([5.0, 1.0, 9.0]) == [50.0, 0.0, 100.0]


def test_percentiles_of_a_single_value() -> None:
    assert _percentiles([7.0]) == [100.0]


def test_tied_values_share_a_percentile() -> None:
    low, mid_a, mid_b, high = _percentiles([0.0, 5.0, 5.0, 9.0])
    assert mid_a == mid_b
    assert low == 0.0
    assert high == 100.0


def test_ranking_is_best_first() -> None:
    weak = make_job(title="Office Manager", source_id="1")
    strong = make_job(title="Python Developer", source_id="2")
    ranked = rank([weak, strong], cfg(positive={"python": 15}))
    assert [j.title for j in ranked] == ["Python Developer", "Office Manager"]


# --- the blend ---------------------------------------------------------------


def test_blend_averages_all_three_signals() -> None:
    job = make_job(relevance_prob=0.5)
    job.keyword_norm = 100.0
    job.semantic_norm = 0.0
    blended = _blend(job, Blend(keyword=0.5, semantic=0.25, relevance=0.25))
    assert blended == pytest.approx(100 * 0.5 + 0 * 0.25 + 50 * 0.25)


def test_missing_signal_redistributes_its_weight() -> None:
    """The documented behaviour — and a trap worth stating out loud.

    Setting relevance: 0.4 does NOT reserve 40% of the score for the classifier
    when no classifier exists. The weight silently vanishes and the remaining
    signals absorb it. With keyword 0.2 / semantic 0.4 and no relevance_prob,
    semantic ends up driving two thirds of the score, not the 0.4 you wrote.
    """
    job = make_job()  # relevance_prob is None
    job.keyword_norm = 0.0
    job.semantic_norm = 100.0
    blended = _blend(job, Blend(keyword=0.2, semantic=0.4, relevance=0.4))
    assert blended == pytest.approx(100 * 0.4 / 0.6)  # ~66.7, not 40


def test_keyword_only_when_nothing_else_is_available() -> None:
    job = make_job()
    job.keyword_norm = 73.0
    assert _blend(job, Blend()) == pytest.approx(73.0)


def test_all_zero_weights_fall_back_to_keyword() -> None:
    """A config of all zeros would divide by zero; we return the keyword score."""
    job = make_job()
    job.keyword_norm = 42.0
    assert _blend(job, Blend(keyword=0, semantic=0, relevance=0)) == pytest.approx(42.0)


def test_semantic_signal_changes_the_order() -> None:
    """Two jobs with identical keyword scores should be separated by CV fit."""
    poor, good = make_job(source_id="1"), make_job(title="ML Engineer", source_id="2")
    poor.semantic_score, good.semantic_score = 0.01, 0.20
    ranked = rank([poor, good], cfg())
    assert ranked[0].source_id == "2"


def test_rank_of_an_empty_list() -> None:
    assert rank([], cfg()) == []


# --- location filter ---------------------------------------------------------

COMMUTABLE = ["Stockholm", "Uppsala", "Remote"]


def strict(**extra: Any) -> Config:
    return cfg(locations=COMMUTABLE, location_filter=True, **extra)


def test_faraway_jobs_are_dropped() -> None:
    assert rank([make_job(location="Göteborg, Västra Götalands län")], strict()) == []


def test_wanted_city_survives() -> None:
    assert len(rank([make_job(location="Stockholm, Stockholms län")], strict())) == 1


def test_county_suffix_keeps_commuter_towns() -> None:
    """Solna and Södertälje arrive as '<town>, Stockholms län'. They're within
    reach and must not be filtered out by an exact-city match."""
    jobs = [make_job(location="Solna, Stockholms län", source_id="1"),
            make_job(location="Södertälje, Stockholms län", source_id="2")]
    assert len(rank(jobs, strict())) == 2


def test_remote_survives_from_anywhere() -> None:
    """A remote role registered in Göteborg is still a remote role."""
    job = make_job(location="Göteborg, Västra Götalands län", remote=True)
    assert len(rank([job], strict())) == 1


def test_blank_location_falls_back_to_the_ad_text() -> None:
    """Plenty of ads leave the field empty but say 'based in Stockholm' in the
    body. Read the text rather than guessing either way."""
    named = make_job(location="", description="A full-time role based in Stockholm.")
    assert len(rank([named], strict())) == 1


def test_blank_location_with_no_city_named_is_dropped() -> None:
    """An unnamed city is not a reason to show a job he might not be able to take."""
    anonymous = make_job(location="", description="A full-time engineering role.")
    assert rank([anonymous], strict()) == []


def test_hybrid_elsewhere_is_dropped_even_though_it_mentions_remote() -> None:
    """One office day in Göteborg makes it a Göteborg job."""
    job = make_job(
        location="Göteborg, Västra Götalands län",
        description="Possibility to work from home some days a week.",
    )
    assert rank([job], strict()) == []


def test_filter_is_off_by_default() -> None:
    """Existing configs must not start silently dropping jobs on upgrade."""
    jobs = [make_job(location="Kalmar, Kalmar län")]
    assert len(rank(jobs, cfg(locations=COMMUTABLE))) == 1


# --- experience penalty ------------------------------------------------------

TOO_SENIOR = "At least 5 years of experience in a similar role."
JUNIOR_OK = "At least 2 years of experience in a similar role."


def test_over_experienced_job_is_demoted_not_removed() -> None:
    """The whole design decision: he thumbed up ads wanting 3 and 5 years, so
    these must stay reachable — just lower down."""
    jobs = [make_job(description=TOO_SENIOR)]
    ranked = rank(jobs, cfg(max_years_experience=2, experience_penalty=8))
    assert len(ranked) == 1
    assert ranked[0].years_required == 5


def test_penalty_scales_with_the_gap() -> None:
    reachable = rank([make_job(description=JUNIOR_OK)],
                     cfg(positive={"experience": 50}, max_years_experience=2))
    stretch = rank([make_job(description=TOO_SENIOR)],
                   cfg(positive={"experience": 50}, max_years_experience=2))
    assert stretch[0].keyword_score < reachable[0].keyword_score


def test_penalty_appears_in_the_reasons() -> None:
    ranked = rank([make_job(description=TOO_SENIOR)],
                  cfg(max_years_experience=2, experience_penalty=8))
    assert "wants 5y exp -24" in ranked[0].score_reasons


def test_years_required_is_recorded_even_when_reachable() -> None:
    """The viewer shows this as a badge, so it must be set regardless."""
    ranked = rank([make_job(description=JUNIOR_OK)], cfg(max_years_experience=2))
    assert ranked[0].years_required == 2


def test_zero_max_years_disables_the_penalty() -> None:
    ranked = rank([make_job(description=TOO_SENIOR)],
                  cfg(max_years_experience=0, experience_penalty=8))
    assert ranked[0].keyword_score == 0
    assert not any("exp" in r for r in ranked[0].score_reasons)


def test_hard_drop_is_opt_in() -> None:
    jobs = [make_job(description=TOO_SENIOR)]
    assert len(rank(jobs, cfg(max_years_experience=2))) == 1
    assert rank(jobs, cfg(max_years_experience=2, drop_over_experience=True)) == []


def test_experience_stretch_flag_true_when_over_cap() -> None:
    """The viewer's amber badge reads this flag instead of re-deriving the cap
    client-side — it must be set whenever the ad asks for more than allowed."""
    ranked = rank([make_job(description=TOO_SENIOR)], cfg(max_years_experience=2))
    assert ranked[0].experience_stretch is True


def test_experience_stretch_flag_false_when_within_cap() -> None:
    ranked = rank([make_job(description=JUNIOR_OK)], cfg(max_years_experience=2))
    assert ranked[0].experience_stretch is False


def test_nlp_role_follows_the_same_cap() -> None:
    """NLP roles used to be exempt from the cap; dropped 2026-10-21 (no NLP
    openings in Sweden). They are capped like every other role now."""
    job = make_job(title="NLP Engineer", description=TOO_SENIOR)
    assert rank([job], cfg(max_years_experience=2, drop_over_experience=True)) == []


@pytest.mark.parametrize(
    ("description", "kept"),
    [
        ("At least 4 years of experience with Python.", False),
        ("3 years of experience with Python.", False),
        ("3+ years of experience with Python.", False),
        ("3-5 years of experience with Python.", False),
        ("2 years of experience with Python.", True),
        ("2-4 years of experience with Python.", True),  # smallest figure counts
        ("1-3 years of experience with Python.", True),
        ("0-3 years of experience with Python.", True),  # "0 to 3 is ok"
        ("You know Python.", True),  # no years stated: not a reason to drop
    ],
)
def test_shipped_config_drops_ads_asking_more_than_2_years(
    description: str, kept: bool
) -> None:
    """His rule (2026-12-07, replacing the 3-year cap of 2026-10-21): "0 to 3
    is ok, if it gives a number can be 2 at most". The smallest figure in the
    ad counts, so a range starting at 2 or lower stays."""
    config = Config.load(Path("config.yaml"))
    job = make_job(location="Stockholm", description=description)
    assert (len(rank([job], config)) == 1) is kept


# --- rules decided 2026-12-07 -----------------------------------------------
# His decisions that day: "associate" counts as entry level like junior; no data
# engineer / data analyst roles (but a title that also says data scientist
# stays); coordinator / project manager ads only if they involve AI, ML or data
# science; Gothenburg removed; "side projects are fine" ads get points.

AI_TEAM = "You will coordinate our machine learning team."


def test_always_excluded_title_beats_an_exception() -> None:
    """'associate' rescues a manager title, but must never rescue a senior one:
    'Associate Director' and 'Senior Associate' are senior roles."""
    rules = cfg(
        excluded_titles=["manager"],
        always_excluded_titles=["director", "senior"],
        excluded_title_exceptions=["associate"],
    )
    kept = make_job(title="Associate Project Manager")
    assert rank([kept, make_job(title="Associate Director"),
                 make_job(title="Senior Associate")], rules) == [kept]


def test_excluded_role_is_dropped_unless_the_title_also_names_a_wanted_role() -> None:
    """No data engineer roles, not even junior ones, but a mixed title that also
    says data scientist stays."""
    rules = cfg(
        excluded_roles=["data engineer"],
        excluded_role_exceptions=["data scientist"],
        excluded_title_exceptions=["junior"],
    )
    mixed = make_job(title="Data Scientist / Data Engineer")
    jobs = [make_job(title="Data Engineer"), make_job(title="Junior Data Engineer"), mixed]
    assert rank(jobs, rules) == [mixed]


def test_excluded_role_ignores_the_description() -> None:
    """A data scientist ad that mentions working with data engineers is fine."""
    job = make_job(title="Data Scientist", description="You work with data engineers.")
    assert len(rank([job], cfg(excluded_roles=["data engineer"]))) == 1


def test_topic_gated_title_needs_a_topic_term_in_the_ad() -> None:
    """A coordinator ad is only kept when the ad is about AI/ML; the rule does
    not touch titles that are not gated."""
    rules = cfg(titles_needing_topic=["coordinator"], topic_terms=["machine learning"])
    ai = make_job(title="Project Coordinator", description=AI_TEAM)
    building = make_job(title="Project Coordinator", description="Coordinate our building sites.")
    other = make_job(title="Data Scientist", description="Python and SQL.")
    kept = rank([ai, building, other], rules)
    assert len(kept) == 2
    assert building not in kept


@pytest.mark.parametrize(
    ("title", "description", "kept"),
    [
        ("Associate Project Manager", AI_TEAM, True),
        ("Associate Data Scientist", "", True),
        ("Junior Project Manager", AI_TEAM, True),
        ("Trainee Project Manager", AI_TEAM, True),  # trainee still rescues (if paid)
        ("Project Coordinator", AI_TEAM, True),
        # "keep any coordinator" (2026-12-10): no AI mention needed any more.
        ("Project Coordinator", "Coordinate deliveries on our building sites.", True),
        # 2026-12-17: manager freed and the AI requirement for PMs removed.
        ("Associate Project Manager", "Run our office move.", True),
        ("Project Manager", AI_TEAM, True),
        ("Associate Director", "", False),
        ("Senior Associate", "", False),
        ("VP AI Ventures", "", False),
        ("Vice President, Machine Learning", "", False),
        ("AI Transformation Leader", "", False),
        ("Data Engineer", "", False),
        ("Junior Data Engineer", "", False),
        ("Data Analyst", "", False),
        ("Associate Data Analyst", "", False),
        ("Data Scientist / Data Engineer", "", True),
    ],
)
def test_shipped_config_2026_12_title_rules(title: str, description: str, kept: bool) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(title=title, description=description, location="Stockholm")
    assert (len(rank([job], config)) == 1) is kept


def test_shipped_config_drops_gothenburg_jobs_remote_or_not() -> None:
    """Gothenburg removed 2026-12-07; remote removed 2026-12-10, so a remote
    job registered in Göteborg is out too."""
    config = Config.load(Path("config.yaml"))
    hybrid = make_job(location="Göteborg, Västra Götalands län", source_id="1")
    remote = make_job(location="Göteborg, Västra Götalands län", remote=True, source_id="2")
    assert rank([hybrid, remote], config) == []


@pytest.mark.parametrize(
    ("title", "description", "reason"),
    [
        ("Associate Data Scientist", "", "title: associate +50"),
        ("Data Scientist, Early Career", "", "title: early career +50"),
        ("Data Scientist", "Experience from personal projects counts.", "personal projects +15"),
        ("Data Scientist", "Side projects are a great way in.", "side projects +15"),
    ],
)
def test_shipped_config_gives_points_for_entry_level_and_side_projects(
    title: str, description: str, reason: str
) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(title=title, description=description, location="Stockholm")
    assert reason in rank([job], config)[0].score_reasons


# His rule (2026-12-07): "if the title is in swedish, the ad is in swedish, and
# subsequently swedish is self evident it is gonna be a requirement, even if
# the job does not say it." Judged on the ad TEXT, so an English title on a
# Swedish ad ("Platform Engineer") is caught too.

SWEDISH_TEXT = (
    "Vi söker en projektkoordinator som vill arbeta med oss i Stockholm. Du kommer "
    "att ha en viktig roll i teamet och det är en fördel om du har erfarenhet av "
    "projekt. Vi erbjuder dig en trygg anställning hos oss."
)
ENGLISH_TEXT = (
    "We are looking for a data scientist to join our team in Stockholm. You will "
    "work with machine learning models and you will be responsible for the whole "
    "pipeline, together with our engineers."
)


def test_drop_swedish_written_removes_swedish_ads_only() -> None:
    swedish = make_job(title="Platform Engineer", description=SWEDISH_TEXT, source_id="1")
    english = make_job(description=ENGLISH_TEXT, source_id="2")
    assert rank([swedish, english], cfg(drop_swedish_written=True)) == [english]


def test_swedish_written_ads_are_kept_when_the_setting_is_off() -> None:
    assert len(rank([make_job(description=SWEDISH_TEXT)], cfg())) == 1


def test_shipped_config_keeps_swedish_written_ads_below_english_ones() -> None:
    """2026-12-17: dropping every Swedish-written ad also killed jobs that work
    in English. Kept now, badged, and pushed down (an ad that STATES Swedish is
    required is still dropped)."""
    config = Config.load(Path("config.yaml"))
    swedish = make_job(title="Projektkoordinator", description=SWEDISH_TEXT,
                       location="Stockholm", source_id="1")
    english = make_job(description=ENGLISH_TEXT, location="Stockholm", source_id="2")
    ranked = rank([swedish, english], config)
    assert ranked == [english, swedish]
    assert ranked[1].is_swedish_ad and not ranked[0].is_swedish_ad


@pytest.mark.parametrize(
    ("description", "kept"),
    [
        # Live #1 on 2026-12-07, wrongly kept: the 5+ was missed, the 2-3 won.
        ("Who you are. We believe you have: 5+ years in software and/or ML "
         "engineering, including at least 2–3 years working with LLM/GenAI "
         "systems in production.", False),
        ("What You Bring: Several years of experience in software and backend "
         "development, preferably with Python.", False),
        ("You also have a few years of experience in a similar role.", True),
    ],
)
def test_shipped_config_years_rules_2026_12(description: str, kept: bool) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(title="AI Engineer", description=description, location="Stockholm")
    assert (len(rank([job], config)) == 1) is kept


# --- rules decided 2026-12-10 -----------------------------------------------
# His words: "30 days? ... 2 weeks at most most most. keep any coordinator,
# remove remote. can be uppsala or stockholm, in presens or hybrid".


def test_remote_only_counts_when_remote_is_a_wanted_location() -> None:
    rules = cfg(locations=["Stockholm", "Uppsala"], location_filter=True)
    away = make_job(location="Göteborg, Västra Götalands län", remote=True, source_id="1")
    home = make_job(location="Stockholm, Stockholms län", remote=True, source_id="2")
    assert rank([away, home], rules) == [home]


@pytest.mark.parametrize(
    ("location", "remote", "kept"),
    [
        ("Stockholm, Stockholms län", False, True),
        ("Solna, Stockholms län", False, True),
        ("Uppsala, Uppsala län", False, True),
        ("Malmö, Skåne län", True, False),
        ("Kiruna, Norrbottens län", True, False),
    ],
)
def test_shipped_config_stockholm_or_uppsala_only(location: str, remote: bool, kept: bool) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(location=location, remote=remote)
    assert (len(rank([job], config)) == 1) is kept


def test_shipped_config_gives_no_points_for_remote() -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(location="Stockholm", remote=True, description="Fully remote role.")
    assert not any("remote" in reason for reason in rank([job], config)[0].score_reasons)


def test_shipped_config_drops_ads_older_than_14_days() -> None:
    config = Config.load(Path("config.yaml"))
    fresh = make_job(location="Stockholm", posted_at=days_ago(10), source_id="1")
    stale = make_job(location="Stockholm", posted_at=days_ago(16), source_id="2")
    assert rank([fresh, stale], config) == [fresh]


@pytest.mark.parametrize(
    "title", ["Project Coordinator", "Logistics Coordinator", "Event Coordinator"]
)
def test_shipped_config_keeps_any_coordinator(title: str) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(title=title, description="Coordinate deliveries on our sites.",
                   location="Stockholm")
    assert len(rank([job], config)) == 1


def test_shipped_config_badges_swedish_titles_even_without_ad_text() -> None:
    """LinkedIn ads on GitHub often have no text, so the title has to decide."""
    config = Config.load(Path("config.yaml"))
    swedish = make_job(title="Projektkoordinator inom industri", location="Stockholm",
                       source="linkedin", source_id="1")
    english = make_job(title="Applied AI Engineer", location="Stockholm",
                       source="linkedin", source_id="2")
    ranked = rank([swedish, english], config)
    assert ranked == [english, swedish]
    assert ranked[1].is_swedish_ad


# --- Evaluation points (his decision 2026-12-10) ------------------------------
# Evaluation is his strongest evidence (evaluation frameworks, LLM-as-judge,
# ground truth, annotation). That work sits inside AI/ML ads, not in titles,
# so it earns points instead of being a search term.


@pytest.mark.parametrize(
    ("description", "reason"),
    [
        ("You will own the evaluation of our LLM features.", "evaluation +15"),
        ("Build evals for our legal assistant.", "evals +15"),
        ("Experience with LLM-as-a-judge setups.", "LLM-as-a-judge +15"),
        ("We use LLM-as-judge scoring on every release.", "LLM-as-judge +15"),
        ("Using an LLM as a judge to grade answers.", "LLM as a judge +15"),
        ("Create ground truth datasets with experts.", "ground truth +10"),
        ("Design human-in-the-loop review flows.", "human-in-the-loop +10"),
        ("Keep a human in the loop on edge cases.", "human in the loop +10"),
        ("Coordinate annotation across markets.", "annotation +10"),
        ("Run data labelling with our vendors.", "labelling +10"),
        ("Own the data labeling pipeline.", "labeling +10"),
    ],
)
def test_shipped_config_gives_points_for_evaluation_work(
    description: str, reason: str
) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(description=description, location="Stockholm")
    assert reason in rank([job], config)[0].score_reasons


def test_shipped_config_evaluation_word_in_title_counts_double() -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(title="Annotation Coordinator", location="Stockholm")
    assert "title: annotation +20" in rank([job], config)[0].score_reasons


def test_shipped_config_gives_no_points_for_qa() -> None:
    """His decision 2026-12-10: in tech ads QA / quality assurance almost
    always means software testing, not data or AI quality."""
    config = Config.load(Path("config.yaml"))
    job = make_job(
        description="QA and quality assurance of our web app.", location="Stockholm"
    )
    reasons = rank([job], config)[0].score_reasons
    assert not any("qa" in r.lower() or "quality" in r.lower() for r in reasons)


# --- rules decided 2026-12-17 -----------------------------------------------
# His words: "remove associate partner from knockout filters", "remove manager
# from knockout list", "any project manager is fine", "indeed and linkedin can
# be last 10 days", Swedish ads that work in English must not be killed
# ("find the best way yourself": kept, badged, pushed down), blank location
# with no text can't be judged (kept, badged), Indeed county codes "fix".


@pytest.mark.parametrize(
    "title",
    ["Associate Partner, Data & AI", "Project Manager", "Product Manager",
     "IT Project Manager", "Data Science Manager"],
)
def test_shipped_config_keeps_manager_and_associate_partner_titles(title: str) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(title=title, description="Run our office move.", location="Stockholm")
    assert len(rank([job], config)) == 1


@pytest.mark.parametrize("title", ["Senior Project Manager", "Project Manager Lead",
                                   "Associate Director"])
def test_shipped_config_still_drops_senior_and_lead_titles(title: str) -> None:
    config = Config.load(Path("config.yaml"))
    assert rank([make_job(title=title, location="Stockholm")], config) == []


def test_swedish_ad_penalty_lowers_the_score_and_says_why() -> None:
    rules = cfg(swedish_ad_penalty=15)
    english = rank([make_job(description=ENGLISH_TEXT)], rules)[0]
    swedish = rank([make_job(description=SWEDISH_TEXT)], rules)[0]
    assert english.score - swedish.score == pytest.approx(15)
    assert "swedish ad -15" in swedish.score_reasons
    assert swedish.is_swedish_ad and not english.is_swedish_ad


def test_swedish_ad_penalty_never_goes_below_zero() -> None:
    job = rank([make_job(description=SWEDISH_TEXT)], cfg(swedish_ad_penalty=500))[0]
    assert job.score == 0


def test_stated_swedish_requirement_still_drops_the_job_in_shipped_config() -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(description="Fluent Swedish is required for this role.",
                   location="Stockholm")
    assert rank([job], config) == []


def test_blank_location_and_no_text_is_kept_with_city_unknown() -> None:
    """GitHub gets LinkedIn ads with no text; with no location either there is
    nothing to judge, so keep it and say so (Sellpy ML Engineer, 2026-12-17)."""
    job = make_job(location="", description="", source="linkedin")
    ranked = rank([job], strict())
    assert len(ranked) == 1
    assert ranked[0].city_unknown


def test_known_location_is_not_city_unknown() -> None:
    ranked = rank([make_job(location="Stockholm, Stockholms län")], strict())
    assert not ranked[0].city_unknown


@pytest.mark.parametrize(
    ("location", "kept"),
    [
        ("Solna, AB, SE", True),       # AB = Stockholms län
        ("Stockholm, AB, SE", True),
        ("Sundbyberg, AB, SE", True),
        ("Uppsala, C, SE", True),      # C = Uppsala län
        ("C, SE", True),
        ("Göteborg, O, SE", False),    # O = Västra Götaland
        ("Lund, M, SE", False),
        # On GitHub, Indeed writes "Sweden" instead of "SE" (seen 2026-12-17).
        ("Solna, AB, Sweden", True),
        ("Sundbyberg, AB, Sweden", True),
        ("Uppsala, C, Sweden", True),
        ("C, Sweden", True),
        ("Göteborg, O, Sweden", False),
        ("Lund, M, Sweden", False),
    ],
)
def test_shipped_config_reads_indeed_county_codes(location: str, kept: bool) -> None:
    config = Config.load(Path("config.yaml"))
    job = make_job(location=location, source="indeed")
    assert (len(rank([job], config)) == 1) is kept
