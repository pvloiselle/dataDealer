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
