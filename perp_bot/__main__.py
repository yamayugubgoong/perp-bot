"""python -m perp_bot  — runs the scanner loop, the Telegram listener and (if API_TOKEN is set) the internal API.

python -m perp_bot scan   — one scan of the enabled rule sets printed to the terminal, no Telegram.
"""
import sys
import threading
import time

from . import api
from .binance import Screener
from .bot import COMMANDS, Bot
from .config import settings
from .marketcap import MarketCaps
from .store import Store
from .telegram import Telegram


def scan_once() -> None:
    store = Store(settings.db_path)
    Bot(None, store, settings.chat_ids).seed()
    rules = store.rules(enabled_only=True)
    results, _ = Screener().scan(rules)
    for rule in rules:
        print(f"\n#{rule['id']} {rule['name']}")
        for r in results.get(rule["id"], []):
            print(f"  {'PASS' if r['all_pass'] else '    '} #{r['rank']:<2} {r['symbol']:<16} {r['change_pct']:+7.1f}%  "
                  f"funding {r['funding_rate']} / {r['funding_interval_h']}h  RSI {r['rsi']}  OI {r['oi_change']}  "
                  f"{r['checks']}")


def scanner_loop(bot: Bot, store: Store, screener: Screener, stop: threading.Event, wake: threading.Event) -> None:
    backoff = settings.scan_seconds
    while not stop.is_set():
        started = time.time()
        wake.clear()
        try:
            rules = store.rules(enabled_only=True)
            results, everyone = screener.scan(rules)
            res = bot.on_scan(results, everyone, rules)
            print(f"[scan] {len(rules)} rules, {res['pass']} pass, alerted {res['alerted']}, exited {res['exited']}",
                  flush=True)
            backoff = settings.scan_seconds
        except Exception as exc:
            print(f"[scan] error: {exc}", flush=True)
            backoff = min(backoff * 2, 900)  # back off on rate limits / outages
        # sleep until the next scan, or until a rule set changes
        wake.wait(max(5, backoff - (time.time() - started)))
        if wake.is_set():
            stop.wait(2)  # let a burst of edits settle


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
    stop, wake = threading.Event(), threading.Event()
    mcaps = MarketCaps(settings.coingecko_api_key) if settings.show_market_cap else None
    bot = Bot(tg, store, settings.chat_ids, on_rules_changed=wake.set, mcaps=mcaps)
    bot.seed()
    tg.set_commands(COMMANDS)
    if settings.api_token:
        if len(settings.api_token) < 24:
            sys.exit("API_TOKEN must be at least 24 characters (openssl rand -hex 24)")
        api.serve(store, settings.api_token, settings.api_port, wake.set)
        print(f"[perp-bot] API on :{settings.api_port} (private Docker network only)", flush=True)
    threads = [threading.Thread(target=telegram_loop, args=(bot, tg, store, stop), daemon=True)]
    if settings.chat_ids:
        threads.append(threading.Thread(target=scanner_loop, args=(bot, store, Screener(), stop, wake), daemon=True))
        print(f"[perp-bot] scanning every {settings.scan_seconds}s; alerts → chats {', '.join(settings.chat_ids)}", flush=True)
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
