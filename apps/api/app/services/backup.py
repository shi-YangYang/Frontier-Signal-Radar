"""Non-destructive verification of local backup manifest artifacts.

Backups are logical JSON manifests (schema metadata and table counts, no business
rows). Verification reads the artifact under the managed ``<storage_dir>/backups``
directory, checks size/SHA-256/JSON/schema/backupId, and never restores or modifies
production data.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

from ..config import get_settings


def backup_root(storage_dir: Optional[str] = None) -> Path:
    return (Path(storage_dir or get_settings().storage_dir) / "backups").resolve()


def backup_file_path(filename: str, storage_dir: Optional[str] = None) -> Optional[Path]:
    """Resolve a backup filename strictly inside the managed backups directory."""
    raw = str(filename or "")
    if not raw or raw != Path(raw).name or raw in (".", ".."):
        return None
    root = backup_root(storage_dir)
    candidate = (root / raw).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def verify_backup_artifact(backup: Any, storage_dir: Optional[str] = None) -> Dict[str, Any]:
    manifest = dict(getattr(backup, "manifest", None) or {})
    checks: list[dict] = []

    def add(item: str, passed: bool, note: Optional[str] = None) -> None:
        entry: dict = {"item": item, "passed": bool(passed)}
        if note:
            entry["note"] = note
        checks.append(entry)

    checksum = str(getattr(backup, "checksum", "") or "")
    add("校验和已记录", bool(checksum))
    tables = manifest.get("tables")
    add(
        "清单包含 schema 版本与表计数",
        bool(manifest.get("schemaVersion") and isinstance(tables, dict) and tables),
    )

    filename = str(getattr(backup, "filename", "") or "")
    path = backup_file_path(filename, storage_dir)
    add("备份文件位于受管目录", path is not None)
    exists = bool(path is not None and path.is_file())
    add("备份文件存在", exists)

    expected_size = int(getattr(backup, "size_bytes", 0) or 0)
    actual_size: Optional[int] = None
    if exists and path is not None:
        try:
            raw = path.read_bytes()
            actual_size = len(raw)
            checksum_ok = (
                checksum.startswith("sha256:")
                and hashlib.sha256(raw).hexdigest() == checksum[len("sha256:"):]
            )
            add(
                "文件大小与记录一致",
                actual_size == expected_size,
                f"recorded={expected_size}, actual={actual_size}",
            )
            add("文件 SHA-256 与记录一致", checksum_ok)
            parsed: Any = None
            json_ok = False
            try:
                parsed = json.loads(raw.decode("utf-8"))
                json_ok = isinstance(parsed, dict)
            except (UnicodeDecodeError, ValueError):
                json_ok = False
            add("备份清单 JSON 可解析", json_ok)
            schema_ok = bool(json_ok and parsed.get("schemaVersion") == manifest.get("schemaVersion"))
            add("文件内 schema 版本与记录一致", schema_ok)
            id_ok = bool(json_ok and parsed.get("backupId") == getattr(backup, "id", None))
            add("文件内 backupId 与记录一致", id_ok)
        except OSError:
            add("文件大小与记录一致", False, "备份文件读取失败")
            add("文件 SHA-256 与记录一致", False, "备份文件读取失败")
            add("备份清单 JSON 可解析", False)
            add("文件内 schema 版本与记录一致", False)
            add("文件内 backupId 与记录一致", False)
    else:
        add("文件大小与记录一致", False, "备份文件不存在")
        add("文件 SHA-256 与记录一致", False, "备份文件不存在")
        add("备份清单 JSON 可解析", False)
        add("文件内 schema 版本与记录一致", False)
        add("文件内 backupId 与记录一致", False)

    return {
        "ok": all(item["passed"] for item in checks),
        "checks": checks,
        "filename": filename,
        "sizeBytes": actual_size,
        "filePresent": exists,
        "storageManaged": path is not None,
    }
