import json
import os
from pathlib import Path
from typing import Optional

import httpx
from urllib.parse import urlparse

from models import AuthorizationConfig, CandidateProfile, DiscoveryConfig


BASE_DIR = Path(__file__).resolve().parent


def _fetch_supabase_config(config_key: str) -> Optional[dict]:
    """Load a config JSON from Supabase agent_configs table if configured."""
    raw_url = os.getenv("SUPABASE_URL", "").strip()
    parsed = urlparse(raw_url)
    url = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else raw_url.rstrip("/")
    key = os.getenv("SUPABASE_KEY", "").strip()
    if not url or not key:
        return None
    try:
        resp = httpx.get(
            f"{url}/rest/v1/agent_configs?config_key=eq.{config_key}&select=config_json",
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            timeout=10.0,
        )
        resp.raise_for_status()
        rows = resp.json()
        if rows and isinstance(rows[0].get("config_json"), dict):
            return rows[0]["config_json"]
    except Exception:
        return None
    return None


def load_discovery_config(path: Path | None = None) -> DiscoveryConfig:
    """Load Agent 1 search configuration from Supabase, local JSON, or defaults."""
    cloud = _fetch_supabase_config("search_config")
    if cloud is not None:
        return DiscoveryConfig(**cloud)
    config_path = path or (BASE_DIR / "search_config.json")
    if not config_path.exists():
        return DiscoveryConfig()
    return DiscoveryConfig(**json.loads(config_path.read_text(encoding="utf-8")))


def load_candidate_profile(path: Path | None = None) -> CandidateProfile:
    """Load candidate profile from Supabase, local JSON, or defaults."""
    cloud = _fetch_supabase_config("candidate_profile")
    if cloud is not None:
        return CandidateProfile(**cloud)
    profile_path = path or (BASE_DIR / "candidate_profile.json")
    if not profile_path.exists():
        return CandidateProfile()
    return CandidateProfile(**json.loads(profile_path.read_text(encoding="utf-8")))


def load_authorization_config(path: Path | None = None) -> AuthorizationConfig:
    """Load Agent 5 authorization rules from Supabase, local JSON, or defaults."""
    cloud = _fetch_supabase_config("authorization_config")
    if cloud is not None:
        return AuthorizationConfig(**cloud)
    config_path = path or (BASE_DIR / "authorization_config.json")
    if not config_path.exists():
        return AuthorizationConfig()
    return AuthorizationConfig(**json.loads(config_path.read_text(encoding="utf-8")))
