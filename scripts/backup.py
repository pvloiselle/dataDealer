"""
backup.py — Consistent backup of the database and uploaded files
─────────────────────────────────────────────────────────────────
Usage:  python scripts/backup.py [destination_folder]     (default: backups/)

Uses SQLite's online backup API, so it is safe to run while the app is running.
Schedule it nightly (cron, or a Railway cron service) and copy the result off
the machine. Gmail credentials are deliberately NOT included.
"""

import datetime
import os
import sqlite3
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config


def main(dest_dir: str) -> str:
    os.makedirs(dest_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    db_copy = os.path.join(dest_dir, f"datadealer_{stamp}.db")

    src = sqlite3.connect(config.DATABASE_PATH)
    dst = sqlite3.connect(db_copy)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()

    archive = os.path.join(dest_dir, f"datadealer_backup_{stamp}.tar.gz")
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(db_copy, arcname="datadealer.db")
        if os.path.isdir(config.UPLOAD_FOLDER):
            tar.add(config.UPLOAD_FOLDER, arcname="uploads")
    os.remove(db_copy)
    print(f"Backup written to {archive}")
    return archive


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "backups")
