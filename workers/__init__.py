"""FSR 异步任务包。

本地/测试直接 ``import workers`` 时，把 ``apps/api`` 加入 ``sys.path``，使 ``from app...``
可解析；容器内 ``apps/api`` 内容已平铺到 ``/app``，该目录不存在，不会改动路径。
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_API_DIR = _REPO_ROOT / "apps" / "api"
if _API_DIR.is_dir() and str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))
