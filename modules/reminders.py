"""予定から「いつ・何を知らせるか」を決める。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta

from modules.calendar_source import JST, Event

EVENING = time(20, 0)  # 7日前・3日前・前日の通知
MORNING = time(8, 0)   # 当日の通知
START_LIMIT = timedelta(hours=6)  # 開始の通知は、これより遅れたら送らない
DATE_MARKS = {"発売": "発売", "ライブ": "開催"}
PERIOD_MARKS = {"チケット": "締切", "イベント": "終了", "ガチャ": "終了"}


@dataclass(frozen=True)
class Reminder:
    event: Event
    kind: str  # day：その日の予定 / start：開始 / end：締切・終了
    anchor: datetime
    due: datetime
    expires: datetime

    @property
    def key(self) -> str:
        return "|".join((self.event.uid, self.kind, self.anchor.isoformat(), self.due.isoformat()))


def mark_of(title: str) -> str:
    # NFKC で、全角の［］は半角の [] に、半角カナは全角カナにそろう
    match = re.match(r"\s*(?:【([^】]+)】|\[([^\]]+)\])", unicodedata.normalize("NFKC", title))
    return (match.group(1) or match.group(2)).strip() if match else ""


def _at(anchor: datetime, days_before: int, clock: time) -> datetime:
    return datetime.combine(anchor.date() - timedelta(days=days_before), clock, JST)


def deadline_of(event: Event) -> datetime:
    return event.end - timedelta(minutes=1) if event.all_day else event.end


def plan(event: Event) -> list[Reminder]:
    mark = mark_of(event.title)
    items: list[tuple[str, datetime, datetime, datetime]] = []
    if mark in PERIOD_MARKS:
        end = deadline_of(event)
        begin = _at(event.start, 0, MORNING) if event.all_day else event.start
        days = (3, 1) if mark == "チケット" else (1,)
        dues = [_at(end, d, EVENING) for d in days] + [end - timedelta(hours=3)]
        if event.end > event.start:
            items.append(("start", event.start, begin, min(begin + START_LIMIT, end)))
            dues = [due for due in dues if due > begin]
        items += [("end", end, due, end) for due in dues]
    else:
        start = event.start
        limit = start + timedelta(days=1) if event.all_day else start
        dues = [_at(start, 1, EVENING), _at(start, 0, MORNING)]
        if mark in DATE_MARKS:
            dues.insert(0, _at(start, 7, EVENING))
        items = [("day", start, due, limit) for due in dues]

    items.sort(key=lambda item: item[2])
    result = [Reminder(event, *item) for item in items]
    # 次の通知の時刻が来たら、古い通知は送らない
    for i in range(len(result) - 1):
        result[i] = replace(result[i], expires=min(result[i].expires, result[i + 1].due))
    return [r for r in result if r.due < r.expires]


def due_now(events: list[Event], now: datetime) -> list[Reminder]:
    found = [r for e in events for r in plan(e) if r.due <= now < r.expires]
    return sorted(found, key=lambda r: (r.anchor, r.event.title))


def initial_now(events: list[Event], now: datetime) -> list[Reminder]:
    """初回用：今送る通知に、すでに始まっている（まだ終わっていない）予定を加える。"""
    found = due_now(events, now)
    covered = {r.event for r in found}
    for event in events:
        if event in covered or deadline_of(event) <= now:
            continue
        found += [r for r in plan(event) if r.kind == "start" and r.due <= now]
    return sorted(found, key=lambda r: (r.anchor, r.event.title))


def format_time(value: datetime, all_day: bool) -> str:
    text = f"{value.month}/{value.day}({'月火水木金土日'[value.weekday()]})"
    return text if all_day else f"{text} {value:%H:%M}"


def compose(reminder: Reminder, now: datetime) -> str:
    event, anchor = reminder.event, reminder.anchor
    mark = mark_of(event.title)
    days = (anchor.date() - now.date()).days
    end_word = PERIOD_MARKS.get(mark, "終了")
    when = format_time(anchor, event.all_day)

    if reminder.kind == "start":
        icon = "🎫" if mark == "チケット" else "🎮"
        if now >= reminder.due + START_LIMIT:
            lead = "受付中です。" if mark == "チケット" else "開催中です。"
        else:
            lead = "受付が始まりました。" if mark == "チケット" else "始まりました。"
        detail = f"{end_word}：{format_time(deadline_of(event), event.all_day)}"
    elif reminder.kind == "end":
        icon = "⏰"
        left = anchor - now
        if event.all_day and days == 0:
            lead = "今日までです。"
        elif not event.all_day and left <= timedelta(hours=4):
            hours = round(left.total_seconds() / 3600)
            lead = f"{end_word}まであと約{hours}時間です。" if left >= timedelta(hours=1) \
                else f"まもなく{end_word}です。"
        else:
            lead = {0: f"今日{end_word}です。", 1: f"明日{end_word}です。"}.get(
                days, f"{end_word}まであと{days}日です。")
        detail = f"{end_word}：{when}"
    else:
        icon = {"発売": "💿", "ライブ": "🎤"}.get(mark, "📅")
        word = DATE_MARKS.get(mark, "")
        lead = {0: f"今日{word}です。", 1: f"明日{word}です。"}.get(
            days, f"{word}まであと{days}日です。" if word else f"あと{days}日です。")
        detail = f"日時：{when}"
    return "\n".join(line for line in (f"{icon} {event.title}", lead, detail, event.url) if line)
