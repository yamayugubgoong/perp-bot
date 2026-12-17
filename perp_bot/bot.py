"""Alert logic + Telegram command/button handling.

Each scan:
  • a coin that starts passing → alert (price, 24h %, funding, RSI, Binance link, mute buttons),
    unless it is muted or was alerted less than REALERT_COOLDOWN_MIN ago;
  • a coin that was passing and has not passed for EXIT_CONFIRM_SCANS scans in a row → "dropped out"
    message, sent as a reply to its alert, saying which condition broke and the move since the alert.
"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import settings
from .telegram import esc

COMMANDS = [
    ("status", "top 10 ล่าสุด + ตัวที่ผ่านเงื่อนไข"),
    ("muted", "เหรียญที่ปิดแจ้งเตือนอยู่"),
    ("unmute", "เปิดแจ้งเตือนเหรียญ เช่น /unmute BTCUSDT"),
    ("help", "วิธีใช้"),
]


def binance_url(symbol: str) -> str:
    return f"https://www.binance.com/en/futures/{symbol}"


def _pct(x: float | None, digits: int = 1) -> str:
    return "–" if x is None else f"{x:+.{digits}f}%"


def _price(p: float | None) -> str:
    if p is None:
        return "–"
    return f"{p:,.2f}" if p >= 100 else f"{p:.4f}" if p >= 1 else f"{p:.6g}"


def _funding(r: dict) -> str:
    if r.get("funding_rate") is None:
        return "–"
    return f"{r['funding_rate'] * 100:+.3f}% / {r['funding_interval_h']}h"


class Bot:
    def __init__(self, tg, store, chat_id: str, clock=time.time):
        self.tg, self.store, self.chat_id, self.clock = tg, store, str(chat_id), clock
        self.tz = ZoneInfo(settings.tz)

    def _hhmm(self, ts: float) -> str:
        return datetime.fromtimestamp(ts, self.tz).strftime("%H:%M")

    def _when(self, ts: float) -> str:
        d = datetime.fromtimestamp(ts, self.tz)
        same_day = d.date() == datetime.fromtimestamp(self.clock(), self.tz).date()
        return d.strftime("%H:%M") if same_day else d.strftime("%d/%m %H:%M")

    # ---------- messages ----------
    def mute_buttons(self, symbol: str) -> list[list[dict]]:
        return [
            [{"text": "เปิดใน Binance ↗", "url": binance_url(symbol)}],
            [{"text": f"🔕 {h} ชม.", "callback_data": f"mute:{symbol}:{h}"} for h in settings.mute_options],
        ]

    def muted_buttons(self, symbol: str, until: float) -> list[list[dict]]:
        return [
            [{"text": "เปิดใน Binance ↗", "url": binance_url(symbol)}],
            [{"text": f"🔕 เงียบถึง {self._when(until)} · กดเพื่อเปิด", "callback_data": f"unmute:{symbol}"}],
        ]

    def alert_text(self, r: dict) -> str:
        nf = f" · จ่ายรอบถัดไป {self._hhmm(r['next_funding_ms'] / 1000)}" if r.get("next_funding_ms") else ""
        return "\n".join([
            f"⚡ <b>{esc(r['symbol'])}</b> ผ่านครบ 3 เงื่อนไข",
            f"ราคา <b>{_price(r['price'])}</b> · 24h <b>{_pct(r['change_pct'])}</b> (อันดับ #{r['rank']})",
            f"Funding <b>{_funding(r)}</b>{nf}",
            f"RSI14 (5m) <b>{r['rsi']:.1f}</b>",
        ])

    def exit_text(self, c: dict, row: dict | None, now_price: float | None, change: float | None) -> str:
        if row is None:
            why = f"หลุด top {settings.top_n} gainer แล้ว (24h {_pct(change)})"
        else:
            bits = []
            if not row["pass_funding"]:
                bits.append(f"funding {_funding(row)}")
            if not row["pass_rsi"]:
                bits.append(f"RSI {row['rsi']:.1f}" if row["rsi"] is not None else "RSI อ่านไม่ได้")
            why = "ไม่ผ่าน: " + ", ".join(bits) if bits else "ไม่ผ่านเงื่อนไข"
        move = ""
        if c.get("alert_price") and now_price:
            move = f"\nราคา {_price(now_price)} ({_pct((now_price / c['alert_price'] - 1) * 100, 2)} จากตอนแจ้ง)"
        held = ""
        if c.get("entered_at"):
            mins = int((self.clock() - c["entered_at"]) // 60)
            held = f" · ผ่านอยู่ {mins // 60} ชม. {mins % 60} นาที" if mins >= 60 else f" · ผ่านอยู่ {mins} นาที"
        return f"↩️ <b>{esc(c['symbol'])}</b> หลุดเงื่อนไข{held}\n{why}{move}"

    # ---------- scan handling ----------
    def on_scan(self, rows: list[dict], everyone: dict[str, dict]) -> dict:
        now = self.clock()
        passing = {r["symbol"]: r for r in rows if r["all_pass"]}
        by_symbol = {r["symbol"]: r for r in rows}
        alerted, exited = [], []

        for sym, r in passing.items():
            c = self.store.coin(sym)
            c["misses"] = 0
            if not c["active"]:
                c["active"], c["entered_at"], c["alert_msg_id"] = 1, now, None
            # alert once per stretch of passing; a muted / cooling-down coin that is still passing
            # gets its alert later, once the mute or cooldown has run out
            muted = c["muted_until"] and c["muted_until"] > now
            cooling = c["alert_at"] and now - c["alert_at"] < settings.realert_cooldown_min * 60
            if c["alert_msg_id"] is None and not muted and not cooling:
                msg_id = self.tg.send(self.chat_id, self.alert_text(r), self.mute_buttons(sym))
                if msg_id:
                    c["alert_msg_id"], c["alert_price"], c["alert_at"] = msg_id, r["price"], now
                    alerted.append(sym)
            self.store.save(c)

        for c in self.store.active():
            if c["symbol"] in passing:
                continue
            c["misses"] += 1
            if c["misses"] >= settings.exit_confirm_scans:
                muted = c["muted_until"] and c["muted_until"] > now
                if c["alert_msg_id"] and not muted:
                    t = everyone.get(c["symbol"], {})
                    self.tg.send(self.chat_id,
                                 self.exit_text(c, by_symbol.get(c["symbol"]), t.get("price"), t.get("change_pct")),
                                 [[{"text": "เปิดใน Binance ↗", "url": binance_url(c["symbol"])}]],
                                 reply_to=c["alert_msg_id"])
                    exited.append(c["symbol"])
                c["active"], c["misses"], c["alert_msg_id"], c["entered_at"] = 0, 0, None, None
            self.store.save(c)

        self.store.put("last_scan", {"at": now, "rows": rows})
        return {"pass": len(passing), "alerted": alerted, "exited": exited}

    # ---------- Telegram updates ----------
    def handle(self, upd: dict) -> None:
        if "callback_query" in upd:
            return self._callback(upd["callback_query"])
        msg = upd.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            return
        if chat != self.chat_id:
            # strangers learn only their own chat id (handy for setup) — nothing else
            if text.split()[0].split("@")[0] == "/start":
                self.tg.send(chat, f"chat id ของห้องนี้คือ <code>{esc(chat)}</code>\n"
                                   "ถ้าเป็นเจ้าของบอท ให้ใส่เลขนี้ใน TELEGRAM_CHAT_ID แล้วรีสตาร์ตบอท")
            return
        cmd, *args = text.split()
        cmd = cmd.split("@")[0].lower()
        if cmd in ("/start", "/help"):
            self.tg.send(self.chat_id, self.help_text())
        elif cmd == "/status":
            self.tg.send(self.chat_id, self.status_text())
        elif cmd == "/muted":
            self.tg.send(self.chat_id, self.muted_text())
        elif cmd == "/unmute":
            if not args:
                self.tg.send(self.chat_id, "ใส่ชื่อเหรียญด้วย เช่น <code>/unmute BTCUSDT</code>")
            else:
                sym = args[0].upper()
                sym = sym if sym.endswith("USDT") else sym + "USDT"
                self.store.mute(sym, None)
                self.tg.send(self.chat_id, f"🔔 เปิดแจ้งเตือน <b>{esc(sym)}</b> แล้ว")

    def _callback(self, q: dict) -> None:
        msg = q.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        if chat != self.chat_id:
            self.tg.answer_callback(q["id"], "ไม่มีสิทธิ์")
            return
        parts = (q.get("data") or "").split(":")
        now = self.clock()
        if parts[0] == "mute" and len(parts) == 3 and parts[2].isdigit():
            sym, hours = parts[1], int(parts[2])
            until = now + hours * 3600
            self.store.mute(sym, until)
            self.tg.edit_buttons(chat, msg["message_id"], self.muted_buttons(sym, until))
            self.tg.answer_callback(q["id"], f"เงียบ {sym} {hours} ชม. (ถึง {self._when(until)})")
        elif parts[0] == "unmute" and len(parts) == 2:
            sym = parts[1]
            self.store.mute(sym, None)
            self.tg.edit_buttons(chat, msg["message_id"], self.mute_buttons(sym))
            self.tg.answer_callback(q["id"], f"เปิดแจ้งเตือน {sym} แล้ว")
        else:
            self.tg.answer_callback(q["id"])

    def help_text(self) -> str:
        ivs = "/".join(f"{i}h" for i in sorted(settings.allowed_intervals))
        return "\n".join([
            "<b>Binance perp alert</b>",
            f"สแกนทุก {settings.scan_seconds} วิ · top {settings.top_n} gainer 24h (USDT-M perpetual)",
            f"• funding ≤ {settings.funding_max * 100:.2f}% บนสัญญารอบ {ivs}",
            f"• RSI14 กราฟ 5 นาที ≥ {settings.rsi_min:g}",
            "แจ้งตอนเหรียญเริ่มผ่านครบ และตอบกลับข้อความเดิมเมื่อหลุดเงื่อนไข",
            "",
            "/status · /muted · /unmute BTCUSDT",
        ])

    def status_text(self) -> str:
        last = self.store.get("last_scan")
        if not last:
            return "ยังไม่มีผลสแกน รอสักครู่นะ"
        lines = [f"<b>Top {len(last['rows'])} gainer</b> · สแกนล่าสุด {self._when(last['at'])}"]
        for r in last["rows"]:
            mark = "✅" if r["all_pass"] else "▫️"
            f = "✓" if r["pass_funding"] else "✗"
            s = "✓" if r["pass_rsi"] else "✗"
            rsi = f"{r['rsi']:.0f}" if r["rsi"] is not None else "–"
            lines.append(f"{mark} <b>{esc(r['symbol'])}</b> {_pct(r['change_pct'])} · fund {_funding(r)} {f} · RSI {rsi} {s}")
        return "\n".join(lines)

    def muted_text(self) -> str:
        rows = self.store.muted(self.clock())
        if not rows:
            return "ไม่มีเหรียญที่ปิดแจ้งเตือนอยู่"
        return "\n".join(["<b>ปิดแจ้งเตือนอยู่</b>"] +
                         [f"🔕 {esc(r['symbol'])} ถึง {self._when(r['muted_until'])}" for r in rows])
