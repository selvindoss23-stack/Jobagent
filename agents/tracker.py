import asyncio
import json
import logging
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import List, Optional, Set
from urllib.parse import urlparse

import httpx

from models import (
    ApplicationRecord,
    EligibilityResult,
    JobListing,
    SubmissionResult,
    TailoredResume,
)

logger = logging.getLogger(__name__)


class TrackerAndNotifierAgent:
    """Agent 6: Updates the cloud database (Supabase or JSON fallback) and sends notifications."""

    def __init__(self, fallback_path: Path | None = None):
        raw_url = os.getenv("SUPABASE_URL", "").strip()
        parsed = urlparse(raw_url)
        self.supabase_url = (
            f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else raw_url.rstrip("/")
        )
        self.supabase_key = os.getenv("SUPABASE_KEY", "").strip()
        self.bucket = os.getenv("SUPABASE_RESUME_BUCKET", "resumes").strip()
        self.fallback_path = fallback_path or (
            Path(__file__).resolve().parent.parent / "data" / "applications.json"
        )

    @property
    def use_supabase(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    def _headers(self) -> dict:
        return {
            "apikey": self.supabase_key,
            "Authorization": f"Bearer {self.supabase_key}",
            "Content-Type": "application/json",
        }

    async def get_seen_job_ids(self) -> Set[str]:
        """Fetch previously processed job IDs so Agent 1 skips duplicates."""
        if self.use_supabase:
            url = f"{self.supabase_url}/rest/v1/applications?select=job_id"
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=self._headers())
                resp.raise_for_status()
                return {row["job_id"] for row in resp.json() if row.get("job_id")}

        if self.fallback_path.exists():
            rows = json.loads(self.fallback_path.read_text(encoding="utf-8"))
            return {row["job_id"] for row in rows if row.get("job_id")}
        return set()

    async def get_applications_today_count(self) -> int:
        """Count how many applications were submitted today (UTC) for Agent 5's daily cap."""
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.use_supabase:
            url = (
                f"{self.supabase_url}/rest/v1/applications"
                f"?select=job_id&submission_status=eq.submitted"
                f"&updated_at=gte.{today_prefix}T00:00:00Z"
            )
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=self._headers())
                resp.raise_for_status()
                return len(resp.json())

        if self.fallback_path.exists():
            rows = json.loads(self.fallback_path.read_text(encoding="utf-8"))
            return sum(
                1
                for r in rows
                if r.get("submission_status") == "submitted"
                and (r.get("updated_at") or "").startswith(today_prefix)
            )
        return 0

    async def upload_resume_pdf(self, pdf_path: str) -> Optional[str]:
        """Upload tailored PDF to Supabase Storage if configured; return public URL."""
        path = Path(pdf_path)
        if not self.use_supabase or not path.exists():
            return None

        object_name = path.name
        upload_url = f"{self.supabase_url}/storage/v1/object/{self.bucket}/{object_name}"
        headers = {
            "apikey": self.supabase_key,
            "Authorization": f"Bearer {self.supabase_key}",
            "Content-Type": "application/pdf",
            "x-upsert": "true",
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(upload_url, headers=headers, content=path.read_bytes())
            if resp.status_code in (200, 201):
                return f"{self.supabase_url}/storage/v1/object/public/{self.bucket}/{object_name}"
            logger.warning("Resume upload failed (%s): %s", resp.status_code, resp.text)
            return None

    async def save_record(self, record: ApplicationRecord) -> None:
        """Upsert an ApplicationRecord into Supabase or the JSON fallback."""
        data = record.model_dump()
        if not data.get("updated_at"):
            data["updated_at"] = datetime.now(timezone.utc).isoformat()

        if self.use_supabase:
            url = f"{self.supabase_url}/rest/v1/applications?on_conflict=job_id"
            headers = {**self._headers(), "Prefer": "resolution=merge-duplicates"}
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, headers=headers, json=data)
                resp.raise_for_status()
            return

        self.fallback_path.parent.mkdir(parents=True, exist_ok=True)
        existing: List[dict] = []
        if self.fallback_path.exists():
            existing = json.loads(self.fallback_path.read_text(encoding="utf-8"))
        existing = [r for r in existing if r.get("job_id") != record.job_id]
        existing.append(data)
        self.fallback_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    def _send_email_sync(self, subject: str, body: str) -> None:
        email_addr = os.getenv("ALERT_EMAIL_ADDRESS", "").strip()
        app_pw = os.getenv("ALERT_EMAIL_APP_PASSWORD", "").strip()
        if not email_addr or not app_pw:
            return
        smtp_host = os.getenv("ALERT_SMTP_HOST", "smtp.gmail.com").strip()
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = email_addr
        msg["To"] = email_addr
        msg.set_content(body)
        with smtplib.SMTP_SSL(smtp_host, 465) as smtp:
            smtp.login(email_addr, app_pw)
            smtp.send_message(msg)

    async def notify(self, message: str, subject: str = "JobAgent Run Update") -> None:
        """Send notification via Gmail/SMTP email."""
        try:
            await asyncio.to_thread(self._send_email_sync, subject, message)
        except Exception as exc:
            logger.warning("Email notification failed: %s", exc)

    async def run(
        self,
        job: JobListing,
        eligibility: EligibilityResult,
        submission: SubmissionResult,
        resume: TailoredResume | None = None,
    ) -> ApplicationRecord:
        """Upload resume (if any), save application record, and send notification."""
        resume_url = None
        if resume and resume.pdf_path:
            resume_url = await self.upload_resume_pdf(resume.pdf_path)

        record = ApplicationRecord(
            job_id=job.job_id,
            title=job.title,
            company=job.company,
            location=job.location,
            source=job.source,
            url=job.apply_url or job.url,
            match_score=eligibility.match_score,
            eligible=eligibility.eligible,
            submission_status=submission.status,
            submission_method=submission.method,
            resume_url=resume_url,
            notes=submission.notes or eligibility.disqualification_reason or "",
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        await self.save_record(record)

        summary = (
            f"[{record.submission_status.upper()}] {record.title} @ {record.company}\n"
            f"Score: {record.match_score}% | Method: {record.submission_method}\n"
            f"Link: {record.url}"
        )
        if record.notes:
            summary += f"\nNotes: {record.notes}"
        await self.notify(summary)
        return record
