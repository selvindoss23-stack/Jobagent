import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from agents.tracker import TrackerAndNotifierAgent
from models import EligibilityResult, JobListing, SubmissionResult


def test_tracker_saves_and_reads_seen_ids_and_daily_count(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)

    db_file = tmp_path / "apps.json"
    agent = TrackerAndNotifierAgent(fallback_path=db_file)

    job = JobListing(
        job_id="remotive_999",
        source="remotive",
        title="Backend Engineer",
        company="CloudCo",
        location="Remote",
        url="https://example.com/999",
        description="Python role",
    )
    elig = EligibilityResult(job_id="remotive_999", eligible=True, match_score=92)
    sub = SubmissionResult(job_id="remotive_999", status="submitted", method="web_form")

    with patch.object(agent, "notify", new=AsyncMock()) as notify_mock:
        record = asyncio.run(agent.run(job, elig, sub))

    assert record.submission_status == "submitted"
    assert db_file.exists()
    seen = asyncio.run(agent.get_seen_job_ids())
    assert "remotive_999" in seen
    assert asyncio.run(agent.get_applications_today_count()) == 1
    notify_mock.assert_awaited_once()
