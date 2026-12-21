"""
preflight.py — "Is everything ready for the demo?" in one command
───────────────────────────────────────────────────────────────────
Checks configuration, the demo database, Gmail access, the Claude API, the
embedding model and the matching rules. It SENDS NOTHING and changes nothing.
Run it the morning of the demo, and again right before you present.

    set -a; source demo/.env.demo; set +a
    python scripts/preflight.py
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config

results = []


def check(name, ok, detail="", warn=False):
    tag = "PASS" if ok else ("WARN" if warn else "FAIL")
    results.append(tag)
    print(f"[{tag}] {name}" + (f": {detail}" if detail else ""))
    return ok


def main():
    print("DataDealer demo pre-flight\n")

    # ── Configuration ────────────────────────────────────────────────────────
    check("Production mode", config.IS_PRODUCTION, "DATADEALER_ENV=production" if config.IS_PRODUCTION
          else "not set: source demo/.env.demo first")
    check("Strong SECRET_KEY", len(config.SECRET_KEY or "") >= 32 and config.SECRET_KEY != "dev-secret-key-change-in-production")
    check("Admin login configured", bool(config.ADMIN_PASSWORD and config.ADMIN_EMAIL))
    for var in ("ANTHROPIC_API_KEY", "GMAIL_INBOX_EMAIL", "CONSULTANT_EMAIL", "DEMO_CONSULTANT_EMAIL", "DEMO_CR_EMAIL"):
        check(f"{var} set", bool(os.environ.get(var) or getattr(config, var, "")))
    if (os.environ.get("DEMO_CONSULTANT_EMAIL", "").lower() == config.GMAIL_INBOX_EMAIL.lower()):
        check("Demo consultant differs from the DataDealer inbox", False,
              "the 'consultant' must email the inbox FROM a different address")
    for var in ("DEMO_CONSULTANT_EMAIL", "DEMO_CR_EMAIL"):
        if os.environ.get(var, "").lower().endswith(("@example.com", ".example")):
            check(f"{var} is a real address", False, "still a placeholder: you would never receive the emails", warn=True)
    check("Demo database path", "demo" in os.path.abspath(config.DATABASE_PATH),
          config.DATABASE_PATH)

    # ── Demo database ────────────────────────────────────────────────────────
    from modules import routing
    from modules.database import get_db
    if os.path.exists(config.DATABASE_PATH):
        conn = get_db()
        count = lambda sql: conn.execute(sql).fetchone()[0]
        files, users = count("SELECT COUNT(*) FROM files"), count("SELECT COUNT(*) FROM users")
        regions, cons = count("SELECT COUNT(*) FROM cr_assignments"), count("SELECT COUNT(*) FROM consultants")
        conn.close()
        check("Demo data loaded", files > 0 and users > 0 and regions > 0 and cons > 0,
              f"{files} files, {users} users, {regions} CR assignments, {cons} outreach consultants"
              if files else "empty: run scripts/seed_demo.py")
        mode = routing.get_auto_send_mode()
        check("Auto-send mode", True, f"{mode}" + ("  (requests that pass every check ARE sent automatically)" if mode == "on" else
              "  (everything is forwarded; switch to On on the Config page to show auto-send)"))
    else:
        check("Demo data loaded", False, "no database yet: run scripts/seed_demo.py")

    # ── Gmail ────────────────────────────────────────────────────────────────
    try:
        from modules import email_handler
        service = email_handler.get_gmail_service()
        profile = service.users().getProfile(userId="me").execute()
        connected = profile.get("emailAddress", "").lower()
        check("Gmail access (token refreshes)", True, f"connected as {connected}")
        check("Gmail account matches GMAIL_INBOX_EMAIL", connected == config.GMAIL_INBOX_EMAIL.lower(),
              f"token is for {connected}, config says {config.GMAIL_INBOX_EMAIL}")
        unread = service.users().messages().list(userId="me", labelIds=["INBOX"], q="is:unread").execute()
        n = len(unread.get("messages", []))
        check("Inbox has no stray unread mail", n == 0,
              f"{n} unread message(s): DataDealer will process them on its first poll" if n else "clean", warn=True)
    except Exception as e:
        check("Gmail access (token refreshes)", False,
              f"{type(e).__name__}: {str(e)[:160]}. If this says invalid_grant, re-authorize locally "
              f"(see DEMO.md, 'Gmail token expired')")

    # ── Claude ───────────────────────────────────────────────────────────────
    try:
        from anthropic import Anthropic
        t = time.time()
        Anthropic(api_key=config.ANTHROPIC_API_KEY).messages.create(
            model=config.CLAUDE_METADATA_MODEL, max_tokens=5,
            messages=[{"role": "user", "content": "Reply with the word ok."}])
        check("Claude API reachable", True, f"{time.time() - t:.1f}s")
    except Exception as e:
        check("Claude API reachable", False, f"{type(e).__name__}: {str(e)[:160]}")

    # ── Embedding model + matching rules (read-only) ─────────────────────────
    try:
        from modules import ai_parser, file_manager
        t = time.time()
        file_manager.generate_embedding("warm up")
        check("Embedding model loads", True, f"{config.EMBEDDING_MODEL}, {time.time() - t:.1f}s")

        consultant = os.environ.get("DEMO_CONSULTANT_EMAIL", "")
        q, y = None, None
        import datetime
        today = datetime.date.today()
        qn, yr = (today.month - 1) // 3, today.year          # last COMPLETED quarter
        if qn == 0:
            qn, yr = 4, yr - 1
        # Roughly what Claude extracts from "Q3 returns for the Large Cap Growth LP, Class I"
        sample = {"firm_name": "Northwind Asset Management", "asset_class": "Equity", "region": "US",
                  "fund_name": "Large Cap Growth", "vehicle": "LP", "share_class": "Class I",
                  "data_type": "monthly_returns", "confidence": "high", "time_period": f"Q{qn} {yr}"}
        # Scenario 1 end to end, with a REAL Claude parse of a sample email (nothing is sent)
        email_text = (f"Hi team, could you send me the Q{qn} {yr} monthly returns for the Northwind "
                      f"Large Cap Growth LP, Class I share class? Thanks, Alex")
        parsed_list = ai_parser.parse_email_requests("Returns request", email_text)
        check("Claude parses the sample email", bool(parsed_list),
              (parsed_list[0].get("summary", "") if parsed_list else "no result"))
        parsed = parsed_list[0] if parsed_list else sample
        match, score = file_manager.search_files(ai_parser.build_search_query(parsed), parsed)
        d = routing.decide_route(consultant, parsed, match, score, sender_verified=True)
        check("Demo scenario 1 would auto-send (approved consultant, exact request)",
              d["would_auto_send"], f"matched '{match['filename']}' score {score:.2f}" if match
              else "no file matched")
        if not d["would_auto_send"]:
            print("       blockers: " + " | ".join(d["blockers"]))
            print("       what Claude extracted: " + str({k: parsed.get(k) for k in
                  ("fund_name", "vehicle", "share_class", "data_type", "time_period", "confidence")}))
        bond = dict(sample, fund_name="Global Bond", vehicle="CIT")
        match2, score2 = file_manager.search_files(ai_parser.build_search_query(bond), bond)
        d2 = routing.decide_route(consultant, bond, match2, score2, sender_verified=True)
        check("Demo scenario 2 would be forwarded (consultant not approved for Global Bond CIT)",
              d2["action"] == "forward" and not d2["approved"])
    except Exception as e:
        check("Matching dry run", False, f"{type(e).__name__}: {str(e)[:160]}")

    fails, warns = results.count("FAIL"), results.count("WARN")
    print(f"\n{'READY' if not fails else 'NOT READY'}: {fails} failed, {warns} warning(s).")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
