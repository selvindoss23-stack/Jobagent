# JobAgent — 6-Agent Cloud Job Hunting & Application System (\$0/month)

Runs **100% in the cloud** (GitHub Actions + Free Cloud LLMs + Supabase + Streamlit Community Cloud) with **0 MB** runtime storage on your PC.

## Architecture (6 Agents in Order)
1. **Agent 1 (`agents/discovery.py`)** — Discovers jobs from Remotive, Arbeitnow, Greenhouse, Lever, Ashby, custom company career pages, RSS feeds, and optional LinkedIn/Naukri email alerts.
2. **Agent 2 (`agents/eligibility.py`)** — Checks deal-breakers and scores job fit (`0–100%`) using Gemini / Groq free tiers.
3. **Agent 3 (`agents/resume_builder.py`)** — Tailors your resume honestly and compiles an ATS-friendly PDF in the cloud.
4. **Agent 4 (`agents/form_filler.py`)** — Opens application forms in headless Chromium, uploads your tailored PDF, answers questions, and pauses before Submit (stops cleanly on CAPTCHAs/login walls).
5. **Agent 5 (`agents/submitter.py`)** — Enforces daily caps, blacklists, and Vercel Dashboard approvals (or auto-submit rules), then submits.
6. **Agent 6 (`agents/tracker.py`)** — Logs applications & tailored PDFs to Supabase and sends Gmail notifications.

---

## Free Cloud Setup (Step-by-Step)

### 1. Create a Free Private GitHub Repository
- Push this folder to a **private** repository on **your own GitHub account**.

### 2. Set Up Free Supabase (Database + PDF Storage)
- Create a free project at [supabase.com](https://supabase.com).
- Open **SQL Editor** and run `supabase_schema.sql`.
- Create a Storage bucket named `resumes`.
- Copy your `SUPABASE_URL` and `SUPABASE_KEY` (service_role or anon key with policy).

### 3. Get Free Cloud AI Keys
- **Google Gemini API Key** (Free Tier) from Google AI Studio (`GEMINI_API_KEY`).
- **Groq API Key** (Free Tier fallback) from console.groq.com (`GROQ_API_KEY`).

### 4. Add GitHub Repository Secrets
In your GitHub repo → **Settings → Secrets and variables → Actions**, add:
- `GEMINI_API_KEY`
- `GROQ_API_KEY` (optional fallback)
- `SUPABASE_URL`
- `SUPABASE_KEY`
- `ALERT_EMAIL_ADDRESS` & `ALERT_EMAIL_APP_PASSWORD` (Gmail App Password for notifications, email applications, & LinkedIn/Naukri email alerts)

### 5. Deploy Your Free Admin Dashboard on Vercel
- Go to [vercel.com](https://vercel.com), import your private GitHub repo, and add `SUPABASE_URL`, `SUPABASE_KEY`, and `ADMIN_PASSWORD` in Environment Variables.
