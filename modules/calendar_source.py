"""Google カレンダー（iCal）を読み、予定の一覧にする。"""
from __future__ import annotations

import html
import os
import re
import time as clock
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
import recurring_ical_events
from icalendar import Calendar

from modules.misskey import make_ssl_context

JST = ZoneInfo("Asia/Tokyo")
REST_SECONDS = 3600  # Google に断られたら、この秒数だけ読みに行かない


class CalendarError(Exception):
    """カレンダーを読めなかった。メッセージに URL（秘密）は入れない。"""


class RefusedError(CalendarError):
    """Google に断られた（403・429）。"""


@dataclass(frozen=True)
class Event:
    uid: str
    title: str
    start: datetime
    end: datetime  # 終日の予定は、最終日の翌日 0:00
    all_day: bool
    url: str = ""


def download(url: str, transport: httpx.BaseTransport | None = None) -> bytes:
    try:
        with httpx.Client(timeout=20, verify=make_ssl_context(), transport=transport) as client:
            response = client.get(url)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise CalendarError(f"カレンダーに接続できません（{type(exc).__name__}）") from None
    if response.status_code in (403, 429):
        raise RefusedError(f"Google に断られました（HTTP {response.status_code}）")
    if response.status_code != 200:
        raise CalendarError(f"カレンダーを取得できません（HTTP {response.status_code}）")
    return response.content


def parse(data: bytes) -> Calendar:
    try:
        calendar = Calendar.from_ical(data)
    except Exception as exc:
        raise CalendarError(f"カレンダーの形式が正しくありません（{type(exc).__name__}）") from None
    if getattr(calendar, "name", None) != "VCALENDAR":
        raise CalendarError("カレンダーの形式が正しくありません")
    return calendar


def load(url: str, cache: Path, *, save: bool, warn=lambda message: None) -> Calendar:
    """取得して控えを残す。取得できなければ前回の控えを使う。"""
    rest = cache.with_suffix(".rest")  # 断られた時刻の目印
    try:
        if rest.exists() and 0 <= clock.time() - rest.stat().st_mtime < REST_SECONDS:
            raise CalendarError("Google に断られたので、1時間休んでいます")
        data = download(url)
        calendar = parse(data)
    except CalendarError as exc:
        if save and isinstance(exc, RefusedError):
            rest.parent.mkdir(parents=True, exist_ok=True)
            rest.touch()
        if not cache.exists():
            raise
        warn(f"{exc}。前回の控えを使います")
        return parse(cache.read_bytes())
    if save:
        cache.parent.mkdir(parents=True, exist_ok=True)
        temp = cache.with_suffix(".tmp")
        temp.write_bytes(data)
        os.replace(temp, cache)
    return calendar


def first_url(description: str) -> str:
    match = re.search(r"https?://[^\s<>\"'）」】]+", html.unescape(description))
    if not match:
        return ""
    url = match.group().rstrip(".,。、")
    parts = urlsplit(url)
    if parts.hostname == "www.google.com" and parts.path == "/url":
        url = parse_qs(parts.query).get("q", [url])[0]
    return url


def _to_jst(value: date) -> datetime:
    if not isinstance(value, datetime):
        return datetime.combine(value, time(), JST)
    return value.replace(tzinfo=JST) if value.tzinfo is None else value.astimezone(JST)


def events_between(calendar: Calendar, start: datetime, end: datetime) -> list[Event]:
    result = []
    for item in recurring_ical_events.of(calendar).between(start, end):
        if str(item.get("STATUS", "")).upper() == "CANCELLED":
            continue
        raw = item["DTSTART"].dt
        all_day = not isinstance(raw, datetime)
        begin = _to_jst(raw)
        finish = _to_jst(item["DTEND"].dt) if "DTEND" in item else begin
        if all_day and finish <= begin:
            finish = begin + timedelta(days=1)
        title = " ".join(str(item.get("SUMMARY", "")).split()).replace("@", "＠")
        result.append(Event(str(item.get("UID", "")), title or "（無題）", begin, finish,
                            all_day, first_url(str(item.get("DESCRIPTION", "")))))
    return sorted(result, key=lambda e: (e.start, e.title))
