import asyncio
import logging
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from models import (
    AuthorizationConfig,
    CandidateProfile,
    EligibilityResult,
    FilledApplicationDraft,
    JobListing,
    SubmissionResult,
    TailoredResume,
)

logger = logging.getLogger(__name__)


class AuthorizedSubmissionAgent:
    """Agent 5: Enforces authorization rules, gets 1-tap approval if configured, and submits."""

    def __init__(self, config: AuthorizationConfig, profile: CandidateProfile):
        self.config = config
        self.profile = profile

    def check_policy(
        self,
        job: JobListing,
        eligibility: EligibilityResult,
        draft: FilledApplicationDraft,
        applications_today: int = 0,
    ) -> Optional[SubmissionResult]:
        """Return a blocking SubmissionResult if policy prevents submission, else None."""
        if draft.status in ("captcha_blocked", "login_required", "manual_review"):
            return SubmissionResult(
                job_id=job.job_id,
                status="needs_manual_action",
                method="none",
                notes=draft.notes or f"Form status is '{draft.status}'.",
            )
        if draft.status != "ready_to_submit":
            return SubmissionResult(
                job_id=job.job_id,
                status="failed",
                method="none",
                notes=draft.notes or "Draft not ready to submit.",
            )

        if any(b.lower() in job.company.lower() for b in self.config.blocked_companies):
            return SubmissionResult(
                job_id=job.job_id,
                status="blocked_by_policy",
                method="none",
                notes=f"Company '{job.company}' is in blocked_companies.",
            )

        if applications_today >= self.config.max_applications_per_day:
            return SubmissionResult(
                job_id=job.job_id,
                status="blocked_by_policy",
                method="none",
                notes=f"Daily cap ({self.config.max_applications_per_day}) reached.",
            )

        if self.config.require_resume_uploaded and not draft.resume_uploaded and not draft.apply_url.startswith("mailto:"):
            return SubmissionResult(
                job_id=job.job_id,
                status="needs_manual_action",
                method="none",
                notes="Resume file upload field was not detected on the form.",
            )

        if (
            self.config.mode == "auto_submit"
            and eligibility.match_score < self.config.auto_submit_min_score
        ):
            return SubmissionResult(
                job_id=job.job_id,
                status="awaiting_approval",
                method="none",
                notes=(
                    f"Score {eligibility.match_score} is below auto_submit_min_score "
                    f"({self.config.auto_submit_min_score})."
                ),
            )

        return None

    def _send_email_application_sync(
        self, job: JobListing, resume: TailoredResume
    ) -> SubmissionResult:
        """Send an email application with the tailored PDF attached."""
        sender = os.getenv("ALERT_EMAIL_ADDRESS", "").strip()
        password = os.getenv("ALERT_EMAIL_APP_PASSWORD", "").strip()
        smtp_host = os.getenv("ALERT_SMTP_HOST", "smtp.gmail.com").strip()
        recipient = (job.apply_url or "").replace("mailto:", "").split("?")[0].strip()

        if not sender or not password or not recipient:
            return SubmissionResult(
                job_id=job.job_id,
                status="failed",
                method="email",
                notes="Missing SMTP credentials or recipient email.",
            )

        msg = EmailMessage()
        msg["Subject"] = f"Application for {job.title} - {self.profile.full_name}"
        msg["From"] = sender
        msg["To"] = recipient
        msg.set_content(
            f"{resume.content.cover_letter_note}\n\n"
            f"Best regards,\n{self.profile.full_name}\n{self.profile.email}"
        )

        pdf_file = Path(resume.pdf_path)
        if pdf_file.exists():
            msg.add_attachment(
                pdf_file.read_bytes(),
                maintype="application",
                subtype="pdf",
                filename=pdf_file.name,
            )

        with smtplib.SMTP_SSL(smtp_host, 465) as smtp:
            smtp.login(sender, password)
            smtp.send_message(msg)

        return SubmissionResult(
            job_id=job.job_id,
            status="submitted",
            method="email",
            submitted_at=datetime.now(timezone.utc).isoformat(),
            notes=f"Sent email application to {recipient}.",
        )

    async def _submit_web_form(
        self, job: JobListing, draft: FilledApplicationDraft, resume: TailoredResume
    ) -> SubmissionResult:
        """Open the application form in Playwright, re-fill fields, and click Submit."""
        from playwright.async_api import async_playwright
        from agents.form_filler import ApplicationFormFillerAgent

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.goto(draft.apply_url, wait_until="domcontentloaded", timeout=30000)
                filler = ApplicationFormFillerAgent(profile=self.profile)
                refilled = await filler.fill_on_page(page, job, resume)
                if refilled.status != "ready_to_submit":
                    return SubmissionResult(
                        job_id=job.job_id,
                        status="needs_manual_action",
                        method="web_form",
                        notes=refilled.notes,
                    )

                submit_btn = page.locator(
                    'button[type="submit"], input[type="submit"], button:has-text("Submit")'
                ).first
                await submit_btn.click()
                await page.wait_for_timeout(3000)

                return SubmissionResult(
                    job_id=job.job_id,
                    status="submitted",
                    method="web_form",
                    submitted_at=datetime.now(timezone.utc).isoformat(),
                    notes=f"Submitted web application at {draft.apply_url}",
                )
            except Exception as exc:
                logger.warning("Submission failed for %s: %s", draft.apply_url, exc)
                return SubmissionResult(
                    job_id=job.job_id,
                    status="failed",
                    method="web_form",
                    notes=str(exc),
                )
            finally:
                await browser.close()

    async def run(
        self,
        job: JobListing,
        eligibility: EligibilityResult,
        resume: TailoredResume,
        draft: FilledApplicationDraft,
        applications_today: int = 0,
        already_approved: bool = False,
    ) -> SubmissionResult:
        """Authorize and execute the final submission."""
        blocked = self.check_policy(job, eligibility, draft, applications_today)
        if blocked:
            return blocked

        if self.config.mode == "approval_required" and not already_approved:
            return SubmissionResult(
                job_id=job.job_id,
                status="awaiting_approval",
                method="none",
                notes="Waiting for your Approve/Skip click in the Vercel Admin Dashboard.",
            )

        method = "email" if draft.apply_url.startswith("mailto:") else "web_form"
        if self.config.dry_run:
            return SubmissionResult(
                job_id=job.job_id,
                status="dry_run_ready",
                method=method,
                notes="Dry run enabled: authorized and ready, but Submit was not clicked.",
            )

        if method == "email":
            return await asyncio.to_thread(self._send_email_application_sync, job, resume)
        return await self._submit_web_form(job, draft, resume)
