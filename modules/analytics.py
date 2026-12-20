"""
analytics.py — Request log queries and summary statistics
──────────────────────────────────────────────────────────
Kept free of Flask so it is easy to test.
"""

import datetime
import statistics
from modules.database import get_db

PAGE_SIZE = 50
LOG_COLUMNS = ["id", "received_at", "sender_email", "subject", "status", "parsed_fund",
               "parsed_data_type", "parsed_period", "parse_confidence", "assigned_to",
               "matched_filename", "outcome", "flag_reason"]


def query_log(role: str, email: str = "", q: str = "", status: str = "",
              page: int = 1, per_page: int = PAGE_SIZE) -> dict:
    """
    Search the request log. CR members only ever see their own assigned requests.
    Returns {"rows": [...], "total": n, "page": p, "pages": n_pages}.
    """
    where, params = [], []
    if role != "admin":
        where.append("r.assigned_to = ?")
        params.append(email)
    if status:
        where.append("r.status = ?")
        params.append(status)
    if q:
        like = f"%{q.lower()}%"
        where.append("(LOWER(r.sender_email) LIKE ? OR LOWER(COALESCE(r.subject,'')) LIKE ? "
                     "OR LOWER(COALESCE(r.parsed_fund,'')) LIKE ? "
                     "OR LOWER(COALESCE(r.parse_summary,'')) LIKE ?)")
        params += [like] * 4
    clause = ("WHERE " + " AND ".join(where)) if where else ""

    conn = get_db()
    total = conn.execute(f"SELECT COUNT(*) FROM requests r {clause}", params).fetchone()[0]
    pages = max(1, -(-total // per_page))
    page = min(max(1, page), pages)
    rows = conn.execute(
        f"SELECT r.*, f.filename AS matched_filename FROM requests r "
        f"LEFT JOIN files f ON r.matched_file_id = f.id {clause} "
        f"ORDER BY r.received_at DESC LIMIT ? OFFSET ?",
        params + [per_page, (page - 1) * per_page],
    ).fetchall()
    conn.close()
    return {"rows": rows, "total": total, "page": page, "pages": pages}


def csv_safe(value) -> str:
    """Neutralise spreadsheet formula injection in exported cells."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def log_to_csv(rows) -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(LOG_COLUMNS)
    for r in rows:
        r = dict(r)
        w.writerow([csv_safe(r.get(c)) for c in LOG_COLUMNS])
    return buf.getvalue()


def get_stats(sla_hours: int = 24) -> dict:
    """System-wide numbers for the analytics page."""
    conn = get_db()
    by_status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM requests GROUP BY status")}
    outcomes = {r["outcome"]: r["n"] for r in conn.execute(
        "SELECT outcome, COUNT(*) AS n FROM requests WHERE outcome IS NOT NULL GROUP BY outcome")}
    handled = conn.execute(
        "SELECT received_at, handled_at FROM requests "
        "WHERE status IN ('reviewed','auto_sent') AND handled_at IS NOT NULL").fetchall()
    due = (datetime.datetime.now() - datetime.timedelta(hours=sla_hours)).isoformat()
    overdue = conn.execute(
        "SELECT COUNT(*) FROM requests WHERE status IN ('forwarded','flagged') AND received_at < ?",
        (due,)).fetchone()[0]
    conn.close()

    hours = []
    for r in handled:
        try:
            delta = (datetime.datetime.fromisoformat(r["handled_at"])
                     - datetime.datetime.fromisoformat(r["received_at"]))
            hours.append(max(0.0, delta.total_seconds() / 3600))
        except (TypeError, ValueError):
            pass

    actionable = sum(n for s, n in by_status.items() if s != "ignored")
    auto = by_status.get("auto_sent", 0)
    return {
        "by_status": by_status,
        "total": actionable,
        "auto_send_rate": round(100 * auto / actionable, 1) if actionable else 0.0,
        "median_resolution_hours": round(statistics.median(hours), 1) if hours else None,
        "overdue": overdue,
        "outcomes": outcomes,
        "sla_hours": sla_hours,
    }
