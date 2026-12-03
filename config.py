"""設定を .env から読み込む。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ACCOUNTS = {"account1": "アカウント1", "account2": "アカウント2"}


@dataclass(frozen=True)
class Account:
    name: str
    label: str
    ical_url: str = field(repr=False)
    token: str = field(repr=False)


@dataclass(frozen=True)
class Settings:
    host: str
    enable_posting: bool
    visibility: str
    local_only: bool
    accounts: tuple[Account, ...]


def _get(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


def _bool(name: str, default: str) -> bool:
    value = _get(name, default).lower()
    if value not in {"true", "false"}:
        raise ValueError(f"{name} は true か false にしてください")
    return value == "true"


def load_settings() -> Settings:
    load_dotenv(BASE_DIR / ".env", override=False)
    host = _get("MISSKEY_HOST").lower()
    if "/" in host:
        raise ValueError("MISSKEY_HOST はドメインだけを書いてください")
    visibility = _get("POST_VISIBILITY", "public")
    if visibility not in {"public", "home", "followers"}:
        raise ValueError("POST_VISIBILITY は public / home / followers のどれかにしてください")

    accounts = []
    for name, label in ACCOUNTS.items():
        prefix = name.upper()
        url = _get(f"{prefix}_ICAL_URL")
        if url:
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.hostname != "calendar.google.com":
                raise ValueError(f"{prefix}_ICAL_URL が Google カレンダーの URL ではありません")
        accounts.append(Account(name, label, url, _get(f"{prefix}_TOKEN")))
    # 貼り間違えで、別のアカウントに投稿してしまうのを防ぐ
    for what in ("ical_url", "token"):
        values = [getattr(a, what) for a in accounts if getattr(a, what)]
        if len(values) != len(set(values)):
            raise ValueError("アカウント1と2に同じ URL またはトークンが書かれています")
    return Settings(host, _bool("ENABLE_POSTING", "false"), visibility,
                    _bool("POST_LOCAL_ONLY", "true"), tuple(accounts))
