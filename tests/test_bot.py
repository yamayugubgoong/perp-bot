import copy
import json
import os
import sys
import urllib.request

os.environ.setdefault("TZ", "Asia/Bangkok")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

from perp_bot import rules as R  # noqa: E402
from perp_bot.api import serve  # noqa: E402
from perp_bot.binance import Screener, rsi_wilder  # noqa: E402
from perp_bot.bot import Bot  # noqa: E402
from perp_bot.store import Store  # noqa: E402

CHAT = "1001"
BASE_RULE = R.normalize({**R.TEMPLATE, "name": "Squeeze"})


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
    pf = fund is not None and fund * 100 <= -0.5 and interval in (1, 4)
    pr = rsi is not None and rsi >= 90
    return {"symbol": sym, "rank": rank, "change_pct": change, "price": price, "quote_volume": 25e6,
            "funding_rate": fund, "funding_interval_h": interval, "next_funding_ms": 1_800_003_600_000,
            "rsi": rsi, "rsi_tf": "5m", "oi_change": None, "oi_window": None,
            "checks": {"funding": pf, "rsi": pr}, "all_pass": pf and pr}


def make():
    tg, clock = FakeTG(), Clock()
    store = Store(":memory:")
    rid = store.add_rule(BASE_RULE)
    bot = Bot(tg, store, CHAT, clock)
    return bot, tg, clock, rid


def scan(bot, rid, rows, everyone=None):
    return bot.on_scan({rid: rows}, everyone or {}, bot.store.rules(enabled_only=True))


def cmd(bot, text, chat=CHAT):
    bot.handle({"message": {"chat": {"id": int(chat)}, "text": text}})


def test_alert_then_exit_after_two_misses():
    bot, tg, clock, rid = make()
    r = scan(bot, rid, [row("AAAUSDT")], {"AAAUSDT": {"price": 1.0, "change_pct": 40}})
    assert r["alerted"] == [(rid, "AAAUSDT")]
    a = tg.sent[0]
    for bit in ("AAAUSDT", "Squeeze", "+40.0%", "Top gainer #1", "vol 25M", "-0.700% / 4h</b> ✅", "RSI14 (5m) <b>93.0</b> ✅"):
        assert bit in a["text"], bit
    assert a["buttons"][0][0]["url"] == "https://www.binance.com/en/futures/AAAUSDT"
    assert [b["callback_data"] for b in a["buttons"][1]] == ["mute:AAAUSDT:1", "mute:AAAUSDT:4", "mute:AAAUSDT:24"]
    clock.t += 60
    scan(bot, rid, [row("AAAUSDT")])
    assert len(tg.sent) == 1
    clock.t += 60
    scan(bot, rid, [row("AAAUSDT", rsi=80.0, price=1.1)], {"AAAUSDT": {"price": 1.1, "change_pct": 45}})
    assert len(tg.sent) == 1
    clock.t += 60
    r = scan(bot, rid, [row("AAAUSDT", rsi=78.5, price=1.12)], {"AAAUSDT": {"price": 1.12, "change_pct": 47}})
    assert r["exited"] == [(rid, "AAAUSDT")]
    e = tg.sent[1]
    assert e["reply_to"] == a["id"] and "RSI 78.5" in e["text"] and "+12.00%" in e["text"] and "ผ่านอยู่ 3 นาที" in e["text"]


def test_exit_when_out_of_universe():
    bot, tg, clock, rid = make()
    scan(bot, rid, [row("BBBUSDT")])
    for _ in range(2):
        clock.t += 60
        scan(bot, rid, [row("CCCUSDT", fund=0.0001)], {"BBBUSDT": {"price": 0.9, "change_pct": 12.0}})
    assert "หลุดจาก Top gainer 10 อันดับ" in tg.sent[-1]["text"] and "+12.0%" in tg.sent[-1]["text"]


def test_realert_cooldown_then_alert_later_while_passing():
    bot, tg, clock, rid = make()
    scan(bot, rid, [row("AAAUSDT")])
    for _ in range(2):
        clock.t += 60
        scan(bot, rid, [])
    assert len(tg.sent) == 2
    clock.t += 60
    scan(bot, rid, [row("AAAUSDT")])
    assert len(tg.sent) == 2
    clock.t += 30 * 60
    scan(bot, rid, [row("AAAUSDT")])
    assert len(tg.sent) == 3 and tg.sent[-1]["text"].startswith("⚡")


def test_mute_is_per_coin_across_rules():
    bot, tg, clock, rid = make()
    rid2 = bot.store.add_rule({**BASE_RULE, "name": "Second"})
    scan(bot, rid, [row("AAAUSDT")])
    bot.handle({"callback_query": {"id": "q1", "data": "mute:AAAUSDT:4",
                                   "message": {"message_id": tg.sent[0]["id"], "chat": {"id": int(CHAT)}}}})
    assert tg.edits[-1][1][1][0]["callback_data"] == "unmute:AAAUSDT"
    clock.t += 60
    bot.on_scan({rid: [row("AAAUSDT")], rid2: [row("AAAUSDT")]}, {}, bot.store.rules(enabled_only=True))
    assert len(tg.sent) == 1  # second rule stays quiet while the coin is muted
    cmd(bot, "/unmute aaa")
    clock.t += 60
    bot.on_scan({rid: [row("AAAUSDT")], rid2: [row("AAAUSDT")]}, {}, bot.store.rules(enabled_only=True))
    assert "Second" in tg.sent[-1]["text"]


def test_rule_commands():
    bot, tg, clock, rid = make()
    cmd(bot, "/new Short squeeze")
    assert "เพิ่มชุด #2" in tg.sent[-1]["text"]
    cmd(bot, "/set 2 rsi 15m<=20")
    cmd(bot, "/set 2 oi 1h>=5")
    cmd(bot, "/set 2 funding >=0.1")
    cmd(bot, "/set 2 fundint any")
    cmd(bot, "/set 2 sort losers")
    cmd(bot, "/set 2 minvol 5m")
    cmd(bot, "/set 2 name Long flush")
    r2 = bot.store.rule(2)
    assert r2["rsi"] == {"on": True, "tf": "15m", "op": "<=", "value": 20.0}
    assert r2["oi"] == {"on": True, "window": "1h", "op": ">=", "value": 5.0}
    assert r2["funding"]["op"] == ">=" and r2["funding"]["intervals"] == []
    assert r2["universe"] == {"sort": "losers", "top_n": 10, "min_volume": 5e6} and r2["name"] == "Long flush"
    assert not r2["enabled"]
    cmd(bot, "/on 2")
    assert bot.store.rule(2)["enabled"]
    cmd(bot, "/set 2 rsi 15m=20")
    assert tg.sent[-1]["text"].startswith("⚠️")
    cmd(bot, "/set 2 funding off")
    cmd(bot, "/set 2 rsi off")
    cmd(bot, "/set 2 oi off")
    assert "อย่างน้อย 1 เงื่อนไข" in tg.sent[-1]["text"]
    cmd(bot, "/rules")
    text, buttons = tg.sent[-1]["text"], tg.sent[-1]["buttons"]
    assert "#1 Squeeze" in text and "#2 Long flush" in text and buttons[1][0]["callback_data"] == "toggle:2"
    bot.handle({"callback_query": {"id": "t", "data": "toggle:2", "message": {"message_id": 5, "chat": {"id": int(CHAT)}}}})
    assert not bot.store.rule(2)["enabled"]
    cmd(bot, "/del 2")
    bot.handle({"callback_query": {"id": "d", "data": "del:2", "message": {"message_id": 6, "chat": {"id": int(CHAT)}}}})
    assert bot.store.rule(2) is None


def test_disabling_rule_forgets_state_without_exit_message():
    bot, tg, clock, rid = make()
    scan(bot, rid, [row("AAAUSDT")])
    cmd(bot, f"/off {rid}")
    n = len(tg.sent)
    for _ in range(3):
        clock.t += 60
        scan(bot, rid, [])
    assert len(tg.sent) == n and not bot.store.active_hits(rid)


def test_strangers_are_ignored():
    bot, tg, clock, rid = make()
    scan(bot, rid, [row("AAAUSDT")])
    bot.handle({"callback_query": {"id": "q", "data": "toggle:1",
                                   "message": {"message_id": 1, "chat": {"id": 999}}}})
    assert tg.answers[-1] == "ไม่มีสิทธิ์" and bot.store.rule(rid)["enabled"]
    for t in ("/status", "/rules", "/off 1", "/new x", "/set 1 top 5"):
        cmd(bot, t, chat="999")
    assert all(m["chat"] == CHAT for m in tg.sent) and len(bot.store.rules()) == 1 and bot.store.rule(1)["enabled"]
    cmd(bot, "/start", chat="999")
    assert tg.sent[-1]["chat"] == "999" and "999" in tg.sent[-1]["text"]


def test_status_text():
    bot, tg, clock, rid = make()
    bot.mcaps = FakeCaps({"AAAUSDT": 1.234e9})
    scan(bot, rid, [row("AAAUSDT"), row("BBBUSDT", rank=2, fund=0.0001, interval=8, rsi=60, price=0.01234)])
    cmd(bot, "/status")
    t = tg.sent[-1]["text"]
    pad = "\u00a0" * 6
    assert t.startswith("<b>#1 Squeeze</b> · ผ่าน 1/2")
    assert "✅ <b>AAAUSDT</b> · MC $1.23B\n" + pad + "+40.0%\n" + pad + "fund -0.700% / 4h ✅\n" + pad + "RSI 5m 93 ✅\n" + pad + "ราคา 1.0000" in t
    assert "▫️ <b>BBBUSDT</b> · MC –\n" + pad + "+40.0%\n" + pad + "fund +0.010% / 8h ✗\n" + pad + "RSI 5m 60 ✗\n" + pad + "ราคา 0.01234" in t


def test_status_one_message_per_rule():
    bot, tg, clock, rid = make()
    rid2 = bot.store.add_rule({**BASE_RULE, "name": "Second"})
    bot.on_scan({rid: [row("AAAUSDT")], rid2: [row("BBBUSDT")]}, {}, bot.store.rules(enabled_only=True))
    n = len(tg.sent)
    cmd(bot, "/status")
    assert len(tg.sent) == n + 2 and "Second" in tg.sent[-1]["text"] and "MC" not in tg.sent[-1]["text"]


class FakeCaps:
    def __init__(self, caps):
        self.caps = caps

    def get(self, symbols):
        return {s: self.caps.get(s) for s in symbols}


def test_marketcap_lookup():
    from perp_bot.marketcap import MarketCaps, base_asset, fmt_cap
    assert [base_asset(s) for s in ("EGLDUSDT", "1000PEPEUSDT", "1000000MOGUSDT", "1MBABYDOGEUSDT", "BTCUSDC")] == \
        ["egld", "pepe", "mog", "babydoge", "btc"]
    assert (fmt_cap(1.234e9), fmt_cap(456.7e6), fmt_cap(89_000), fmt_cap(None), fmt_cap(2.1e12)) == \
        ("$1.23B", "$457M", "$89.00K", "–", "$2.10T")

    class Resp:
        def __init__(self, data, ok=True):
            self.data, self.ok = data, ok

        def raise_for_status(self):
            if not self.ok:
                raise RuntimeError("429")

        def json(self):
            return self.data

    class Session:
        def __init__(self):
            self.calls, self.fail = [], False

        def get(self, url, headers=None, timeout=None, params=None):
            self.calls.append(params["symbols"])
            if self.fail:
                return Resp(None, ok=False)
            return Resp([{"symbol": "egld", "market_cap": 70e6}, {"symbol": "egld", "market_cap": 5e3},
                         {"symbol": "pepe", "market_cap": 4e9}])

    clock = Clock()
    sess = Session()
    mc = MarketCaps(session=sess, clock=clock)
    assert mc.get(["EGLDUSDT", "1000PEPEUSDT", "ZZZUSDT"]) == {"EGLDUSDT": 70e6, "1000PEPEUSDT": 4e9, "ZZZUSDT": None}
    assert sess.calls == ["egld,pepe,zzz"]
    mc.get(["EGLDUSDT"])
    assert len(sess.calls) == 1  # cached
    clock.t += 16 * 60
    sess.fail = True
    assert mc.get(["EGLDUSDT"]) == {"EGLDUSDT": 70e6}  # keeps the old value when CoinGecko fails
    mc.get(["PEPEUSDT"])
    assert len(sess.calls) == 2  # backing off after a failure


def test_normalize_rejects_bad_values():
    for bad in ({"name": ""}, {**BASE_RULE, "rsi": {"on": True, "tf": "7m", "op": ">=", "value": 90}},
                {**BASE_RULE, "rsi": {"on": True, "tf": "5m", "op": ">", "value": 90}},
                {**BASE_RULE, "universe": {"sort": "gainers", "top_n": 500}},
                {**BASE_RULE, "funding": {"on": True, "op": "<=", "value": -0.5, "intervals": [3]}}):
        with pytest.raises(ValueError):
            R.normalize(bad)


class FakeAPI:
    def exchange_info(self):
        return {"symbols": [
            {"symbol": s, "contractType": "PERPETUAL", "status": "TRADING", "quoteAsset": "USDT"}
            for s in ("AAAUSDT", "BBBUSDT", "CCCUSDT")] + [
            {"symbol": "DDDUSDT_260327", "contractType": "CURRENT_QUARTER", "status": "TRADING", "quoteAsset": "USDT"}]}

    def tickers_24h(self):
        return [{"symbol": "AAAUSDT", "priceChangePercent": "50", "lastPrice": "2", "quoteVolume": "1000000"},
                {"symbol": "BBBUSDT", "priceChangePercent": "30", "lastPrice": "3", "quoteVolume": "90000000"},
                {"symbol": "CCCUSDT", "priceChangePercent": "-25", "lastPrice": "4", "quoteVolume": "50000000"},
                {"symbol": "DDDUSDT_260327", "priceChangePercent": "99", "lastPrice": "1", "quoteVolume": "1"}]

    def premium_index(self):
        return [{"symbol": "AAAUSDT", "lastFundingRate": "-0.0060", "nextFundingTime": 1},
                {"symbol": "BBBUSDT", "lastFundingRate": "-0.0080", "nextFundingTime": 1},
                {"symbol": "CCCUSDT", "lastFundingRate": "0.0015", "nextFundingTime": 1}]

    def funding_info(self):
        return [{"symbol": "AAAUSDT", "fundingIntervalHours": 1}]

    def __init__(self):
        self.kline_calls, self.oi_calls = [], []

    def klines(self, symbol, interval, limit):
        self.kline_calls.append((symbol, interval))
        if symbol == "CCCUSDT":
            return [[0, 0, 0, 0, str(10 - i * 0.01)] for i in range(200)]  # straight down → RSI 0
        return [[0, 0, 0, 0, str(1 + i * 0.01)] for i in range(200)]  # straight up → RSI 100

    def open_interest_hist(self, symbol, period, limit):
        self.oi_calls.append((symbol, period, limit))
        return [{"sumOpenInterest": str(100 + i)} for i in range(limit)]  # 100 → 100+limit-1


def test_screener_rules():
    api = FakeAPI()
    sq = {"id": 1, **BASE_RULE, "funding": {**BASE_RULE["funding"], "intervals": [1, 4]}}
    loser = {"id": 2, **R.normalize({"name": "flush", "universe": {"sort": "losers", "top_n": 1},
                                     "funding": {"on": True, "op": ">=", "value": 0.1, "intervals": []},
                                     "rsi": {"on": True, "tf": "15m", "op": "<=", "value": 20},
                                     "oi": {"on": True, "window": "1h", "op": ">=", "value": 5}})}
    vol = {"id": 3, **R.normalize({"name": "vol", "universe": {"sort": "volume", "top_n": 5, "min_volume": 40e6},
                                   "rsi": {"on": True, "tf": "5m", "op": ">=", "value": 90}})}
    res, everyone = Screener(api).scan([sq, loser, vol])
    a, b, c = res[1]
    assert [x["symbol"] for x in res[1]] == ["AAAUSDT", "BBBUSDT", "CCCUSDT"]  # quarterly excluded
    assert a["all_pass"] and a["funding_interval_h"] == 1 and a["rsi"] == 100
    assert not b["all_pass"] and b["checks"] == {"funding": False, "rsi": True}  # 8h contract doesn't count
    (l1,) = res[2]
    assert l1["symbol"] == "CCCUSDT" and l1["rsi"] == 0 and l1["oi_change"] == 12.0 and l1["all_pass"]
    assert [x["symbol"] for x in res[3]] == ["BBBUSDT", "CCCUSDT"]  # volume order, AAA below 40M
    assert api.kline_calls.count(("BBBUSDT", "5m")) == 1  # shared between rule 1 and 3
    assert api.oi_calls == [("CCCUSDT", "5m", 13)]
    assert everyone["CCCUSDT"]["price"] == 4.0


def test_rsi_basic():
    assert rsi_wilder([1, 2]) is None
    assert 40 < rsi_wilder([10 + (i % 2) for i in range(40)]) < 60


def test_api():
    store = Store(":memory:")
    store.add_rule(BASE_RULE)
    changes = []
    srv = serve(store, "t" * 32, 0, lambda: changes.append(1))
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(method, path, body=None, token="t" * 32, user=None):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        if user:
            req.add_header("X-User", user)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    assert call("GET", "/health", token=None)[0] == 200
    assert call("GET", "/api/rules", token=None)[0] == 401
    assert call("GET", "/api/rules", token="x" * 32)[0] == 401
    code, body = call("GET", "/api/rules")
    assert code == 200 and body["rules"][0]["name"] == "Squeeze" and body["limits"]["max_rules"] == R.MAX_RULES
    new = copy.deepcopy(BASE_RULE)
    new["name"] = "จากเว็บ"
    code, body = call("POST", "/api/rules", new, user="pimmy<script>")
    assert code == 201 and body["rule"]["id"] == 2 and body["rule"]["updated_by"] == "web:pimmyscript"
    new["rsi"]["tf"] = "9m"
    code, body = call("PUT", "/api/rules/2", new)
    assert code == 400 and "timeframe" in body["error"]
    new["rsi"]["tf"] = "1h"
    assert call("PUT", "/api/rules/2", new)[1]["rule"]["rsi"]["tf"] == "1h"
    assert call("PUT", "/api/rules/99", new)[0] == 404
    assert call("DELETE", "/api/rules/2")[0] == 200 and store.rule(2) is None
    assert call("GET", "/api/status")[0] == 200
    assert len(changes) == 3
    srv.shutdown()


def test_several_chats():
    tg, clock = FakeTG(), Clock()
    store = Store(":memory:")
    rid = store.add_rule(BASE_RULE)
    bot = Bot(tg, store, ["1001", "2002"], clock)
    scan(bot, rid, [row("AAAUSDT")])
    assert [m["chat"] for m in tg.sent] == ["1001", "2002"]
    ids = {m["chat"]: m["id"] for m in tg.sent}
    # the second person can use commands; the answer goes to them only
    cmd(bot, "/rules", chat="2002")
    assert tg.sent[-1]["chat"] == "2002" and "#1 Squeeze" in tg.sent[-1]["text"]
    # drop-out replies under each chat's own alert
    for _ in range(2):
        clock.t += 60
        scan(bot, rid, [])
    exits = tg.sent[-2:]
    assert {(m["chat"], m["reply_to"]) for m in exits} == {("1001", ids["1001"]), ("2002", ids["2002"])}
    # a mute pressed by one person mutes the coin for everyone
    clock.t += 3600
    scan(bot, rid, [row("BBBUSDT")])
    bot.handle({"callback_query": {"id": "q", "data": "mute:BBBUSDT:4",
                                   "message": {"message_id": tg.sent[-1]["id"], "chat": {"id": 2002}}}})
    assert "ทุกคน" in tg.answers[-1] and store.muted_until("BBBUSDT", clock.t)
    # strangers still get nothing but their id
    cmd(bot, "/status", chat="3003")
    assert all(m["chat"] in ("1001", "2002") for m in tg.sent)


def test_chat_ids_parsing(monkeypatch):
    from perp_bot.config import Settings
    s = Settings(telegram_chat_id="6750096759, 8801811503 ,6750096759 -100123")
    assert s.chat_ids == ["6750096759", "8801811503", "-100123"]
    assert Settings(telegram_chat_id="").chat_ids == []


def test_old_single_chat_database_upgrades(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("""CREATE TABLE hits (rule_id INTEGER NOT NULL, symbol TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0,
      misses INTEGER NOT NULL DEFAULT 0, alert_msg_id INTEGER, alert_price REAL, alert_at REAL, entered_at REAL,
      PRIMARY KEY (rule_id, symbol));
      INSERT INTO hits VALUES (1, 'AAAUSDT', 1, 0, 55, 1.0, 1.0, 1.0);""")
    con.commit()
    con.close()
    store = Store(str(db))
    h = store.hit(1, "AAAUSDT")
    assert h["active"] == 1 and h["alert_msgs"] == {}
    h["alert_msgs"] = {"1001": 7}
    store.save_hit(h)
    assert store.hit(1, "AAAUSDT")["alert_msgs"] == {"1001": 7}
