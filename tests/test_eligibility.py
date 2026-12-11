import asyncio
from unittest.mock import MagicMock

from agents.eligibility import EligibilityAgent, _LLMEligibilityPayload
from models import CandidateProfile, JobListing


def _sample_job(title: str = "Python Backend Engineer", desc: str = "FastAPI and SQL") -> JobListing:
    return JobListing(
        job_id="remotive_101",
        source="remotive",
        title=title,
        company="Acme",
        location="Remote",
        url="https://example.com/101",
        description=desc,
    )


def test_deal_breaker_skips_llm_call():
    profile = CandidateProfile(deal_breakers=["security clearance"], min_match_score=75)
    mock_llm = MagicMock()
    agent = EligibilityAgent(profile=profile, llm=mock_llm)

    job = _sample_job(desc="Requires active US security clearance.")
    eligible, skipped = asyncio.run(agent.run([job]))

    assert eligible == []
    assert len(skipped) == 1
    assert skipped[0][1].match_score == 0
    assert "security clearance" in (skipped[0][1].disqualification_reason or "").lower()
    mock_llm.generate_json.assert_not_called()


def test_eligible_job_passes_threshold():
    profile = CandidateProfile(min_match_score=75)
    mock_llm = MagicMock()
    mock_llm.generate_json.return_value = _LLMEligibilityPayload(
        eligible=True,
        match_score=88,
        matched_skills=["Python", "FastAPI", "SQL"],
        missing_skills=[],
        reasoning="Strong Python backend match.",
    )
    agent = EligibilityAgent(profile=profile, llm=mock_llm)

    eligible, skipped = asyncio.run(agent.run([_sample_job()]))

    assert len(eligible) == 1
    assert skipped == []
    assert eligible[0][1].match_score == 88


def test_low_score_job_is_skipped():
    profile = CandidateProfile(min_match_score=75)
    mock_llm = MagicMock()
    mock_llm.generate_json.return_value = _LLMEligibilityPayload(
        eligible=True,
        match_score=60,
        matched_skills=["Python"],
        missing_skills=["Rust", "Kubernetes"],
        reasoning="Missing core systems skills.",
    )
    agent = EligibilityAgent(profile=profile, llm=mock_llm)

    eligible, skipped = asyncio.run(agent.run([_sample_job()]))

    assert eligible == []
    assert len(skipped) == 1
    assert skipped[0][1].eligible is False
    assert "below minimum" in (skipped[0][1].disqualification_reason or "").lower()
