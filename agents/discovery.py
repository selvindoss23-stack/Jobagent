import asyncio
import email
import hashlib
import imaplib
import logging
import os
import re
from email.message import Message
from typing import Iterable, List, Set
from urllib.parse import urljoin, urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup

from models import DiscoveryConfig, JobListing

logger = logging.getLogger(__name__)


def clean_html(raw_html: str) -> str:
    """Convert raw HTML job description into clean plain text."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def make_job_id(source: str, external_id: str) -> str:
    """Create a deterministic unique job ID across runs."""
    digest = hashlib.sha256(f"{source}:{external_id}".encode("utf-8")).hexdigest()[:16]
    return f"{source}_{digest}"


def matches_filters(job: JobListing, config: DiscoveryConfig) -> bool:
    """Check whether a discovered job matches the user's role/location/exclusion rules."""
    title_lower = job.title.lower()
    desc_lower = job.description.lower()
    loc_lower = job.location.lower()
    combined = f"{title_lower}\n{desc_lower}"

    for bad_kw in config.exclude_keywords:
        if bad_kw.lower() in combined:
            return False

    if config.target_roles:
        if not any(role.lower() in combined for role in config.target_roles):
            return False

    if config.remote_only and "remote" not in loc_lower and "remote" not in title_lower:
        return False

    if config.preferred_locations:
        if not any(loc.lower() in loc_lower for loc in config.preferred_locations):
            return False

    return True


async def fetch_remotive(client: httpx.AsyncClient, config: DiscoveryConfig) -> List[JobListing]:
    """Fetch remote jobs from Remotive's free public API."""
    url = "https://remotive.com/api/remote-jobs"
    resp = await client.get(url, timeout=20.0)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        job_url = item.get("url", "")
        jobs.append(
            JobListing(
                job_id=make_job_id("remotive", str(item.get("id") or job_url)),
                source="remotive",
                title=item.get("title", "").strip(),
                company=item.get("company_name", "").strip(),
                location=item.get("candidate_required_location", "Remote") or "Remote",
                url=job_url,
                apply_url=job_url,
                description=clean_html(item.get("description", "")),
                tags=item.get("tags") or [],
                posted_at=item.get("publication_date"),
            )
        )
    return jobs


async def fetch_arbeitnow(client: httpx.AsyncClient, config: DiscoveryConfig) -> List[JobListing]:
    """Fetch jobs from Arbeitnow's free public API."""
    url = "https://www.arbeitnow.com/api/job-board-api"
    resp = await client.get(url, timeout=20.0)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("data", []):
        job_url = item.get("url", "")
        loc = "Remote" if item.get("remote") else (item.get("location") or "Unknown")
        jobs.append(
            JobListing(
                job_id=make_job_id("arbeitnow", str(item.get("slug") or job_url)),
                source="arbeitnow",
                title=item.get("title", "").strip(),
                company=item.get("company_name", "").strip(),
                location=loc,
                url=job_url,
                apply_url=job_url,
                description=clean_html(item.get("description", "")),
                tags=item.get("tags") or [],
                posted_at=str(item.get("created_at")) if item.get("created_at") else None,
            )
        )
    return jobs


async def fetch_greenhouse_board(client: httpx.AsyncClient, board: str) -> List[JobListing]:
    """Fetch jobs from a company's public Greenhouse board."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    resp = await client.get(url, timeout=20.0)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        job_url = item.get("absolute_url", "")
        loc = (item.get("location") or {}).get("name", "Unknown")
        jobs.append(
            JobListing(
                job_id=make_job_id(f"greenhouse:{board}", str(item.get("id") or job_url)),
                source=f"greenhouse:{board}",
                title=item.get("title", "").strip(),
                company=board.replace("-", " ").title(),
                location=loc,
                url=job_url,
                apply_url=job_url,
                description=clean_html(item.get("content", "")),
                posted_at=item.get("updated_at"),
            )
        )
    return jobs


async def fetch_lever_board(client: httpx.AsyncClient, board: str) -> List[JobListing]:
    """Fetch jobs from a company's public Lever board."""
    url = f"https://api.lever.co/v0/postings/{board}?mode=json"
    resp = await client.get(url, timeout=20.0)
    resp.raise_for_status()
    jobs = []
    for item in resp.json():
        job_url = item.get("hostedUrl", "")
        apply_url = item.get("applyUrl") or job_url
        loc = (item.get("categories") or {}).get("location", "Unknown")
        jobs.append(
            JobListing(
                job_id=make_job_id(f"lever:{board}", str(item.get("id") or job_url)),
                source=f"lever:{board}",
                title=item.get("text", "").strip(),
                company=board.replace("-", " ").title(),
                location=loc,
                url=job_url,
                apply_url=apply_url,
                description=clean_html(item.get("description", "")),
                posted_at=str(item.get("createdAt")) if item.get("createdAt") else None,
            )
        )
    return jobs


async def fetch_rss_feed(client: httpx.AsyncClient, feed_url: str) -> List[JobListing]:
    """Fetch jobs from any RSS/Atom job feed."""
    resp = await client.get(feed_url, timeout=20.0)
    resp.raise_for_status()
    parsed = feedparser.parse(resp.text)
    jobs = []
    for entry in parsed.entries:
        job_url = entry.get("link", "")
        summary = entry.get("summary") or entry.get("description") or ""
        jobs.append(
            JobListing(
                job_id=make_job_id("rss", entry.get("id") or job_url),
                source="rss",
                title=entry.get("title", "").strip(),
                company=entry.get("author", "Unknown").strip(),
                location="Remote",
                url=job_url,
                apply_url=job_url,
                description=clean_html(summary),
                posted_at=entry.get("published"),
            )
        )
    return jobs


async def fetch_ashby_board(client: httpx.AsyncClient, board: str) -> List[JobListing]:
    """Fetch jobs from a company's public Ashby job board."""
    url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
    resp = await client.get(url, timeout=20.0)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        job_url = item.get("jobUrl") or item.get("applyUrl") or ""
        loc = item.get("location") or ("Remote" if item.get("isRemote") else "Unknown")
        jobs.append(
            JobListing(
                job_id=make_job_id(f"ashby:{board}", str(item.get("id") or job_url)),
                source=f"ashby:{board}",
                title=item.get("title", "").strip(),
                company=board.replace("-", " ").title(),
                location=loc,
                url=job_url,
                apply_url=item.get("applyUrl") or job_url,
                description=clean_html(item.get("descriptionHtml") or item.get("descriptionPlain", "")),
                posted_at=item.get("publishedAt"),
            )
        )
    return jobs


def extract_career_links(html: str, base_url: str) -> List[tuple[str, str]]:
    """Extract likely (title, absolute_url) pairs from a generic company career page."""
    soup = BeautifulSoup(html, "html.parser")
    job_path_hints = ("/job", "/jobs", "/career", "/careers", "/position", "/opening", "/apply", "gh_jid")
    seen_urls: Set[str] = set()
    links: List[tuple[str, str]] = []

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        title = " ".join(anchor.get_text(" ", strip=True).split())
        if not title or len(title) < 4 or len(title) > 140:
            continue
        full_url = urljoin(base_url, href)
        if full_url in seen_urls or not full_url.startswith(("http://", "https://")):
            continue
        href_lower = full_url.lower()
        if any(hint in href_lower for hint in job_path_hints):
            seen_urls.add(full_url)
            links.append((title, full_url))
    return links


async def fetch_career_page(client: httpx.AsyncClient, career_url: str) -> List[JobListing]:
    """Fetch jobs from a custom company career page URL."""
    resp = await client.get(career_url, timeout=20.0)
    resp.raise_for_status()
    domain = urlparse(career_url).netloc.replace("www.", "")
    company = domain.split(".")[0].replace("-", " ").title()
    jobs = []
    for title, job_url in extract_career_links(resp.text, career_url):
        jobs.append(
            JobListing(
                job_id=make_job_id(f"career:{domain}", job_url),
                source=f"career:{domain}",
                title=title,
                company=company,
                location="Remote",
                url=job_url,
                apply_url=job_url,
                description=title,
            )
        )
    return jobs


def extract_alert_urls(body_text: str, senders: List[str]) -> List[str]:
    """Extract LinkedIn, Naukri, or other job-alert URLs from an email body."""
    raw_urls = re.findall(r"https?://[^\s<>\"']+", body_text)
    job_url_patterns = (
        "linkedin.com/jobs/view",
        "linkedin.com/comm/jobs/view",
        "naukri.com/job-listings",
        "naukri.com/jd/",
    )
    cleaned: List[str] = []
    seen: Set[str] = set()
    for url in raw_urls:
        url = url.rstrip(".,);]")
        lower = url.lower()
        if any(pat in lower for pat in job_url_patterns) or any(s.lower() in lower for s in senders):
            if ("job" in lower or "jd" in lower) and url not in seen:
                seen.add(url)
                cleaned.append(url)
    return cleaned


def _get_email_body(msg: Message) -> str:
    """Extract text/html or text/plain content from an email.message.Message."""
    parts: List[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                payload = part.get_payload(decode=True)
                if payload:
                    parts.append(payload.decode(errors="ignore"))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            parts.append(payload.decode(errors="ignore"))
    return "\n".join(parts)


def fetch_email_alerts_sync(config: DiscoveryConfig) -> List[JobListing]:
    """Read recent unread job-alert emails (LinkedIn/Naukri) via IMAP."""
    email_addr = os.getenv("ALERT_EMAIL_ADDRESS", "").strip()
    app_password = os.getenv("ALERT_EMAIL_APP_PASSWORD", "").strip()
    imap_host = os.getenv("ALERT_IMAP_HOST", "imap.gmail.com").strip()

    if not email_addr or not app_password:
        logger.info("Email alerts enabled, but ALERT_EMAIL_ADDRESS/APP_PASSWORD not set.")
        return []

    jobs: List[JobListing] = []
    with imaplib.IMAP4_SSL(imap_host) as mail:
        mail.login(email_addr, app_password)
        mail.select("INBOX")
        status, data = mail.search(None, "UNSEEN")
        if status != "OK" or not data or not data[0]:
            return []

        for msg_num in data[0].split()[-25:]:
            _, msg_data = mail.fetch(msg_num, "(RFC822)")
            if not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            sender = (msg.get("From") or "").lower()
            subject = (msg.get("Subject") or "Job Alert").strip()
            if config.email_alert_senders and not any(
                s.lower() in sender for s in config.email_alert_senders
            ):
                continue

            body = _get_email_body(msg)
            for job_url in extract_alert_urls(body, config.email_alert_senders):
                source = "linkedin_alert" if "linkedin.com" in job_url.lower() else (
                    "naukri_alert" if "naukri.com" in job_url.lower() else "email_alert"
                )
                jobs.append(
                    JobListing(
                        job_id=make_job_id(source, job_url),
                        source=source,
                        title=subject,
                        company="From Email Alert",
                        location="Remote",
                        url=job_url,
                        apply_url=job_url,
                        description=clean_html(body)[:2000],
                    )
                )
    return jobs


async def fetch_email_alerts(config: DiscoveryConfig) -> List[JobListing]:
    """Async wrapper for reading job-alert emails."""
    return await asyncio.to_thread(fetch_email_alerts_sync, config)


class JobDiscoveryAgent:
    """Agent 1: Discovers new, matching jobs from free cloud sources."""

    def __init__(self, config: DiscoveryConfig):
        self.config = config

    async def run(self, seen_job_ids: Set[str] | None = None) -> List[JobListing]:
        seen = set(seen_job_ids or ())
        async with httpx.AsyncClient(follow_redirects=True) as client:
            tasks = []
            if self.config.enable_remotive:
                tasks.append(fetch_remotive(client, self.config))
            if self.config.enable_arbeitnow:
                tasks.append(fetch_arbeitnow(client, self.config))
            for board in self.config.greenhouse_boards:
                tasks.append(fetch_greenhouse_board(client, board))
            for board in self.config.lever_boards:
                tasks.append(fetch_lever_board(client, board))
            for board in self.config.ashby_boards:
                tasks.append(fetch_ashby_board(client, board))
            for career_url in self.config.career_urls:
                tasks.append(fetch_career_page(client, career_url))
            for feed_url in self.config.rss_feeds:
                tasks.append(fetch_rss_feed(client, feed_url))
            if self.config.enable_email_alerts:
                tasks.append(fetch_email_alerts(self.config))

            results = await asyncio.gather(*tasks, return_exceptions=True)

        discovered: List[JobListing] = []
        for result in results:
            if isinstance(result, Exception):
                logger.warning("Job source failed: %s", result)
                continue
            for job in self._filter_and_dedupe(result, seen):
                discovered.append(job)
                if len(discovered) >= self.config.max_jobs_per_run:
                    return discovered

        return discovered

    def _filter_and_dedupe(
        self, jobs: Iterable[JobListing], seen: Set[str]
    ) -> List[JobListing]:
        accepted = []
        for job in jobs:
            if not job.url or job.job_id in seen:
                continue
            if matches_filters(job, self.config):
                seen.add(job.job_id)
                accepted.append(job)
        return accepted


if __name__ == "__main__":
    from config import load_discovery_config

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = load_discovery_config()
    found = asyncio.run(JobDiscoveryAgent(cfg).run())
    print(f"Discovered {len(found)} matching jobs:")
    for idx, j in enumerate(found[:10], start=1):
        print(f"{idx}. [{j.source}] {j.title} @ {j.company} ({j.location}) -> {j.url}")
