import asyncio
import json
import re
import tempfile
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from llm_client import CloudLLMClient
from models import (
    CandidateProfile,
    EligibilityResult,
    JobListing,
    TailoredResume,
    TailoredResumeContent,
)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

SYSTEM_PROMPT = (
    "You are an expert ATS resume writer. Tailor the candidate's summary, skill ordering, "
    "and experience/project bullet points to align with the target job description. "
    "STRICT RULE: Never invent companies, job titles, dates, degrees, or skills the "
    "candidate does not actually have in their Master Profile."
)


def _safe_filename(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", text).strip("_")[:50] or "resume"


class ResumeTailoringAgent:
    """Agent 3: Creates a tailored, ATS-friendly PDF resume for an eligible job."""

    def __init__(
        self,
        profile: CandidateProfile,
        llm: CloudLLMClient | None = None,
        output_dir: Path | None = None,
    ):
        self.profile = profile
        self.llm = llm or CloudLLMClient()
        self.output_dir = output_dir or (Path(tempfile.gettempdir()) / "jobagent_resumes")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.jinja_env = Environment(
            loader=FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=select_autoescape(["html", "xml"]),
        )

    async def tailor_content(
        self, job: JobListing, eligibility: EligibilityResult
    ) -> TailoredResumeContent:
        """Ask the Cloud AI Brain to tailor resume sections without fabricating facts."""
        master_data = {
            "summary": self.profile.summary,
            "skills": self.profile.skills,
            "experience": self.profile.experience,
            "projects": self.profile.projects,
        }
        prompt = (
            f"Master Profile:\n{json.dumps(master_data, indent=2)}\n\n"
            f"Target Job: {job.title} at {job.company}\n"
            f"Matched Skills: {', '.join(eligibility.matched_skills)}\n"
            f"Job Description:\n{job.description[:4000]}\n\n"
            f"Return tailored_summary, highlighted_skills (ordered by relevance), "
            f"tailored_experience (preserving company/role/dates), tailored_projects, "
            f"and a concise 3-sentence cover_letter_note."
        )
        return await asyncio.to_thread(
            self.llm.generate_json,
            prompt,
            TailoredResumeContent,
            SYSTEM_PROMPT,
        )

    def render_html(self, content: TailoredResumeContent) -> str:
        """Render the tailored resume content into an ATS-friendly HTML document."""
        template = self.jinja_env.get_template("resume.html")
        return template.render(profile=self.profile, content=content)

    async def html_to_pdf(self, html_content: str, pdf_path: Path) -> Path:
        """Convert HTML to a clean A4 PDF using headless Chromium (Playwright)."""
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(html_content, wait_until="networkidle")
                await page.pdf(path=str(pdf_path), format="A4", print_background=True)
            finally:
                await browser.close()
        return pdf_path

    async def run(
        self, job: JobListing, eligibility: EligibilityResult, generate_pdf: bool = True
    ) -> TailoredResume:
        """Tailor content, render HTML, and compile the PDF resume."""
        content = await self.tailor_content(job, eligibility)
        html_content = self.render_html(content)
        filename = f"{_safe_filename(job.company)}_{_safe_filename(job.title)}_{job.job_id}.pdf"
        pdf_path = self.output_dir / filename

        if generate_pdf:
            await self.html_to_pdf(html_content, pdf_path)

        return TailoredResume(
            job_id=job.job_id,
            pdf_path=str(pdf_path),
            html_content=html_content,
            content=content,
        )
