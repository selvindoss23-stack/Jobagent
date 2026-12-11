import asyncio
import json
import logging
from typing import List, Tuple

from pydantic import BaseModel, Field

from llm_client import CloudLLMClient
from models import CandidateProfile, EligibilityResult, JobListing

logger = logging.getLogger(__name__)


class _LLMEligibilityPayload(BaseModel):
    """Internal schema returned by the LLM before attaching job_id and threshold."""

    eligible: bool
    match_score: int = Field(..., ge=0, le=100)
    matched_skills: List[str] = Field(default_factory=list)
    missing_skills: List[str] = Field(default_factory=list)
    disqualification_reason: str | None = None
    reasoning: str = ""


SYSTEM_PROMPT = (
    "You are a strict technical recruiter evaluating whether a candidate is eligible "
    "for a job posting. Be honest, never inflate scores, and check hard requirements "
    "(required years of experience, mandatory skills, location/work authorization)."
)


class EligibilityAgent:
    """Agent 2: Checks hard deal-breakers and scores job fit using the Cloud AI Brain."""

    def __init__(self, profile: CandidateProfile, llm: CloudLLMClient | None = None):
        self.profile = profile
        self.llm = llm or CloudLLMClient()

    def _check_deal_breakers(self, job: JobListing) -> str | None:
        """Fast deterministic check to save free LLM API quota."""
        combined = f"{job.title}\n{job.location}\n{job.description}".lower()
        for breaker in self.profile.deal_breakers:
            if breaker.lower() in combined:
                return f"Matched deal-breaker: '{breaker}'"
        return None

    async def evaluate_one(self, job: JobListing) -> EligibilityResult:
        """Evaluate a single job against the candidate profile."""
        breaker_reason = self._check_deal_breakers(job)
        if breaker_reason:
            return EligibilityResult(
                job_id=job.job_id,
                eligible=False,
                match_score=0,
                disqualification_reason=breaker_reason,
                reasoning=breaker_reason,
            )

        profile_summary = {
            "location": self.profile.location,
            "work_authorization": self.profile.work_authorization,
            "years_of_experience": self.profile.years_of_experience,
            "skills": self.profile.skills,
            "preferred_roles": self.profile.preferred_roles,
            "summary": self.profile.summary,
        }
        prompt = (
            f"Candidate Profile:\n{json.dumps(profile_summary, indent=2)}\n\n"
            f"Job Title: {job.title}\n"
            f"Company: {job.company}\n"
            f"Location: {job.location}\n"
            f"Description:\n{job.description[:4000]}\n\n"
            f"Evaluate eligibility and give a match_score from 0 to 100."
        )

        payload = await asyncio.to_thread(
            self.llm.generate_json,
            prompt,
            _LLMEligibilityPayload,
            SYSTEM_PROMPT,
        )

        is_eligible = (
            payload.eligible
            and payload.match_score >= self.profile.min_match_score
            and not payload.disqualification_reason
        )
        reason = payload.disqualification_reason
        if not is_eligible and not reason:
            reason = (
                f"Match score {payload.match_score} is below minimum "
                f"threshold {self.profile.min_match_score}."
            )

        return EligibilityResult(
            job_id=job.job_id,
            eligible=is_eligible,
            match_score=payload.match_score,
            matched_skills=payload.matched_skills,
            missing_skills=payload.missing_skills,
            disqualification_reason=reason,
            reasoning=payload.reasoning,
        )

    async def run(
        self, jobs: List[JobListing]
    ) -> Tuple[List[tuple[JobListing, EligibilityResult]], List[tuple[JobListing, EligibilityResult]]]:
        """Evaluate all discovered jobs and split into (eligible, skipped)."""
        eligible_list: List[tuple[JobListing, EligibilityResult]] = []
        skipped_list: List[tuple[JobListing, EligibilityResult]] = []

        for job in jobs:
            try:
                result = await self.evaluate_one(job)
            except Exception as exc:
                logger.warning("Eligibility check failed for %s: %s", job.job_id, exc)
                result = EligibilityResult(
                    job_id=job.job_id,
                    eligible=False,
                    match_score=0,
                    disqualification_reason=f"Evaluation error: {exc}",
                )
            if result.eligible:
                eligible_list.append((job, result))
            else:
                skipped_list.append((job, result))

        return eligible_list, skipped_list
