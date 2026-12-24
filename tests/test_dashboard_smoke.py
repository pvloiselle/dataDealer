"""Smoke tests for the dashboard routes (Flask test client, temp DB, auth enabled)."""
import pytest

flask_wtf = pytest.importorskip("flask_wtf")

from flask import Flask
import config
from extensions import csrf, limiter
from modules.dashboard import bp
from modules.database import get_db
from werkzeug.security import generate_password_hash


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    app = Flask(__name__, template_folder="../templates")
    app.secret_key = "test"
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["TESTING"] = True
    csrf.init_app(app)
    limiter.init_app(app)
    limiter.enabled = False
    app.register_blueprint(bp)
    conn = get_db()
    for email, role in (("admin@x.com", "admin"), ("bob@x.com", "cr_member")):
        conn.execute("INSERT INTO users (email,name,password_hash,role,created_date) VALUES (?,?,?,?,'2024')",
                     (email, email, generate_password_hash("pw12345678"), role))
    conn.execute("INSERT INTO requests (sender_email,subject,received_at,status,assigned_to) "
                 "VALUES ('a@c.com','Q3','2024-01-01T10:00:00','forwarded','bob@x.com')")
    conn.commit(); conn.close()
    return app.test_client()


def login(c, email):
    return c.post("/admin/login", data={"email": email, "password": "pw12345678"})


def test_open_redirect_blocked(client):
    r = client.post("/admin/login", data={"email": "admin@x.com", "password": "pw12345678", "next": "//evil.com"})
    assert r.status_code == 302 and "evil.com" not in r.headers["Location"]


@pytest.mark.parametrize("path", ["/", "/log", "/log?q=q3&status=forwarded", "/review", "/analytics",
                                  "/config", "/permissions", "/strategies", "/log/export.csv", "/upload", "/admin/users"])
def test_admin_pages_render(client, path):
    login(client, "admin@x.com")
    _add_file()   # so the file library table renders with a row
    r = client.get(path)
    assert r.status_code == 200, path
    if path == "/upload":
        assert b'class="up-file-link"' in r.data and b'target="_blank"' in r.data


def test_cr_member_cannot_see_admin_pages_but_sees_own_log(client):
    login(client, "bob@x.com")
    assert client.get("/analytics").status_code == 302
    assert client.get("/config").status_code == 302
    assert b"Q3" in client.get("/log").data


def test_auto_send_mode_switch(client):
    from modules import routing
    login(client, "admin@x.com")
    client.post("/config/auto-send-mode", data={"mode": "on"})
    assert routing.get_auto_send_mode() == "on"
    client.post("/config/auto-send-mode", data={"mode": "bogus"})
    assert routing.get_auto_send_mode() == "on"


def test_granted_by_comes_from_session_not_client(client):
    from modules import permissions
    login(client, "admin@x.com")
    client.post("/permissions/add", data={"email_address": "z@c.com", "fund_name": "Growth",
                                          "granted_by": "someone.else@x.com"})
    perm = permissions.get_all_permissions()[0]
    assert perm["granted_by"] == "admin@x.com"


def test_csv_import_route(client):
    from modules import permissions
    import io
    login(client, "admin@x.com")
    data = {"csv_file": (io.BytesIO(b"email,firm,fund\n@big.com,Acme,Growth\n"), "p.csv")}
    client.post("/permissions/import", data=data, content_type="multipart/form-data")
    assert permissions.is_approved("x@big.com", "Growth", "Acme")


def test_cr_member_cannot_send_for_someone_elses_request(client):
    conn = get_db()
    conn.execute("INSERT INTO requests (sender_email,subject,received_at,status,assigned_to) "
                 "VALUES ('q@c.com','Other','2024-01-01T10:00:00','forwarded','carol@x.com')")
    conn.commit(); conn.close()
    login(client, "bob@x.com")
    r = client.post("/review/2/send", data={"file_id": "1"}, follow_redirects=True)
    assert b"only answer your own" in r.data


def test_production_refuses_insecure_config(monkeypatch):
    import app as app_module
    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(config, "SECRET_KEY", "dev-secret-key-change-in-production")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
    with pytest.raises(RuntimeError, match="SECRET_KEY.*ADMIN_PASSWORD"):
        app_module.create_app()


def test_file_download_requires_login_and_serves_file(client, tmp_path):
    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF-1.4 test")
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO files (filename, file_path, firm_name, asset_class, region, fund_name, data_type, upload_date) "
        "VALUES ('report.pdf', ?, 'Firm', 'Equity', 'US', 'Fund A', 'factsheet', '2024-01-01')", (str(f),))
    fid = cur.lastrowid
    conn.commit(); conn.close()
    assert client.get(f"/files/{fid}/download").status_code == 302   # not logged in
    login(client, "bob@x.com")
    r = client.get(f"/files/{fid}/download")
    assert r.status_code == 200 and r.data.startswith(b"%PDF")
    assert "attachment" not in r.headers.get("Content-Disposition", "")          # opens in the browser
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    r = client.get(f"/files/{fid}/download?download=1")
    assert "attachment" in r.headers["Content-Disposition"]                     # forced download
    assert client.get("/files/99999/download").status_code == 404


# ── Editing a file's classification ───────────────────────────────────────────

def _add_file(fund="Fund A", period="Q3 2026", share="Class I", upload="2024-01-01T10:00:00", name="a.pdf"):
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO files (filename, file_path, firm_name, asset_class, region, fund_name, vehicle, share_class, "
        "investment_style, data_type, time_period, access_level, upload_date, description, embedding) "
        "VALUES (?, '/x', 'Firm', 'Equity', 'US', ?, 'Mutual Fund', ?, 'Not Applicable', 'factsheet', ?, 'restricted', ?, '', '[0.0]')",
        (name, fund, share, period, upload))
    conn.execute("INSERT OR IGNORE INTO strategies (firm_name, investment_style, asset_class, region, fund_name, vehicle, share_class, created_date) "
                 "VALUES ('Firm','Not Applicable','Equity','US',?,'Mutual Fund',?, '2024')", (fund, share))
    fid = cur.lastrowid
    conn.commit(); conn.close()
    return fid


def _form(**over):
    base = dict(firm_name="Firm", asset_class="Equity", region="US", fund_name="Fund A", vehicle="Mutual Fund",
                share_class="Class I", investment_style="Not Applicable", data_type="factsheet",
                time_period="Q3 2026", access_level="restricted", description="", update_cadence="")
    base.update(over)
    return base


@pytest.fixture
def fake_embeddings(monkeypatch):
    from modules import file_manager
    monkeypatch.setattr(file_manager, "generate_embedding", lambda text: [float(len(text))])


def test_edit_file_saves_and_rebuilds_embedding(client, fake_embeddings):
    fid = _add_file()
    login(client, "admin@x.com")
    assert client.get(f"/files/{fid}/edit").status_code == 200
    r = client.post(f"/files/{fid}/edit", data=_form(fund_name="Fund B", share_class="Admiral", access_level="public",
                                                    description="Corrected"))
    assert r.status_code == 302
    conn = get_db()
    row = conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    assert (row["fund_name"], row["share_class"], row["access_level"]) == ("Fund B", "Admiral", "public")
    assert row["embedding"] != "[0.0]"                       # search index rebuilt
    funds = [r[0] for r in conn.execute("SELECT fund_name FROM strategies")]
    assert "Fund B" in funds and "Fund A" not in funds       # mistaken strategy cleaned up
    conn.close()


def test_edit_file_validation_and_roles(client, fake_embeddings):
    fid = _add_file()
    login(client, "admin@x.com")
    r = client.post(f"/files/{fid}/edit", data=_form(fund_name=""))
    assert r.status_code == 200 and b"required" in r.data     # re-shown with an error, nothing saved
    r = client.post(f"/files/{fid}/edit", data=_form(access_level="everyone"))
    assert r.status_code == 200 and b"public or restricted" in r.data
    conn = get_db()
    assert conn.execute("SELECT fund_name FROM files WHERE id=?", (fid,)).fetchone()[0] == "Fund A"
    conn.close()
    client.post("/admin/logout")
    login(client, "bob@x.com")
    assert client.get(f"/files/{fid}/edit").status_code == 302
    assert client.post(f"/files/{fid}/edit", data=_form(fund_name="Hacked")).status_code == 302


def test_edit_file_collision_needs_confirmation(client, fake_embeddings):
    older = _add_file(period="Q2 2026", name="old.pdf", upload="2024-01-01T10:00:00")
    newer = _add_file(period="Q3 2026", name="new.pdf", upload="2024-06-01T10:00:00")
    login(client, "admin@x.com")
    r = client.post(f"/files/{older}/edit", data=_form(time_period="Q3 2026"))   # now identical to `newer`
    assert r.status_code == 200 and b"match another current file" in r.data
    conn = get_db()
    assert conn.execute("SELECT time_period FROM files WHERE id=?", (older,)).fetchone()[0] == "Q2 2026"
    conn.close()
    r = client.post(f"/files/{older}/edit", data=_form(time_period="Q3 2026", confirm_replace="1"))
    assert r.status_code == 302
    conn = get_db()
    assert conn.execute("SELECT superseded_by FROM files WHERE id=?", (older,)).fetchone()[0] == newer
    assert conn.execute("SELECT superseded_by FROM files WHERE id=?", (newer,)).fetchone()[0] is None
    conn.close()
