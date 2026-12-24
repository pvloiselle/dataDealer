"""
file_manager.py — File upload, storage, and semantic search
─────────────────────────────────────────────────────────────
Handles:
  1. Saving uploaded files to disk in an organized folder structure
  2. Generating text embeddings for each file's metadata (used for search)
  3. Searching for the best-matching file given a text query

Semantic search means we can match "Q3 performance for the flagship strategy"
to a file tagged as "Flagship Fund quarterly returns 2024 Q3" — no exact
keyword match required.
"""

import os
import json
import datetime
import calendar
import numpy as np
from werkzeug.utils import secure_filename

import config
from modules.database import get_db
from modules.security import content_matches_extension


# ── Embedding Model ───────────────────────────────────────────────────────────
# We load the model lazily (only when first needed) to avoid slowing down startup.
# all-MiniLM-L6-v2 is a compact model (~80MB) that works very well for
# semantic similarity of short text descriptions.
_embedding_model = None


def _get_model():
    """Load and cache the sentence-transformers embedding model."""
    global _embedding_model
    if _embedding_model is None:
        from sentence_transformers import SentenceTransformer
        print("[Files] Loading embedding model (first time only — may take 15-20 seconds)...")
        # Default all-mpnet-base-v2 is more accurate than all-MiniLM-L6-v2 at telling
        # similar strategies apart (~400MB, loads once per session). Set via EMBEDDING_MODEL.
        _embedding_model = SentenceTransformer(config.EMBEDDING_MODEL)
        print("[Files] Embedding model loaded.")
    return _embedding_model


def generate_embedding(text: str) -> list[float]:
    """
    Convert a text string into a list of floats (a vector embedding).
    Similar texts will produce similar vectors — this is how semantic search works.
    """
    model = _get_model()
    embedding = model.encode(text)
    return embedding.tolist()  # Convert numpy array → Python list for JSON storage


def cosine_similarity(vec_a: list, vec_b: list) -> float:
    """
    Compute the cosine similarity between two embedding vectors.
    Returns a value between 0.0 (completely different) and 1.0 (identical).
    """
    a = np.array(vec_a)
    b = np.array(vec_b)
    norm_a = np.linalg.norm(a)
    norm_b = np.linalg.norm(b)
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


def build_file_text(firm_name, asset_class, region, fund_name, vehicle, share_class,
                    investment_style, data_type, time_period, description) -> str:
    """
    Build a single descriptive text string from a file's full taxonomy metadata.
    Full hierarchy: Firm → Asset Class → Region → Strategy → Vehicle → Share Class
    Investment style (Active/Passive/Smart Beta) is included so queries mentioning
    'index fund' or 'passive' correctly favour passive-tagged files over active ones.
    """
    parts = []
    if firm_name:
        parts.append(firm_name)
    if asset_class:
        parts.append(asset_class)
    if region:
        parts.append(region)
    if fund_name:
        parts.append(fund_name)
    # Add the combined "Firm Fund" phrase explicitly so that queries like
    # "Vanguard Growth ETF" match a file tagged firm="Vanguard", fund="Growth ETF".
    if firm_name and fund_name:
        parts.append(f"{firm_name} {fund_name}")
    if vehicle:
        parts.append(vehicle)
    if share_class:
        parts.append(share_class)
    if investment_style and investment_style != "Not Applicable":
        parts.append(investment_style)
    if data_type:
        parts.append(data_type.replace("_", " "))
    if time_period:
        parts.append(time_period)
    if description:
        parts.append(description)
    return " ".join(parts)


# ── File Upload ───────────────────────────────────────────────────────────────

def _calculate_next_update_date(upload_date_str: str, update_cadence: str):
    """Calculate the expected next update date based on upload date and cadence."""
    if not update_cadence or update_cadence == "ad-hoc":
        return None
    try:
        upload_date = datetime.datetime.fromisoformat(upload_date_str).date()
        if update_cadence == "monthly":
            month = upload_date.month + 1
            year = upload_date.year
            if month > 12:
                month, year = 1, year + 1
            day = min(upload_date.day, calendar.monthrange(year, month)[1])
            return datetime.date(year, month, day).isoformat()
        elif update_cadence == "quarterly":
            month = upload_date.month + 3
            year = upload_date.year
            while month > 12:
                month -= 12
                year += 1
            day = min(upload_date.day, calendar.monthrange(year, month)[1])
            return datetime.date(year, month, day).isoformat()
        elif update_cadence == "annually":
            try:
                return datetime.date(upload_date.year + 1, upload_date.month, upload_date.day).isoformat()
            except ValueError:
                return datetime.date(upload_date.year + 1, upload_date.month, 28).isoformat()
    except Exception:
        return None


def is_stale(file: dict) -> bool:
    """Return True if the file is past its expected update date + grace period."""
    next_update = file.get("next_update_date")
    if not next_update:
        return False
    try:
        import datetime as dt
        grace = dt.timedelta(days=config.FRESHNESS_GRACE_PERIOD_DAYS)
        return dt.date.today() > dt.date.fromisoformat(next_update) + grace
    except Exception:
        return False


def get_stale_files() -> list:
    """Return all files that are past their expected update date + grace period."""
    import datetime as dt
    grace = dt.timedelta(days=config.FRESHNESS_GRACE_PERIOD_DAYS)
    cutoff = (dt.date.today() - grace).isoformat()
    conn = get_db()
    rows = conn.execute(
        """SELECT id, filename, firm_name, asset_class, region, fund_name,
                  update_cadence, next_update_date, upload_date
           FROM files
           WHERE update_cadence IS NOT NULL
             AND update_cadence != ''
             AND update_cadence != 'ad-hoc'
             AND next_update_date IS NOT NULL
             AND next_update_date <= ?
             AND superseded_by IS NULL
           ORDER BY next_update_date ASC""",
        (cutoff,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def allowed_file(filename: str) -> bool:
    """Check that a file has an allowed extension."""
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in config.ALLOWED_EXTENSIONS
    )


def save_file(file, firm_name: str, asset_class: str, region: str, fund_name: str,
              vehicle: str, share_class: str, investment_style: str, data_type: str,
              time_period: str, access_level: str, description: str,
              update_cadence: str = "", supersede_file_id: int = None) -> dict | None:
    """
    Save an uploaded file to disk and store its metadata + embedding in the database.

    Files are organized on disk following the full taxonomy:
        uploads / Asset Class / Region / Strategy / filename

    Args:
        file:         The file object from Flask's request.files
        asset_class:  e.g. "Equity", "Fixed Income"
        region:       e.g. "US", "Global", "Emerging Markets"
        fund_name:    The strategy name, e.g. "Large Cap Growth"
        vehicle:      Legal/structural wrapper, e.g. "Mutual Fund", "LP", "CIT", "ETF"
        share_class:  Share class within the vehicle, e.g. "Class I", "Class A"
        data_type:    e.g. "monthly_returns"
        time_period:  e.g. "Q3 2024"
        description:  Free-text description to improve search accuracy
    """
    if not file or file.filename == "":
        return None

    if not allowed_file(file.filename):
        raise ValueError(f"File type not allowed. Allowed types: {config.ALLOWED_EXTENSIONS}")

    filename = secure_filename(file.filename)

    def safe_name(s):
        return "".join(c for c in s if c.isalnum() or c in (" ", "-", "_")).strip()

    # Organize files on disk: uploads/Firm/AssetClass/Region/Strategy/
    folder = os.path.join(
        config.UPLOAD_FOLDER,
        safe_name(firm_name),
        safe_name(asset_class),
        safe_name(region),
        safe_name(fund_name),
    )
    os.makedirs(folder, exist_ok=True)

    file_path = os.path.join(folder, filename)
    if os.path.exists(file_path):
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        name, ext = os.path.splitext(filename)
        filename = f"{name}_{timestamp}{ext}"
        file_path = os.path.join(folder, filename)

    head = file.stream.read(16)
    file.stream.seek(0)
    if not content_matches_extension(file.filename, head):
        raise ValueError("The file's contents do not match its extension.")

    file.save(file_path)
    print(f"[Files] Saved file to: {file_path}")

    file_text = build_file_text(firm_name, asset_class, region, fund_name, vehicle, share_class, investment_style, data_type, time_period, description)
    embedding = generate_embedding(file_text)

    upload_date_str = datetime.datetime.now().isoformat()
    next_update_date = _calculate_next_update_date(upload_date_str, update_cadence)

    conn = get_db()
    cursor = conn.execute(
        """
        INSERT INTO files (filename, file_path, firm_name, asset_class, region, fund_name,
                           vehicle, share_class, investment_style, data_type, time_period,
                           access_level, upload_date, description, embedding,
                           update_cadence, next_update_date, embedding_model)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            filename,
            file_path,
            firm_name,
            asset_class,
            region,
            fund_name,
            vehicle or "",
            share_class or "",
            investment_style or "Not Applicable",
            data_type,
            time_period or "",
            access_level or "restricted",
            upload_date_str,
            description or "",
            json.dumps(embedding),
            update_cadence or "",
            next_update_date,
            config.EMBEDDING_MODEL,
        ),
    )
    # Register the strategy — INSERT OR IGNORE keeps a permanent record even if the
    # file is later deleted. This is what populates the Strategy Browser.
    conn.execute(
        """
        INSERT OR IGNORE INTO strategies
            (firm_name, investment_style, asset_class, region, fund_name, vehicle, share_class, created_date)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            firm_name,
            investment_style or "Not Applicable",
            asset_class,
            region,
            fund_name,
            vehicle or "",
            share_class or "",
            datetime.datetime.now().isoformat(),
        ),
    )

    conn.commit()
    file_id = cursor.lastrowid

    if not supersede_file_id:
        # Same strategy, vehicle, share class, data type and period = a corrected re-upload
        twin = conn.execute(
            """SELECT id FROM files WHERE id != ? AND superseded_by IS NULL
               AND LOWER(firm_name)=LOWER(?) AND LOWER(fund_name)=LOWER(?)
               AND LOWER(COALESCE(vehicle,''))=LOWER(?) AND LOWER(COALESCE(share_class,''))=LOWER(?)
               AND LOWER(data_type)=LOWER(?) AND LOWER(COALESCE(time_period,''))=LOWER(?)
               ORDER BY id DESC LIMIT 1""",
            (file_id, firm_name, fund_name, vehicle or "", share_class or "",
             data_type, time_period or ""),
        ).fetchone()
        if twin:
            supersede_file_id = twin["id"]

    if supersede_file_id:
        conn.execute(
            "UPDATE files SET superseded_by = ? WHERE id = ?",
            (file_id, supersede_file_id)
        )
        conn.commit()
        print(f"[Files] File {supersede_file_id} superseded by new file {file_id}.")

    conn.close()

    print(f"[Files] Saved file metadata to database. File ID: {file_id}")
    return {"id": file_id, "filename": filename, "file_path": file_path}


# ── Editing a saved file's classification ─────────────────────────────────────

EDITABLE_FIELDS = ("firm_name", "asset_class", "region", "fund_name", "vehicle", "share_class",
                   "investment_style", "data_type", "time_period", "access_level",
                   "description", "update_cadence")
_REQUIRED_LABELS = {"firm_name": "Firm name", "asset_class": "Asset class", "region": "Region",
                    "fund_name": "Strategy / fund name", "data_type": "Data type"}


def get_file(file_id: int):
    """Return one file's row as a dict (without the embedding), or None."""
    conn = get_db()
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d.pop("embedding", None)
    return d


def _twin_of(conn, file_id: int, c: dict):
    """Another current file with the same firm/fund/vehicle/class/type/period, if any."""
    return conn.execute(
        """SELECT id, filename, upload_date FROM files WHERE id != ? AND superseded_by IS NULL
           AND LOWER(firm_name)=LOWER(?) AND LOWER(fund_name)=LOWER(?)
           AND LOWER(COALESCE(vehicle,''))=LOWER(?) AND LOWER(COALESCE(share_class,''))=LOWER(?)
           AND LOWER(data_type)=LOWER(?) AND LOWER(COALESCE(time_period,''))=LOWER(?)
           ORDER BY id DESC LIMIT 1""",
        (file_id, c["firm_name"], c["fund_name"], c["vehicle"], c["share_class"],
         c["data_type"], c["time_period"]),
    ).fetchone()


def update_file_metadata(file_id: int, data: dict, confirm_replace: bool = False) -> dict:
    """
    Change a saved file's classification and rebuild its search embedding.

    Returns one of:
        {"ok": True, "changed": [field, ...], "identity_changed": bool}
        {"error": "message"}
        {"collision": {"id":…, "filename":…}}   (nothing saved; ask the user to confirm)

    If the edit makes this file identical to another current file, nothing is saved
    until confirm_replace is true; then the older upload is marked as replaced.
    """
    c = {k: (data.get(k) or "").strip() for k in EDITABLE_FIELDS}
    c["investment_style"] = c["investment_style"] or "Not Applicable"
    for key, label in _REQUIRED_LABELS.items():
        if not c[key]:
            return {"error": f"{label} is required."}
    if c["access_level"] not in ("public", "restricted"):
        return {"error": "Access level must be public or restricted."}

    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        if not row:
            return {"error": "File not found."}
        old = dict(row)

        twin = _twin_of(conn, file_id, c) if old["superseded_by"] is None else None
        if twin and not confirm_replace:
            return {"collision": {"id": twin["id"], "filename": twin["filename"]}}

        text = build_file_text(c["firm_name"], c["asset_class"], c["region"], c["fund_name"],
                               c["vehicle"], c["share_class"], c["investment_style"],
                               c["data_type"], c["time_period"], c["description"])
        embedding = generate_embedding(text)
        next_update = _calculate_next_update_date(old["upload_date"], c["update_cadence"])

        conn.execute(
            """UPDATE files SET firm_name=?, asset_class=?, region=?, fund_name=?, vehicle=?,
                   share_class=?, investment_style=?, data_type=?, time_period=?, access_level=?,
                   description=?, update_cadence=?, next_update_date=?, embedding=?, embedding_model=?
               WHERE id=?""",
            (c["firm_name"], c["asset_class"], c["region"], c["fund_name"], c["vehicle"],
             c["share_class"], c["investment_style"], c["data_type"], c["time_period"],
             c["access_level"], c["description"], c["update_cadence"], next_update,
             json.dumps(embedding), config.EMBEDDING_MODEL, file_id),
        )

        conn.execute(
            """INSERT OR IGNORE INTO strategies
                   (firm_name, investment_style, asset_class, region, fund_name, vehicle, share_class, created_date)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (c["firm_name"], c["investment_style"], c["asset_class"], c["region"], c["fund_name"],
             c["vehicle"], c["share_class"], datetime.datetime.now().isoformat()),
        )

        # An edit that fixes a mistake should not leave the mistaken strategy behind.
        combo = ("firm_name", "investment_style", "asset_class", "region", "fund_name", "vehicle", "share_class")
        old_key = tuple((old.get(k) or "") for k in combo)
        if old_key != tuple(c[k] for k in combo):
            still_used = conn.execute(
                "SELECT 1 FROM files WHERE firm_name=? AND investment_style=? AND asset_class=? AND region=? "
                "AND fund_name=? AND COALESCE(vehicle,'')=? AND COALESCE(share_class,'')=? LIMIT 1", old_key
            ).fetchone()
            if not still_used:
                conn.execute(
                    "DELETE FROM strategies WHERE firm_name=? AND investment_style=? AND asset_class=? "
                    "AND region=? AND fund_name=? AND vehicle=? AND share_class=?", old_key)

        if twin and confirm_replace:
            older, newer = sorted([(old["upload_date"], file_id), (twin["upload_date"], twin["id"])])
            conn.execute("UPDATE files SET superseded_by=? WHERE id=?", (newer[1], older[1]))

        conn.commit()
    finally:
        conn.close()

    changed = [k for k in EDITABLE_FIELDS if (old.get(k) or "") != c[k]]
    identity = ["firm_name", "fund_name", "vehicle", "share_class", "access_level"]
    print(f"[Files] File {file_id} edited. Changed: {', '.join(changed) or 'nothing'}")
    return {"ok": True, "changed": changed, "identity_changed": any(k in changed for k in identity)}


# ── Semantic Search ───────────────────────────────────────────────────────────

def _score_files(query_text: str) -> list:
    """
    Score every current (non-superseded) file against a text query.

    How it works:
      1. Convert the query to an embedding vector
      2. Load all file embeddings from the database
      3. Compute cosine similarity between the query and each file
      4. Return the best match if its score exceeds the configured threshold

    Args:
        query_text: A plain-English description of what's being requested
                    (e.g. "Flagship Fund LP monthly returns Q3 2024")

    Returns:
        A list of (file_dict, similarity) pairs, best first (empty if there are no files).
    """
    query_embedding = generate_embedding(query_text)

    conn = get_db()
    files = [dict(f) for f in conn.execute("SELECT * FROM files WHERE superseded_by IS NULL").fetchall()]
    # Re-embed anything built with a different (or unknown) model: vectors from
    # different models are not comparable and may not even have the same length.
    for f in files:
        if f.get("embedding_model") != config.EMBEDDING_MODEL:
            text = build_file_text(f["firm_name"], f["asset_class"], f["region"], f["fund_name"],
                                   f["vehicle"], f["share_class"], f["investment_style"],
                                   f["data_type"], f["time_period"], f["description"])
            f["embedding"] = json.dumps(generate_embedding(text))
            f["embedding_model"] = config.EMBEDDING_MODEL
            conn.execute("UPDATE files SET embedding=?, embedding_model=? WHERE id=?",
                         (f["embedding"], f["embedding_model"], f["id"]))
    conn.commit()
    conn.close()

    if not files:
        return []

    scored = []
    for file in files:
        if not file["embedding"]:
            continue  # Skip files without embeddings (shouldn't happen normally)
        scored.append((file, cosine_similarity(query_embedding, json.loads(file["embedding"]))))
    scored.sort(key=lambda fs: fs[1], reverse=True)
    return scored


RERANK_WINDOW = 0.06  # files this close to the top similarity score are tie-broken by exact details


def _rerank(scored: list, parsed: dict | None) -> list:
    """Among near-top candidates, prefer the one that matches the request's exact details."""
    if not scored or not parsed:
        return scored
    from modules import routing
    top = scored[0][1]
    near = [fs for fs in scored if top - fs[1] <= RERANK_WINDOW]
    rest = [fs for fs in scored if top - fs[1] > RERANK_WINDOW]
    near.sort(key=lambda fs: (routing.agreement_score(parsed, fs[0]), fs[1]), reverse=True)
    return near + rest


def search_files(query_text: str, parsed: dict | None = None) -> tuple[dict | None, float]:
    """
    Best match for a query: (file_dict, score), or (None, best_score) below the threshold.
    Pass the parsed request so near-ties are broken by exact period/vehicle/share class.
    """
    scored = _rerank(_score_files(query_text), parsed)
    if not scored:
        print("[Files] No files in database to search.")
        return None, 0.0
    best, best_score = scored[0]
    for f, sc in scored:
        print(f"[Files] '{f['filename']}' similarity score: {sc:.3f}")
    if best_score >= config.SIMILARITY_THRESHOLD:
        print(f"[Files] Best match: '{best['filename']}' (score: {best_score:.3f})")
        return dict(best), best_score
    print(f"[Files] No match above threshold {config.SIMILARITY_THRESHOLD}. "
          f"Best score was: {best_score:.3f}")
    return None, best_score


def search_candidates(query_text: str, n: int = 3, parsed: dict | None = None) -> list:
    """Top-n files above the similarity threshold as [{id, filename, score, ...}] for human review."""
    out = []
    for f, sc in _rerank(_score_files(query_text), parsed)[:n]:
        if sc >= config.SIMILARITY_THRESHOLD:
            out.append({"id": f["id"], "filename": f["filename"], "fund_name": f["fund_name"],
                        "time_period": f["time_period"], "score": round(sc, 3)})
    return out


def get_all_files() -> list:
    """Return all files in the database (for the admin dashboard)."""
    conn = get_db()
    rows = conn.execute(
        "SELECT f.id, f.filename, f.firm_name, f.asset_class, f.region, f.fund_name, "
        "f.vehicle, f.share_class, f.investment_style, f.data_type, f.time_period, "
        "f.access_level, f.upload_date, f.description, f.update_cadence, f.next_update_date, "
        "f.superseded_by, nf.filename as superseded_by_filename "
        "FROM files f "
        "LEFT JOIN files nf ON nf.id = f.superseded_by "
        "ORDER BY f.firm_name, f.asset_class, f.region, f.fund_name, f.upload_date DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_file(file_id: int) -> bool:
    """
    Remove a file from the database and delete it from disk.
    Returns True if successful, False if the file wasn't found.
    """
    conn = get_db()
    row = conn.execute("SELECT file_path FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        conn.close()
        return False

    file_path = row["file_path"]

    # Delete from database first
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    conn.commit()
    conn.close()

    # Delete from disk (only if the file actually exists)
    if os.path.exists(file_path):
        os.remove(file_path)
        print(f"[Files] Deleted file from disk: {file_path}")

    return True
