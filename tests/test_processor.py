"""End-to-end routing of process_email with Gmail, Claude and file search mocked."""
import pytest
from modules import permissions, request_processor as rp
from modules.database import get_db, set_setting
from tests.conftest import make_file, make_parsed

MSG = {"id": "m1", "thread_id": "t1", "sender": "Alice <alice@consultant.com>",
       "subject": "Q3 returns", "body": "Please send Q3 returns for Large Cap Growth LP Class I"}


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
