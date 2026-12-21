"""
reauthorize_gmail.py — Get a fresh Gmail token (opens your browser)
────────────────────────────────────────────────────────────────────
Use when preflight says "invalid_grant" or the app logs Gmail auth errors.
Sign in with the DataDealer inbox account and approve access. The old token is
kept as token.json.bak. Run this on the Mac with the browser, not on a server.

    python scripts/reauthorize_gmail.py
"""

import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build


def main():
    if not os.path.exists(config.GMAIL_CREDENTIALS_FILE):
        sys.exit(f"credentials.json not found at {config.GMAIL_CREDENTIALS_FILE}")
    flow = InstalledAppFlow.from_client_secrets_file(config.GMAIL_CREDENTIALS_FILE, config.GMAIL_SCOPES)
    creds = flow.run_local_server(port=0)

    profile = build("gmail", "v1", credentials=creds).users().getProfile(userId="me").execute()
    email = profile["emailAddress"].lower()
    if config.GMAIL_INBOX_EMAIL and email != config.GMAIL_INBOX_EMAIL.lower():
        sys.exit(f"You signed in as {email}, but GMAIL_INBOX_EMAIL is {config.GMAIL_INBOX_EMAIL}. "
                 f"Nothing was saved. Run again and choose the DataDealer inbox account.")

    if os.path.exists(config.GMAIL_TOKEN_FILE):
        shutil.copy(config.GMAIL_TOKEN_FILE, config.GMAIL_TOKEN_FILE + ".bak")
    with open(config.GMAIL_TOKEN_FILE, "w") as f:
        f.write(creds.to_json())
    os.chmod(config.GMAIL_TOKEN_FILE, 0o600)
    print(f"Saved a new token for {email}.")
    print("Note: while the Google Cloud app is in 'Testing' mode this token expires in about 7 days. "
          "Run this script again the day before and the morning of any demo (see DEMO.md).")


if __name__ == "__main__":
    main()
