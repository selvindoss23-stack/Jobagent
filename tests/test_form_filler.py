import asyncio
from unittest.mock import MagicMock

from agents.form_filler import (
    ApplicationFormFillerAgent,
    _FormAnswersPayload,
    detect_gate,
    map_standard_field,
)
from models import CandidateProfile, JobListing


def test_detect_gate_catches_captcha_and_login():
    assert detect_gate('<div class="g-recaptcha"></div>') == "captcha_blocked"
    assert detect_gate("<p>Please Sign in to apply for this role</p>") == "login_required"
    assert detect_gate("<form><input name='email'></form>") is None


def test_map_standard_field_maps_profile_fields():
    profile = CandidateProfile(
        full_name="Selvin Doss",
        email="selvin@example.com",
        phone="+91-9999999999",
        links={"github": "https://github.com/selvin"},
    )
    assert map_standard_field("First Name", profile) == "Selvin"
    assert map_standard_field("Last Name", profile) == "Doss"
    assert map_standard_field("Email Address", profile) == "selvin@example.com"
    assert map_standard_field("GitHub Profile", profile) == "https://github.com/selvin"
    assert map_standard_field("Why do you want to join us?", profile) is None


def test_answer_custom_questions_uses_llm():
    profile = CandidateProfile(full_name="Selvin Doss")
    mock_llm = MagicMock()
    mock_llm.generate_json.return_value = _FormAnswersPayload(
        answers={"Years of Python experience?": "2 years"}
    )
    agent = ApplicationFormFillerAgent(profile=profile, llm=mock_llm)
    job = JobListing(
        job_id="1",
        source="remotive",
        title="Python Dev",
        company="Acme",
        url="https://example.com/1",
        description="Python role",
    )
    answers = asyncio.run(
        agent.answer_custom_questions(job, ["Years of Python experience?"], "Excited to apply.")
    )
    assert answers == {"Years of Python experience?": "2 years"}
