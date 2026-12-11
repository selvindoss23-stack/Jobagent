import asyncio

from agents.submitter import AuthorizedSubmissionAgent
from models import (
    AuthorizationConfig,
    CandidateProfile,
    EligibilityResult,
    FilledApplicationDraft,
    JobListing,
    TailoredResume,
    TailoredResumeContent,
)


def _fixtures():
    profile = CandidateProfile(full_name="Selvin Doss", email="selvin@example.com")
    job = JobListing(
        job_id="job_1",
        source="remotive",
        title="Python Engineer",
        company="Acme Corp",
        url="https://example.com/job/1",
        apply_url="https://example.com/job/1/apply",
        description="Python role",
    )
    elig = EligibilityResult(job_id="job_1", eligible=True, match_score=90)
    resume = TailoredResume(
        job_id="job_1",
        pdf_path="resume.pdf",
        html_content="<html></html>",
        content=TailoredResumeContent(tailored_summary="Python dev"),
    )
    draft = FilledApplicationDraft(
        job_id="job_1",
        apply_url="https://example.com/job/1/apply",
        status="ready_to_submit",
        resume_uploaded=True,
    )
    return profile, job, elig, resume, draft


def test_blocked_company_is_rejected():
    profile, job, elig, resume, draft = _fixtures()
    cfg = AuthorizationConfig(mode="auto_submit", blocked_companies=["Acme"], dry_run=True)
    res = asyncio.run(AuthorizedSubmissionAgent(cfg, profile).run(job, elig, resume, draft))
    assert res.status == "blocked_by_policy"


def test_daily_cap_is_enforced():
    profile, job, elig, resume, draft = _fixtures()
    cfg = AuthorizationConfig(mode="auto_submit", max_applications_per_day=5, dry_run=True)
    res = asyncio.run(
        AuthorizedSubmissionAgent(cfg, profile).run(
            job, elig, resume, draft, applications_today=5
        )
    )
    assert res.status == "blocked_by_policy"


def test_captcha_draft_requires_manual_action():
    profile, job, elig, resume, draft = _fixtures()
    draft.status = "captcha_blocked"
    cfg = AuthorizationConfig(mode="auto_submit", dry_run=True)
    res = asyncio.run(AuthorizedSubmissionAgent(cfg, profile).run(job, elig, resume, draft))
    assert res.status == "needs_manual_action"


def test_auto_submit_dry_run_passes():
    profile, job, elig, resume, draft = _fixtures()
    cfg = AuthorizationConfig(mode="auto_submit", auto_submit_min_score=85, dry_run=True)
    res = asyncio.run(AuthorizedSubmissionAgent(cfg, profile).run(job, elig, resume, draft))
    assert res.status == "dry_run_ready"
