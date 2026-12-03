"""Googleカレンダー連携bot。

python main.py check               設定とつながりを確認（投稿しない）
python main.py upcoming            これから送る通知の一覧（投稿しない）
python main.py run --dry-run       今送る通知を表示（投稿・記録しない）
python main.py run                 今送る通知を投稿
--sample を付けると、Google カレンダーの代わりに samples/ の予定を使う。
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler

from config import BASE_DIR, Account, Settings, load_settings
from modules.calendar_source import JST, CalendarError, events_between, load, parse
from modules.misskey import MisskeyClient, MisskeyError
from modules.reminders import compose, due_now, initial_now, plan
from modules.store import Store

log = logging.getLogger("reminder")
PAST_DAYS = 10
MAX_POSTS = 5  # 1回・1アカウントの上限。残りは次の回に送る


def get_events(account: Account, now: datetime, days: int, *, sample: bool, save: bool):
    if sample:
        calendar = parse((BASE_DIR / "samples" / f"{account.name}.ics").read_bytes())
    else:
        calendar = load(account.ical_url, BASE_DIR / "cache" / f"{account.name}.ics", save=save,
                        warn=lambda m: log.warning("%s：%s", account.label, m))
    return events_between(calendar, now - timedelta(days=PAST_DAYS), now + timedelta(days=days))


def send(account: Account, reminders, now: datetime, store: Store, client, settings: Settings) -> bool:
    """投稿する。1件でも失敗したら False。"""
    ok, count = True, 0
    for reminder in reminders:
        if count >= MAX_POSTS:
            log.info("%s：上限に達したので、残りは次の回に送ります", account.label)
            break
        if not store.claim(account.name, reminder.key):
            continue
        count += 1
        try:
            client.create_note(compose(reminder, now), visibility=settings.visibility,
                               local_only=settings.local_only)
            log.info("%s：投稿しました：%s", account.label, reminder.event.title)
        except Exception as exc:
            store.release(account.name, reminder.key)
            log.error("%s：投稿できません：%s", account.label,
                      exc if isinstance(exc, MisskeyError) else type(exc).__name__)
            ok = False
            break
    return ok


def command_run(args, settings: Settings, now: datetime) -> bool:
    posting = not args.dry_run
    if posting and not settings.enable_posting:
        log.error("ENABLE_POSTING=false なので投稿しません（試すときは --dry-run）")
        return False
    ok, used = True, 0
    db_path = BASE_DIR / "database" / "reminder.sqlite3"
    store = Store(db_path) if posting else None
    try:
        for account in settings.accounts:
            if not args.sample and not account.ical_url:
                log.info("%s：カレンダーの URL が無いので飛ばします", account.label)
                continue
            if posting and not (account.token and settings.host):
                log.error("%s：MISSKEY_HOST かトークンがありません", account.label)
                ok = False
                continue
            used += 1
            try:
                events = get_events(account, now, 10, sample=args.sample, save=posting)
                done = store.is_initialized(account.name) if posting                     else Store.peek_initialized(db_path, account.name)
                reminders = (due_now if done else initial_now)(events, now)
                if posting:
                    with MisskeyClient(settings.host, account.token) as client:
                        ok = send(account, reminders, now, store, client, settings) and ok
                    # 予定が1件も読めないうちと、送り残しがあるうちは、初回のままにする
                    if not done and events and all(store.is_sent(account.name, r.key) for r in reminders):
                        store.set_initialized(account.name)
                else:
                    print(f"=== {account.label}：{len(reminders)}件 ===")
                    for reminder in reminders:
                        print(compose(reminder, now) + "\n")
            except Exception as exc:  # 片方の失敗で、もう片方を止めない
                ok = False
                log.error("%s：失敗しました：%s", account.label,
                          exc if isinstance(exc, (CalendarError, MisskeyError)) else type(exc).__name__)
    finally:
        if store:
            store.close()
    if not used:
        log.error("使えるカレンダーがありません")
    return ok and used > 0


def command_upcoming(args, settings: Settings, now: datetime) -> bool:
    ok = True
    for account in settings.accounts:
        if not args.sample and not account.ical_url:
            continue
        try:
            events = get_events(account, now, args.days + 10, sample=args.sample, save=False)
        except CalendarError as exc:
            log.error("%s：%s", account.label, exc)
            ok = False
            continue
        until = now + timedelta(days=args.days)
        rows = sorted((r for e in events for r in plan(e) if now <= r.due <= until), key=lambda r: r.due)
        print(f"=== {account.label}：{len(rows)}件 ===")
        for r in rows:
            print(f"{r.due:%m/%d %H:%M}  " + compose(r, r.due).replace("\n", " / "))
    return ok


def command_check(args, settings: Settings, now: datetime) -> bool:
    ok = True
    print(f"投稿：{'する' if settings.enable_posting else 'しない'}／サーバー：{settings.host or '未設定'}")
    if not any(a.ical_url for a in settings.accounts):
        ok = False
    for account in settings.accounts:
        if not account.ical_url and not account.token:
            print(f"{account.label}：未設定（使いません）")
            continue
        try:
            if not account.ical_url:
                raise CalendarError("カレンダーの URL が未設定です")
            print(f"{account.label}：予定 {len(get_events(account, now, 30, sample=False, save=False))}件（{PAST_DAYS}日前～30日後）")
            if not (account.token and settings.host):
                raise MisskeyError("MISSKEY_HOST かトークンが未設定です")
            with MisskeyClient(settings.host, account.token) as client:
                print(f"{account.label}：投稿先 @{client.get_me().get('username')}")
        except (CalendarError, MisskeyError) as exc:
            print(f"{account.label}：{exc}")
            ok = False
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Googleカレンダー連携bot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    run = sub.add_parser("run")
    run.add_argument("--dry-run", action="store_true")
    upcoming = sub.add_parser("upcoming")
    upcoming.add_argument("--days", type=int, default=14)
    for p in (run, upcoming):
        p.add_argument("--sample", action="store_true")
        p.add_argument("--now", help='時刻を仮に決める（例 "2026-12-10 08:00"）')
    args = parser.parse_args(argv)
    if args.command == "run" and not args.dry_run and (args.sample or args.now):
        parser.error("--sample と --now は --dry-run と一緒に使ってください")

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    (BASE_DIR / "logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[
        logging.StreamHandler(),
        RotatingFileHandler(BASE_DIR / "logs" / "bot.log", maxBytes=500_000, backupCount=3, encoding="utf-8")])
    # httpx は URL（秘密）をログに書くので止める
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        now = datetime.fromisoformat(getattr(args, "now", None) or datetime.now(JST).isoformat())
        now = now.replace(tzinfo=JST) if now.tzinfo is None else now.astimezone(JST)
        settings = load_settings()
    except ValueError as exc:
        log.error("設定が正しくありません：%s", exc)
        return 1
    command = {"check": command_check, "run": command_run, "upcoming": command_upcoming}[args.command]
    return 0 if command(args, settings, now) else 1


if __name__ == "__main__":
    sys.exit(main())
