import html
import json
import os
import sys
from pathlib import Path

import httpx
from urllib.parse import urlparse
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import (
    load_authorization_config,
    load_candidate_profile,
    load_discovery_config,
)

app = FastAPI(title="JobAgent Admin Dashboard")


@app.middleware("http")
async def vercel_path_rewrite(request: Request, call_next):
    vpath = request.query_params.get("__path")
    if vpath:
        request.scope["path"] = vpath if vpath.startswith("/") else f"/{vpath}"
    return await call_next(request)


def _supabase_creds() -> tuple[str, str]:
    raw_url = os.getenv("SUPABASE_URL", "").strip()
    parsed = urlparse(raw_url)
    url = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else raw_url.rstrip("/")
    key = os.getenv("SUPABASE_KEY", "").strip()
    return url, key


def _headers(key: str) -> dict:
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }


def _parse_lines(raw: str) -> list[str]:
    return [line.strip() for line in raw.replace(",", "\n").splitlines() if line.strip()]


def _save_config(config_key: str, filename: str, data: dict) -> None:
    url, key = _supabase_creds()
    if url and key:
        resp = httpx.post(
            f"{url}/rest/v1/agent_configs?on_conflict=config_key",
            headers={**_headers(key), "Prefer": "resolution=merge-duplicates"},
            json={"config_key": config_key, "config_json": data},
            timeout=10.0,
        )
        if resp.is_error:
            raise RuntimeError(f"Supabase {resp.status_code}: {resp.text}")
    elif os.getenv("VERCEL"):
        raise RuntimeError("SUPABASE_URL or SUPABASE_KEY is missing in Vercel Environment Variables.")
    else:
        (ROOT_DIR / filename).write_text(json.dumps(data, indent=2), encoding="utf-8")


def _load_applications() -> list[dict]:
    url, key = _supabase_creds()
    if url and key:
        try:
            resp = httpx.get(
                f"{url}/rest/v1/applications?select=*&order=updated_at.desc",
                headers=_headers(key),
                timeout=10.0,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception:
            return []
    fallback = ROOT_DIR / "data" / "applications.json"
    if fallback.exists():
        return json.loads(fallback.read_text(encoding="utf-8"))
    return []


def _is_authorized(request: Request) -> bool:
    admin_pw = os.getenv("ADMIN_PASSWORD", "").strip()
    if not admin_pw:
        return True
    return request.cookies.get("jobagent_auth") == admin_pw


@app.post("/login")
async def login(password: str = Form(...)):
    admin_pw = os.getenv("ADMIN_PASSWORD", "").strip()
    resp = RedirectResponse(url="/", status_code=303)
    if password == admin_pw:
        resp.set_cookie("jobagent_auth", admin_pw, httponly=True, samesite="lax")
    return resp


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, saved: str = "", error: str = ""):
    if not _is_authorized(request):
        return HTMLResponse(
            """<!DOCTYPE html><html><head><title>JobAgent Login</title>
            <style>body{font-family:system-ui;background:#0f172a;color:#e2e8f0;display:flex;justify-content:center;align-items:center;height:100vh;margin:0}
            form{background:#1e293b;padding:28px;border-radius:12px;width:320px}input,button{width:100%;padding:10px;margin-top:10px;border-radius:8px;border:1px solid #334155;box-sizing:border-box}
            input{background:#0f172a;color:#fff}button{background:#2563eb;color:#fff;border:none;font-weight:600;cursor:pointer}</style></head>
            <body><form method="post" action="/login"><h2>JobAgent Admin</h2>
            <input type="password" name="password" placeholder="Admin Password" required />
            <button type="submit">Unlock Dashboard</button></form></body></html>"""
        )

    url, key = _supabase_creds()
    storage_mode = "Supabase Cloud" if (url and key) else "Local JSON Fallback"
    apps = _load_applications()
    search_cfg = load_discovery_config()
    profile = load_candidate_profile()
    auth_cfg = load_authorization_config()

    total_apps = len(apps)
    submitted_count = sum(1 for a in apps if a.get("submission_status") == "submitted")
    manual_count = sum(1 for a in apps if a.get("submission_status") == "needs_manual_action")
    skipped_count = sum(1 for a in apps if "skipped" in (a.get("submission_status") or ""))

    rows_html = ""
    for a in apps[:100]:
        jid = html.escape(str(a.get("job_id", "")))
        status_val = str(a.get("submission_status", ""))
        actions_html = ""
        if status_val == "awaiting_approval":
            actions_html = (
                f"<form method='post' action='/decision/{jid}' style='display:inline'>"
                f"<input type='hidden' name='decision' value='approved_pending_submit'/>"
                f"<button type='submit' style='margin:0;padding:4px 10px;background:#16a34a;font-size:12px'>Approve</button>"
                f"</form> "
                f"<form method='post' action='/decision/{jid}' style='display:inline'>"
                f"<input type='hidden' name='decision' value='rejected_by_user'/>"
                f"<button type='submit' style='margin:0;padding:4px 10px;background:#dc2626;font-size:12px'>Skip</button>"
                f"</form>"
            )
        rows_html += (
            f"<tr>"
            f"<td><a href='{html.escape(str(a.get('url', '#')))}' target='_blank'>{html.escape(str(a.get('title', '')))}</a></td>"
            f"<td>{html.escape(str(a.get('company', '')))}</td>"
            f"<td>{html.escape(str(a.get('match_score', 0)))}%</td>"
            f"<td><span class='badge'>{html.escape(status_val)}</span></td>"
            f"<td>{actions_html or html.escape(str(a.get('notes', ''))[:80])}</td>"
            f"</tr>"
        )
    if not rows_html:
        rows_html = "<tr><td colspan='5' style='text-align:center;color:#94a3b8'>No applications logged yet. Run your first workflow in GitHub Actions!</td></tr>"

    banner = f"<div class='banner'>Saved {html.escape(saved)} settings!</div>" if saved else ""
    if error:
        banner += f"<div class='banner' style='background:#7f1d1d;color:#fee2e2'>Save failed: {html.escape(error)}</div>"

    return HTMLResponse(f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>JobAgent Admin Dashboard</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background:#0f172a; color:#e2e8f0; margin:0; padding:24px; }}
    .wrap {{ max-width:1100px; margin:0 auto; }}
    h1 {{ margin:0 0 6px 0; }}
    .sub {{ color:#94a3b8; margin-bottom:20px; font-size:14px; }}
    .banner {{ background:#065f46; color:#d1fae5; padding:10px 14px; border-radius:8px; margin-bottom:16px; }}
    .metrics {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-bottom:20px; }}
    .card {{ background:#1e293b; padding:16px; border-radius:10px; border:1px solid #334155; margin-bottom:18px; }}
    .metric-val {{ font-size:26px; font-weight:700; color:#38bdf8; }}
    .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; }}
    label {{ display:block; font-size:13px; color:#cbd5e1; margin-top:10px; margin-bottom:4px; }}
    input[type=text], input[type=number], textarea, select {{ width:100%; padding:8px 10px; border-radius:6px; border:1px solid #475569; background:#0f172a; color:#f8fafc; box-sizing:border-box; }}
    textarea {{ min-height:74px; }}
    .checks {{ display:flex; flex-wrap:wrap; gap:16px; margin-top:12px; }}
    .checks label {{ display:flex; align-items:center; gap:6px; margin:0; }}
    button {{ margin-top:14px; background:#2563eb; color:#fff; border:none; padding:10px 18px; border-radius:8px; font-weight:600; cursor:pointer; }}
    table {{ width:100%; border-collapse:collapse; font-size:14px; }}
    th, td {{ text-align:left; padding:10px 8px; border-bottom:1px solid #334155; }}
    th {{ color:#94a3b8; }}
    a {{ color:#60a5fa; text-decoration:none; }}
    .badge {{ background:#334155; padding:3px 8px; border-radius:999px; font-size:12px; }}
    @media (max-width: 720px) {{ .grid2 {{ grid-template-columns:1fr; }} }}
  </style>
</head>
<body>
<div class="wrap">
  <h1>JobAgent — Cloud Admin Dashboard</h1>
  <div class="sub">Storage: <strong>{storage_mode}</strong></div>
  {banner}

  <div class="metrics">
    <div class="card"><div>Total Discovered</div><div class="metric-val">{total_apps}</div></div>
    <div class="card"><div>Submitted</div><div class="metric-val">{submitted_count}</div></div>
    <div class="card"><div>Needs Manual Action</div><div class="metric-val">{manual_count}</div></div>
    <div class="card"><div>Skipped</div><div class="metric-val">{skipped_count}</div></div>
  </div>

  <div class="card">
    <h2>Applications Tracker</h2>
    <table>
      <thead><tr><th>Role</th><th>Company</th><th>Score</th><th>Status</th><th>Notes</th></tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>1. Job Search Filters (Agent 1)</h2>
    <form method="post" action="/save-search">
      <div class="grid2">
        <div><label>Target Roles (one per line)</label><textarea name="target_roles">{html.escape(chr(10).join(search_cfg.target_roles))}</textarea></div>
        <div><label>Preferred Locations (one per line)</label><textarea name="preferred_locations">{html.escape(chr(10).join(search_cfg.preferred_locations))}</textarea></div>
        <div><label>Exclude Keywords (one per line)</label><textarea name="exclude_keywords">{html.escape(chr(10).join(search_cfg.exclude_keywords))}</textarea></div>
        <div><label>Company Career Page URLs (one per line)</label><textarea name="career_urls">{html.escape(chr(10).join(search_cfg.career_urls))}</textarea></div>
        <div><label>Greenhouse Boards (comma-separated)</label><input type="text" name="greenhouse_boards" value="{html.escape(', '.join(search_cfg.greenhouse_boards))}" /></div>
        <div><label>Lever Boards (comma-separated)</label><input type="text" name="lever_boards" value="{html.escape(', '.join(search_cfg.lever_boards))}" /></div>
        <div><label>Ashby Boards (comma-separated)</label><input type="text" name="ashby_boards" value="{html.escape(', '.join(search_cfg.ashby_boards))}" /></div>
        <div><label>Max Jobs Per Run</label><input type="number" name="max_jobs_per_run" value="{search_cfg.max_jobs_per_run}" min="1" max="100" /></div>
      </div>
      <label>RSS Feeds (one per line)</label>
      <textarea name="rss_feeds">{html.escape(chr(10).join(search_cfg.rss_feeds))}</textarea>
      <div class="checks">
        <label><input type="checkbox" name="remote_only" {'checked' if search_cfg.remote_only else ''} /> Remote Only</label>
        <label><input type="checkbox" name="enable_remotive" {'checked' if search_cfg.enable_remotive else ''} /> Remotive</label>
        <label><input type="checkbox" name="enable_arbeitnow" {'checked' if search_cfg.enable_arbeitnow else ''} /> Arbeitnow</label>
        <label><input type="checkbox" name="enable_email_alerts" {'checked' if search_cfg.enable_email_alerts else ''} /> LinkedIn/Naukri Email Alerts</label>
      </div>
      <button type="submit">Save Search Filters</button>
    </form>
  </div>

  <div class="card">
    <h2>2. Profile &amp; Eligibility (Agents 2 &amp; 3)</h2>
    <form method="post" action="/save-profile">
      <div class="grid2">
        <div><label>Full Name</label><input type="text" name="full_name" value="{html.escape(profile.full_name)}" /></div>
        <div><label>Email</label><input type="text" name="email" value="{html.escape(profile.email)}" /></div>
        <div><label>Location</label><input type="text" name="location" value="{html.escape(profile.location)}" /></div>
        <div><label>Work Authorization</label><input type="text" name="work_authorization" value="{html.escape(profile.work_authorization)}" /></div>
        <div><label>Years of Experience</label><input type="number" step="0.5" name="years_of_experience" value="{profile.years_of_experience}" /></div>
        <div><label>Minimum Match Score (%)</label><input type="number" min="0" max="100" name="min_match_score" value="{profile.min_match_score}" /></div>
        <div><label>Skills (comma or newline separated)</label><textarea name="skills">{html.escape(', '.join(profile.skills))}</textarea></div>
        <div><label>Deal-Breakers (one per line)</label><textarea name="deal_breakers">{html.escape(chr(10).join(profile.deal_breakers))}</textarea></div>
      </div>
      <label>Master Summary</label>
      <textarea name="summary">{html.escape(profile.summary)}</textarea>
      <button type="submit">Save Profile &amp; Eligibility</button>
    </form>
  </div>

  <div class="card">
    <h2>3. Authorization Rules (Agent 5)</h2>
    <form method="post" action="/save-auth">
      <div class="grid2">
        <div>
          <label>Submission Mode</label>
          <select name="mode">
            <option value="approval_required" {'selected' if auth_cfg.mode == 'approval_required' else ''}>approval_required (Vercel Dashboard)</option>
            <option value="auto_submit" {'selected' if auth_cfg.mode == 'auto_submit' else ''}>auto_submit (Pre-Authorized)</option>
          </select>
        </div>
        <div><label>Auto-Submit Min Score (%)</label><input type="number" min="50" max="100" name="auto_submit_min_score" value="{auth_cfg.auto_submit_min_score}" /></div>
        <div><label>Max Applications Per Day</label><input type="number" min="1" max="100" name="max_applications_per_day" value="{auth_cfg.max_applications_per_day}" /></div>
        <div><label>Blocked Companies (one per line)</label><textarea name="blocked_companies">{html.escape(chr(10).join(auth_cfg.blocked_companies))}</textarea></div>
      </div>
      <div class="checks">
        <label><input type="checkbox" name="dry_run" {'checked' if auth_cfg.dry_run else ''} /> Dry Run (test without clicking Submit)</label>
      </div>
      <button type="submit">Save Authorization Rules</button>
    </form>
  </div>
</div>
</body>
</html>""")


@app.post("/save-search")
async def save_search(
    request: Request,
    target_roles: str = Form(""),
    preferred_locations: str = Form(""),
    exclude_keywords: str = Form(""),
    career_urls: str = Form(""),
    greenhouse_boards: str = Form(""),
    lever_boards: str = Form(""),
    ashby_boards: str = Form(""),
    rss_feeds: str = Form(""),
    max_jobs_per_run: int = Form(20),
    remote_only: str | None = Form(None),
    enable_remotive: str | None = Form(None),
    enable_arbeitnow: str | None = Form(None),
    enable_email_alerts: str | None = Form(None),
):
    if not _is_authorized(request):
        return RedirectResponse("/", status_code=303)
    cfg = load_discovery_config().model_copy(
        update={
            "target_roles": _parse_lines(target_roles),
            "preferred_locations": _parse_lines(preferred_locations),
            "exclude_keywords": _parse_lines(exclude_keywords),
            "career_urls": _parse_lines(career_urls),
            "greenhouse_boards": _parse_lines(greenhouse_boards),
            "lever_boards": _parse_lines(lever_boards),
            "ashby_boards": _parse_lines(ashby_boards),
            "rss_feeds": _parse_lines(rss_feeds),
            "max_jobs_per_run": max_jobs_per_run,
            "remote_only": remote_only is not None,
            "enable_remotive": enable_remotive is not None,
            "enable_arbeitnow": enable_arbeitnow is not None,
            "enable_email_alerts": enable_email_alerts is not None,
        }
    )
    try:
        _save_config("search_config", "search_config.json", cfg.model_dump())
    except Exception as exc:
        from urllib.parse import quote_plus
        return RedirectResponse(f"/?error={quote_plus(str(exc))}", status_code=303)
    return RedirectResponse("/?saved=Search+Filters", status_code=303)


@app.post("/save-profile")
async def save_profile(
    request: Request,
    full_name: str = Form(""),
    email: str = Form(""),
    location: str = Form(""),
    work_authorization: str = Form(""),
    years_of_experience: float = Form(2.0),
    min_match_score: int = Form(75),
    skills: str = Form(""),
    deal_breakers: str = Form(""),
    summary: str = Form(""),
):
    if not _is_authorized(request):
        return RedirectResponse("/", status_code=303)
    prof = load_candidate_profile().model_copy(
        update={
            "full_name": full_name,
            "email": email,
            "location": location,
            "work_authorization": work_authorization,
            "years_of_experience": years_of_experience,
            "min_match_score": min_match_score,
            "skills": _parse_lines(skills),
            "deal_breakers": _parse_lines(deal_breakers),
            "summary": summary,
        }
    )
    try:
        _save_config("candidate_profile", "candidate_profile.json", prof.model_dump())
    except Exception as exc:
        from urllib.parse import quote_plus
        return RedirectResponse(f"/?error={quote_plus(str(exc))}", status_code=303)
    return RedirectResponse("/?saved=Profile", status_code=303)


@app.post("/save-auth")
async def save_auth(
    request: Request,
    mode: str = Form("approval_required"),
    auto_submit_min_score: int = Form(85),
    max_applications_per_day: int = Form(15),
    blocked_companies: str = Form(""),
    dry_run: str | None = Form(None),
):
    if not _is_authorized(request):
        return RedirectResponse("/", status_code=303)
    auth = load_authorization_config().model_copy(
        update={
            "mode": mode,
            "auto_submit_min_score": auto_submit_min_score,
            "max_applications_per_day": max_applications_per_day,
            "blocked_companies": _parse_lines(blocked_companies),
            "dry_run": dry_run is not None,
        }
    )
    try:
        _save_config("authorization_config", "authorization_config.json", auth.model_dump())
    except Exception as exc:
        from urllib.parse import quote_plus
        return RedirectResponse(f"/?error={quote_plus(str(exc))}", status_code=303)
    return RedirectResponse("/?saved=Authorization+Rules", status_code=303)


@app.post("/decision/{job_id}")
async def update_decision(request: Request, job_id: str, decision: str = Form(...)):
    if not _is_authorized(request):
        return RedirectResponse("/", status_code=303)
    if decision not in ("approved_pending_submit", "rejected_by_user"):
        return RedirectResponse("/", status_code=303)

    url, key = _supabase_creds()
    note = "Approved in Vercel Dashboard; ready for next run." if decision == "approved_pending_submit" else "Skipped by user in Vercel Dashboard."
    if url and key:
        httpx.patch(
            f"{url}/rest/v1/applications?job_id=eq.{job_id}",
            headers=_headers(key),
            json={"submission_status": decision, "notes": note},
            timeout=10.0,
        )
    else:
        fallback = ROOT_DIR / "data" / "applications.json"
        if fallback.exists():
            rows = json.loads(fallback.read_text(encoding="utf-8"))
            for row in rows:
                if row.get("job_id") == job_id:
                    row["submission_status"] = decision
                    row["notes"] = note
            fallback.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return RedirectResponse("/?saved=Decision", status_code=303)
