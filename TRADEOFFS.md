# Challenges and tradeoffs

A running log of the hard choices made while building DataDealer: what we picked, what we gave up, and when to revisit it. Add a new entry at the top of the right section whenever a decision like this comes up. Keep each entry short and in plain English.

Status key: **Open** = still a risk or a gap. **Accepted** = a conscious choice we are living with. **Resolved** = fixed, kept for the record.

---

## 1. Safety and routing

### Auto-send is real, and it is guarded by many checks  (Accepted)
- **Choice:** the app emails files to real senders without a person looking, but only after every check passes (sender approved for the *matched file*, sender verified by SPF/DKIM, fund/data type/share class/period agree, file not stale, similarity above threshold, parser confidence high).
- **Gave up:** speed and coverage. Anything uncertain is forwarded to a person, so more requests land in the review queue than a looser system would send.
- **Why:** a wrong auto-send leaks restricted fund data. A forward only costs a few minutes.
- **Revisit:** after real data shows how often the checks block correct matches.

### Shadow mode is the default  (Accepted)
- **Choice:** auto-send mode is off / shadow / on, and the default is shadow (forward everything, note what would have been auto-sent).
- **Gave up:** nothing is automated until someone flips the switch.
- **Why:** it is the safe way to pilot. The demo environment runs in "on".

### Permission is checked against the matched file, not the request  (Resolved)
- **Problem found in the audit:** permission was checked against the fund Claude parsed, but the file sent was whatever scored highest. A sender approved for Fund A could be sent a Fund B file.
- **Fix:** one function (`decide_route` in `modules/routing.py`) now makes every routing decision and checks the file actually being sent.

### Similarity threshold is a guess  (Open)
- **Choice:** the demo uses `HIGH_CONFIDENCE_THRESHOLD=0.74`. At the original 0.82, a correct exact request scored 0.81 and was blocked. Correct matches scored 0.75–0.85 on demo data. Wrong-fund requests are stopped by the exact-match checks, not by the score.
- **Gave up:** rigor. This was tuned on seven fictional files.
- **Revisit:** run `scripts/evaluate_matching.py` on real, labeled requests before any pilot.

### Embeddings cannot tell Q2 from Q3  (Resolved)
- **Problem:** "Q2 returns" and "Q3 returns" differ by one token, so the wrong quarter could rank first.
- **Fix:** after similarity, a re-rank step breaks near-ties by exact period, vehicle, share class and data type.
- **Cost:** a little extra logic in `file_manager._rerank` and `routing.agreement_score`.

### Fund names match by exact text  (Open)
- **Choice:** a permission for "Large Cap Growth" does not match "Large-Cap Growth Fund".
- **Gave up:** convenience. It fails safe (forwards instead of sending) but forwards more than needed.
- **Not built:** permissions tied to a canonical strategy ID.

### Sender is verified from email headers only  (Accepted)
- **Choice:** auto-send requires SPF or DKIM to pass in the `Authentication-Results` header.
- **Gave up:** senders whose mail provider does not pass those checks are always forwarded.

---

## 2. Gmail and Google

### OAuth app stays in "Testing" mode  (Open, matters for the demo)
- **Choice:** we did not publish the Google OAuth consent screen, because Google would want a privacy policy and the user judged that too much work for a demo.
- **Gave up:** the Gmail sign-in token expires every 7 days. It was last refreshed Dec 21, so it dies about Dec 28.
- **Workaround:** re-run `scripts/reauthorize_gmail.py` and `scripts/preflight.py` the day before and the morning of the demo.
- **Correction on record:** we first said publishing needs no Google review. That is only true for Workspace accounts. A personal Gmail project would show as "unverified".
- **Revisit:** a Workspace account or a verified app, before anything beyond a demo.

### Possible auto-deletion of the unused OAuth client  (Open)
- Google sent notices (Nov 2 and 6) that unused OAuth clients get deleted. Someone should open the `datadealer` Cloud project and check that the client still exists.

### Automatic mail has to be filtered by hand  (Accepted)
- **Problem:** Google "no-reply" notices were treated as real requests.
- **Fix:** a pattern match on `no-reply` / `do-not-reply` plus the standard auto-reply headers. First poll after the fix ignored all 8 notices and sent no replies.
- **Gave up:** a real person who happens to write from a no-reply address would be skipped.

### Emails over 20 MB are forwarded with a note instead of sent  (Accepted)
- Gmail's limit is about 25 MB, so we cap attachments at 20 MB to leave headroom.

---

## 3. Demo environment

### One separate, production-style demo setup  (Accepted)
- **Choice:** `demo/` has its own database, uploads and `.env.demo` with generated secrets, and runs through gunicorn in production mode. The seed script refuses to touch any database outside `demo/`.
- **Gave up:** the demo differs from a real deployment in some ways (HTTP not HTTPS, 1-minute polling, lower threshold, a fictional firm).
- **Why:** it behaves like production without any risk to the real database.

### All demo data is fictional  (Accepted)
- Seeded history, firm ("Northwind Asset Management") and consultants use `.example` domains. This was confirmed to the user when they asked.
- "Clear the data" was read as: remove requests, outreach history and meeting notes, but keep files, permissions, regions and logins. A backup is at `demo/data/datadealer_demo.db.bak`.

### The demo can email real people  (Accepted, needs care)
- With auto-send "on", the pipeline replies to whoever emails the inbox. Test only from your own addresses.
- Roles in the demo: datadealertestuser@ is the DataDealer inbox, pvloiselle@ plays the consultant, pvloiselle2@ plays the CR team member.

### Real public fact sheets loaded into the demo  (Accepted)
- **Choice (2026-12-24):** 20 public PDFs (fact sheets, plus one commentary and one attribution report) from Vanguard, T. Rowe Price, J.P. Morgan Asset Management, State Street (SPDR) and BlackRock (iShares) were downloaded from the managers' own sites and uploaded into the **demo** database as public files. The demo now holds 27 files: 7 fictional Northwind plus 20 real. Originals are in `demo/data/downloads/` (gitignored).
- **Gave up:** a clean, fully fictional demo. Real documents make it more convincing, but real fund names now sit beside the fictional ones, and a request for, say, "Core Bond" can now match a real J.P. Morgan file.
- **Checked:** both demo scenarios still route correctly (preflight READY). Scenario 1 still matches the right Northwind file at 0.82.
- **Not available:** PIMCO and Capital Group links are dynamic and could not be fetched directly. iShares' US IVV link returned 404, so only the Canadian XUS sheet came from BlackRock. Dimensional publishes holdings files rather than fact sheets, so it was skipped.
- **Judgment calls:** every file is tagged public (they are public marketing documents). Share classes were corrected by hand where the AI guessed wrong (for example the T. Rowe "T3" file is actually class T4). Non-US versions of the same product (SPY for Australia, XUS for Canada) are tagged region "International" so they do not replace the US sheet.
- **Undo:** `demo/data/datadealer_demo.db.pre-import.bak` is the database from just before the import.

### AI upload prefill was silently degraded  (Resolved)
- **Problem:** `pdfplumber` is listed in `requirements.txt` but was not installed in this environment, so the AI metadata step read only filenames and its suggestions were poor. It failed quietly (only a console message).
- **Fix:** installed the pinned version into `venv/`. Anyone building a fresh environment from `requirements.txt` gets it automatically.
- **Revisit:** make the Upload page warn visibly when text extraction fails.

### Demo secrets live in a gitignored file  (Accepted)
- `demo/.env.demo` holds a copy of the real Anthropic key and the generated logins. It is gitignored and checked before every commit. Never commit it. Demo logins are shown in chat only, not in the repo.

---

## 4. Product decisions

### Outreach drafts are never sent  (Accepted)
- **Choice:** the quarterly-outreach feature builds a `mailto:` draft and opens it in the person's own email app.
- **Gave up:** one-click sending from the dashboard.
- **Why:** the CR person should send relationship emails from their own account, in their own voice.

### Two roles only  (Accepted)
- `admin` sees everything. `cr_member` sees only their own assigned requests and their own outreach consultants.
- If `ADMIN_PASSWORD` is empty, login is disabled (dev mode only). In production the app refuses to start with weak secrets.

### Uploaded files can now be downloaded  (Accepted)
- **Choice:** any logged-in admin or CR member can download any uploaded file, including restricted ones.
- **Gave up:** finer control. A CR member can fetch files outside their own region.
- **Why:** they already see the file names, and they send these files by hand.
- **Revisit:** limit CR members to files tied to their own requests.

### Editing a file's classification  (Accepted)
- **Choice (2026-12-24):** admins can edit a saved file from the Upload files page (pencil icon). Saving rebuilds the file's search embedding, so edits change what the AI matches.
- **Free text for vehicle and share class:** the edit form uses text boxes with suggestions, not the upload form's fixed dropdowns, because many real share classes (Admiral, T1, Unit FLX) are not on the dropdown list. Cost: typos are possible, and the upload form and edit form now differ.
- **Collisions need a confirmation:** if an edit makes a file identical to another current file, nothing is saved until the admin ticks "save anyway". The older upload is then marked as replaced.
- **Mistaken strategies are cleaned up:** if an edit leaves the old firm/fund/vehicle/class combination with no files, that Strategy Browser entry is removed. This differs from deleting a file, where the strategy stays on purpose.
- **Permissions are not changed:** approved senders are matched by firm, fund, vehicle and share class. Renaming a fund can silently stop a permission from matching, so the save message tells the admin to check the Permissions page.
- **No change history yet:** edits overwrite the old values. An audit trail of who changed what is not built.
- **Option lists are duplicated** in `upload.html` and `edit_file.html`. Revisit by moving them to one shared place.

### Not built yet  (Open)
Permissions by strategy ID, structured logging, a weekly outreach digest email, CSV export of outreach touchpoints, Postgres instead of SQLite, a persistent volume plus backups on Railway.

---

## 5. Design and branding

### Redesign by parallel agents  (Accepted)
- **Choice:** six agents each owned different template files, working from one shared design brief.
- **Gave up:** consistency. Pages carry their own page-level CSS with fallback colors, so a color change means editing many files. The Marsh rebrand needed a bulk color swap across all templates for that reason.
- **Revisit:** fold the page-level CSS into shared styles in `base.html`.

### Modal bug from the fade-in  (Resolved)
- The page-load fade-in left the content area layered above Bootstrap's dark backdrop, so pop-ups were dimmed and unclickable. Fixed by letting the animation release its layer when it finishes.

### Marsh Serif is not available  (Open)
- **Choice:** headlines use Noto Serif as a stand-in. The page asks for Marsh Serif first, so it is used automatically where installed.
- **Needed:** the real font files from Marsh's brand team.

### Marsh brand rules only partly applied  (Open)
- Done: palette (Midnight Blue, Sky Blue, sapphire accents, gold on two buttons), Noto Sans weights 300/400/500/700, regular-weight headlines, no all-caps labels.
- Not done: sentence case for every heading and button (some Title Case remains), and the status colors (green/amber/red) are not checked against Marsh's extended palette.
- Not used: the Marsh logo (the user said it was not needed). The app keeps its own "D" mark and the DataDealer name.

### Smaller visual tradeoffs  (Accepted)
- Expiry badges on the Permissions page only turn red or amber when JavaScript runs.
- The Off / Shadow / On tiles on Config are display-only. The dropdown is the real control.
- Page-header icons were replaced with plain titles on Upload and Strategies.

---

## 6. Process and tooling

### Plain-English explanations over brevity  (Accepted)
- The user is non-technical. Replies explain what changed and what to click, even when it makes them longer.

### Changes to the user's Python environment  (Accepted)
- To run the dashboard tests we installed `flask-wtf`, `flask-limiter`, `gunicorn` and `pytest` into the project's `venv/`. These are listed in `requirements.txt` / `requirements-dev.txt`.

### Commit and push only on request  (Accepted)
- Each commit and each push has been confirmed individually. Nothing is pushed unless asked.

### Browser checks are partial  (Open)
- Pages were checked in a real browser with sample data, but not every page and state (for example the Users and Permissions pages after the rebrand, the outreach detail page, and error states).
