from modules import email_handler as eh, permissions


def test_sender_verified_requires_dkim_or_spf_pass():
    assert eh.is_sender_verified("mx.google.com; dkim=pass header.i=@x.com; spf=fail")
    assert eh.is_sender_verified("mx.google.com; spf=pass smtp.mailfrom=x.com")
    assert not eh.is_sender_verified("mx.google.com; dkim=fail; spf=softfail")
    assert not eh.is_sender_verified("")


def test_auto_generated_detection(monkeypatch):
    monkeypatch.setattr(eh.config, "GMAIL_INBOX_EMAIL", "inbox@us.com")
    assert eh.is_auto_generated({"Auto-Submitted": "auto-replied"}, "a@b.com")
    assert eh.is_auto_generated({"Precedence": "bulk"}, "a@b.com")
    assert eh.is_auto_generated({"List-Id": "<x.list>"}, "a@b.com")
    assert eh.is_auto_generated({}, "MAILER-DAEMON@b.com")
    assert eh.is_auto_generated({}, "Us <inbox@us.com>")
    assert not eh.is_auto_generated({"Auto-Submitted": "no"}, "Alice <alice@b.com>")
    for sender in ("Google Developers <googledevelopers-noreply@google.com>", "google-noreply@google.com",
                   "CloudPlatform-noreply@google.com", "ads-account-noreply@google.com",
                   "Do_Not_Reply@bank.com", "no-reply@accounts.google.com"):
        assert eh.is_auto_generated({}, sender), sender
    assert not eh.is_auto_generated({}, "Reply Team <reply@consultant.com>")    # real people are not filtered


def test_domain_grant_applies_to_every_sender_at_domain():
    permissions.add_permission("@consultant.com", "Acme", "Growth", "", "", "admin@x.com")
    assert permissions.is_approved("anyone@consultant.com", "Growth", "Acme")
    assert not permissions.is_approved("anyone@other.com", "Growth", "Acme")


def test_forward_sets_reply_to_consultant(monkeypatch):
    sent = {}

    class Svc:
        def users(self): return self
        def messages(self): return self
        def send(self, userId, body):
            import base64
            sent["raw"] = base64.urlsafe_b64decode(body["raw"]).decode()
            return self
        def execute(self): return {"id": "x"}

    monkeypatch.setattr(eh, "get_gmail_service", lambda: Svc())
    eh.forward_to_consultant({"sender": "Alice <alice@c.com>", "subject": "S", "body": "b"},
                             None, None, 0.0, "why", to_email="bob@firm.com")
    assert "Reply-To: alice@c.com" in sent["raw"]


# ── Phase 3 ──────────────────────────────────────────────────────────────────
import io
import pytest
from modules import file_manager
from modules.security import safe_redirect_target, content_matches_extension
from modules.database import get_db


@pytest.mark.parametrize("target,ok", [
    ("/review", True), ("/log?page=2", True),
    ("//evil.com", False), ("/\\evil.com", False), ("https://evil.com", False),
    ("javascript:alert(1)", False), ("", False),
])
def test_safe_redirect_target(target, ok):
    assert (safe_redirect_target(target, "/home") == target) is ok


def test_content_sniffing():
    assert content_matches_extension("a.pdf", b"%PDF-1.7")
    assert not content_matches_extension("a.pdf", b"MZ\x90\x00")
    assert content_matches_extension("a.xlsx", b"PK\x03\x04..")
    assert not content_matches_extension("a.docx", b"%PDF")
    assert content_matches_extension("a.csv", b"a,b\n1,2")
    assert not content_matches_extension("a.csv", b"\x00\x01")


def test_upload_rejects_disguised_file(tmp_path, monkeypatch):
    monkeypatch.setattr(file_manager.config, "UPLOAD_FOLDER", str(tmp_path / "up"))

    class Up:
        filename = "evil.pdf"
        stream = io.BytesIO(b"MZ\x90 not a pdf")
        def save(self, p): raise AssertionError("must not save")

    with pytest.raises(ValueError):
        file_manager.save_file(Up(), "Acme", "Equity", "US", "Growth", "", "", "", "returns", "", "restricted", "")


def test_search_reembeds_files_from_a_different_model(monkeypatch):
    monkeypatch.setattr(file_manager, "generate_embedding", lambda t: [1.0, 0.0])
    conn = get_db()
    conn.execute(
        "INSERT INTO files (filename,file_path,firm_name,asset_class,region,fund_name,data_type,"
        "upload_date,embedding,embedding_model) VALUES ('f.pdf','/x','Acme','Eq','US','Growth',"
        "'returns','2024-01-01','[0.1,0.2,0.3]','old-model')")
    conn.commit(); conn.close()
    match, score = file_manager.search_files("anything")   # would crash on 3 vs 2 dims if not re-embedded
    assert match["filename"] == "f.pdf" and score == pytest.approx(1.0)
    conn = get_db()
    row = conn.execute("SELECT embedding_model FROM files").fetchone()
    conn.close()
    assert row["embedding_model"] == file_manager.config.EMBEDDING_MODEL
