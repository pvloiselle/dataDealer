# DataDealer Demo Runbook

Runs the real system the way production runs it: **production mode, gunicorn (the same server Railway uses), real Gmail, real Claude, real embeddings**. The only fake things are the data (a made-up firm, "Northwind Asset Management") and that it runs on your Mac. It uses its own database in `demo/data/`, so your real data is never touched.

## One-time setup (about 15 minutes, do this soon)

```bash
cd /Users/peterloiselle/Downloads/post_grad_cs/dataDealer
source venv/bin/activate
pip install -r requirements.txt

# 1. Create the demo settings. Use addresses YOU control (Gmail "plus" aliases work:
#    you+consultant@gmail.com arrives in your own inbox).
python scripts/demo_init.py --consultant-email YOU+consultant@gmail.com --cr-email YOU+cr@gmail.com
#    It prints the demo logins. They are also saved in demo/.env.demo.

# 2. Get a fresh Gmail token (opens your browser; sign in as the DataDealer inbox)
python scripts/reauthorize_gmail.py

# 3. Load the demo data
set -a; source demo/.env.demo; set +a
python scripts/seed_demo.py

# 4. Check everything
python scripts/preflight.py
```

`preflight.py` must end with **READY**. It sends nothing. It checks the production settings, the demo data, the Gmail connection, Claude, the embedding model, and runs a real sample email through parsing, matching and the safety rules.

> **Gmail token expiry (important):** while the Google Cloud app is in **Testing** mode, the Gmail login token expires after **7 days**. The old token was already dead (`invalid_grant`). We chose NOT to publish the app (that requires a privacy policy and other paperwork), so instead **refresh the token right before the demo**:
>
> ```bash
> python scripts/reauthorize_gmail.py     # opens your browser; sign in as the DataDealer inbox
> python scripts/preflight.py             # must say READY
> ```
> Do this the **day before** and again the **morning of** the demo. It takes about a minute. A token made today stops working around Dec 28.

## Starting the demo

```bash
scripts/run_demo.sh          # leave this running; Ctrl+C stops it
```
Open http://localhost:5001. Keep the Mac awake: run `caffeinate -i` in another terminal.

| Login | Email | Password |
|---|---|---|
| Admin | `admin@datadealer.demo` | in `demo/.env.demo` (`ADMIN_PASSWORD`) |
| CR member | your `--cr-email` | in `demo/.env.demo` (`DEMO_CR_PASSWORD`) |

The inbox is polled **every 1 minute** in the demo (5 in production). Auto-send mode is **On**.

## The story to tell (send these from your "consultant" address to the DataDealer inbox)

| # | Send this email | What happens | What to show |
|---|---|---|---|
| 1 | "Could you send me the Q3 2026 monthly returns for the Northwind Large Cap Growth LP, Class I?" (use the latest completed quarter) | Within ~1-2 min a reply arrives **with the PDF attached** | Request Log shows `auto_sent`; the sender is approved, the file matches on fund, vehicle, share class, data type and period, and the email passed SPF/DKIM |
| 2 | "Please send the Q3 2026 monthly returns for the Global Bond CIT, Class I" | **Forwarded** to your CR address: reason ("sender not approved for this file"), AI summary, best file attached, other possible files | Review Queue → **Approve & Send** → the consultant receives it; mark handled with feedback |
| 3 | "Can I get the Q1 2026 monthly returns for the Large Cap Growth LP, Class I?" | **Forwarded**: no Q1 file exists. Nothing wrong is ever sent | The system refuses to guess a period |
| 4 | Email the inbox from a **different** alias (e.g. `you+newperson@gmail.com`) with any request | A **region question** goes back to them. Reply "EMEA", and the held request resumes and routes to the EMEA CR person | Config → Known senders |
| 5 | Admin → Config → set mode to **Shadow**, resend #1 | Forwarded with "would have been auto-sent" | How a cautious pilot works |

Then walk through **Outreach** (the CR team's quarterly relationship tracker: overdue, due soon, log a coffee, draft an invitation) and **Analytics**, **Request Log** (search, CSV export), **Permissions** (domain grants, CSV import, expiry), **Upload** (AI pre-fills metadata).

Rehearse each email once beforehand. A factsheet request for the *public* mutual fund factsheet scores close to the threshold, so treat it as a bonus, not a scripted step.

## Between rehearsals

```bash
set -a; source demo/.env.demo; set +a
python scripts/seed_demo.py --reset      # wipes ONLY the demo database and demo uploads, then reloads files/logins
# add --sample-history to also invent past requests and outreach consultants (fictional, for a fuller-looking dashboard)
python scripts/seed_demo.py --clear-activity   # keeps setup, deletes all requests and outreach records
```
Emails already processed stay read in Gmail, so there is no cleanup there. Delete the replies if you like.

## Checklist

- **Now:** setup above; rehearse all 5 emails.
- **Day before:** `reauthorize_gmail.py` then `preflight.py`; one full rehearsal; record a screen capture as a fallback.
- **Morning of:** `reauthorize_gmail.py` and `preflight.py` again (it warns about stray unread mail, which would be processed on the first poll); close other apps; plug in the Mac; `caffeinate -i`.
- **If Gmail breaks live:** the Request Log, Outreach, Analytics and Review Queue still work from the seeded data. Narrate from there.
- **If a reply is slow:** the poll is every minute; wait for it, or run `python poll_now.py` in another terminal with the demo env loaded.

## What is real, and what is still different from production

Real: production mode and safety checks, gunicorn, Gmail send/receive, Claude parsing, embeddings, permissions, routing, audit log, auth.

Different: data is fictional; it runs on your Mac over http://localhost (a hosted deployment uses HTTPS and a persistent volume, see README "Cloud Deployment"); the demo polls every minute; the auto-send similarity threshold is set to **0.74** in `demo/.env.demo`. That number was tuned on the demo data (correct requests scored 0.75-0.85 and wrong ones are stopped by the exact-match checks, not the score). **Re-check it on real data with `scripts/evaluate_matching.py` before any real pilot.**
