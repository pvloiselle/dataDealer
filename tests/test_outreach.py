import datetime
import pytest
from modules import outreach
from modules.database import get_db

D = datetime.date


def test_quarter_bounds_and_label():
    assert outreach.quarter_bounds(D(2026, 5, 15)) == (D(2026, 4, 1), D(2026, 6, 30))
    assert outreach.quarter_bounds(D(2026, 12, 20)) == (D(2026, 10, 1), D(2026, 12, 31))
    assert outreach.quarter_bounds(D(2026, 1, 1)) == (D(2026, 1, 1), D(2026, 3, 31))
    assert outreach.quarter_label(D(2026, 12, 20)) == "Q4 2026"


def test_compute_status():
    today = D(2026, 12, 20)
    assert outreach.compute_status(None, 90, today)["status"] == "never"
    assert outreach.compute_status("2026-12-01", 90, today)["status"] == "ok"
    assert outreach.compute_status("2026-09-25", 90, today)["status"] == "due_soon"   # due 2026-12-24
    s = outreach.compute_status("2026-09-01", 90, today)                              # due 2026-11-30
    assert s["status"] == "overdue" and s["days_until_due"] == -20


def test_add_consultant_validation():
    assert outreach.add_consultant("not-an-email")[0] is None
    assert outreach.add_consultant("a@b.com", cadence_days="abc")[0] is None
    assert outreach.add_consultant("a@b.com", cadence_days=3)[0] is None
    cid, _ = outreach.add_consultant("Alice <A@B.com>", name="Alice")
    assert cid
    assert outreach.get_consultant(cid)["email"] == "a@b.com"
    assert outreach.add_consultant("a@b.com")[0] is None            # duplicate


def test_log_touchpoint_validation():
    cid, _ = outreach.add_consultant("a@b.com")
    assert not outreach.log_touchpoint(cid, "karaoke", "2026-01-01")[0]
    assert not outreach.log_touchpoint(cid, "coffee", "01/02/2026")[0]
    future = (D.today() + datetime.timedelta(days=3)).isoformat()
    assert not outreach.log_touchpoint(cid, "coffee", future)[0]
    assert not outreach.log_touchpoint(9999, "coffee", "2026-01-01")[0]
    assert outreach.log_touchpoint(cid, "coffee", "2026-01-01", "chat", "me@x.com")[0]
    assert len(outreach.get_touchpoints(cid)) == 1


def test_list_sorted_by_urgency_and_scoped_by_owner():
    today = D(2026, 12, 20)
    ok, _ = outreach.add_consultant("ok@x.com", owner_email="bob@x.com")
    late, _ = outreach.add_consultant("late@x.com", owner_email="bob@x.com")
    never, _ = outreach.add_consultant("never@x.com", owner_email="bob@x.com")
    other, _ = outreach.add_consultant("other@x.com", owner_email="carol@x.com")
    conn = get_db()
    for cid, day in ((ok, "2026-12-10"), (late, "2026-08-01"), (other, "2026-12-10")):
        conn.execute("INSERT INTO touchpoints (consultant_id,kind,occurred_on,created_date) VALUES (?,?,?,'x')",
                     (cid, "coffee", day))
    conn.commit(); conn.close()

    mine = outreach.list_consultants(False, "bob@x.com", today=today)
    assert [c["email"] for c in mine] == ["never@x.com", "late@x.com", "ok@x.com"]
    assert len(outreach.list_consultants(True, "", today=today)) == 4
    assert [c["email"] for c in outreach.list_consultants(True, "", status="overdue", today=today)] == ["late@x.com"]
    assert len(outreach.list_consultants(True, "", owner="carol@x.com", today=today)) == 1

    prog = outreach.quarter_progress(outreach.list_consultants(True, "", today=today), today)
    assert prog["total"] == 4 and prog["done"] == 2 and prog["percent"] == 50
    assert prog["counts"]["never"] == 1 and prog["counts"]["overdue"] == 1


def test_archived_consultants_disappear_but_history_stays():
    cid, _ = outreach.add_consultant("a@b.com")
    outreach.log_touchpoint(cid, "call", "2026-01-01")
    outreach.update_consultant(cid, is_active=0)
    assert outreach.list_consultants(True, "") == []
    assert len(outreach.get_touchpoints(cid)) == 1


def test_import_from_requests_skips_existing_and_ignored_mail():
    conn = get_db()
    conn.execute("INSERT INTO sender_profiles (email_address,region_name,created_date) VALUES ('alice@c.com','EMEA','x')")
    for sender, status in (("Alice Smith <alice@c.com>", "forwarded"), ("alice@c.com", "auto_sent"),
                           ("bob@c.com", "forwarded"), ("mailer-daemon@c.com", "ignored")):
        conn.execute("INSERT INTO requests (sender_email,subject,received_at,status) VALUES (?,?,?,?)",
                     (sender, "s", "2026-01-01T00:00:00", status))
    conn.commit(); conn.close()
    assert outreach.import_from_requests("bob@x.com") == 2
    assert outreach.import_from_requests("bob@x.com") == 0
    rows = {c["email"]: c for c in outreach.list_consultants(True, "")}
    assert rows["alice@c.com"]["region"] == "EMEA" and rows["alice@c.com"]["name"] == "Alice Smith"
    assert "mailer-daemon@c.com" not in rows


def test_draft_invite_uses_name_and_recent_topic_and_encodes_mailto():
    d = outreach.draft_invite({"name": "Alice Smith", "email": "alice@c.com"},
                              [{"parsed_fund": "Large Cap Growth"}], "Bob")
    assert d["body"].startswith("Hi Alice,")
    assert "Large Cap Growth" in d["body"]
    assert d["mailto"].startswith("mailto:alice@c.com?subject=") and " " not in d["mailto"]


# ── Pages ────────────────────────────────────────────────────────────────────
pytest.importorskip("flask_wtf")
from tests.test_dashboard_smoke import client, login  # noqa: E402,F401


def test_outreach_pages_render_and_log_flow(client):
    login(client, "admin@x.com")
    r = client.post("/outreach/add", data={"email": "alice@c.com", "name": "Alice", "owner_email": "bob@x.com"})
    assert r.status_code == 302
    page = client.get("/outreach")
    assert page.status_code == 200 and b"Alice" in page.data and b"Never met" in page.data
    cid = outreach.list_consultants(True, "")[0]["id"]
    client.post(f"/outreach/{cid}/touchpoint", data={"kind": "coffee", "occurred_on": D.today().isoformat(), "notes": "Great chat"})
    detail = client.get(f"/outreach/{cid}")
    assert detail.status_code == 200 and b"Great chat" in detail.data and b"mailto:alice@c.com" in detail.data
    assert b"On track" in client.get("/outreach").data


def test_cr_member_only_sees_and_edits_own_consultants(client):
    a, _ = outreach.add_consultant("mine@c.com", owner_email="bob@x.com")
    b, _ = outreach.add_consultant("theirs@c.com", owner_email="carol@x.com")
    login(client, "bob@x.com")
    assert b"mine@c.com" in client.get("/outreach").data or b"mine" in client.get("/outreach").data
    assert b"theirs" not in client.get("/outreach").data
    assert b"Consultant not found" in client.get(f"/outreach/{b}", follow_redirects=True).data
    client.post(f"/outreach/{b}/touchpoint", data={"kind": "coffee", "occurred_on": D.today().isoformat()})
    assert outreach.get_touchpoints(b) == []
    client.post(f"/outreach/{b}/archive")
    assert outreach.get_consultant(b)["is_active"] == 1
    # adding as a CR member forces ownership to themselves
    client.post("/outreach/add", data={"email": "new@c.com", "owner_email": "carol@x.com"})
    assert outreach.list_consultants(True, "", q="new@c.com")[0]["owner_email"] == "bob@x.com"
    # and import is admin-only
    assert client.post("/outreach/import").status_code == 302
