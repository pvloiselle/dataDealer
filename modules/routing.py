"""
routing.py — The single place that decides auto-send vs. forward
─────────────────────────────────────────────────────────────────
Every path that can send a file to a consultant (new email, reprocess,
clarification reply) must go through decide_route() so the safety rules
cannot drift apart.

Safety rules enforced here:
  1. Permission is checked against the file that WOULD BE SENT (its firm, fund,
     vehicle and share class), not just what the email asked for.
  2. The file must agree with the request on fund, data type, share class and
     time period. Any disagreement blocks auto-send.
  3. A stale file is never auto-sent.
  4. The sender must be verified (when the caller can tell).
  5. The auto-send mode switch (off / shadow / on) has the final say.
     Default is "shadow": everything is forwarded to a human, with a note
     saying what would have been auto-sent.
"""

import re
import config
from modules import permissions
from modules.database import get_setting

AUTO_SEND_MODES = ("off", "shadow", "on")
DEFAULT_AUTO_SEND_MODE = "shadow"


def get_auto_send_mode() -> str:
    mode = get_setting("auto_send_mode", DEFAULT_AUTO_SEND_MODE)
    return mode if mode in AUTO_SEND_MODES else DEFAULT_AUTO_SEND_MODE


def _tokens(value) -> list:
    """Lowercase alphanumeric tokens, order-insensitive ('Q3 2024' == '2024 Q3')."""
    return sorted(re.findall(r"[a-z0-9]+", (value or "").lower().replace("_", " ")))


def _same(a, b) -> bool:
    return _tokens(a) == _tokens(b)


def _fund_compatible(requested, firm, file_fund) -> bool:
    """True if the requested fund and the file's fund are plausibly the same strategy."""
    req, fil = _tokens(requested), _tokens(file_fund)
    firm_tokens = set(_tokens(firm))
    req = [t for t in req if t not in firm_tokens] or req
    fil = [t for t in fil if t not in firm_tokens] or fil
    return set(req) <= set(fil) or set(fil) <= set(req)


def agreement_score(parsed: dict, f: dict) -> int:
    """
    How many structured details of the request the file matches exactly
    (fund, vehicle, share class, data type, time period). Embeddings are poor at
    telling "Q3 2026" from "Q2 2026"; this breaks ties between near-identical files.
    """
    parsed = parsed or {}
    score = 0
    if parsed.get("fund_name") and _fund_compatible(parsed["fund_name"], f.get("firm_name"), f.get("fund_name")):
        score += 1
    for key, fkey in (("vehicle", "vehicle"), ("share_class", "share_class"),
                      ("data_type", "data_type"), ("time_period", "time_period")):
        if parsed.get(key) and _same(parsed[key], f.get(fkey)):
            score += 1
    return score


def check_approval(sender_email: str, matched_file) -> bool:
    """Is this sender allowed to receive THIS file? Public files need no approval."""
    if not matched_file:
        return False
    if matched_file.get("access_level") == "public":
        return True
    return permissions.is_approved(
        sender_email,
        matched_file.get("fund_name"),
        matched_file.get("firm_name"),
        matched_file.get("vehicle"),
        matched_file.get("share_class"),
    )


def find_mismatches(parsed: dict, matched_file: dict) -> list:
    """Plain-English reasons the file does not match what was asked for."""
    issues = []
    parsed = parsed or {}

    req_fund = parsed.get("fund_name")
    if req_fund and not _fund_compatible(req_fund, matched_file.get("firm_name"),
                                         matched_file.get("fund_name")):
        issues.append(f"Fund mismatch: asked for '{req_fund}' but the file is "
                      f"'{matched_file.get('fund_name')}'.")

    req_type = parsed.get("data_type")
    if req_type == "other":
        issues.append("The requested data type could not be identified (classified as 'other').")
    elif req_type and matched_file.get("data_type") and not _same(req_type, matched_file["data_type"]):
        issues.append(f"Data type mismatch: asked for '{req_type}' but the file is "
                      f"'{matched_file['data_type']}'.")

    req_class = parsed.get("share_class")
    if req_class and matched_file.get("share_class") and not _same(req_class, matched_file["share_class"]):
        issues.append(f"Share class mismatch: asked for '{req_class}' but the file is "
                      f"'{matched_file['share_class']}'.")

    req_period = parsed.get("time_period")
    if req_period and not _same(req_period, matched_file.get("time_period")):
        issues.append(f"Time period mismatch: asked for '{req_period}' but the file covers "
                      f"'{matched_file.get('time_period') or 'an unspecified period'}'.")

    from modules.file_manager import is_stale
    if is_stale(matched_file):
        issues.append("The file is past its expected update date and may be out of date.")

    return issues


def decide_route(sender_email: str, parsed: dict, matched_file, score: float,
                 sender_verified: bool = True) -> dict:
    """
    Decide what to do with a request.

    Returns a dict:
      action          "auto_send" or "forward"
      approved        sender may receive the matched file
      blockers        list of reasons auto-send was not allowed (may be empty)
      would_auto_send True if every check passed (even if the mode forces a forward)
      mode            the auto-send mode in effect
    """
    parsed = parsed or {}
    mode = get_auto_send_mode()
    approved = check_approval(sender_email, matched_file)
    blockers = []

    if matched_file is None:
        blockers.append("No file matched this request.")
    else:
        if score < config.HIGH_CONFIDENCE_THRESHOLD:
            blockers.append(f"Match score {score:.2f} is below the "
                            f"{config.HIGH_CONFIDENCE_THRESHOLD} auto-send threshold.")
        blockers.extend(find_mismatches(parsed, matched_file))

    if not approved and matched_file is not None:
        blockers.append("Sender is not approved for this file.")
    if parsed.get("confidence", "low") != "high":
        blockers.append(f"AI parse confidence is '{parsed.get('confidence', 'low')}', not 'high'.")
    if not sender_verified:
        blockers.append("The sender's identity could not be verified.")

    would_auto_send = not blockers
    action = "auto_send" if (would_auto_send and mode == "on") else "forward"
    return {
        "action": action,
        "approved": approved,
        "blockers": blockers,
        "would_auto_send": would_auto_send,
        "mode": mode,
    }


def mode_note(decision: dict) -> str:
    """Text to add to a forward reason explaining the auto-send mode, or ''."""
    if decision["would_auto_send"] and decision["mode"] != "on":
        return (f"[Auto-send mode: {decision['mode']}] This request passed every auto-send "
                f"check and would have been sent automatically. ")
    return ""
