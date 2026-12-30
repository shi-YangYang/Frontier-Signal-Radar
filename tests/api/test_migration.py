from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "apps" / "api"


def test_alembic_upgrade_head_on_empty_sqlite(tmp_path):
    db_path = tmp_path / "migration-test.sqlite3"
    env = dict(os.environ)
    env["FSR_DATABASE_URL"] = f"sqlite:///{db_path}"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(API_DIR / "alembic.ini"), "upgrade", "head"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"users", "scopes", "events", "evidence", "reports", "report_editions", "deliveries", "audit_logs", "alembic_version"} <= tables
        columns = [row[1] for row in conn.execute("PRAGMA table_info(report_editions)")]
        assert "decision_reason" in columns and "merged_into_edition_id" in columns
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision and revision[0]
    finally:
        conn.close()
    # Re-running upgrade head is a no-op and succeeds.
    again = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(API_DIR / "alembic.ini"), "upgrade", "head"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120,
    )
    assert again.returncode == 0, again.stdout + "\n" + again.stderr
