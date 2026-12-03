from datetime import datetime, timedelta

import httpx
import pytest

import config
import main
from modules import calendar_source as cs
from modules.misskey import MisskeyClient, MisskeyError
from modules.reminders import compose, due_now, plan
from modules.store import Store

SECRET = "https://calendar.google.com/calendar/ical/secret/basic.ics"


def t(text):
    return datetime.fromisoformat(text).replace(tzinfo=cs.JST)


def ev(title, start, end, all_day=False, url=""):
    return cs.Event("u", title, t(start), t(end), all_day, url)


def dues(event):
    return [(r.kind, f"{r.due:%m/%d %H:%M}") for r in plan(event)]


def test_release():
    e = ev("【発売】CD", "2026-12-17", "2026-12-18", True)
    assert dues(e) == [("day", "12/10 20:00"), ("day", "12/16 20:00"), ("day", "12/17 08:00")]
    assert "今日発売です" in compose(due_now([e], t("2026-12-17 08:03"))[0], t("2026-12-17 08:03"))
    # 登録が遅れても、残りの日数は正しい
    now = t("2026-12-14 09:00")
    assert "あと3日" in compose(due_now([e], now)[0], now)


def test_ticket():
    e = ev("【チケット】先行", "2026-12-05 12:00", "2026-12-13 23:59")
    assert dues(e) == [("start", "12/05 12:00"), ("end", "12/10 20:00"),
                       ("end", "12/12 20:00"), ("end", "12/13 20:59")]
    now = t("2026-12-13 21:00")
    assert "あと約3時間" in compose(due_now([e], now)[0], now)


def test_game_event_and_expiry():
    e = ev("【イベント】A", "2026-12-10 17:00", "2026-12-20 10:59")
    assert dues(e) == [("start", "12/10 17:00"), ("end", "12/19 20:00"), ("end", "12/20 07:59")]
    assert due_now([e], t("2026-12-11 12:00")) == []
    assert due_now([e], t("2026-12-20 10:59")) == []


def test_all_day_event_ends_on_last_day():
    e = ev("【ガチャ】A", "2026-12-10", "2026-12-13", True)
    r = plan(e)[-1]
    assert "12/12(土)" in compose(r, r.due) and "今日まで" in compose(r, r.due)


def test_short_event_never_sends_deadline_before_start():
    assert dues(ev("【イベント】A", "2026-12-10 17:00", "2026-12-10 18:00")) == [("start", "12/10 17:00")]


def test_time_change_makes_new_key():
    a, b = (plan(ev("【ライブ】A", f"2026-12-11 {h}:00", "2026-12-11 22:00"))[-1] for h in (18, 19))
    assert a.due == b.due and a.key != b.key


def ics(body):
    return cs.parse(("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n" + body.replace("\n", "\r\n")
                     + "\r\nEND:VCALENDAR\r\n").encode())


def test_calendar_utc_cancelled_and_recurrence():
    cal = ics("""BEGIN:VEVENT
UID:1
SUMMARY:weekly
DTSTART:20261201T010000Z
DTEND:20261201T020000Z
RRULE:FREQ=WEEKLY;COUNT=3
EXDATE:20261208T010000Z
END:VEVENT
BEGIN:VEVENT
UID:2
SUMMARY:cancelled
STATUS:CANCELLED
DTSTART:20261202T010000Z
DTEND:20261202T020000Z
END:VEVENT""")
    got = cs.events_between(cal, t("2026-11-30"), t("2026-12-31"))
    assert [e.start for e in got] == [t("2026-12-01 10:00"), t("2026-12-15 10:00")]


@pytest.mark.parametrize("text,want", [
    ("メモ https://example.com/a?x=1&amp;y=2 おわり", "https://example.com/a?x=1&y=2"),
    ('<a href="https://www.google.com/url?q=https://example.com/b&sa=D">x</a>', "https://example.com/b"),
    ("なし", "")])
def test_first_url(text, want):
    assert cs.first_url(text) == want


def test_download_error_hides_url():
    def fail(request):
        raise httpx.ConnectError("no " + SECRET)
    for handler in (fail, lambda r: httpx.Response(404)):
        with pytest.raises(cs.CalendarError) as info:
            cs.download(SECRET, httpx.MockTransport(handler))
        assert "secret" not in str(info.value)


def test_cache_is_used_and_kept_on_bad_data(tmp_path, monkeypatch):
    cache = tmp_path / "a.ics"
    good = (config.BASE_DIR / "samples" / "account2.ics").read_bytes()
    monkeypatch.setattr(cs, "download", lambda url: good)
    cs.load(SECRET, cache, save=True)
    monkeypatch.setattr(cs, "download", lambda url: b"<html>login</html>")
    warned = []
    cal = cs.load(SECRET, cache, save=True, warn=warned.append)
    assert warned and len(cs.events_between(cal, t("2026-12-01"), t("2026-12-31"))) == 3
    assert cache.read_bytes() == good


def settings():
    return config.Settings("m.example", True, "public", True, ())


def client(handler):
    return MisskeyClient("m.example", "tok", transport=httpx.MockTransport(handler))


def test_send_once_and_retry_after_failure(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    account = config.Account("account2", "アカウント2", "", "")
    e = ev("【発売】CD", "2026-12-17", "2026-12-18", True)
    now = t("2026-12-17 08:00")
    posted = []

    def ok(request):
        posted.append(request.content)
        return httpx.Response(200, json={"createdNote": {"id": "1"}})
    args = (account, due_now([e], now), now, store)
    assert not main.send(*args, client(lambda r: httpx.Response(500)), settings())
    for _ in range(2):
        assert main.send(*args, client(ok), settings())
    assert len(posted) == 1 and b'"localOnly":true' in posted[0].replace(b" ", b"")
    store.close()


def test_post_limit(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    account = config.Account("account2", "アカウント2", "", "")
    now = t("2026-12-17 08:00")
    events = [cs.Event(str(i), "【発売】CD", t("2026-12-17"), t("2026-12-18"), True) for i in range(7)]
    posted = []

    def ok(request):
        posted.append(1)
        return httpx.Response(200, json={"createdNote": {"id": "1"}})
    main.send(account, due_now(events, now), now, store, client(ok), settings())
    assert len(posted) == 5
    main.send(account, due_now(events, now), now, store, client(ok), settings())
    assert len(posted) == 7
    store.close()


def test_config_rejects_swapped_values(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("ACCOUNT1_TOKEN", "same")
    monkeypatch.setenv("ACCOUNT2_TOKEN", "same")
    with pytest.raises(ValueError):
        config.load_settings()


def test_one_account_only(monkeypatch, capsys):
    first = config.Account("account1", "アカウント1", SECRET, "tok")
    second = config.Account("account2", "アカウント2", "", "")
    s = config.Settings("m.example", False, "public", True, (first, second))
    sample = cs.parse((config.BASE_DIR / "samples" / "account1.ics").read_bytes())
    monkeypatch.setattr(main, "load", lambda *a, **k: sample)
    monkeypatch.setattr(main.MisskeyClient, "get_me", lambda self: {"username": "bot"})
    assert main.command_check(None, s, t("2026-12-10 20:00"))
    assert "アカウント2：未設定（使いません）" in capsys.readouterr().out

    class Args:
        dry_run, sample = True, False
    assert main.command_run(Args, s, t("2026-12-10 20:00"))
    out = capsys.readouterr().out
    assert "アカウント1：3件" in out and "アカウント2" not in out


def test_initial_run_posts_ongoing_once(tmp_path, monkeypatch):
    now = t("2026-12-03 12:00")
    cal = ics("""BEGIN:VEVENT
UID:g
SUMMARY:【ガチャ】A
DTSTART;TZID=Asia/Tokyo:20261110T120000
DTEND;TZID=Asia/Tokyo:20261220T105900
END:VEVENT
BEGIN:VEVENT
UID:e
SUMMARY:【イベント】B
DTSTART;VALUE=DATE:20261201
DTEND;VALUE=DATE:20261210
END:VEVENT
BEGIN:VEVENT
UID:old
SUMMARY:【ガチャ】終わったもの
DTSTART;TZID=Asia/Tokyo:20261120T120000
DTEND;TZID=Asia/Tokyo:20261130T105900
END:VEVENT""")
    empty = ics("X-WR-CALNAME:x")
    current = [empty]
    monkeypatch.setattr(main, "load", lambda *a, **k: current[0])
    monkeypatch.setattr(main, "BASE_DIR", tmp_path)
    posted, broken = [], [False]

    def create(self, text, **kw):
        if broken[0]:
            raise MisskeyError("down")
        posted.append(text)
    monkeypatch.setattr(main.MisskeyClient, "create_note", create)
    s = config.Settings("m.example", True, "public", True,
                        (config.Account("account1", "アカウント1", SECRET, "tok"),))

    class Args:
        dry_run, sample = False, False

    class Dry:
        dry_run, sample = True, False
    assert main.command_run(Dry, s, now) and not (tmp_path / "database").exists()
    assert main.command_run(Args, s, now) and posted == []  # 空のあいだは初回のまま
    current[0] = cal
    broken[0] = True
    assert not main.command_run(Args, s, now)  # 失敗しても初回のまま
    broken[0] = False
    for _ in range(2):
        assert main.command_run(Args, s, now)
    assert len(posted) == 2 and all("開催中です" in p for p in posted)
    assert not any("終わったもの" in p for p in posted)


def test_peek_old_database(tmp_path):
    import sqlite3
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sent (account TEXT, key TEXT)")
    db.commit()
    db.close()
    assert Store.peek_initialized(path, "account1") is False


@pytest.mark.parametrize("title,want", [
    ("【ガチャ】A", "ガチャ"), ("[ガチャ]A", "ガチャ"), ("［ガチャ］A", "ガチャ"),
    ("【ｶﾞﾁｬ】A", "ガチャ"), ("[ ｲﾍﾞﾝﾄ ] A", "イベント"), (" 【 発売 】A", "発売"),
    ("A【ガチャ】", ""), ("ガチャ A", ""), ("[ガチャ A", "")])
def test_mark_variants(title, want):
    from modules.reminders import mark_of
    assert mark_of(title) == want
