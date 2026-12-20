"""
outreach.py — Quarterly consultant outreach tracking
─────────────────────────────────────────────────────
Helps the consultant-relations team keep up a regular rhythm with each
consultant: who has been met, when, and who is due for a catch-up.

Concepts:
  consultant  a person at a consulting firm, with an owner on the CR team
              and a cadence (default every 90 days)
  touchpoint  one logged interaction (coffee, meeting, call, event...)

Nothing here sends email. Invitations are drafted as text for a person to
send themselves.
"""

import datetime
from urllib.parse import quote
from modules.database import get_db

TOUCHPOINT_KINDS = {
    "meeting": "In-person meeting",
    "coffee": "Coffee / drinks",
    "meal": "Lunch / dinner",
    "call": "Call / video",
    "event": "Event / conference",
    "email": "Email exchange",
}
DUE_SOON_DAYS = 14
STATUS_ORDER = {"never": 0, "overdue": 1, "due_soon": 2, "ok": 3}


def quarter_bounds(day: datetime.date) -> tuple[datetime.date, datetime.date]:
    """First and last day of the calendar quarter containing `day`."""
    q_start_month = 3 * ((day.month - 1) // 3) + 1
    start = datetime.date(day.year, q_start_month, 1)
    next_month = q_start_month + 3
    end = (datetime.date(day.year + 1, 1, 1) if next_month > 12
           else datetime.date(day.year, next_month, 1)) - datetime.timedelta(days=1)
    return start, end


def quarter_label(day: datetime.date) -> str:
    return f"Q{(day.month - 1) // 3 + 1} {day.year}"


def _clean_email(email: str) -> str:
    email = (email or "").strip().lower()
    if "<" in email and ">" in email:
        email = email.split("<")[1].split(">")[0].strip()
    return email


# ── Consultants ───────────────────────────────────────────────────────────────

def add_consultant(email, name="", firm="", region="", owner_email="",
                   cadence_days=90, notes="") -> tuple[int | None, str]:
    """Add a consultant. Returns (id, message); id is None if rejected."""
    email = _clean_email(email)
    if "@" not in email or "." not in email.split("@")[-1]:
        return None, "A valid email address is required."
    try:
        cadence = int(cadence_days)
    except (TypeError, ValueError):
        return None, "Cadence must be a number of days."
    if not 7 <= cadence <= 730:
        return None, "Cadence must be between 7 and 730 days."

    conn = get_db()
    try:
        if conn.execute("SELECT 1 FROM consultants WHERE email = ?", (email,)).fetchone():
            return None, f"{email} is already in the outreach list."
        cur = conn.execute(
            "INSERT INTO consultants (email, name, firm, region, owner_email, cadence_days, notes, created_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (email, (name or "").strip(), (firm or "").strip(), (region or "").strip(),
             _clean_email(owner_email), cadence, (notes or "").strip(),
             datetime.datetime.now().isoformat()),
        )
        conn.commit()
        return cur.lastrowid, f"Added {name.strip() or email}."
    finally:
        conn.close()


def update_consultant(consultant_id, **fields) -> bool:
    """Update name, firm, region, owner_email, cadence_days, notes or is_active."""
    allowed = {"name", "firm", "region", "owner_email", "cadence_days", "notes", "is_active"}
    sets, params = [], []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "owner_email":
            value = _clean_email(value)
        if key == "cadence_days":
            value = int(value)
            if not 7 <= value <= 730:
                return False
        sets.append(f"{key} = ?")
        params.append(value)
    if not sets:
        return False
    conn = get_db()
    try:
        cur = conn.execute(f"UPDATE consultants SET {', '.join(sets)} WHERE id = ?",
                           params + [consultant_id])
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_consultant(consultant_id) -> dict | None:
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM consultants WHERE id = ?", (consultant_id,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def can_access(consultant: dict | None, is_admin: bool, user_email: str) -> bool:
    """Admins see everyone; CR members only the consultants they own."""
    if not consultant:
        return False
    return is_admin or consultant["owner_email"] == (user_email or "").lower()


# ── Touchpoints ───────────────────────────────────────────────────────────────

def log_touchpoint(consultant_id, kind, occurred_on, notes="", logged_by="") -> tuple[bool, str]:
    if kind not in TOUCHPOINT_KINDS:
        return False, "Choose what kind of interaction it was."
    try:
        day = datetime.date.fromisoformat(occurred_on)
    except (TypeError, ValueError):
        return False, "Date must be YYYY-MM-DD."
    if day > datetime.date.today():
        return False, "Log meetings after they happen (that date is in the future)."
    conn = get_db()
    try:
        if not conn.execute("SELECT 1 FROM consultants WHERE id = ?", (consultant_id,)).fetchone():
            return False, "Consultant not found."
        conn.execute(
            "INSERT INTO touchpoints (consultant_id, kind, occurred_on, notes, logged_by, created_date) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (consultant_id, kind, day.isoformat(), (notes or "").strip(),
             _clean_email(logged_by), datetime.datetime.now().isoformat()),
        )
        conn.commit()
    finally:
        conn.close()
    return True, "Logged."


def get_touchpoints(consultant_id) -> list:
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM touchpoints WHERE consultant_id = ? ORDER BY occurred_on DESC, id DESC",
            (consultant_id,)).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def delete_touchpoint(touchpoint_id) -> bool:
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM touchpoints WHERE id = ?", (touchpoint_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# ── Status and listing ────────────────────────────────────────────────────────

def compute_status(last_touch: str | None, cadence_days: int, today: datetime.date = None) -> dict:
    """
    Work out where a consultant stands.
    Returns {status, due_date, days_until_due, days_since_last} where status is
    'never' | 'overdue' | 'due_soon' | 'ok'.
    """
    today = today or datetime.date.today()
    if not last_touch:
        return {"status": "never", "due_date": None, "days_until_due": None, "days_since_last": None}
    last = datetime.date.fromisoformat(last_touch)
    due = last + datetime.timedelta(days=cadence_days)
    until = (due - today).days
    status = "overdue" if until < 0 else "due_soon" if until <= DUE_SOON_DAYS else "ok"
    return {"status": status, "due_date": due.isoformat(), "days_until_due": until,
            "days_since_last": (today - last).days}


def list_consultants(is_admin: bool, user_email: str = "", status: str = "", q: str = "",
                     owner: str = "", today: datetime.date = None) -> list:
    """
    Consultants with their outreach status, most urgent first.
    CR members only get the ones they own; admins can filter by owner.
    """
    today = today or datetime.date.today()
    q_start, q_end = quarter_bounds(today)
    where, params = ["c.is_active = 1"], []
    if not is_admin:
        where.append("c.owner_email = ?")
        params.append((user_email or "").lower())
    elif owner:
        where.append("c.owner_email = ?")
        params.append(owner.lower())
    if q:
        like = f"%{q.lower()}%"
        where.append("(LOWER(c.name) LIKE ? OR LOWER(c.email) LIKE ? OR LOWER(c.firm) LIKE ?)")
        params += [like] * 3

    conn = get_db()
    try:
        rows = conn.execute(
            f"""SELECT c.*,
                   (SELECT MAX(occurred_on) FROM touchpoints t WHERE t.consultant_id = c.id) AS last_touch,
                   (SELECT COUNT(*) FROM touchpoints t WHERE t.consultant_id = c.id
                        AND t.occurred_on BETWEEN ? AND ?) AS touches_this_quarter
                FROM consultants c WHERE {' AND '.join(where)}""",
            [q_start.isoformat(), q_end.isoformat()] + params,
        ).fetchall()
    finally:
        conn.close()

    out = []
    for r in rows:
        d = dict(r)
        d.update(compute_status(d["last_touch"], d["cadence_days"], today))
        d["contacted_this_quarter"] = d["touches_this_quarter"] > 0
        if status and d["status"] != status:
            continue
        out.append(d)
    out.sort(key=lambda d: (STATUS_ORDER[d["status"]],
                            d["days_until_due"] if d["days_until_due"] is not None else 0,
                            (d["name"] or d["email"]).lower()))
    return out


def quarter_progress(consultants: list, today: datetime.date = None) -> dict:
    """How many of these consultants have been contacted so far this quarter."""
    today = today or datetime.date.today()
    start, end = quarter_bounds(today)
    total = len(consultants)
    done = sum(1 for c in consultants if c["contacted_this_quarter"])
    return {
        "label": quarter_label(today), "total": total, "done": done,
        "percent": round(100 * done / total) if total else 0,
        "days_left": (end - today).days,
        "counts": {s: sum(1 for c in consultants if c["status"] == s) for s in STATUS_ORDER},
    }


# ── Helpers that connect outreach to the request pipeline ─────────────────────

def import_from_requests(owner_email: str = "") -> int:
    """
    Add every sender who has ever emailed DataDealer and is not yet tracked.
    Region comes from sender_profiles when known. Returns how many were added.
    """
    conn = get_db()
    try:
        senders = conn.execute(
            "SELECT DISTINCT sender_email FROM requests WHERE status != 'ignored'").fetchall()
        profiles = {r["email_address"]: r["region_name"]
                    for r in conn.execute("SELECT email_address, region_name FROM sender_profiles")}
    finally:
        conn.close()
    added = 0
    for row in senders:
        email = _clean_email(row["sender_email"])
        display = row["sender_email"].split("<")[0].strip().strip('"') if "<" in row["sender_email"] else ""
        cid, _ = add_consultant(email, name=display, region=profiles.get(email, ""),
                                owner_email=owner_email)
        added += cid is not None
    return added


def recent_requests(email: str, limit: int = 5) -> list:
    """What this consultant has asked DataDealer for lately (good conversation material)."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT received_at, parse_summary, parsed_fund, status FROM requests "
            "WHERE LOWER(sender_email) LIKE ? AND status != 'ignored' ORDER BY received_at DESC LIMIT ?",
            (f"%{email.lower()}%", limit)).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def draft_invite(consultant: dict, requests: list, sender_name: str = "") -> dict:
    """A friendly invitation draft (subject, body, mailto link). A person sends it."""
    first = (consultant.get("name") or "").split(" ")[0] or "there"
    topics = [r["parsed_fund"] for r in requests if r.get("parsed_fund")]
    topic_line = (f"I noticed you've been looking at {topics[0]} recently, and I'd enjoy hearing "
                  f"what you're seeing in the market.\n\n") if topics else ""
    subject = "Catching up this quarter?"
    body = (f"Hi {first},\n\n"
            f"It's been a little while since we last connected. I'd love to catch up over "
            f"coffee or lunch, or a quick call if that's easier.\n\n"
            f"{topic_line}"
            f"Do you have any time in the coming weeks?\n\n"
            f"Best,\n{sender_name}".rstrip())
    return {"subject": subject, "body": body,
            "mailto": f"mailto:{consultant['email']}?subject={quote(subject)}&body={quote(body)}"}
