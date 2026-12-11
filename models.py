from datetime import datetime, timezone
from typing import List, Optional
from pydantic import BaseModel, Field


class JobListing(BaseModel):
    """Standardized job object passed from Agent 1 -> Agent 2 -> ... -> Agent 6."""

    job_id: str = Field(..., description="Unique ID (source + external ID or URL hash)")
    source: str = Field(..., description="Where the job was found (e.g. remotive, greenhouse, lever, rss)")
    title: str
    company: str
    location: str = "Remote"
    url: str
    apply_url: Optional[str] = None
    description: str = Field(..., description="Cleaned plain-text job description")
    tags: List[str] = Field(default_factory=list)
    posted_at: Optional[str] = None
    discovered_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class DiscoveryConfig(BaseModel):
    """User-customizable settings for Agent 1 (Job Discovery)."""

    target_roles: List[str] = Field(
        default_factory=lambda: ["python developer", "backend engineer", "ai engineer"]
    )
    preferred_locations: List[str] = Field(
        default_factory=lambda: ["remote", "india", "anywhere"]
    )
    exclude_keywords: List[str] = Field(
        default_factory=lambda: ["senior staff", "principal", "10+ years"]
    )
    remote_only: bool = False
    max_jobs_per_run: int = 20
    greenhouse_boards: List[str] = Field(default_factory=list)
    lever_boards: List[str] = Field(default_factory=list)
    ashby_boards: List[str] = Field(default_factory=list)
    career_urls: List[str] = Field(default_factory=list)
    rss_feeds: List[str] = Field(default_factory=list)
    enable_remotive: bool = True
    enable_arbeitnow: bool = True
    enable_email_alerts: bool = False
    email_alert_senders: List[str] = Field(
        default_factory=lambda: ["linkedin.com", "naukri.com"]
    )


class CandidateProfile(BaseModel):
    """Master candidate profile used by Agent 2 (Eligibility) & Agent 3 (Resume)."""

    full_name: str = "Your Name"
    email: str = "you@example.com"
    phone: str = ""
    location: str = "India"
    work_authorization: str = "Authorized to work remotely"
    years_of_experience: float = 2.0
    skills: List[str] = Field(default_factory=lambda: ["Python", "FastAPI", "SQL", "Git"])
    preferred_roles: List[str] = Field(
        default_factory=lambda: ["Python Developer", "Backend Engineer", "AI Engineer"]
    )
    min_salary_usd: Optional[int] = None
    min_match_score: int = Field(default=75, ge=0, le=100)
    deal_breakers: List[str] = Field(
        default_factory=lambda: ["security clearance", "us citizen only"]
    )
    summary: str = ""
    experience: List[dict] = Field(default_factory=list)
    education: List[dict] = Field(default_factory=list)
    projects: List[dict] = Field(default_factory=list)
    links: dict = Field(default_factory=dict)


class EligibilityResult(BaseModel):
    """Structured output from Agent 2 passed to Agent 3."""

    job_id: str
    eligible: bool
    match_score: int = Field(..., ge=0, le=100)
    matched_skills: List[str] = Field(default_factory=list)
    missing_skills: List[str] = Field(default_factory=list)
    disqualification_reason: Optional[str] = None
    reasoning: str = ""


class TailoredResumeContent(BaseModel):
    """AI-tailored resume sections (strictly grounded in CandidateProfile)."""

    tailored_summary: str
    highlighted_skills: List[str] = Field(default_factory=list)
    tailored_experience: List[dict] = Field(default_factory=list)
    tailored_projects: List[dict] = Field(default_factory=list)
    cover_letter_note: str = ""


class TailoredResume(BaseModel):
    """Output from Agent 3 passed to Agent 4 (Form-Filler) & Agent 6 (Storage)."""

    job_id: str
    pdf_path: str
    html_content: str
    content: TailoredResumeContent


class FilledApplicationDraft(BaseModel):
    """Output from Agent 4 passed to Agent 5 (Authorized Submission)."""

    job_id: str
    apply_url: str
    status: str = "ready_to_submit"  # ready_to_submit | captcha_blocked | login_required | manual_review | error
    filled_fields: dict = Field(default_factory=dict)
    unfilled_required_fields: List[str] = Field(default_factory=list)
    resume_uploaded: bool = False
    screenshot_path: Optional[str] = None
    notes: str = ""


class AuthorizationConfig(BaseModel):
    """User-customizable rules for Agent 5 (Authorized Submission)."""

    mode: str = "approval_required"  # approval_required | auto_submit
    auto_submit_min_score: int = Field(default=85, ge=0, le=100)
    max_applications_per_day: int = Field(default=15, ge=1)
    require_resume_uploaded: bool = True
    blocked_companies: List[str] = Field(default_factory=list)
    approval_timeout_seconds: int = 120
    dry_run: bool = True


class SubmissionResult(BaseModel):
    """Output from Agent 5 passed to Agent 6 (Tracker & Notification)."""

    job_id: str
    status: str  # submitted | dry_run_ready | awaiting_approval | rejected_by_user | blocked_by_policy | needs_manual_action | failed
    method: str = "web_form"  # web_form | email | none
    submitted_at: Optional[str] = None
    notes: str = ""


class ApplicationRecord(BaseModel):
    """Final record saved by Agent 6 into the cloud database."""

    job_id: str
    title: str
    company: str
    location: str
    source: str
    url: str
    match_score: int = 0
    eligible: bool = False
    submission_status: str
    submission_method: str = "none"
    resume_url: Optional[str] = None
    notes: str = ""
    updated_at: Optional[str] = None
