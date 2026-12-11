import asyncio
import logging

from dotenv import load_dotenv

from agents.discovery import JobDiscoveryAgent
from agents.eligibility import EligibilityAgent
from agents.form_filler import ApplicationFormFillerAgent
from agents.resume_builder import ResumeTailoringAgent
from agents.submitter import AuthorizedSubmissionAgent
from agents.tracker import TrackerAndNotifierAgent
from config import (
    load_authorization_config,
    load_candidate_profile,
    load_discovery_config,
)
from llm_client import CloudLLMClient
from models import SubmissionResult

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("JobAgent")


async def run_pipeline() -> None:
    """Execute the 6-agent job hunting & application workflow in order."""
    load_dotenv()

    search_cfg = load_discovery_config()
    profile = load_candidate_profile()
    auth_cfg = load_authorization_config()

    llm = CloudLLMClient()
    tracker = TrackerAndNotifierAgent()

    seen_ids = await tracker.get_seen_job_ids()
    applications_today = await tracker.get_applications_today_count()
    logger.info("Loaded %d seen jobs; %d submitted today.", len(seen_ids), applications_today)

    # Agent 1: Discover jobs
    discovered = await JobDiscoveryAgent(search_cfg).run(seen_job_ids=seen_ids)
    logger.info("Agent 1 discovered %d new matching jobs.", len(discovered))
    if not discovered:
        await tracker.notify(
            "JobAgent run finished: 0 new jobs matched your current Search Filters.\n"
            "Tip: In your Vercel Dashboard, add 'worldwide' or 'anywhere' to Preferred Locations "
            "or broaden Target Roles.",
            subject="JobAgent Run Summary: 0 New Matches",
        )
        return

    # Agent 2: Check eligibility
    eligible_jobs, skipped_jobs = await EligibilityAgent(profile, llm).run(discovered)
    logger.info(
        "Agent 2 evaluated: %d eligible, %d skipped.",
        len(eligible_jobs),
        len(skipped_jobs),
    )

    for job, elig in skipped_jobs:
        await tracker.run(
            job,
            elig,
            SubmissionResult(
                job_id=job.job_id,
                status="skipped_ineligible",
                method="none",
                notes=elig.disqualification_reason or "",
            ),
        )

    resume_agent = ResumeTailoringAgent(profile, llm)
    filler_agent = ApplicationFormFillerAgent(profile, llm)
    submit_agent = AuthorizedSubmissionAgent(auth_cfg, profile)

    for job, elig in eligible_jobs:
        logger.info("Processing: %s @ %s (score=%d%%)", job.title, job.company, elig.match_score)

        # Agent 3: Create tailored resume PDF
        resume = await resume_agent.run(job, elig, generate_pdf=True)

        # Agent 4: Fill application form & pause before Submit
        draft = await filler_agent.run(job, resume)

        # Agent 5: Authorize & submit
        submission = await submit_agent.run(
            job, elig, resume, draft, applications_today=applications_today
        )
        if submission.status == "submitted":
            applications_today += 1

        # Agent 6: Update database & send notification
        await tracker.run(job, elig, submission, resume=resume)


if __name__ == "__main__":
    asyncio.run(run_pipeline())
