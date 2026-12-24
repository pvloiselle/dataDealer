# DataDealer — Progress Tracker

Working log for Claude sessions. Read this first, then update it at the end of every piece of work.
Last updated: 2026-12-20 (initial creation, from a full read-through of the repo)

Also keep `TRADEOFFS.md` up to date: log every real challenge or tradeoff (what we chose, what we gave up, when to revisit).

---

## What this project is

A Flask web app that watches a dedicated Gmail inbox for investment-data requests from consultants.
For each email it:

1. **Polls** Gmail every N minutes (APScheduler, default 5).
2. **Region check** — if CR routing is configured and the sender's region is unknown, sends a clarification email and holds the request until they reply.
3. **Parses** the email with Claude (tool-use structured output): firm, fund, vehicle, share class, data type, period.
4. **Searches** uploaded files by semantic similarity (local `all-MiniLM-L6-v2` embeddings, cosine similarity).
5. **Checks permissions** — restricted files need an approved sender for that fund; public files skip this.
6. **Routes** — either **auto-sends** the file, or **forwards** to a CR team member (least-loaded in the sender's region) with an AI summary, best-match attachment and a plain-English reason.
7. **Logs** everything to an audit trail shown in the dashboard.

Auto-send only happens when ALL are true: sender approved + similarity >= `HIGH_CONFIDENCE_THRESHOLD` (0.82) + Claude parse confidence is high. Anything else is forwarded.

## Stack

Python 3.11+ / Flask 3 / Jinja2 + Bootstrap 5 · raw `sqlite3` (no ORM) · Gmail API (OAuth) · Anthropic API · sentence-transformers + numpy · Flask-APScheduler · Flask-WTF (CSRF) · Flask-Limiter · gunicorn (Railway, `Procfile`).

Claude models in use: `claude-sonnet-4-6` for email parsing (`ai_parser.py`) and region-reply parsing (`request_processor.py`); `claude-haiku-4-5-20251001` for upload metadata suggestions (`ai_analyzer.py`).

## Code map

| File | Role |
|---|---|
| `app.py` | App factory, security headers, CSRF/limiter init, credential bootstrap from env, starts scheduler. Port 5001 |
| `config.py` | Env vars, thresholds, Gmail scopes |
| `extensions.py` | Shared `csrf` and `limiter` instances (avoids circular imports) |
| `scheduler.py` / `poll_now.py` | Background polling / manual one-off poll |
| `modules/request_processor.py` | Core pipeline, clarification replies, forwarding, `reprocess_request` |
| `modules/email_handler.py` | Gmail read / send / forward |
| `modules/ai_parser.py` | Claude tool-use extraction (includes prompt-injection defenses) |
| `modules/ai_analyzer.py` | PDF text extraction + AI metadata suggestions for uploads |
| `modules/file_manager.py` | Upload, embeddings, similarity search, supersession |
| `modules/permissions.py` | Approved-sender rules with ownership tracking |
| `modules/cr_routing.py` | Regions, assignments, sender profiles, load balancing |
| `modules/dashboard.py` | All web routes + auth (login, roles, user management) |
| `modules/database.py` | Schema, `get_db()`, admin seeding |
| `templates/` | base, index, upload, strategies, permissions, review, log, config, users, login, change_password |

DB tables: `files`, `permissions`, `requests`, `strategies`, `cr_regions`, `cr_assignments`, `sender_profiles`, `users`.
Roles: `admin` (full access) and `cr_member` (only their assigned requests).

## Completed (from git history, oldest to newest)

- [x] Initial commit — core pipeline
- [x] Railway deployment support, recent feature updates
- [x] Fixes: AI auto-fill admin check, upload-page JS crash on JSON prefill, error logging on `upload_analyze`
- [x] Upgrade anthropic SDK (Python 3.13 compatibility)
- [x] UI/UX pass: Haiku for metadata, loading spinners, plus buttons, inline permissions
- [x] Visual redesign (enterprise design system)
- [x] Permission ownership tracking + load-balanced CR routing
- [x] README / `.env.example` updated; `.claude/` untracked and git-ignored
- [x] Multi-user auth: login/logout, role-scoped views, user management
- [x] README updated for multi-user auth
- [x] Security hardening: CSRF, rate limiting, security headers, 8-hour session expiry, prompt-injection protection

## Demo environment (2026-12-20, uncommitted until requested)

- [x] `DEMO.md` runbook; `scripts/demo_init.py`, `seed_demo.py` (fictional data via the real upload/embedding code), `preflight.py`, `reauthorize_gmail.py`, `run_demo.sh` (gunicorn, production mode, separate demo DB; seed refuses any DB outside `demo/`)
- [x] Found and fixed while building: ranking could not tell Q2 from Q3 (`file_manager._rerank` + `routing.agreement_score` now break near-ties on exact period/vehicle/share class/data type); `SESSION_COOKIE_SECURE` override for http localhost; embedding model pre-loaded at production startup
- **Open (needs the owner):** Gmail token is dead (`invalid_grant`): run `scripts/reauthorize_gmail.py` (re-run before every demo: Testing-mode tokens expire in 7 days; owner chose not to publish the app because it needs a privacy policy); `CONSULTANT_EMAIL` was missing from `.env` (forwards would silently fail); real addresses for `demo_init.py`
- Threshold note: demo uses `HIGH_CONFIDENCE_THRESHOLD=0.74`; correct requests scored 0.75-0.85 on demo data. Must be re-validated on real data before a real pilot.

## Feature: quarterly consultant outreach (2026-12-20, uncommitted until requested)

- [x] `modules/outreach.py`, tables `consultants` + `touchpoints` (schema v5), routes under `/outreach`, pages `outreach.html` + `outreach_detail.html`, nav link, 18 tests (`tests/test_outreach.py`)
- Assumptions made (no spec given): per-consultant owner on the CR team, 90-day default cadence, calendar-quarter progress, invitation is a `mailto:` draft only (nothing is ever sent)
- Ideas not built: emailed weekly digest of overdue consultants, CSV export of touchpoints, linking touchpoints to the consultant's firm for group meetings

## Audit remediation plan (approved 2026-12-20): all phases implemented

Plan file: `~/.claude/plans/replicated-juggling-brook-of-6ad03fa7-5848-40af-8afe-0df4da253d46.md`. Order: Phase 0 -> 1+2 -> 3 -> 4. Priority is safety first.

**Done so far (uncommitted):**
- [x] Phase 0: `tests/` (22 pytest tests, temp DB, mocked Gmail/Claude); `requirements-dev.txt`
- [x] Phase 0: `settings` table + `get_setting/set_setting`; auto-send mode `off/shadow/on`, **default shadow** (nothing auto-sends until an admin sets it to `on` on the Config page)
- [x] Phase 1: new `modules/routing.py` with `decide_route()`; used by `process_email` and `reprocess_request`. Permission is now checked against the matched FILE; fund, data type, share class, period and staleness mismatches block auto-send
- [x] Phase 1: `granted_by` comes from the logged-in session (client value only a fallback when login is disabled)

- [x] Phase 1 (rest): SPF/DKIM sender verification (unverified senders never auto-send); domain-level permissions (`@firm.com`); fail-closed startup when `RAILWAY_ENVIRONMENT` or `DATADEALER_ENV=production` is set and `SECRET_KEY`/`ADMIN_PASSWORD` are missing
- [x] Phase 2: clarification flow fixed (parse first, store all parsed fields, resume and auto-send after reply, replier must equal original sender, 3-day expiry); `Reply-To` on forwards; auto-reply/bounce/list/own-inbox mail logged as `ignored`; undownloadable messages logged; Gmail outage vs empty inbox distinguished with alert after 3 failures; 20 MB attachment cap; `<`/`>` escaped in parser prompt
- [x] Indexes on `requests`/`permissions`; new `requests` columns (migration-safe)

- [x] Phase 3: open-redirect fix (`modules/security.py`), secure session cookies, CSRF enforced on the strategy permission endpoints, local bind 127.0.0.1, cached Gmail client (no browser prompt in production), upload content sniffing, `embedding_model` stored per file with automatic re-embed, model IDs in `config.py`, `db_session()` helper, `schema_version`, `scripts/evaluate_matching.py`, `scripts/backup.py`, README/requirements corrected

- [x] Phase 4: top-3 candidates (stored, shown in review queue and forward email); Approve & Send; multi-request emails; auto-supersede on re-upload; permission expiry + CSV import; log search/pagination/CSV export (formula-injection safe); Analytics page; SLA overdue reminders; reviewer outcome feedback. Pipeline refactored so new emails, clarification resumes and extra requests all share `_route_parsed`.

**Still to do (not done):**
- [ ] `strategy_id`-based permissions (permissions still match fund names as text)
- [ ] Structured `logging` instead of `print`
- [ ] Deployment steps for the owner: Railway volume / backups schedule, Google OAuth to Production, set `SECRET_KEY` and `ADMIN_PASSWORD`
- [ ] Run `scripts/evaluate_matching.py` on real labeled requests and tune thresholds before switching auto-send to `On`
- [ ] Manual browser walk-through of the new dashboard pages (route-level smoke tests pass in `tests/test_dashboard_smoke.py`, but nobody has clicked through them)
- Note: `flask-wtf` and `flask-limiter` were installed into the project venv this session so the dashboard tests can run.

## Open items / things to verify

- [ ] **Stale memory note:** the older project memory says Gmail is draft-only (`gmail.compose`). The code now requests `gmail.send` + `gmail.modify` (`config.py`) and auto-sends. The memory file needs correcting.
- [ ] README shows both `gmail.send` behavior and "never sends without a file" — confirm that is enforced in `request_processor.py` before any production use.
- [ ] No automated tests exist in the repo.
- [ ] Rate limiter uses in-memory storage — fine for one gunicorn worker (current `Procfile`), breaks if scaled to multiple workers.
- [ ] CSP allows `'unsafe-inline'` for scripts and styles.
- [ ] `requirements.txt` has a duplicated header comment line (cosmetic).
- [ ] `database/` and `uploads/` are git-ignored, so back them up separately.

## Ideas / backlog

(Add feature ideas here as they come up.)

## Session log

| Date | What was done |
|---|---|
| 2026-12-20 | Read the whole repo, created this `PROGRESS.md`. No code changes. |
| 2026-12-20 | Added the Outreach feature (see above); pushed phases 0-4 to GitHub. |
| 2026-12-20 | Phases 1-4 implemented and committed (see git log).
| 2026-12-20 | Full audit + plan approved. Implemented Phase 0 and the core of Phase 1 (routing.py, auto-send mode, session-based granted_by, tests). |

---

## How to use this file

- Move items from "Open items" to "Completed" when done, with a short note.
- Add one line to the session log per working session.
- Record decisions and their reasons, not just actions.
