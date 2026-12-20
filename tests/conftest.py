import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from modules import database


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """Every test gets its own empty database."""
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "CONSULTANT_EMAIL", "consultant@example.com")
    database.init_db()
    yield


def make_file(**overrides):
    f = {
        "id": 1, "filename": "growth_q3.pdf", "file_path": "/tmp/growth_q3.pdf",
        "firm_name": "Acme", "fund_name": "Large Cap Growth", "vehicle": "LP",
        "share_class": "Class I", "data_type": "monthly_returns",
        "time_period": "Q3 2024", "access_level": "restricted",
        "upload_date": "2024-10-01T00:00:00", "next_update_date": None,
    }
    f.update(overrides)
    return f


def make_parsed(**overrides):
    p = {
        "firm_name": "Acme", "fund_name": "Large Cap Growth", "vehicle": "LP",
        "share_class": "Class I", "data_type": "monthly_returns",
        "time_period": "Q3 2024", "confidence": "high", "summary": "Q3 returns",
    }
    p.update(overrides)
    return p
