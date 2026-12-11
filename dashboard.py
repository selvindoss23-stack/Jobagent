import json
import os
from pathlib import Path

import httpx
import streamlit as st
from dotenv import load_dotenv

from config import (
    BASE_DIR,
    load_authorization_config,
    load_candidate_profile,
    load_discovery_config,
)

load_dotenv()

st.set_page_config(page_title="JobAgent Admin Dashboard", layout="wide")
st.title("JobAgent — Cloud Admin Dashboard")

SUPABASE_URL = (os.getenv("SUPABASE_URL") or st.secrets.get("SUPABASE_URL", "")).rstrip("/")
SUPABASE_KEY = (os.getenv("SUPABASE_KEY") or st.secrets.get("SUPABASE_KEY", "")).strip()
USE_CLOUD = bool(SUPABASE_URL and SUPABASE_KEY)


def _headers() -> dict:
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }


def save_config(config_key: str, filename: str, data: dict) -> None:
    if USE_CLOUD:
        resp = httpx.post(
            f"{SUPABASE_URL}/rest/v1/agent_configs?on_conflict=config_key",
            headers={**_headers(), "Prefer": "resolution=merge-duplicates"},
            json={"config_key": config_key, "config_json": data},
            timeout=10.0,
        )
        resp.raise_for_status()
    else:
        (BASE_DIR / filename).write_text(json.dumps(data, indent=2), encoding="utf-8")


def load_applications() -> list[dict]:
    if USE_CLOUD:
        try:
            resp = httpx.get(
                f"{SUPABASE_URL}/rest/v1/applications?select=*&order=updated_at.desc",
                headers=_headers(),
                timeout=10.0,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            st.error(f"Failed to load applications from Supabase: {exc}")
            return []
    fallback = BASE_DIR / "data" / "applications.json"
    if fallback.exists():
        return json.loads(fallback.read_text(encoding="utf-8"))
    return []


def _parse_lines(text: str) -> list[str]:
    return [line.strip() for line in text.replace(",", "\n").splitlines() if line.strip()]


st.caption(
    f"Storage Mode: **{'Supabase Cloud' if USE_CLOUD else 'Local JSON Fallback'}**"
)

tab_apps, tab_search, tab_profile, tab_auth = st.tabs(
    [
        "Applications Tracker",
        "Job Search Filters (Agent 1)",
        "Profile & Eligibility (Agents 2-3)",
        "Authorization Rules (Agent 5)",
    ]
)

with tab_apps:
    apps = load_applications()
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Discovered", len(apps))
    col2.metric("Submitted", sum(1 for a in apps if a.get("submission_status") == "submitted"))
    col3.metric(
        "Needs Manual Action",
        sum(1 for a in apps if a.get("submission_status") == "needs_manual_action"),
    )
    col4.metric("Skipped", sum(1 for a in apps if "skipped" in (a.get("submission_status") or "")))

    status_filter = st.multiselect(
        "Filter by Status",
        sorted({a.get("submission_status", "") for a in apps if a.get("submission_status")}),
    )
    filtered = [
        a for a in apps if not status_filter or a.get("submission_status") in status_filter
    ]
    st.dataframe(filtered, use_container_width=True)

with tab_search:
    cfg = load_discovery_config()
    with st.form("search_filters_form"):
        c1, c2 = st.columns(2)
        target_roles = c1.text_area("Target Roles (one per line)", "\n".join(cfg.target_roles))
        preferred_locations = c2.text_area(
            "Preferred Locations (one per line)", "\n".join(cfg.preferred_locations)
        )
        exclude_keywords = c1.text_area(
            "Exclude Keywords (one per line)", "\n".join(cfg.exclude_keywords)
        )
        career_urls = c2.text_area(
            "Company Career Page URLs (one per line)", "\n".join(cfg.career_urls)
        )
        greenhouse = c1.text_input("Greenhouse Boards (comma-separated)", ", ".join(cfg.greenhouse_boards))
        lever = c2.text_input("Lever Boards (comma-separated)", ", ".join(cfg.lever_boards))
        ashby = c1.text_input("Ashby Boards (comma-separated)", ", ".join(cfg.ashby_boards))
        rss = c2.text_area("RSS Feeds (one per line)", "\n".join(cfg.rss_feeds))

        t1, t2, t3, t4 = st.columns(4)
        remote_only = t1.checkbox("Remote Only", value=cfg.remote_only)
        enable_remotive = t2.checkbox("Enable Remotive", value=cfg.enable_remotive)
        enable_arbeitnow = t3.checkbox("Enable Arbeitnow", value=cfg.enable_arbeitnow)
        enable_email_alerts = t4.checkbox(
            "Enable Email Alerts (LinkedIn/Naukri)", value=cfg.enable_email_alerts
        )
        max_jobs = st.slider("Max Jobs Per Run", 5, 100, cfg.max_jobs_per_run)

        if st.form_submit_button("Save Search Filters"):
            updated = cfg.model_copy(
                update={
                    "target_roles": _parse_lines(target_roles),
                    "preferred_locations": _parse_lines(preferred_locations),
                    "exclude_keywords": _parse_lines(exclude_keywords),
                    "career_urls": _parse_lines(career_urls),
                    "greenhouse_boards": _parse_lines(greenhouse),
                    "lever_boards": _parse_lines(lever),
                    "ashby_boards": _parse_lines(ashby),
                    "rss_feeds": _parse_lines(rss),
                    "remote_only": remote_only,
                    "enable_remotive": enable_remotive,
                    "enable_arbeitnow": enable_arbeitnow,
                    "enable_email_alerts": enable_email_alerts,
                    "max_jobs_per_run": max_jobs,
                }
            )
            save_config("search_config", "search_config.json", updated.model_dump())
            st.success("Search filters saved!")

with tab_profile:
    prof = load_candidate_profile()
    with st.form("profile_form"):
        c1, c2 = st.columns(2)
        full_name = c1.text_input("Full Name", prof.full_name)
        email = c2.text_input("Email", prof.email)
        location = c1.text_input("Location", prof.location)
        work_auth = c2.text_input("Work Authorization", prof.work_authorization)
        yoe = c1.number_input("Years of Experience", 0.0, 40.0, float(prof.years_of_experience), 0.5)
        min_score = c2.slider("Minimum Eligibility Match Score (%)", 0, 100, prof.min_match_score)
        skills = c1.text_area("Skills (comma or newline separated)", ", ".join(prof.skills))
        deal_breakers = c2.text_area("Deal-Breakers (one per line)", "\n".join(prof.deal_breakers))
        summary = st.text_area("Master Summary", prof.summary)

        if st.form_submit_button("Save Profile & Eligibility"):
            updated = prof.model_copy(
                update={
                    "full_name": full_name,
                    "email": email,
                    "location": location,
                    "work_authorization": work_auth,
                    "years_of_experience": yoe,
                    "min_match_score": min_score,
                    "skills": _parse_lines(skills),
                    "deal_breakers": _parse_lines(deal_breakers),
                    "summary": summary,
                }
            )
            save_config("candidate_profile", "candidate_profile.json", updated.model_dump())
            st.success("Profile & eligibility settings saved!")

with tab_auth:
    auth = load_authorization_config()
    with st.form("auth_form"):
        mode = st.selectbox(
            "Submission Mode",
            ["approval_required", "auto_submit"],
            index=0 if auth.mode == "approval_required" else 1,
        )
        auto_min = st.slider("Auto-Submit Minimum Match Score (%)", 50, 100, auth.auto_submit_min_score)
        daily_cap = st.number_input("Max Applications Per Day", 1, 100, auth.max_applications_per_day)
        blocked = st.text_area("Blocked Companies (one per line)", "\n".join(auth.blocked_companies))
        dry_run = st.checkbox("Dry Run (fill forms & test without clicking Submit)", value=auth.dry_run)

        if st.form_submit_button("Save Authorization Rules"):
            updated = auth.model_copy(
                update={
                    "mode": mode,
                    "auto_submit_min_score": auto_min,
                    "max_applications_per_day": int(daily_cap),
                    "blocked_companies": _parse_lines(blocked),
                    "dry_run": dry_run,
                }
            )
            save_config("authorization_config", "authorization_config.json", updated.model_dump())
            st.success("Authorization rules saved!")
