import pytest
from modules import permissions, routing
from modules.database import set_setting
from tests.conftest import make_file, make_parsed

SENDER = "alice@consultant.com"


@pytest.fixture
def approved_alice():
    permissions.add_permission(SENDER, "Acme", "Large Cap Growth", "LP", "Class I", "admin@x.com")


def route(parsed=None, file=None, score=0.9, **kw):
    return routing.decide_route(SENDER, parsed or make_parsed(),
                                file if file is not None else make_file(), score, **kw)


def test_default_mode_is_shadow_and_never_auto_sends(approved_alice):
    d = route()
    assert d["mode"] == "shadow"
    assert d["would_auto_send"] is True
    assert d["action"] == "forward"
    assert "would have been sent automatically" in routing.mode_note(d)


def test_on_mode_auto_sends_when_everything_passes(approved_alice):
    set_setting("auto_send_mode", "on")
    assert route()["action"] == "auto_send"


def test_off_mode_always_forwards(approved_alice):
    set_setting("auto_send_mode", "off")
    assert route()["action"] == "forward"


def test_invalid_mode_value_falls_back_to_shadow(approved_alice):
    set_setting("auto_send_mode", "banana")
    assert routing.get_auto_send_mode() == "shadow"


def test_permission_is_checked_against_the_matched_file_not_the_request(approved_alice):
    """Alice is approved for Large Cap Growth but the matched file is another fund."""
    set_setting("auto_send_mode", "on")
    other = make_file(fund_name="Small Cap Value")
    d = route(parsed=make_parsed(), file=other)
    assert d["approved"] is False
    assert d["action"] == "forward"


def test_unapproved_sender_forwards():
    set_setting("auto_send_mode", "on")
    d = route()
    assert d["approved"] is False and d["action"] == "forward"


def test_public_file_needs_no_permission():
    set_setting("auto_send_mode", "on")
    assert route(file=make_file(access_level="public"))["action"] == "auto_send"


@pytest.mark.parametrize("file_over,parsed_over", [
    ({"time_period": "Q4 2024"}, {}),                  # wrong period
    ({"data_type": "fee_schedule"}, {}),               # wrong data type
    ({"share_class": "Class A"}, {}),                  # wrong share class
    ({"fund_name": "Small Cap Value"}, {}),            # wrong fund
    ({}, {"data_type": "other"}),                      # unidentifiable data type
    ({}, {"confidence": "medium"}),                    # low parse confidence
    ({"next_update_date": "2020-01-01"}, {}),          # stale file
])
def test_mismatches_block_auto_send(approved_alice, file_over, parsed_over):
    set_setting("auto_send_mode", "on")
    d = route(parsed=make_parsed(**parsed_over), file=make_file(**file_over))
    assert d["action"] == "forward"
    assert d["blockers"]


def test_period_matching_ignores_word_order_and_case(approved_alice):
    set_setting("auto_send_mode", "on")
    d = route(parsed=make_parsed(time_period="2024 q3"))
    assert d["action"] == "auto_send"


def test_low_score_blocks(approved_alice):
    set_setting("auto_send_mode", "on")
    assert route(score=0.70)["action"] == "forward"


def test_unverified_sender_blocks(approved_alice):
    set_setting("auto_send_mode", "on")
    assert route(sender_verified=False)["action"] == "forward"


def test_no_file_forwards():
    d = routing.decide_route(SENDER, make_parsed(), None, 0.0)
    assert d["action"] == "forward" and d["approved"] is False
