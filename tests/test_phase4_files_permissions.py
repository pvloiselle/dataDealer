import datetime
import pytest
from modules import permissions, file_manager
from modules.database import get_db


def test_expired_permission_does_not_approve():
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    permissions.add_permission("a@x.com", "Acme", "Growth", "", "", "admin@x.com", expires_at=yesterday)
    assert not permissions.is_approved("a@x.com", "Growth", "Acme")
    permissions.add_permission("b@x.com", "Acme", "Growth", "", "", "admin@x.com", expires_at=tomorrow)
    assert permissions.is_approved("b@x.com", "Growth", "Acme")


def test_csv_import_adds_valid_rows_and_reports_bad_ones():
    text = ("email,firm,fund,vehicle,share_class,expires_at\n"
            "a@x.com,Acme,Growth,LP,Class I,2099-01-01\n"
            "@big.com,Acme,Value,,,\n"
            ",Acme,Growth,,,\n"
            "notanemail,Acme,Growth,,,\n"
            "c@x.com,Acme,Growth,,,31/12/2099\n")
    added, errors = permissions.import_permissions_csv(text, "admin@x.com")
    assert added == 2
    assert len(errors) == 3
    assert permissions.is_approved("anyone@big.com", "Value", "Acme")


def _insert(conn, fid, fname, period, superseded=None):
    conn.execute(
        "INSERT INTO files (id,filename,file_path,firm_name,asset_class,region,fund_name,vehicle,"
        "share_class,data_type,time_period,upload_date,embedding,embedding_model,superseded_by) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (fid, fname, "/x/" + fname, "Acme", "Eq", "US", "Growth", "LP", "I", "returns", period,
         "2024-01-01", "[1.0,0.0]", file_manager.config.EMBEDDING_MODEL, superseded))


def test_search_candidates_ranked_and_thresholded(monkeypatch):
    monkeypatch.setattr(file_manager, "generate_embedding", lambda t: [1.0, 0.0])
    conn = get_db()
    _insert(conn, 1, "a.pdf", "Q1")
    conn.execute("INSERT INTO files (id,filename,file_path,firm_name,asset_class,region,fund_name,"
                 "data_type,upload_date,embedding,embedding_model) VALUES (2,'far.pdf','/x','A','E','U',"
                 "'G','r','2024-01-01','[0.0,1.0]',?)", (file_manager.config.EMBEDDING_MODEL,))
    conn.commit(); conn.close()
    cands = file_manager.search_candidates("q", 3)
    assert [c["filename"] for c in cands] == ["a.pdf"]          # orthogonal file is below threshold


# ── analytics + log ──────────────────────────────────────────────────────────
from modules import analytics


def _req(conn, sender, subject, status, assigned=None, received="2024-01-01T10:00:00", handled=None, outcome=None):
    conn.execute("INSERT INTO requests (sender_email,subject,received_at,status,assigned_to,handled_at,outcome) "
                 "VALUES (?,?,?,?,?,?,?)", (sender, subject, received, status, assigned, handled, outcome))


def test_log_search_scoping_and_pagination():
    conn = get_db()
    for i in range(7):
        _req(conn, f"s{i}@x.com", f"Q{i} returns", "forwarded", "bob@firm.com")
    _req(conn, "z@x.com", "Fee schedule", "auto_sent", "carol@firm.com")
    conn.commit(); conn.close()
    assert analytics.query_log("admin")["total"] == 8
    assert analytics.query_log("cr_member", "bob@firm.com")["total"] == 7
    assert analytics.query_log("cr_member", "nobody@firm.com")["total"] == 0
    assert analytics.query_log("admin", q="fee")["total"] == 1
    assert analytics.query_log("admin", status="auto_sent")["total"] == 1
    p = analytics.query_log("admin", per_page=3, page=99)
    assert p["pages"] == 3 and p["page"] == 3 and len(p["rows"]) == 2


def test_csv_export_blocks_formula_injection():
    conn = get_db()
    _req(conn, "a@x.com", "=HYPERLINK(\"http://evil\")", "forwarded")
    conn.commit(); conn.close()
    out = analytics.log_to_csv(analytics.query_log("admin")["rows"])
    assert "'=HYPERLINK" in out


def test_stats():
    conn = get_db()
    _req(conn, "a@x.com", "1", "auto_sent", received="2024-01-01T10:00:00", handled="2024-01-01T10:30:00")
    _req(conn, "b@x.com", "2", "reviewed", received="2024-01-01T10:00:00", handled="2024-01-01T12:00:00", outcome="correct")
    _req(conn, "c@x.com", "3", "forwarded", received="2020-01-01T10:00:00")
    _req(conn, "d@x.com", "4", "ignored")
    conn.commit(); conn.close()
    s = analytics.get_stats()
    assert s["total"] == 3                      # ignored mail excluded
    assert s["auto_send_rate"] == 33.3
    assert s["median_resolution_hours"] == 1.2  # median of 0.5h and 2h
    assert s["overdue"] == 1
    assert s["outcomes"] == {"correct": 1}


def test_reupload_of_same_period_supersedes_older_file(tmp_path, monkeypatch):
    import io
    monkeypatch.setattr(file_manager.config, "UPLOAD_FOLDER", str(tmp_path))
    monkeypatch.setattr(file_manager, "generate_embedding", lambda t: [1.0, 0.0])

    class Up:
        def __init__(self, name):
            self.filename = name
            self.stream = io.BytesIO(b"%PDF-1.4 data")
        def save(self, p):
            open(p, "wb").write(b"%PDF-1.4 data")

    args = ("Acme", "Equity", "US", "Growth", "LP", "I", "", "returns", "Q3 2024", "restricted", "")
    first = file_manager.save_file(Up("a.pdf"), *args)
    second = file_manager.save_file(Up("b.pdf"), *args)
    conn = get_db()
    sup = conn.execute("SELECT superseded_by FROM files WHERE id=?", (first["id"],)).fetchone()[0]
    conn.close()
    assert sup == second["id"]


def test_rerank_prefers_exact_period_among_near_ties(monkeypatch):
    """Embeddings can't tell Q2 from Q3; exact details must break the tie."""
    monkeypatch.setattr(file_manager, "generate_embedding", lambda t: [1.0, 0.0])
    conn = get_db()
    for fid, period, vec in ((1, "Q2 2026", "[1.0,0.0]"), (2, "Q3 2026", "[0.99,0.14]")):   # Q2 slightly closer
        conn.execute(
            "INSERT INTO files (id,filename,file_path,firm_name,asset_class,region,fund_name,vehicle,"
            "share_class,data_type,time_period,upload_date,embedding,embedding_model) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fid, f"f{fid}.pdf", "/x", "Acme", "Eq", "US", "Growth", "LP", "I", "monthly_returns",
             period, "2026-01-01", vec, file_manager.config.EMBEDDING_MODEL))
    conn.commit(); conn.close()
    parsed = {"fund_name": "Growth", "firm_name": "Acme", "vehicle": "LP", "share_class": "I",
              "data_type": "monthly_returns", "time_period": "Q3 2026"}
    assert file_manager.search_files("q")[0]["filename"] == "f1.pdf"            # embeddings alone: wrong
    assert file_manager.search_files("q", parsed)[0]["filename"] == "f2.pdf"    # with exact details: right
    assert file_manager.search_candidates("q", 2, parsed)[0]["filename"] == "f2.pdf"
