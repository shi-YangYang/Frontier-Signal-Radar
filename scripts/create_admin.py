#!/usr/bin/env python3
"""创建首个管理员（仅当数据库中还没有任何用户时）。

优先读取环境变量 FSR_ADMIN_EMAIL / FSR_ADMIN_PASSWORD / FSR_ADMIN_NAME，也可用参数覆盖。
密码不会打印到任何日志；未提供时在交互终端中安全输入。已有用户时拒绝执行。

用法：
    .venv/bin/python scripts/create_admin.py --email admin@frontier.local
    docker compose --env-file infra/.env -f infra/docker-compose.yml exec api python scripts/create_admin.py --email admin@frontier.local
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for candidate in (ROOT / "apps" / "api", ROOT):
    if (candidate / "app").is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

MIN_PASSWORD_LENGTH = 8


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="创建 FSR 首个管理员（已有用户时拒绝）。")
    parser.add_argument("--email", default=os.environ.get("FSR_ADMIN_EMAIL") or "admin@frontier.local", help="管理员邮箱")
    parser.add_argument("--name", default=os.environ.get("FSR_ADMIN_NAME") or "系统管理员", help="显示名")
    parser.add_argument(
        "--password",
        default=None,
        help="初始密码；不推荐（会进入 shell 历史）。优先使用环境变量 FSR_ADMIN_PASSWORD 或交互输入",
    )
    return parser.parse_args()


def _resolve_password(cli_password: str | None) -> str | None:
    candidate = cli_password if cli_password is not None else os.environ.get("FSR_ADMIN_PASSWORD")
    if candidate:
        return candidate
    if not sys.stdin.isatty():
        return None
    first = getpass.getpass("管理员初始密码（不回显）: ")
    second = getpass.getpass("再次输入密码: ")
    if first != second:
        print("两次输入的密码不一致。", file=sys.stderr)
        return None
    return first


def main() -> int:
    args = _parse_args()
    email = (args.email or "").strip().lower()
    display_name = (args.name or "系统管理员").strip()[:120] or "系统管理员"
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        print("邮箱格式无效。", file=sys.stderr)
        return 2
    password = _resolve_password(args.password)
    if not password:
        print("未提供密码：请设置 FSR_ADMIN_PASSWORD、使用 --password，或在交互终端中输入。", file=sys.stderr)
        return 2
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"密码长度至少 {MIN_PASSWORD_LENGTH} 位。", file=sys.stderr)
        return 2

    try:
        from sqlalchemy import func, select
        from sqlalchemy.exc import OperationalError
        from app.db import SessionLocal, new_id
        from app.models import Membership, User
        from app.security import hash_password
        from app.seed import ensure_default_company
    except Exception as exc:
        print(f"无法加载后端模块：{type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return 3

    db = SessionLocal()
    try:
        try:
            existing = db.scalar(select(func.count(User.id))) or 0
        except OperationalError:
            print("数据库尚未初始化，请先执行迁移：alembic -c apps/api/alembic.ini upgrade head", file=sys.stderr)
            return 3
        if existing > 0:
            print(f"拒绝执行：数据库中已存在 {existing} 个用户，不能再次创建“首个管理员”。", file=sys.stderr)
            print("如需新增管理员，请由现有管理员在管理后台授权。", file=sys.stderr)
            return 1
        company = ensure_default_company(db)
        user_id = "usr_admin" if email == "admin@frontier.local" else new_id("usr")
        user = User(
            id=user_id,
            email=email,
            display_name=display_name,
            password_hash=hash_password(password),
            status="active",
            roles=["admin"],
            policy_version=1,
        )
        db.add(user)
        db.flush()
        # 与种子逻辑一致：管理员在默认组织有基础成员身份；受限内容仍需显式授权。
        db.add(Membership(user_id=user.id, scope_id=company.id, role="employee", is_responsible=True))
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"创建管理员失败：{type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return 1
    finally:
        db.close()

    from app.config import get_settings

    if get_settings().auto_import_catalog:
        try:
            from app.services.source_catalog import ensure_default_catalog

            catalog_result = ensure_default_catalog()
            if catalog_result:
                print(
                    f"来源目录已初始化：新增 {catalog_result.get('imported', 0)} 个，"
                    f"恢复 {catalog_result.get('reactivated', 0)} 个，共 {catalog_result.get('skipped', 0)} 个已有。"
                )
        except Exception as exc:
            print(f"警告：来源目录初始化失败（可在登录后手动导入）：{type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)

    # 仅输出非敏感信息；绝不打印密码或哈希。
    print(f"已创建首个管理员：{email}（id={user_id}，scope={company.id}）。请登录后尽快修改密码。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
