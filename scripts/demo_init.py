"""
demo_init.py — Create the demo environment file (demo/.env.demo)
─────────────────────────────────────────────────────────────────
Copies your API key and inbox address from .env, generates fresh secrets and
passwords, and points everything at a separate demo database so your real data
is never touched.

Usage:
    python scripts/demo_init.py --consultant-email YOU+consultant@gmail.com \
                                --cr-email YOU+cr@gmail.com [--cr-email2 ...]

  --consultant-email  an address YOU control that plays "the consultant" in the demo.
                      It is approved for one fund, so its requests get auto-answered.
  --cr-email          an address YOU control that plays a CR team member. Forwarded
                      requests land here. (Gmail trick: you+cr@gmail.com arrives in
                      your own inbox.)
"""

import argparse
import os
import secrets
import stat
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, "demo", ".env.demo")


def read_env(path):
    out = {}
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--consultant-email", required=True)
    ap.add_argument("--cr-email", required=True)
    ap.add_argument("--cr-email2", default="")
    ap.add_argument("--force", action="store_true", help="overwrite an existing demo/.env.demo")
    a = ap.parse_args()

    if os.path.exists(TARGET) and not a.force:
        print(f"{TARGET} already exists. Use --force to regenerate (this makes new passwords).")
        return 1

    real = read_env(os.path.join(ROOT, ".env"))
    missing = [k for k in ("ANTHROPIC_API_KEY", "GMAIL_INBOX_EMAIL") if not real.get(k)]
    if missing:
        print(f"Your .env is missing: {', '.join(missing)}")
        return 1

    values = {
        "DATADEALER_ENV": "production",
        "SESSION_COOKIE_SECURE": "false",       # plain http://localhost; hosted HTTPS leaves this unset
        "SECRET_KEY": secrets.token_hex(32),
        "ADMIN_EMAIL": "admin@datadealer.demo",
        "ADMIN_PASSWORD": secrets.token_urlsafe(12),
        "ANTHROPIC_API_KEY": real["ANTHROPIC_API_KEY"],
        "GMAIL_INBOX_EMAIL": real["GMAIL_INBOX_EMAIL"],
        "GMAIL_CREDENTIALS_FILE": os.path.join(ROOT, "credentials", "credentials.json"),
        "GMAIL_TOKEN_FILE": os.path.join(ROOT, "credentials", "token.json"),
        "CONSULTANT_EMAIL": a.cr_email,          # fallback recipient for forwards
        "NOTIFICATION_EMAIL": a.cr_email,        # system alerts
        "DATABASE_PATH": os.path.join(ROOT, "demo", "data", "datadealer_demo.db"),
        "UPLOAD_FOLDER": os.path.join(ROOT, "demo", "data", "uploads"),
        # Calibrated on the demo data: correct requests score 0.75-0.85. Wrong-fund/period/class
        # requests are stopped by the structured checks, not by this number. VALIDATE ON REAL
        # DATA (scripts/evaluate_matching.py) before using this value in production.
        "HIGH_CONFIDENCE_THRESHOLD": "0.74",
        "POLL_INTERVAL_MINUTES": "1",            # snappy for a live demo (production default is 5)
        "PORT": "5001",
        "DEMO_CONSULTANT_EMAIL": a.consultant_email,
        "DEMO_CR_EMAIL": a.cr_email,
        "DEMO_CR_EMAIL2": a.cr_email2 or a.cr_email,
        "DEMO_CR_PASSWORD": secrets.token_urlsafe(12),
    }
    os.makedirs(os.path.dirname(TARGET), exist_ok=True)
    with open(TARGET, "w") as f:
        f.write("# Demo environment. Contains secrets: never commit or share.\n")
        for k, v in values.items():
            f.write(f"{k}={v}\n")
    os.chmod(TARGET, stat.S_IRUSR | stat.S_IWUSR)

    print(f"Wrote {TARGET}\n")
    print("Demo logins (also saved in that file):")
    print(f"  Admin:     {values['ADMIN_EMAIL']}   /  {values['ADMIN_PASSWORD']}")
    print(f"  CR member: {values['DEMO_CR_EMAIL']}  /  {values['DEMO_CR_PASSWORD']}")
    print("\nNext: python scripts/seed_demo.py   then   python scripts/preflight.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
