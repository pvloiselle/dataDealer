"""
seed_demo.py — Fill the DEMO database with realistic, fictional data
─────────────────────────────────────────────────────────────────────
Uses the app's own code paths (file upload + embeddings, permissions, users),
so the demo exercises the real system. All firms, funds and people are made up.

Run after demo_init.py, with the demo environment loaded:
    set -a; source demo/.env.demo; set +a
    python scripts/seed_demo.py [--reset] [--mode on|shadow|off]

Safety: refuses to run unless DATABASE_PATH is inside the demo/ folder, so it can
never touch your real database.
"""

import argparse
import datetime
import io
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from modules import cr_routing, file_manager, outreach, permissions, routing
from modules.database import get_db, init_db, seed_admin_from_env, set_setting

FIRM = "Northwind Asset Management"
TODAY = datetime.date.today()


# ── helpers ───────────────────────────────────────────────────────────────────

def last_completed_quarter(day):
    q = (day.month - 1) // 3 + 1
    year = day.year
    q -= 1
    if q == 0:
        q, year = 4, year - 1
    return q, year


def minimal_pdf(lines):
    """A tiny valid one-page PDF containing the given text lines."""
    text = "BT /F1 12 Tf 72 720 Td 16 TL " + " ".join(
        f"({l.replace('(', '[').replace(')', ']')}) Tj T*" for l in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{off:010d} 00000 n \n" for off in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")


class FakeUpload:
    def __init__(self, filename, data):
        self.filename, self._data = filename, data
        self.stream = io.BytesIO(data)

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self._data)


def need(name):
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is not set. Run: set -a; source demo/.env.demo; set +a")
    return value


# ── seeding steps ─────────────────────────────────────────────────────────────

def seed_users(cr1, cr2, password):
    from werkzeug.security import generate_password_hash
    conn = get_db()
    for email, name in ((cr1, "Demo CR (Americas)"), (cr2, "Demo CR (EMEA & APAC)")):
        if not conn.execute("SELECT 1 FROM users WHERE email = ?", (email.lower(),)).fetchone():
            conn.execute(
                "INSERT INTO users (email, name, password_hash, role, is_active, must_change_password, created_date) "
                "VALUES (?, ?, ?, 'cr_member', 1, 0, ?)",
                (email.lower(), name, generate_password_hash(password), datetime.datetime.now().isoformat()))
    conn.commit()
    conn.close()


def seed_regions(cr1, cr2):
    for region in ("Americas", "EMEA", "APAC"):
        cr_routing.add_region(region)
    cr_routing.add_assignment("Americas", "Demo CR (Americas)", cr1)
    cr_routing.add_assignment("EMEA", "Demo CR (EMEA & APAC)", cr2)
    cr_routing.add_assignment("APAC", "Demo CR (EMEA & APAC)", cr2)


def seed_files():
    q, y = last_completed_quarter(TODAY)
    pq, py = (q - 1, y) if q > 1 else (4, y - 1)
    cur, prev = f"Q{q} {y}", f"Q{pq} {py}"
    # (filename, asset_class, region, fund, vehicle, share_class, style, data_type, period, access, cadence, description)
    files = [
        ("LCG_LP_ClassI_monthly_returns_" + cur.replace(" ", "_") + ".pdf", "Equity", "US", "Large Cap Growth", "LP", "Class I",
         "Active", "monthly_returns", cur, "restricted", "quarterly",
         "Monthly net returns for the Large Cap Growth LP, Class I, for the quarter."),
        ("LCG_LP_ClassI_monthly_returns_" + prev.replace(" ", "_") + ".pdf", "Equity", "US", "Large Cap Growth", "LP", "Class I",
         "Active", "monthly_returns", prev, "restricted", "quarterly",
         "Monthly net returns for the Large Cap Growth LP, Class I, for the prior quarter."),
        ("LCG_LP_ClassI_fee_schedule.pdf", "Equity", "US", "Large Cap Growth", "LP", "Class I",
         "Active", "fee_schedule", "", "restricted", "annually",
         "Management and performance fee schedule for the Large Cap Growth LP."),
        ("LCG_MutualFund_ClassI_factsheet_" + cur.replace(" ", "_") + ".pdf", "Equity", "US", "Large Cap Growth", "Mutual Fund", "Class I",
         "Active", "factsheet", cur, "public", "quarterly",
         "Public factsheet for the Large Cap Growth Mutual Fund, Class I."),
        ("GlobalBond_CIT_ClassI_monthly_returns_" + cur.replace(" ", "_") + ".pdf", "Fixed Income", "Global", "Global Bond", "CIT", "Class I",
         "Active", "monthly_returns", cur, "restricted", "quarterly",
         "Monthly returns for the Global Bond collective investment trust, Class I."),
        ("GlobalBond_CIT_ClassI_factsheet_" + cur.replace(" ", "_") + ".pdf", "Fixed Income", "Global", "Global Bond", "CIT", "Class I",
         "Active", "factsheet", cur, "restricted", "quarterly",
         "Factsheet for the Global Bond CIT, Class I. Restricted to approved consultants."),
        ("EMEquity_MutualFund_ClassA_factsheet_" + cur.replace(" ", "_") + ".pdf", "Equity", "Emerging Markets", "Emerging Markets Equity", "Mutual Fund", "Class A",
         "Active", "factsheet", cur, "public", "quarterly",
         "Public factsheet for the Emerging Markets Equity Mutual Fund, Class A."),
    ]
    for (fn, ac, region, fund, veh, sc, style, dtype, period, access, cadence, desc) in files:
        pdf = minimal_pdf([FIRM, f"{fund} - {veh} - {sc}", f"{dtype.replace('_', ' ')} {period}".strip(),
                           "DEMO DATA - fictional, for demonstration only"])
        file_manager.save_file(FakeUpload(fn, pdf), FIRM, ac, region, fund, veh, sc, style, dtype,
                               period, access, desc, update_cadence=cadence)
    # Make one file visibly stale so the dashboard's "stale files" panel has something to show
    conn = get_db()
    conn.execute("UPDATE files SET next_update_date = ? WHERE fund_name = 'Emerging Markets Equity'",
                 ((TODAY - datetime.timedelta(days=60)).isoformat(),))
    conn.commit()
    conn.close()
    return cur, prev


def seed_permissions_and_profiles(consultant_email, admin_email):
    # The demo consultant may receive the Large Cap Growth LP automatically,
    # but has NO permission for the Global Bond CIT (that request gets forwarded).
    permissions.add_permission(consultant_email, FIRM, "Large Cap Growth", "LP", "Class I", admin_email)
    permissions.add_permission("@meridianadvisors.example", FIRM, "Large Cap Growth", "", "", admin_email)
    cr_routing.set_sender_region(consultant_email.lower(), "Americas")


def seed_request_history(cr1, cr2):
    """Two months of plausible past activity so the log and analytics are not empty."""
    senders = [("Priya Raman <priya@meridianadvisors.example>", cr1), ("Tom Becker <tom@harborlight.example>", cr1),
               ("Lena Fischer <lena@alpenconsult.example>", cr2), ("Kenji Mori <kenji@sakuraadvisory.example>", cr2),
               ("Sam Okafor <sam@baobabresearch.example>", cr1)]
    rows = [  # (days_ago, sender idx, summary, fund, dtype, status, outcome, hours_to_resolve)
        (58, 0, "Q2 monthly returns for Large Cap Growth LP", "Large Cap Growth", "monthly_returns", "auto_sent", None, 0.1),
        (52, 1, "Fee schedule for Large Cap Growth LP", "Large Cap Growth", "fee_schedule", "forwarded", "correct", 5.0),
        (47, 2, "Global Bond CIT factsheet", "Global Bond", "factsheet", "reviewed", "correct", 3.5),
        (41, 3, "EM Equity factsheet", "Emerging Markets Equity", "factsheet", "auto_sent", None, 0.1),
        (36, 0, "Large Cap Growth LP Q2 returns, Class I", "Large Cap Growth", "monthly_returns", "auto_sent", None, 0.1),
        (30, 4, "Global Bond CIT monthly returns", "Global Bond", "monthly_returns", "reviewed", "wrong_file", 26.0),
        (24, 1, "Large Cap Growth mutual fund factsheet", "Large Cap Growth", "factsheet", "auto_sent", None, 0.1),
        (19, 2, "Global Bond CIT returns", "Global Bond", "monthly_returns", "reviewed", "correct", 4.0),
        (12, 3, "EM Equity factsheet update", "Emerging Markets Equity", "factsheet", "auto_sent", None, 0.1),
        (9, 4, "Global Bond fee schedule", "Global Bond", "fee_schedule", "reviewed", "not_actionable", 2.0),
        (3, 0, "Large Cap Growth LP monthly returns", "Large Cap Growth", "monthly_returns", "auto_sent", None, 0.1),
        (1, 1, "Global Bond CIT factsheet", "Global Bond", "factsheet", "forwarded", None, None),
    ]
    conn = get_db()
    for days, si, summary, fund, dtype, status, outcome, hrs in rows:
        sender, owner = senders[si]
        received = datetime.datetime.combine(TODAY - datetime.timedelta(days=days), datetime.time(10, 15))
        handled = (received + datetime.timedelta(hours=hrs)).isoformat() if hrs is not None else None
        conn.execute(
            "INSERT INTO requests (sender_email, subject, body, received_at, parsed_fund, parsed_data_type, "
            "parse_confidence, parse_summary, status, handled_at, assigned_to, outcome, sender_verified) "
            "VALUES (?, ?, ?, ?, ?, ?, 'high', ?, ?, ?, ?, ?, 1)",
            (sender, summary, summary, received.isoformat(), fund, dtype, summary, status, handled,
             owner if status != "auto_sent" else None, outcome))
    conn.commit()
    conn.close()


def seed_outreach(cr1, cr2, demo_consultant):
    people = [  # name, email, firm, region, owner, cadence, days since last meeting (None = never)
        ("Priya Raman", "priya@meridianadvisors.example", "Meridian Advisors", "Americas", cr1, 90, 21),
        ("Tom Becker", "tom@harborlight.example", "Harborlight Consulting", "Americas", cr1, 90, 84),
        ("Sam Okafor", "sam@baobabresearch.example", "Baobab Research", "Americas", cr1, 90, 140),
        ("Dana Whitfield", "dana@brightwater.example", "Brightwater Partners", "Americas", cr1, 90, None),
        ("Lena Fischer", "lena@alpenconsult.example", "Alpen Consult", "EMEA", cr2, 90, 33),
        ("Marco Bellini", "marco@lagunaadvisory.example", "Laguna Advisory", "EMEA", cr2, 60, 75),
        ("Kenji Mori", "kenji@sakuraadvisory.example", "Sakura Advisory", "APAC", cr2, 90, 118),
        ("Demo Consultant", demo_consultant, "Demo Advisory Group", "Americas", cr1, 90, 45),
    ]
    kinds = ["coffee", "meal", "meeting", "call"]
    notes = ["Talked about their pension client search and the Q3 outlook.",
             "Caught up on team changes; they're hiring an analyst.",
             "Discussed fee transparency requests from their clients.",
             "Quick call: wanted the latest Global Bond positioning."]
    for i, (name, email, firm, region, owner, cadence, ago) in enumerate(people):
        cid, _ = outreach.add_consultant(email, name, firm, region, owner, cadence)
        if cid and ago is not None:
            day = (TODAY - datetime.timedelta(days=ago)).isoformat()
            outreach.log_touchpoint(cid, kinds[i % 4], day, notes[i % 4], owner)
            if ago > 100:  # a second, older touchpoint for history
                older = (TODAY - datetime.timedelta(days=ago + 95)).isoformat()
                outreach.log_touchpoint(cid, "meal", older, "Lunch after the annual conference.", owner)


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="wipe the demo database and uploaded files first")
    ap.add_argument("--sample-history", action="store_true",
                    help="also invent 12 past requests and 8 outreach consultants (off by default, "
                         "so the dashboard only shows real activity)")
    ap.add_argument("--clear-activity", action="store_true",
                    help="delete all requests, outreach consultants and meeting notes from the demo "
                         "database (keeps files, permissions, regions and logins), then exit")
    ap.add_argument("--mode", choices=routing.AUTO_SEND_MODES, default="on",
                    help="auto-send mode for the demo (default: on)")
    a = ap.parse_args()

    db_path = os.path.abspath(config.DATABASE_PATH)
    if os.path.join(ROOT, "demo") + os.sep not in db_path:
        sys.exit(f"Refusing to seed: DATABASE_PATH ({db_path}) is not inside the demo/ folder.")

    consultant, cr1, cr2 = need("DEMO_CONSULTANT_EMAIL"), need("DEMO_CR_EMAIL"), need("DEMO_CR_EMAIL2")
    password = need("DEMO_CR_PASSWORD")
    admin_email = need("ADMIN_EMAIL")

    if a.clear_activity:
        if not os.path.exists(db_path):
            sys.exit("No demo database to clear.")
        shutil.copy(db_path, db_path + ".bak")
        conn = get_db()
        for table in ("touchpoints", "consultants", "requests"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
        conn.close()
        print(f"Cleared requests, outreach consultants and meeting notes. Backup: {db_path}.bak")
        return

    if a.reset:
        if os.path.exists(db_path):
            os.remove(db_path)
        for ext in ("-wal", "-shm"):
            if os.path.exists(db_path + ext):
                os.remove(db_path + ext)
        shutil.rmtree(os.path.abspath(config.UPLOAD_FOLDER), ignore_errors=True)
        print("Demo data wiped.")

    init_db()
    conn = get_db()
    already = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    conn.close()
    if already:
        sys.exit("The demo database already has data. Use --reset to start over.")

    seed_admin_from_env()
    seed_users(cr1, cr2, password)
    seed_regions(cr1, cr2)
    print("Loading files and computing embeddings (first run may take a minute)...")
    cur, prev = seed_files()
    seed_permissions_and_profiles(consultant, admin_email)
    if a.sample_history:
        seed_request_history(cr1, cr2)
        seed_outreach(cr1, cr2, consultant)
    set_setting("auto_send_mode", a.mode)

    print(f"\nDemo database ready: {db_path}")
    print(f"  Latest data period: {cur} (prior: {prev})   Auto-send mode: {a.mode}")
    print("Next: python scripts/preflight.py")


if __name__ == "__main__":
    main()
