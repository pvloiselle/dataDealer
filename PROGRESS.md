# DataDealer — Progress Tracker

Working log for Claude sessions. Read this first, then update it at the end of every piece of work.
Last updated: 2026-12-20 (initial creation, from a full read-through of the repo)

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

## In progress

- Nothing recorded. Working tree was clean at the start of this session (branch `master`).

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

---

## How to use this file

- Move items from "Open items" to "Completed" when done, with a short note.
- Add one line to the session log per working session.
- Record decisions and their reasons, not just actions.
