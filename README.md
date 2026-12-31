# SmartSEO Pro v4.0 — SEO Automation & Website Intelligence Platform

A Python/Flask educational SEO toolkit for auditing public websites, crawling internal pages, reviewing Lighthouse metrics, and inspecting technical SEO configuration.

## What's new in v4.0

- **Technical Site Diagnostics:** inspect final HTTP status, selected response headers, canonical URL, meta robots, `X-Robots-Tag`, `robots.txt`, and sitemap URL entries.
- **Broken Internal Link Checker:** checks up to 25 unique internal URLs discovered on a submitted page.
- **Competitor On-page Comparison:** compares up to three sites using the same transparent SEO checks (not third-party traffic or backlink estimates).
- **Excel export:** download audit history as `.xlsx`, alongside CSV and individual PDF reports.
- **Accounts and workspace isolation:** registration/login, password hashing, first-account local admin role, session security defaults, and per-account audit/crawl history.
- **Audit trend visualization:** compact score history chart on the dashboard.
- **Image SEO signals:** report missing alt text, missing width/height attributes, and lazy-loaded image counts.
- **Expanded on-page audit:** 20+ transparent checks, including Twitter cards, Open Graph description, character encoding, and hreflang annotations.
- **More audit context:** title and description character counts and nofollow-link count are shown with audit results.
- **Safer response defaults:** adds browser security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy`).
- Existing bulk audits, same-domain crawler, PageSpeed Insights, optional AI suggestions, SQLite history, PDF reports, and CSV exports are retained.

## Features

1. Quick audit for up to five public URLs.
2. On-page and technical SEO checks: title, description, headings, image alt text, content size, HTTPS, viewport, canonical, social metadata, language, internal links, indexability, structured data, and more.
3. Same-domain crawler (up to 30 pages), respecting `robots.txt`, with CSV export.
4. Google PageSpeed Insights for mobile or desktop, including Lighthouse categories and Core Web Vitals-related lab metrics.
5. Keyword frequency extraction and optional AI-generated suggestions.
6. Technical diagnostics for headers, robots directives, `robots.txt`, and sitemap discovery.
7. SQLite audit/crawl history, individual PDF reports, and CSV/Excel audit exports.
8. Broken internal link checks and on-page competitor comparison.
10. Public-host validation, redirect-by-redirect validation for page fetches, response size limits, and request timeouts.

## Run on Windows

```powershell
cd smartseo-plus
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
py app.py
```

Open <http://127.0.0.1:5000> and create your account. The first account created on a fresh database is assigned the local admin role. Existing pre-v4 audit rows are retained in the database but are not automatically assigned to a new account.

## Optional API configuration (PowerShell)

```powershell
$env:SECRET_KEY="replace-with-a-long-random-secret"
$env:PAGESPEED_API_KEY="your-google-pagespeed-api-key"
$env:ANTHROPIC_API_KEY="your-anthropic-api-key"
$env:AI_MODEL="claude-haiku-4-5-20251001"
py app.py
```

**PageSpeed requires a Google PageSpeed Insights API key.** Enable the PageSpeed Insights API in Google Cloud Console, create an API key, and set `PAGESPEED_API_KEY` in your environment (or hosting dashboard). On Render, add it under your service's Environment settings, then redeploy. AI suggestions are optional; the audit works without an AI key.

## Project structure

```text
smartseo-plus/
├── app.py
├── analyzer.py
├── ai.py
├── requirements.txt
├── README.md
├── fonts/                 # Noto Sans Devanagari (OFL) for Hindi PDF text
└── templates/
    ├── index.html
    ├── crawl.html
    ├── pagespeed.html
    ├── tools.html
    ├── broken_links.html
    └── compare.html
```

## Important limitations and responsible use

- This is an educational project, not a production SEO SaaS or a substitute for professional SEO analysis.
- SEO scores are weighted heuristics, not Google ranking predictions.
- The crawler is capped at 30 pages, follows same-domain links, respects `robots.txt`, and does not execute JavaScript-rendered pages.
- The technical diagnostics page reads a limited number of sitemap locations and displays up to 100 discovered URL entries.
- PageSpeed results depend on Google's API availability and quotas. AI suggestions depend on the configured provider and API key.
- Competitor traffic, backlink counts, domain authority, and live keyword rankings are not fabricated or simulated; those require licensed third-party data providers. The competitor tool is an on-page comparison only.
- Keyword insights are extracted from page text; they are not live search-volume or keyword-difficulty data.
- Audit only websites you own or are authorized to test. Do not expose this development server publicly. Before deployment, add CSRF protection, per-user rate limiting, stronger secret management, a production WSGI server, logging, and a security review.


## PageSpeed API setup

1. Open the [Google Cloud Console](https://console.cloud.google.com/).
2. Select or create a project and enable **PageSpeed Insights API**.
3. Create an API key under **APIs & Services → Credentials**. Restrict the key to the PageSpeed Insights API where possible.
4. Set `PAGESPEED_API_KEY` as an environment variable. For local PowerShell:
   ```powershell
   $env:PAGESPEED_API_KEY="your-google-api-key"
   py app.py
   ```
5. For Render, add `PAGESPEED_API_KEY` in **Dashboard → your service → Environment**, save, and redeploy.

The PageSpeed request now sends each Lighthouse category as a separate query parameter, uses a longer analysis timeout, and displays Google's returned error message without exposing the API key.


## Deploy to Render

- Create a new **Web Service** and connect this GitHub repository.
- If the project files are inside the `smartseo-plus` folder, set **Root Directory** to `smartseo-plus`. If you uploaded the contents of this folder directly to the repository root, leave Root Directory blank.
- Build Command: `pip install -r requirements.txt`
- Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --timeout 120`
- Add these environment variables in Render:
  - `SECRET_KEY`: a long random secret value
  - `PAGESPEED_API_KEY`: your Google PageSpeed Insights API key (required for PageSpeed)
  - `ANTHROPIC_API_KEY`: optional; only needed for AI suggestions
  - `COOKIE_SECURE`: `1` on HTTPS hosting

**Database note:** this app stores accounts and history in the local SQLite file `seo.db`. On hosts with ephemeral filesystems, that data can be lost on restart or redeploy. Use a persistent disk or migrate to a managed database before relying on stored accounts/history.

**Security note:** this is an educational project. Add CSRF protection, rate limiting, and a security review before using it with real users.
