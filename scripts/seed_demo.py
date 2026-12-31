from __future__ import annotations

import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1] / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.config import reset_settings_cache  # noqa: E402
from app.seed import run_seed  # noqa: E402


if __name__ == "__main__":
    reset_settings_cache()
    result = run_seed()
    from app.config import get_settings
    from app.services.source_catalog import ensure_default_catalog

    catalog = ensure_default_catalog() if get_settings().auto_import_catalog else None
    if catalog:
        result["catalogImported"] = catalog.get("imported", 0)
        result["catalogReactivated"] = catalog.get("reactivated", 0)
    # Never print credentials or password hints; the demo password is documented only as a local fixture.
    safe = {k: v for k, v in result.items() if "password" not in k.lower()}
    print(safe)
