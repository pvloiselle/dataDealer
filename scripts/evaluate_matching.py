"""
evaluate_matching.py — Measure how well file matching + routing performs
─────────────────────────────────────────────────────────────────────────
Runs labeled sample requests through the REAL search and routing code against
your current database (read-only: nothing is sent), and reports how often the
decision was right at the current thresholds.

Usage:
    python scripts/evaluate_matching.py scripts/matching_cases.example.json

Each case in the JSON file:
    {
      "name": "Q3 returns for Growth LP",
      "sender": "alice@consultant.com",
      "parsed": { ...same fields the AI parser produces... },
      "expect_file": "growth_q3.pdf",     // filename that SHOULD match, or null
      "expect_action": "auto_send"        // or "forward"
    }

The key number is "wrong auto-sends": cases where the system would have sent
a file when a human should have decided. That number must be zero.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from modules import ai_parser, file_manager, routing


def main(path: str) -> int:
    with open(path) as f:
        cases = json.load(f)

    wrong_sends = wrong_files = wrong_actions = 0
    for case in cases:
        parsed = case["parsed"]
        match, score = file_manager.search_files(ai_parser.build_search_query(parsed), parsed)
        decision = routing.decide_route(case["sender"], parsed, match, score)
        # Evaluate as if the mode were "on", so we measure the rules, not the switch
        would = "auto_send" if decision["would_auto_send"] else "forward"

        got_file = match["filename"] if match else None
        file_ok = got_file == case.get("expect_file")
        action_ok = would == case["expect_action"]
        wrong_files += not file_ok
        wrong_actions += not action_ok
        if would == "auto_send" and case["expect_action"] == "forward":
            wrong_sends += 1
        flag = "OK " if (file_ok and action_ok) else "BAD"
        print(f"[{flag}] {case['name']}: file={got_file} score={score:.2f} "
              f"action={would} (expected {case.get('expect_file')} / {case['expect_action']})")

    n = len(cases)
    print(f"\n{n} cases | thresholds: similarity={config.SIMILARITY_THRESHOLD}, "
          f"auto-send={config.HIGH_CONFIDENCE_THRESHOLD}")
    print(f"Wrong file: {wrong_files}   Wrong action: {wrong_actions}   "
          f"WRONG AUTO-SENDS: {wrong_sends}")
    return 1 if wrong_sends else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
