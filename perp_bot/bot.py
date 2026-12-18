"""Alert logic + Telegram command/button handling.

For every enabled rule set, each scan:
  • a coin that starts passing → alert (rule name, price, 24h %, volume, funding, RSI / OI if used,
    Binance link, mute buttons), unless the coin is muted or was alerted for this rule less than
    REALERT_COOLDOWN_MIN ago (then it is alerted once those run out, if it is still passing);
  • a coin that was passing and has not passed for EXIT_CONFIRM_SCANS scans in a row → "dropped out"
    reply to its alert, naming the condition(s) that broke and the move since the alert.
"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import rules as R
from .config import settings
from .marketcap import fmt_cap
from .telegram import esc

COMMANDS = [
    ("status", "ผลล่าสุดของทุกชุด"),
    ("rules", "ดู / เปิด-ปิด ชุดเงื่อนไข"),
    ("set", "แก้ชุด เช่น /set 1 rsi 15m>=85"),
    ("new", "เพิ่มชุดใหม่ เช่น /new Short squeeze"),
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


def _mark(ok: bool | None) -> str:
    return "" if ok is None else (" ✅" if ok else " ✗")


class Bot:
    def __init__(self, tg, store, chat_ids, clock=time.time, on_rules_changed=None, mcaps=None):
        # one chat id or a list: alerts go to each, and each may use commands and buttons
        ids = [chat_ids] if isinstance(chat_ids, (str, int)) else list(chat_ids)
        self.chat_ids = [str(c) for c in ids if str(c)]
        self.tg, self.store, self.clock = tg, store, clock
        self.mcaps = mcaps  # MarketCaps or None (then market cap is left out)
        self.on_rules_changed = on_rules_changed or (lambda: None)
        self.tz = ZoneInfo(settings.tz)

    def seed(self) -> None:
        """First start: turn the env settings into rule set #1."""
        if not self.store.rules():
            self.store.add_rule(R.normalize(R.default_rule(settings)), by="setup")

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

    def metric_lines(self, rule: dict, r: dict) -> list[str]:
        c = r.get("checks", {})
        nf = f" · จ่ายรอบถัดไป {self._hhmm(r['next_funding_ms'] / 1000)}" if r.get("next_funding_ms") else ""
        lines = [f"Funding <b>{_funding(r)}</b>{_mark(c.get('funding'))}{nf}"]
        if rule["rsi"]["on"]:
            v = f"{r['rsi']:.1f}" if r.get("rsi") is not None else "–"
            lines.append(f"RSI14 ({rule['rsi']['tf']}) <b>{v}</b>{_mark(c.get('rsi'))}")
        if rule["oi"]["on"]:
            lines.append(f"OI {rule['oi']['window']} <b>{_pct(r.get('oi_change'), 2)}</b>{_mark(c.get('oi'))}")
        return lines

    def alert_text(self, rule: dict, r: dict) -> str:
        u = rule["universe"]
        cap = self._caps([r["symbol"]]).get(r["symbol"]) if self.mcaps else None
        mc = f" · MC {fmt_cap(cap)}" if self.mcaps else ""
        return "\n".join([
            f"⚡ <b>{esc(r['symbol'])}</b>{mc} เข้าเงื่อนไข · <i>{esc(rule['name'])}</i>",
            f"ราคา <b>{_price(r['price'])}</b> · 24h <b>{_pct(r['change_pct'])}</b> "
            f"({R.SORTS[u['sort']]} #{r['rank']}) · vol {R.fmt_volume(r.get('quote_volume') or 0)}",
            *self.metric_lines(rule, r),
        ])

    def exit_text(self, rule: dict, h: dict, row: dict | None, now_price, change) -> str:
        if row is None:
            why = f"หลุดจาก {R.SORTS[rule['universe']['sort']]} {rule['universe']['top_n']} อันดับแล้ว (24h {_pct(change)})"
        else:
            names = {"funding": f"funding {_funding(row)}",
                     "rsi": f"RSI {row['rsi']:.1f}" if row.get("rsi") is not None else "RSI อ่านไม่ได้",
                     "oi": f"OI {_pct(row.get('oi_change'), 2)}"}
            bad = [names[k] for k, ok in row.get("checks", {}).items() if not ok]
            why = "ไม่ผ่าน: " + ", ".join(bad) if bad else "ไม่ผ่านเงื่อนไข"
        move = ""
        if h.get("alert_price") and now_price:
            move = f"\nราคา {_price(now_price)} ({_pct((now_price / h['alert_price'] - 1) * 100, 2)} จากตอนแจ้ง)"
        held = ""
        if h.get("entered_at"):
            mins = int((self.clock() - h["entered_at"]) // 60)
            held = f" · ผ่านอยู่ {mins // 60} ชม. {mins % 60} นาที" if mins >= 60 else f" · ผ่านอยู่ {mins} นาที"
        return f"↩️ <b>{esc(h['symbol'])}</b> หลุดเงื่อนไข <i>{esc(rule['name'])}</i>{held}\n{why}{move}"

    # ---------- scan handling ----------
    def on_scan(self, results: dict[int, list[dict]], everyone: dict[str, dict], rules: list[dict]) -> dict:
        now = self.clock()
        alerted, exited, passing_total = [], [], 0
        self.store.drop_hits_except([r["id"] for r in rules])
        for rule in rules:
            rows = results.get(rule["id"], [])
            passing = {r["symbol"]: r for r in rows if r["all_pass"]}
            by_symbol = {r["symbol"]: r for r in rows}
            passing_total += len(passing)

            for sym, r in passing.items():
                h = self.store.hit(rule["id"], sym)
                h["misses"] = 0
                if not h["active"]:
                    h["active"], h["entered_at"], h["alert_msgs"] = 1, now, {}
                muted = self.store.muted_until(sym, now)
                cooling = h["alert_at"] and now - h["alert_at"] < settings.realert_cooldown_min * 60
                if not h["alert_msgs"] and not muted and not cooling:
                    text, buttons = self.alert_text(rule, r), self.mute_buttons(sym)
                    for chat in self.chat_ids:
                        msg_id = self.tg.send(chat, text, buttons)
                        if msg_id:
                            h["alert_msgs"][chat] = msg_id
                    if h["alert_msgs"]:  # retried next scan if no chat could be reached
                        h["alert_price"], h["alert_at"] = r["price"], now
                        alerted.append((rule["id"], sym))
                self.store.save_hit(h)

            for h in self.store.active_hits(rule["id"]):
                if h["symbol"] in passing:
                    continue
                h["misses"] += 1
                if h["misses"] >= settings.exit_confirm_scans:
                    if h["alert_msgs"] and not self.store.muted_until(h["symbol"], now):
                        t = everyone.get(h["symbol"], {})
                        text = self.exit_text(rule, h, by_symbol.get(h["symbol"]), t.get("price"), t.get("change_pct"))
                        buttons = [[{"text": "เปิดใน Binance ↗", "url": binance_url(h["symbol"])}]]
                        for chat, msg_id in h["alert_msgs"].items():
                            if chat in self.chat_ids:  # a chat removed from TELEGRAM_CHAT_ID gets nothing
                                self.tg.send(chat, text, buttons, reply_to=msg_id)
                        exited.append((rule["id"], h["symbol"]))
                    h["active"], h["misses"], h["alert_msgs"], h["entered_at"] = 0, 0, {}, None
                self.store.save_hit(h)

        self.store.put("last_scan", {"at": now, "results": {str(k): v for k, v in results.items()}})
        return {"pass": passing_total, "alerted": alerted, "exited": exited}

    # ---------- Telegram updates ----------
    def handle(self, upd: dict) -> None:
        if "callback_query" in upd:
            return self._callback(upd["callback_query"])
        msg = upd.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            return
        if chat not in self.chat_ids:
            # strangers learn only their own chat id (handy for setup) — nothing else
            if text.split()[0].split("@")[0] == "/start":
                self.tg.send(chat, f"chat id ของห้องนี้คือ <code>{esc(chat)}</code>\n"
                                   "ถ้าเป็นเจ้าของบอท ให้ใส่เลขนี้ใน TELEGRAM_CHAT_ID แล้วรีสตาร์ตบอท")
            return
        cmd, _, rest = text.partition(" ")
        cmd, rest = cmd.split("@")[0].lower(), rest.strip()
        args = rest.split()
        send = lambda t, b=None: self.tg.send(chat, t, b)  # noqa: E731 — answer in the chat that asked
        try:
            if cmd in ("/start", "/help"):
                send(self.help_text())
            elif cmd == "/status":
                for m in self.status_messages():
                    send(m)
            elif cmd == "/rules":
                send(*self.rules_message())
            elif cmd == "/muted":
                send(self.muted_text())
            elif cmd == "/unmute":
                if not args:
                    return send("ใส่ชื่อเหรียญด้วย เช่น <code>/unmute BTCUSDT</code>")
                sym = args[0].upper()
                sym = sym if sym.endswith("USDT") else sym + "USDT"
                self.store.mute(sym, None)
                send(f"🔔 เปิดแจ้งเตือน <b>{esc(sym)}</b> แล้ว")
            elif cmd == "/new":
                if len(self.store.rules()) >= R.MAX_RULES:
                    return send(f"มีได้สูงสุด {R.MAX_RULES} ชุด")
                rule = R.normalize({**R.TEMPLATE, "name": rest or "ชุดใหม่", "enabled": False})
                rid = self.store.add_rule(rule, by="telegram")
                send(f"เพิ่มชุด #{rid} <b>{esc(rule['name'])}</b> แล้ว (ยังปิดอยู่)\n"
                     + "\n".join("• " + esc(x) for x in R.describe(rule))
                     + f"\n\nแก้ด้วย /set {rid} … แล้วเปิดด้วย /on {rid}")
                self.on_rules_changed()
            elif cmd in ("/on", "/off", "/del", "/set", "/rule"):
                if not args or not args[0].lstrip("#").isdigit():
                    return send(R.SET_HELP if cmd == "/set" else f"ใส่เลขชุดด้วย เช่น <code>{cmd} 1</code>")
                rid = int(args[0].lstrip("#"))
                rule = self.store.rule(rid)
                if not rule:
                    return send(f"ไม่มีชุด #{rid} (ดูได้ที่ /rules)")
                if cmd == "/rule":
                    return send(self.rule_text(rule))
                if cmd == "/del":
                    return send(f"ลบชุด #{rid} <b>{esc(rule['name'])}</b> จริงไหม?",
                                [[{"text": "ลบเลย", "callback_data": f"del:{rid}"},
                                  {"text": "ไม่ลบ", "callback_data": "noop"}]])
                if cmd in ("/on", "/off"):
                    rule["enabled"] = cmd == "/on"
                    self.store.update_rule(rid, R.normalize(rule), by="telegram")
                    self.on_rules_changed()
                    return send(f"{'🟢 เปิด' if rule['enabled'] else '⚪️ ปิด'}ชุด #{rid} <b>{esc(rule['name'])}</b> แล้ว")
                # /set <id> <key> <value…>
                if len(args) < 3:
                    return send(R.SET_HELP)
                key = args[1]
                value = rest.split(None, 2)[2]
                new = R.apply_set(rule, key, value)
                self.store.update_rule(rid, new, by="telegram")
                self.on_rules_changed()
                send("แก้แล้ว ✓\n" + self.rule_text({"id": rid, **new}))
        except ValueError as exc:
            send(f"⚠️ {esc(exc)}")

    def _callback(self, q: dict) -> None:
        msg = q.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        if chat not in self.chat_ids:
            self.tg.answer_callback(q["id"], "ไม่มีสิทธิ์")
            return
        parts = (q.get("data") or "").split(":")
        now = self.clock()
        if parts[0] == "mute" and len(parts) == 3 and parts[2].isdigit():
            sym, hours = parts[1], int(parts[2])
            until = now + hours * 3600
            self.store.mute(sym, until)
            self.tg.edit_buttons(chat, msg["message_id"], self.muted_buttons(sym, until))
            self.tg.answer_callback(q["id"], f"เงียบ {sym} {hours} ชม. (ถึง {self._when(until)}) · เงียบให้ทุกคน")
        elif parts[0] == "unmute" and len(parts) == 2:
            sym = parts[1]
            self.store.mute(sym, None)
            self.tg.edit_buttons(chat, msg["message_id"], self.mute_buttons(sym))
            self.tg.answer_callback(q["id"], f"เปิดแจ้งเตือน {sym} แล้ว")
        elif parts[0] == "toggle" and len(parts) == 2 and parts[1].isdigit():
            rule = self.store.rule(int(parts[1]))
            if rule:
                rule["enabled"] = not rule["enabled"]
                self.store.update_rule(rule["id"], R.normalize(rule), by="telegram")
                self.on_rules_changed()
                self.tg.edit_buttons(chat, msg["message_id"], self.rules_message()[1])
                self.tg.answer_callback(q["id"], f"{'เปิด' if rule['enabled'] else 'ปิด'}ชุด #{rule['id']} แล้ว")
            else:
                self.tg.answer_callback(q["id"], "ไม่มีชุดนี้แล้ว")
        elif parts[0] == "del" and len(parts) == 2 and parts[1].isdigit():
            ok = self.store.delete_rule(int(parts[1]))
            self.on_rules_changed()
            self.tg.edit_buttons(chat, msg["message_id"], [])
            self.tg.answer_callback(q["id"], "ลบแล้ว" if ok else "ไม่มีชุดนี้แล้ว")
        else:
            self.tg.edit_buttons(chat, msg["message_id"], []) if parts[0] == "noop" else None
            self.tg.answer_callback(q["id"])

    def help_text(self) -> str:
        return "\n".join([
            "<b>Binance perp alert</b>",
            f"สแกนทุก {settings.scan_seconds} วิ ตามชุดเงื่อนไขที่เปิดไว้ (USDT-M perpetual)",
            "แจ้งตอนเหรียญเริ่มผ่านครบทุกข้อในชุด และตอบกลับข้อความเดิมเมื่อหลุด",
            "",
            "/status ผลล่าสุด · /rules ดู/เปิด-ปิดชุด · /rule 1 ดูชุด",
            "/new ชื่อ · /set 1 … · /on 1 · /off 1 · /del 1",
            "/muted · /unmute BTCUSDT",
            "",
            R.SET_HELP,
        ])

    def rule_text(self, rule: dict) -> str:
        state = "🟢 เปิด" if rule["enabled"] else "⚪️ ปิด"
        return "\n".join([f"<b>#{rule['id']} {esc(rule['name'])}</b> · {state}"]
                         + ["• " + esc(x) for x in R.describe(rule)])

    def rules_message(self) -> tuple[str, list]:
        rules = self.store.rules()
        if not rules:
            return "ยังไม่มีชุดเงื่อนไข เพิ่มด้วย /new ชื่อชุด", []
        text = "\n\n".join(self.rule_text(r) for r in rules) + "\n\nกดปุ่มเพื่อเปิด/ปิด · แก้ด้วย /set"
        buttons = [[{"text": f"{'🟢' if r['enabled'] else '⚪️'} #{r['id']} {r['name'][:24]}",
                     "callback_data": f"toggle:{r['id']}"}] for r in rules]
        return text, buttons

    def _caps(self, symbols: list[str]) -> dict[str, float | None]:
        return self.mcaps.get(symbols) if self.mcaps else {}

    def coin_block(self, r: dict, cap: float | None) -> str:
        """One coin in /status:
        ▫️ BLESSUSDT · MC $123M
              +44.7%
              fund +0.005% / 4h ✅
              RSI 48 ✗
              ราคา 0.0123
        """
        pad = "\u00a0" * 6  # Telegram keeps non-breaking spaces at the start of a line
        c = r.get("checks", {})
        head = f"{'✅' if r['all_pass'] else '▫️'} <b>{esc(r['symbol'])}</b>"
        if self.mcaps:
            head += f" · MC {fmt_cap(cap)}"
        lines = [head, f"{pad}{_pct(r['change_pct'])}"]
        if "funding" in c:
            lines.append(f"{pad}fund {_funding(r)}{_mark(c['funding'])}")
        if "rsi" in c:
            v = f"{r['rsi']:.0f}" if r.get("rsi") is not None else "–"
            lines.append(f"{pad}RSI{' ' + r['rsi_tf'] if r.get('rsi_tf') else ''} {v}{_mark(c['rsi'])}")
        if "oi" in c:
            lines.append(f"{pad}OI{' ' + r['oi_window'] if r.get('oi_window') else ''} {_pct(r.get('oi_change'), 2)}{_mark(c['oi'])}")
        lines.append(f"{pad}ราคา {_price(r.get('price'))}")
        return "\n".join(lines)

    def status_messages(self) -> list[str]:
        """/status — one message per enabled rule set (keeps each under Telegram's length limit)."""
        last = self.store.get("last_scan")
        rules = self.store.rules(enabled_only=True)
        if not rules:
            return ["ไม่มีชุดที่เปิดอยู่ เปิดได้ที่ /rules"]
        if not last:
            return ["ยังไม่มีผลสแกน รอสักครู่นะ"]
        all_rows = [r for rows in last["results"].values() for r in rows]
        caps = self._caps(sorted({r["symbol"] for r in all_rows}))
        msgs = []
        for rule in rules:
            head = f"<b>#{rule['id']} {esc(rule['name'])}</b>"
            rows = last["results"].get(str(rule["id"]))
            if rows is None:
                msgs.append(f"{head}\nรอรอบสแกนถัดไป")
                continue
            hits = sum(1 for r in rows if r["all_pass"])
            out = [f"{head} · ผ่าน {hits}/{len(rows)} · สแกน {self._when(last['at'])}"]
            out += [self.coin_block(r, caps.get(r["symbol"])) for r in rows]
            msgs.append("\n\n".join(out))
        return msgs

    def status_text(self) -> str:
        return "\n\n".join(self.status_messages())

    def muted_text(self) -> str:
        rows = self.store.muted(self.clock())
        if not rows:
            return "ไม่มีเหรียญที่ปิดแจ้งเตือนอยู่"
        return "\n".join(["<b>ปิดแจ้งเตือนอยู่</b>"] +
                         [f"🔕 {esc(r['symbol'])} ถึง {self._when(r['until'])}" for r in rows])
