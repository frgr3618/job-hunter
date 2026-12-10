"""Tests for the JobSpy adapter: DataFrame->Job mapping and fault tolerance.

There's no HTTP-mocking pattern to reuse here (jobspy owns its own HTTP
end-to-end), so these monkeypatch `scrape_jobs` itself — the one function
boundary our adapter calls through.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd
import pytest

from job_hunter.config import ApiKeys, Config, JobspySite, JobspySource, Sources
from job_hunter.sources import jobspy_source
from job_hunter.sources.jobspy_source import Jobspy

ROW: dict[str, Any] = {
    "id": "li-123",
    "site": "linkedin",
    "job_url": "https://www.linkedin.com/jobs/view/123",
    "job_url_direct": None,
    "title": "Data Analyst",
    "company": "Acme AB",
    "location": "Stockholm, Stockholm County, Sweden",
    "date_posted": date(2026, 9, 10),
    "min_amount": 40000,
    "max_amount": 50000,
    "currency": "SEK",
    "interval": "monthly",
    "is_remote": True,  # deliberately misleading — see test below
    "description": "Join our on-site team in Stockholm, hybrid welcome.",
}


def _config(sites: list[JobspySite], queries: list[str]) -> Config:
    return Config(
        queries=queries,
        sources=Sources(jobspy=JobspySource(sites=sites)),
    )


def test_maps_dataframe_row_to_job(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        jobspy_source, "scrape_jobs", lambda **_kwargs: pd.DataFrame([ROW])
    )

    jobs = Jobspy().fetch(_config(["linkedin"], ["data analyst"]), ApiKeys())

    assert len(jobs) == 1
    job = jobs[0]
    assert job.source == "linkedin"
    assert job.source_id == "li-123"
    assert job.title == "Data Analyst"
    assert job.company == "Acme AB"
    assert job.location == "Stockholm, Stockholm County, Sweden"
    assert job.url == "https://www.linkedin.com/jobs/view/123"
    assert job.posted_at == datetime(2026, 9, 10, tzinfo=UTC)
    assert job.salary == "40,000–50,000 SEK /monthly"
    # jobspy's own is_remote=True is ignored: the text ties the role to an
    # office ("hybrid", "on-site"), so our own looks_remote() says False.
    assert job.remote is False


def test_failure_in_one_call_does_not_lose_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_scrape_jobs(**kwargs: Any) -> pd.DataFrame:
        if kwargs["search_term"] == "bad query":
            raise RuntimeError("blocked")
        return pd.DataFrame([ROW])

    monkeypatch.setattr(jobspy_source, "scrape_jobs", fake_scrape_jobs)

    jobs = Jobspy().fetch(
        _config(["linkedin"], ["bad query", "data analyst"]), ApiKeys()
    )

    assert len(jobs) == 1
    assert jobs[0].source_id == "li-123"


def test_empty_dataframe_is_skipped_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobspy_source, "scrape_jobs", lambda **_kwargs: pd.DataFrame())

    jobs = Jobspy().fetch(_config(["linkedin"], ["data analyst"]), ApiKeys())

    assert jobs == []


# --- LinkedIn ad text (2026-12-10) -------------------------------------------
# Until 2026-12-10 jobspy was never asked for LinkedIn ad text (its
# linkedin_fetch_description defaults to False), so every LinkedIn ad since
# 2026-09-15 was ranked on its title alone.


def _record_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Replace scrape_jobs with a fake that records the arguments it gets."""
    calls: list[dict[str, Any]] = []

    def fake_scrape_jobs(**kwargs: Any) -> pd.DataFrame:
        calls.append(kwargs)
        return pd.DataFrame()

    monkeypatch.setattr(jobspy_source, "scrape_jobs", fake_scrape_jobs)
    return calls


def test_linkedin_ad_text_is_requested_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _record_calls(monkeypatch)

    Jobspy().fetch(_config(["linkedin"], ["data scientist"]), ApiKeys())

    assert calls[0]["linkedin_fetch_description"] is True


def test_linkedin_ad_text_can_be_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The way back if LinkedIn starts blocking: one line in config.yaml."""
    calls = _record_calls(monkeypatch)
    config = Config(
        queries=["data scientist"],
        sources=Sources(
            jobspy=JobspySource(sites=["linkedin"], linkedin_fetch_description=False)
        ),
    )

    Jobspy().fetch(config, ApiKeys())

    assert calls[0]["linkedin_fetch_description"] is False


def test_missing_text_is_stored_empty_not_as_the_word_nan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """jobspy builds one table per ad, drops each table's empty columns, then
    joins them. An ad whose page LinkedIn blocked ends up with NaN (pandas'
    "missing") as its text, and str(NaN) is the word "nan"."""
    with_text = pd.DataFrame([{**ROW, "id": "li-1"}])
    blocked = pd.DataFrame([{**ROW, "id": "li-2", "description": None}])
    df = pd.concat(
        [part.dropna(axis=1, how="all") for part in (with_text, blocked)],
        ignore_index=True,
    )
    monkeypatch.setattr(jobspy_source, "scrape_jobs", lambda **_kwargs: df)

    jobs = Jobspy().fetch(_config(["linkedin"], ["data scientist"]), ApiKeys())

    by_id = {job.source_id: job for job in jobs}
    assert by_id["li-1"].description == ROW["description"]
    assert by_id["li-2"].description == ""


def test_warns_when_linkedin_ads_come_back_without_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """jobspy gives no error when LinkedIn blocks a job page, only an ad with
    no text. Our own count is the only way to see it in the daily run's log."""
    rows = [
        {**ROW, "id": "li-1"},
        {**ROW, "id": "li-2", "description": None},
        {**ROW, "id": "li-3", "description": ""},
        # Indeed ads are not LinkedIn's problem and are not counted.
        {**ROW, "id": "in-1", "site": "indeed", "description": None},
    ]
    monkeypatch.setattr(
        jobspy_source, "scrape_jobs", lambda **_kwargs: pd.DataFrame(rows)
    )

    with caplog.at_level(logging.WARNING):
        Jobspy().fetch(_config(["linkedin"], ["data scientist"]), ApiKeys())

    assert "2 of 3 LinkedIn ads came back without text" in caplog.text


@pytest.mark.parametrize("fetch_text", [True, False])
def test_no_text_warning_when_there_is_nothing_to_warn_about(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fetch_text: bool,
) -> None:
    """Switched on and every ad has text: nothing to warn about. Switched off:
    no text is expected, so a warning would only be noise."""
    description = ROW["description"] if fetch_text else None
    rows = [{**ROW, "id": "li-1", "description": description}]
    monkeypatch.setattr(
        jobspy_source, "scrape_jobs", lambda **_kwargs: pd.DataFrame(rows)
    )
    config = Config(
        queries=["data scientist"],
        sources=Sources(
            jobspy=JobspySource(
                sites=["linkedin"], linkedin_fetch_description=fetch_text
            )
        ),
    )

    with caplog.at_level(logging.WARNING):
        Jobspy().fetch(config, ApiKeys())

    assert "without text" not in caplog.text
