import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from agents.resume_builder import ResumeTailoringAgent
from models import (
    CandidateProfile,
    EligibilityResult,
    JobListing,
    TailoredResumeContent,
)


def test_resume_agent_renders_tailored_html_and_calls_pdf(tmp_path: Path):
    profile = CandidateProfile(
        full_name="Selvin Doss",
        email="selvin@example.com",
        location="India",
        skills=["Python", "FastAPI", "SQL"],
        links={"github": "https://github.com/example"},
    )
    mock_llm = MagicMock()
    mock_llm.generate_json.return_value = TailoredResumeContent(
        tailored_summary="Python Backend Engineer specializing in FastAPI microservices.",
        highlighted_skills=["Python", "FastAPI", "SQL"],
        tailored_experience=[
            {
                "role": "Backend Developer",
                "company": "TechCorp",
                "dates": "2023 - Present",
                "bullets": ["Built scalable FastAPI endpoints."],
            }
        ],
        tailored_projects=[],
        cover_letter_note="Excited to apply for the Python Engineer role.",
    )

    job = JobListing(
        job_id="remotive_202",
        source="remotive",
        title="Python Engineer",
        company="Acme AI",
        location="Remote",
        url="https://example.com/202",
        description="Looking for Python and FastAPI experience.",
    )
    eligibility = EligibilityResult(
        job_id="remotive_202",
        eligible=True,
        match_score=90,
        matched_skills=["Python", "FastAPI"],
    )

    agent = ResumeTailoringAgent(profile=profile, llm=mock_llm, output_dir=tmp_path)
    with patch.object(agent, "html_to_pdf", new=AsyncMock(return_value=tmp_path / "test.pdf")) as pdf_mock:
        result = asyncio.run(agent.run(job, eligibility, generate_pdf=True))

    assert "Selvin Doss" in result.html_content
    assert "FastAPI microservices" in result.html_content
    assert result.pdf_path.endswith(".pdf")
    pdf_mock.assert_awaited_once()
