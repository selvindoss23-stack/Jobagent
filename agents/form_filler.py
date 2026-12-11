import asyncio
import json
import logging
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from llm_client import CloudLLMClient
from models import (
    CandidateProfile,
    FilledApplicationDraft,
    JobListing,
    TailoredResume,
)

logger = logging.getLogger(__name__)

CAPTCHA_HINTS = (
    "recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "verify you are human",
    "i am not a robot",
    "i'm not a robot",
)

LOGIN_HINTS = (
    "sign in to apply",
    "log in to apply",
    "create an account to apply",
)


class _FormAnswersPayload(BaseModel):
    answers: Dict[str, str] = Field(default_factory=dict)


def detect_gate(page_html: str) -> Optional[str]:
    """Detect CAPTCHA or login walls so we stop cleanly instead of getting blocked."""
    lower = page_html.lower()
    if any(hint in lower for hint in CAPTCHA_HINTS):
        return "captcha_blocked"
    if any(hint in lower for hint in LOGIN_HINTS):
        return "login_required"
    return None


def map_standard_field(label: str, profile: CandidateProfile, cover_note: str = "") -> Optional[str]:
    """Deterministically map common form labels to CandidateProfile fields."""
    key = label.lower().strip()
    parts = profile.full_name.strip().split(maxsplit=1)
    first_name = parts[0] if parts else ""
    last_name = parts[1] if len(parts) > 1 else ""

    if "first name" in key or key == "fname":
        return first_name
    if "last name" in key or key == "lname":
        return last_name
    if "full name" in key or key == "name":
        return profile.full_name
    if "email" in key:
        return profile.email
    if "phone" in key or "mobile" in key:
        return profile.phone
    if "location" in key or "city" in key:
        return profile.location
    if "linkedin" in key:
        return profile.links.get("linkedin", "")
    if "github" in key:
        return profile.links.get("github", "")
    if "portfolio" in key or "website" in key:
        return profile.links.get("portfolio", "")
    if "cover letter" in key or "additional information" in key:
        return cover_note
    return None


class ApplicationFormFillerAgent:
    """Agent 4: Fills job application forms in headless Chromium and pauses before Submit."""

    def __init__(
        self,
        profile: CandidateProfile,
        llm: CloudLLMClient | None = None,
        screenshot_dir: Path | None = None,
    ):
        self.profile = profile
        self.llm = llm or CloudLLMClient()
        self.screenshot_dir = screenshot_dir or (Path(tempfile.gettempdir()) / "jobagent_shots")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

    async def answer_custom_questions(
        self, job: JobListing, questions: List[str], cover_note: str
    ) -> Dict[str, str]:
        """Use the Cloud AI Brain to answer non-standard screening questions."""
        if not questions:
            return {}

        prompt = (
            f"Candidate Profile:\n{json.dumps(self.profile.model_dump(), indent=2)}\n\n"
            f"Job: {job.title} at {job.company}\n"
            f"Cover Note: {cover_note}\n\n"
            f"Answer each of these application form questions concisely and honestly "
            f"(keys must match the exact question strings):\n{json.dumps(questions, indent=2)}"
        )
        payload = await asyncio.to_thread(
            self.llm.generate_json,
            prompt,
            _FormAnswersPayload,
            "You fill out job application questions accurately using only the candidate's real profile.",
        )
        return payload.answers

    async def fill_on_page(
        self, page, job: JobListing, resume: TailoredResume
    ) -> FilledApplicationDraft:
        """Inspect and fill form fields on an already-open Playwright page (no submit)."""
        apply_url = job.apply_url or job.url
        html = await page.content()
        gate = detect_gate(html)
        if gate:
            return FilledApplicationDraft(
                job_id=job.job_id,
                apply_url=apply_url,
                status=gate,
                notes=f"Stopped cleanly due to {gate}. Complete manually at {apply_url}",
            )

        fields = await page.evaluate(
            """() => {
                const items = [];
                document.querySelectorAll('input, textarea, select').forEach((el, idx) => {
                    const type = (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase();
                    if (['hidden', 'submit', 'button', 'reset'].includes(type)) return;
                    const id = el.id || '';
                    const labelEl = id ? document.querySelector(`label[for="${id}"]`) : el.closest('label');
                    const label = (labelEl?.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || `field_${idx}`).trim();
                    el.setAttribute('data-jobagent-idx', String(idx));
                    items.push({
                        idx,
                        selector: `[data-jobagent-idx="${idx}"]`,
                        label,
                        type,
                        required: el.required || false
                    });
                });
                return items;
            }"""
        )

        filled: Dict[str, str] = {}
        custom_questions: List[dict] = []
        resume_uploaded = False
        cover_note = resume.content.cover_letter_note

        for field in fields:
            if field["type"] == "file":
                if Path(resume.pdf_path).exists():
                    await page.set_input_files(field["selector"], resume.pdf_path)
                    resume_uploaded = True
                    filled[field["label"]] = Path(resume.pdf_path).name
                continue

            value = map_standard_field(field["label"], self.profile, cover_note)
            if value is not None and value != "":
                await self._set_field_value(page, field, value)
                filled[field["label"]] = value
            elif field["type"] in ("text", "textarea", "select"):
                custom_questions.append(field)

        if custom_questions:
            answers = await self.answer_custom_questions(
                job, [f["label"] for f in custom_questions], cover_note
            )
            for field in custom_questions:
                ans = answers.get(field["label"], "")
                if ans:
                    await self._set_field_value(page, field, ans)
                    filled[field["label"]] = ans

        unfilled_required = [
            f["label"] for f in fields if f["required"] and f["label"] not in filled
        ]

        shot_path = self.screenshot_dir / f"{job.job_id}_draft.png"
        await page.screenshot(path=str(shot_path), full_page=True)

        status = "ready_to_submit" if not unfilled_required else "manual_review"
        return FilledApplicationDraft(
            job_id=job.job_id,
            apply_url=apply_url,
            status=status,
            filled_fields=filled,
            unfilled_required_fields=unfilled_required,
            resume_uploaded=resume_uploaded,
            screenshot_path=str(shot_path),
            notes="Form filled and paused before Submit." if status == "ready_to_submit" else "Missing required fields.",
        )

    async def _set_field_value(self, page, field: dict, value: str) -> None:
        if field["type"] == "select":
            try:
                await page.select_option(field["selector"], label=value)
            except Exception:
                await page.select_option(field["selector"], index=1)
        elif field["type"] in ("checkbox", "radio"):
            await page.check(field["selector"])
        else:
            await page.fill(field["selector"], value)

    async def run(self, job: JobListing, resume: TailoredResume) -> FilledApplicationDraft:
        """Open the application URL in headless Chromium, fill it, and stop before Submit."""
        from playwright.async_api import async_playwright

        apply_url = job.apply_url or job.url
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.goto(apply_url, wait_until="domcontentloaded", timeout=30000)
                return await self.fill_on_page(page, job, resume)
            except Exception as exc:
                logger.warning("Form-filler failed for %s: %s", apply_url, exc)
                return FilledApplicationDraft(
                    job_id=job.job_id,
                    apply_url=apply_url,
                    status="error",
                    notes=str(exc),
                )
            finally:
                await browser.close()
