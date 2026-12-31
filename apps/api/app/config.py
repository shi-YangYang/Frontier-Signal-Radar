from __future__ import annotations

import os
from functools import lru_cache
from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. External integrations are optional and degrade explicitly."""

    model_config = SettingsConfigDict(env_prefix="FSR_", env_file=".env", extra="ignore")

    app_name: str = "Frontier Signal Radar"
    env: str = "development"
    api_prefix: str = "/api/v1"
    database_url: str = "sqlite:///./data/fsr.sqlite3"
    redis_url: Optional[str] = None
    demo_data: bool = False
    auto_create: bool = False
    allow_default_admin: bool = False
    admin_email: str = "admin@frontier.local"
    admin_password: Optional[str] = None
    secret_key: str = "change-me-in-production"
    session_ttl_hours: int = 24
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    storage_dir: str = "./data/files"
    timezone: str = "Asia/Shanghai"
    auth_local_enabled: bool = True
    oidc_enabled: bool = False
    oidc_issuer: Optional[str] = None
    oidc_client_id: Optional[str] = None
    oidc_client_secret: Optional[str] = None
    oidc_scopes: str = "openid profile email"
    oidc_redirect_uri: Optional[str] = None
    oidc_allowed_domains: str = ""
    oidc_auto_provision: bool = True
    oidc_admin_role: str = "fsr-admin"
    oidc_require_email_verified: bool = True
    oidc_http_timeout_seconds: float = 5.0
    oidc_authorization_endpoint: Optional[str] = None
    oidc_token_endpoint: Optional[str] = None
    oidc_jwks_uri: Optional[str] = None
    oidc_userinfo_endpoint: Optional[str] = None
    directory_enabled: bool = False
    ldap_server_url: Optional[str] = None
    ldap_bind_dn: Optional[str] = None
    ldap_bind_password_ref: Optional[str] = None
    ldap_base_dn: Optional[str] = None
    ldap_user_filter: str = "(objectClass=inetOrgPerson)"
    ldap_email_attribute: str = "mail"
    ldap_name_attribute: str = "displayName"
    ldap_subject_attribute: str = "entryDN"
    ldap_scope_mappings: str = "[]"
    ldap_admin_group: Optional[str] = None
    ldap_allowed_domains: str = ""
    ldap_auto_provision: bool = True
    ldap_disable_missing: bool = True
    ldap_max_users: int = 5000
    ldap_timeout_seconds: float = 5.0
    model_provider: Optional[str] = None
    model_base_url: Optional[str] = None
    model_api_key_ref: Optional[str] = None
    model_name: str = "offline-rules"
    model_enabled: bool = False
    model_daily_budget_usd: float = 20.0
    external_delivery_enabled: bool = False
    allowed_outbound_hosts: str = ""
    allow_catalog_hosts: bool = True
    auto_import_catalog: bool = True
    scheduler_enabled: bool = False

    @property
    def cors_origin_list(self) -> List[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

    @property
    def allowed_hosts(self) -> List[str]:
        return [x.strip() for x in self.allowed_outbound_hosts.split(",") if x.strip()]

    @property
    def database_kind(self) -> str:
        return "postgresql" if self.database_url.startswith("postgresql") else "sqlite"


@lru_cache()
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
