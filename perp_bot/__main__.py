"""python -m perp_bot  — runs the scanner loop and the Telegram listener.

python -m perp_bot scan   — one scan printed to the terminal, no Telegram (for checking).
"""
import sys
import threading
import time

from .binance import Screener
from .bot import COMMANDS, Bot
from .config import settings
from .store import Store
from .telegram import Telegram


def scan_once() -> None:
    rows, _ = Screener().scan()
    for r in rows:
        print(f"{'PASS' if r['all_pass'] else '    '} #{r['rank']:<2} {r['symbol']:<16} {r['change_pct']:+7.1f}%  "
              f"funding {r['funding_rate'] if r['funding_rate'] is not None else '-'} / {r['funding_interval_h']}h  "
              f"RSI {r['rsi']}")


def scanner_loop(bot: Bot, screener: Screener, stop: threading.Event) -> None:
    backoff = settings.scan_seconds
    while not stop.is_set():
        started = time.time()
        try:
            rows, everyone = screener.scan()
            res = bot.on_scan(rows, everyone)
            print(f"[scan] {len(rows)} rows, {res['pass']} pass, alerted {res['alerted']}, exited {res['exited']}",
                  flush=True)
            backoff = settings.scan_seconds
        except Exception as exc:
            print(f"[scan] error: {exc}", flush=True)
            backoff = min(backoff * 2, 900)  # back off on rate limits / outages
        stop.wait(max(5, backoff - (time.time() - started)))


def telegram_loop(bot: Bot, tg: Telegram, store: Store, stop: threading.Event) -> None:
    offset = store.get("tg_offset", 0)
    while not stop.is_set():
        try:
            for upd in tg.get_updates(offset):
                offset = upd["update_id"] + 1
                store.put("tg_offset", offset)
                try:
                    bot.handle(upd)
                except Exception as exc:
                    print(f"[telegram] update error: {exc}", flush=True)
        except Exception as exc:
            print(f"[telegram] poll error: {exc}", flush=True)
            stop.wait(5)


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "scan":
        return scan_once()
    if not settings.telegram_bot_token:
        sys.exit("TELEGRAM_BOT_TOKEN is not set")
    tg = Telegram(settings.telegram_bot_token)
    store = Store(settings.db_path)
    bot = Bot(tg, store, settings.telegram_chat_id)
    tg.set_commands(COMMANDS)
    stop = threading.Event()
    threads = [threading.Thread(target=telegram_loop, args=(bot, tg, store, stop), daemon=True)]
    if settings.telegram_chat_id:
        threads.append(threading.Thread(target=scanner_loop, args=(bot, Screener(), stop), daemon=True))
        print(f"[perp-bot] scanning every {settings.scan_seconds}s; alerts → chat {settings.telegram_chat_id}", flush=True)
    else:
        print("[perp-bot] TELEGRAM_CHAT_ID not set — send /start to the bot to get it; scanner is off", flush=True)
    for t in threads:
        t.start()
    try:
        while all(t.is_alive() for t in threads):
            time.sleep(5)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
