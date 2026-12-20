"""End-to-end routing of process_email with Gmail, Claude and file search mocked."""
import pytest
from modules import permissions, request_processor as rp
from modules.database import get_db, set_setting
from tests.conftest import make_file, make_parsed

MSG = {"id": "m1", "thread_id": "t1", "sender": "Alice <alice@consultant.com>",
       "subject": "Q3 returns", "sender_verified": True, "body": "Please send Q3 returns for Large Cap Growth LP Class I"}


@pytest.fixture
def mocks(monkeypatch):
    calls = {"sent": [], "forwarded": []}
    monkeypatch.setattr(rp.ai_parser, "parse_email_request", lambda s, b: make_parsed())
    monkeypatch.setattr(rp.file_manager, "search_files", lambda q: (make_file(), 0.9))
    monkeypatch.setattr(rp.email_handler, "send_auto_response",
                        lambda **kw: calls["sent"].append(kw) or "sent-1")
    monkeypatch.setattr(rp.email_handler, "forward_to_consultant",
                        lambda **kw: calls["forwarded"].append(kw) or "fwd-1")
    permissions.add_permission("alice@consultant.com", "Acme", "Large Cap Growth",
                               "LP", "Class I", "admin@x.com")
    return calls


def status_of(request_id=1):
    conn = get_db()
    row = conn.execute("SELECT status FROM requests WHERE id=?", (request_id,)).fetchone()
    conn.close()
    return row["status"]


def test_shadow_mode_forwards_with_note(mocks):
    rp.process_email(MSG)
    assert mocks["sent"] == []
    assert len(mocks["forwarded"]) == 1
    assert "would have been sent automatically" in mocks["forwarded"][0]["reason"]
    assert status_of() == "forwarded"


def test_on_mode_auto_sends(mocks):
    set_setting("auto_send_mode", "on")
    rp.process_email(MSG)
    assert len(mocks["sent"]) == 1 and mocks["forwarded"] == []
    assert status_of() == "auto_sent"


def test_on_mode_wrong_fund_file_is_forwarded_not_sent(mocks, monkeypatch):
    set_setting("auto_send_mode", "on")
    monkeypatch.setattr(rp.file_manager, "search_files",
                        lambda q: (make_file(fund_name="Small Cap Value"), 0.95))
    rp.process_email(MSG)
    assert mocks["sent"] == []
    assert len(mocks["forwarded"]) == 1
    assert "not on the approved list" in mocks["forwarded"][0]["reason"] \
        or "Fund mismatch" in mocks["forwarded"][0]["reason"]


def test_send_failure_falls_back_to_forward(mocks, monkeypatch):
    set_setting("auto_send_mode", "on")
    monkeypatch.setattr(rp.email_handler, "send_auto_response", lambda **kw: None)
    rp.process_email(MSG)
    assert len(mocks["forwarded"]) == 1


def test_unverified_sender_is_forwarded_even_in_on_mode(mocks):
    set_setting("auto_send_mode", "on")
    rp.process_email({**MSG, "sender_verified": False})
    assert mocks["sent"] == []
    assert "could not be verified" in mocks["forwarded"][0]["reason"]


def test_all_parsed_fields_are_stored(mocks):
    rp.process_email(MSG)
    conn = get_db()
    row = dict(conn.execute("SELECT * FROM requests WHERE id=1").fetchone())
    conn.close()
    assert row["parsed_firm"] == "Acme"
    assert row["parsed_share_class"] == "Class I"
    assert row["sender_verified"] == 1


# ── Region clarification flow ────────────────────────────────────────────────

@pytest.fixture
def region_setup(mocks, monkeypatch):
    from modules import cr_routing
    cr_routing.add_region("EMEA")
    cr_routing.add_assignment("EMEA", "Bob", "bob@firm.com")
    clar = []
    monkeypatch.setattr(rp.email_handler, "send_clarification_email",
                        lambda **kw: clar.append(kw) or "clar-1")
    monkeypatch.setattr(rp, "_extract_region_from_reply", lambda body, regions: "EMEA")
    return clar


def test_unknown_region_parses_first_then_holds(region_setup):
    rp.process_email(MSG)
    assert len(region_setup) == 1
    conn = get_db()
    row = dict(conn.execute("SELECT * FROM requests WHERE id=1").fetchone())
    conn.close()
    assert row["status"] == "pending_clarification"
    assert row["parsed_fund"] == "Large Cap Growth"      # parsed BEFORE the hold


def test_clarification_reply_resumes_and_auto_sends(region_setup, mocks):
    set_setting("auto_send_mode", "on")
    rp.process_email(MSG)
    original = rp._find_pending_clarification_by_thread("t1")
    reply = {"sender": "alice@consultant.com", "body": "EMEA", "sender_verified": True}
    rp.handle_clarification_reply(reply, original)
    assert len(mocks["sent"]) == 1
    assert status_of() == "auto_sent"


def test_clarification_reply_from_someone_else_is_ignored(region_setup, mocks):
    rp.process_email(MSG)
    original = rp._find_pending_clarification_by_thread("t1")
    rp.handle_clarification_reply(
        {"sender": "mallory@evil.com", "body": "EMEA", "sender_verified": True}, original)
    assert status_of(1) == "pending_clarification"
    assert mocks["sent"] == [] and mocks["forwarded"] == []


def test_stale_clarification_expires_to_consultant(region_setup, mocks):
    rp.process_email(MSG)
    conn = get_db()
    conn.execute("UPDATE requests SET clarification_sent_at='2020-01-01T00:00:00'")
    conn.commit()
    conn.close()
    assert rp.expire_stale_clarifications() == 1
    assert status_of() == "forwarded"
    assert len(mocks["forwarded"]) == 1
