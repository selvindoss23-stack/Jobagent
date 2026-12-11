import asyncio
from unittest.mock import AsyncMock, patch

from agents.discovery import (
    JobDiscoveryAgent,
    clean_html,
    extract_alert_urls,
    extract_career_links,
    matches_filters,
)
from models import DiscoveryConfig, JobListing


def test_clean_html_strips_tags():
    raw = "<div><p>Build <b>Python</b> APIs.</p><ul><li>FastAPI</li></ul></div>"
    assert clean_html(raw) == "Build\nPython\nAPIs.\nFastAPI"


def test_matches_filters_respects_roles_locations_and_exclusions():
    cfg = DiscoveryConfig(
        target_roles=["python developer"],
        preferred_locations=["remote", "india"],
        exclude_keywords=["principal"],
        remote_only=True,
    )
    good = JobListing(
        job_id="1",
        source="remotive",
        title="Python Developer",
        company="Acme",
        location="Remote - Worldwide",
        url="https://example.com/1",
        description="Looking for a Python developer.",
    )
    excluded = good.model_copy(update={"job_id": "2", "title": "Principal Python Developer"})
    onsite = good.model_copy(update={"job_id": "3", "location": "Berlin, Germany"})

    assert matches_filters(good, cfg) is True
    assert matches_filters(excluded, cfg) is False
    assert matches_filters(onsite, cfg) is False


def test_discovery_agent_deduplicates_and_caps():
    cfg = DiscoveryConfig(
        target_roles=["python"],
        preferred_locations=["remote"],
        max_jobs_per_run=2,
        enable_remotive=True,
        enable_arbeitnow=False,
    )
    sample_jobs = [
        JobListing(
            job_id="remotive_1",
            source="remotive",
            title="Python Engineer",
            company="One",
            location="Remote",
            url="https://example.com/1",
            description="Python backend role",
        ),
        JobListing(
            job_id="remotive_2",
            source="remotive",
            title="Python AI Engineer",
            company="Two",
            location="Remote",
            url="https://example.com/2",
            description="Python AI role",
        ),
        JobListing(
            job_id="remotive_3",
            source="remotive",
            title="Python Data Engineer",
            company="Three",
            location="Remote",
            url="https://example.com/3",
            description="Python data role",
        ),
    ]

    with patch("agents.discovery.fetch_remotive", new=AsyncMock(return_value=sample_jobs)):
        results = asyncio.run(JobDiscoveryAgent(cfg).run(seen_job_ids={"remotive_1"}))

    assert [j.job_id for j in results] == ["remotive_2", "remotive_3"]


def test_extract_career_links_finds_job_urls():
    html = """
    <html><body>
      <a href="/about">About Us</a>
      <a href="/careers/python-backend-engineer">Python Backend Engineer</a>
      <a href="https://boards.greenhouse.io/acme/jobs/123?gh_jid=123">AI Engineer</a>
    </body></html>
    """
    links = extract_career_links(html, "https://acme.com/careers")
    assert links == [
        ("Python Backend Engineer", "https://acme.com/careers/python-backend-engineer"),
        ("AI Engineer", "https://boards.greenhouse.io/acme/jobs/123?gh_jid=123"),
    ]


def test_extract_alert_urls_parses_linkedin_and_naukri():
    body = """
    New jobs for you:
    https://www.linkedin.com/jobs/view/4123456789/
    https://www.naukri.com/job-listings-python-developer-bengaluru-123456
    https://www.linkedin.com/unsubscribe/xyz
    """
    urls = extract_alert_urls(body, ["linkedin.com", "naukri.com"])
    assert urls == [
        "https://www.linkedin.com/jobs/view/4123456789/",
        "https://www.naukri.com/job-listings-python-developer-bengaluru-123456",
    ]
