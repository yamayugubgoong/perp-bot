import os
import sys

os.environ.setdefault("TZ", "Asia/Bangkok")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from perp_bot.binance import Screener, rsi_wilder  # noqa: E402
from perp_bot.bot import Bot  # noqa: E402
from perp_bot.store import Store  # noqa: E402

CHAT = "1001"


class FakeTG:
    def __init__(self):
        self.sent, self.edits, self.answers, self.n = [], [], [], 100

    def send(self, chat_id, text, buttons=None, reply_to=None):
        self.n += 1
        self.sent.append({"chat": str(chat_id), "text": text, "buttons": buttons, "reply_to": reply_to, "id": self.n})
        return self.n

    def edit_buttons(self, chat_id, message_id, buttons):
        self.edits.append((message_id, buttons))

    def answer_callback(self, cid, text=""):
        self.answers.append(text)


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def row(sym, rank=1, fund=-0.007, interval=4, rsi=93.0, price=1.0, change=40.0):
    pf = fund is not None and fund <= -0.005 and interval in (1, 4)
    pr = rsi is not None and rsi >= 90
    return {"symbol": sym, "rank": rank, "change_pct": change, "price": price, "funding_rate": fund,
            "funding_interval_h": interval, "next_funding_ms": 1_800_003_600_000, "rsi": rsi,
            "pass_funding": pf, "pass_rsi": pr, "all_pass": pf and pr}


def make():
    tg, clock = FakeTG(), Clock()
    return Bot(tg, Store(":memory:"), CHAT, clock), tg, clock


def test_alert_then_exit_after_two_misses():
    bot, tg, clock = make()
    r = bot.on_scan([row("AAAUSDT")], {"AAAUSDT": {"price": 1.0, "change_pct": 40}})
    assert r["alerted"] == ["AAAUSDT"]
    a = tg.sent[0]
    assert "AAAUSDT" in a["text"] and "+40.0%" in a["text"] and "-0.700% / 4h" in a["text"] and "93.0" in a["text"]
    assert a["buttons"][0][0]["url"] == "https://www.binance.com/en/futures/AAAUSDT"
    assert [b["callback_data"] for b in a["buttons"][1]] == ["mute:AAAUSDT:1", "mute:AAAUSDT:4", "mute:AAAUSDT:24"]
    # still passing → no second alert
    clock.t += 60
    bot.on_scan([row("AAAUSDT")], {})
    assert len(tg.sent) == 1
    # RSI falls: one miss is not enough
    clock.t += 60
    bot.on_scan([row("AAAUSDT", rsi=80.0, price=1.1)], {"AAAUSDT": {"price": 1.1, "change_pct": 45}})
    assert len(tg.sent) == 1
    clock.t += 60
    r = bot.on_scan([row("AAAUSDT", rsi=78.5, price=1.12)], {"AAAUSDT": {"price": 1.12, "change_pct": 47}})
    assert r["exited"] == ["AAAUSDT"]
    e = tg.sent[1]
    assert e["reply_to"] == a["id"] and "RSI 78.5" in e["text"] and "+12.00%" in e["text"] and "ผ่านอยู่ 3 นาที" in e["text"]


def test_exit_when_out_of_top_n():
    bot, tg, clock = make()
    bot.on_scan([row("BBBUSDT")], {})
    for _ in range(2):
        clock.t += 60
        bot.on_scan([row("CCCUSDT", fund=0.0001)], {"BBBUSDT": {"price": 0.9, "change_pct": 12.0}})
    assert "หลุด top 10" in tg.sent[-1]["text"] and "+12.0%" in tg.sent[-1]["text"]


def test_flap_back_resets_misses():
    bot, tg, clock = make()
    bot.on_scan([row("AAAUSDT")], {})
    clock.t += 60
    bot.on_scan([row("AAAUSDT", rsi=85)], {})
    clock.t += 60
    bot.on_scan([row("AAAUSDT")], {})
    clock.t += 60
    bot.on_scan([row("AAAUSDT", rsi=85)], {})
    assert len(tg.sent) == 1  # never two misses in a row


def test_realert_cooldown_then_alert_later_while_passing():
    bot, tg, clock = make()
    bot.on_scan([row("AAAUSDT")], {})
    for _ in range(2):
        clock.t += 60
        bot.on_scan([], {})
    assert len(tg.sent) == 2  # alert + exit
    clock.t += 60
    bot.on_scan([row("AAAUSDT")], {})  # back within 30 min → quiet
    assert len(tg.sent) == 2
    clock.t += 30 * 60
    bot.on_scan([row("AAAUSDT")], {})  # still passing after cooldown → alert
    assert len(tg.sent) == 3 and tg.sent[-1]["text"].startswith("⚡")


def test_mute_button_and_unmute():
    bot, tg, clock = make()
    bot.on_scan([row("AAAUSDT")], {})
    msg_id = tg.sent[0]["id"]
    bot.handle({"callback_query": {"id": "q1", "data": "mute:AAAUSDT:4",
                                   "message": {"message_id": msg_id, "chat": {"id": int(CHAT)}}}})
    assert "4 ชม." in tg.answers[-1]
    mid, buttons = tg.edits[-1]
    assert mid == msg_id and buttons[1][0]["callback_data"] == "unmute:AAAUSDT"
    # muted coin dropping out → no exit message
    for _ in range(2):
        clock.t += 60
        bot.on_scan([], {})
    assert len(tg.sent) == 1
    # comes back while muted → no alert
    clock.t += 3600
    bot.on_scan([row("AAAUSDT")], {})
    assert len(tg.sent) == 1
    bot.handle({"message": {"chat": {"id": int(CHAT)}, "text": "/muted"}})
    assert "AAAUSDT" in tg.sent[-1]["text"]
    bot.handle({"message": {"chat": {"id": int(CHAT)}, "text": "/unmute aaa"}})
    clock.t += 60
    bot.on_scan([row("AAAUSDT")], {})
    assert tg.sent[-1]["text"].startswith("⚡ <b>AAAUSDT")


def test_strangers_are_ignored():
    bot, tg, clock = make()
    bot.on_scan([row("AAAUSDT")], {})
    bot.handle({"callback_query": {"id": "q", "data": "mute:AAAUSDT:24",
                                   "message": {"message_id": 1, "chat": {"id": 999}}}})
    assert tg.answers[-1] == "ไม่มีสิทธิ์" and not tg.edits
    assert bot.store.coin("AAAUSDT")["muted_until"] is None
    bot.handle({"message": {"chat": {"id": 999}, "text": "/status"}})
    assert all(m["chat"] == CHAT for m in tg.sent)
    bot.handle({"message": {"chat": {"id": 999}, "text": "/start"}})
    assert tg.sent[-1]["chat"] == "999" and "999" in tg.sent[-1]["text"]
    bot.handle({"message": {"chat": {"id": 999}, "text": "/unmute AAAUSDT"}})
    assert tg.sent[-1]["chat"] == "999"  # nothing new for strangers beyond /start


def test_status_text():
    bot, tg, clock = make()
    bot.on_scan([row("AAAUSDT"), row("BBBUSDT", rank=2, fund=0.0001, interval=8, rsi=60)], {})
    bot.handle({"message": {"chat": {"id": int(CHAT)}, "text": "/status"}})
    t = tg.sent[-1]["text"]
    assert "✅ <b>AAAUSDT" in t and "▫️ <b>BBBUSDT" in t and "+0.010% / 8h ✗" in t


class FakeAPI:
    def exchange_info(self):
        return {"symbols": [
            {"symbol": s, "contractType": "PERPETUAL", "status": "TRADING", "quoteAsset": "USDT"}
            for s in ("AAAUSDT", "BBBUSDT", "CCCUSDT")] + [
            {"symbol": "DDDUSDT_260327", "contractType": "CURRENT_QUARTER", "status": "TRADING", "quoteAsset": "USDT"}]}

    def tickers_24h(self):
        return [{"symbol": "AAAUSDT", "priceChangePercent": "50", "lastPrice": "2"},
                {"symbol": "BBBUSDT", "priceChangePercent": "30", "lastPrice": "3"},
                {"symbol": "CCCUSDT", "priceChangePercent": "-5", "lastPrice": "4"},
                {"symbol": "DDDUSDT_260327", "priceChangePercent": "99", "lastPrice": "1"}]

    def premium_index(self):
        return [{"symbol": "AAAUSDT", "lastFundingRate": "-0.0060", "nextFundingTime": 1},
                {"symbol": "BBBUSDT", "lastFundingRate": "-0.0080", "nextFundingTime": 1}]

    def funding_info(self):
        return [{"symbol": "AAAUSDT", "fundingIntervalHours": 1}]  # BBB stays at the 8h default

    def klines(self, symbol, interval, limit):
        return [[0, 0, 0, 0, str(1 + i * 0.01)] for i in range(200)]  # straight up → RSI 100


def test_screener_rules():
    rows, everyone = Screener(FakeAPI()).scan()
    assert [r["symbol"] for r in rows] == ["AAAUSDT", "BBBUSDT", "CCCUSDT"]  # quarterly excluded
    a, b, _ = rows
    assert a["all_pass"] and a["funding_interval_h"] == 1 and a["rsi"] == 100
    assert not b["all_pass"] and not b["pass_funding"] and b["pass_rsi"]  # 8h contract doesn't count
    assert everyone["CCCUSDT"]["price"] == 4.0


def test_rsi_basic():
    assert rsi_wilder([1, 2]) is None
    up_down = [10 + (i % 2) for i in range(40)]
    assert 40 < rsi_wilder(up_down) < 60
