"""
security.py — Small framework-free security helpers (easy to unit test)
"""

from urllib.parse import urlparse


def safe_redirect_target(target: str, default: str) -> str:
    """
    Return `target` only if it is a same-site relative path; otherwise `default`.
    Blocks open redirects such as '//evil.com', '/\\evil.com' and 'https://evil.com'.
    """
    if not target or not target.startswith("/"):
        return default
    if target.startswith("//") or target.startswith("/\\"):
        return default
    parts = urlparse(target)
    if parts.scheme or parts.netloc:
        return default
    return target


_MAGIC = {
    "pdf":  (b"%PDF",),
    "xlsx": (b"PK\x03\x04",),
    "docx": (b"PK\x03\x04",),
    "pptx": (b"PK\x03\x04",),
    "xls":  (b"\xd0\xcf\x11\xe0",),
}


def content_matches_extension(filename: str, head: bytes) -> bool:
    """
    Cheap content sniffing: the first bytes must fit the claimed file type.
    CSV has no signature, so it only has to be free of NUL bytes.
    """
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "csv":
        return b"\x00" not in head
    sigs = _MAGIC.get(ext)
    return bool(sigs) and any(head.startswith(s) for s in sigs)
