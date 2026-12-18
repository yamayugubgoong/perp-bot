"""Market cap for futures symbols, from CoinGecko's free API (Binance futures has no market cap).

EGLDUSDT → base "egld" → CoinGecko /coins/markets?symbols=egld. Tickers are not unique on CoinGecko
(several coins can share a symbol), so the one with the largest market cap wins — good enough for a
rough size label, not for anything precise. Contracts like 1000PEPEUSDT are priced per 1000 coins;
the market cap is the coin's own, so the multiplier is just dropped.

Results are cached; when CoinGecko is slow, rate-limited or down, the cap is simply left out.
"""
import re
import threading
import time

import requests

BASE = "https://api.coingecko.com/api/v3"
CACHE_SECONDS = 15 * 60
FAIL_BACKOFF = 5 * 60


def base_asset(symbol: str) -> str:
    s = re.sub(r"USDT$|USDC$", "", symbol.upper())
    s = re.sub(r"^(1000000|100000|10000|1000|1M)(?=[A-Z])", "", s)
    return s.lower()


def fmt_cap(v: float | None) -> str:
    if not v:
        return "–"
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= div:
            return f"${v / div:.2f}{suf}" if v / div < 100 else f"${v / div:.0f}{suf}"
    return f"${v:,.0f}"


class MarketCaps:
    def __init__(self, api_key: str = "", session=None, clock=time.time):
        self.s = session or requests.Session()
        self.api_key, self.clock = api_key, clock
        self.cache: dict[str, tuple[float, float | None]] = {}   # base → (fetched_at, cap)
        self.down_until = 0.0
        self.lock = threading.Lock()

    def _fetch(self, bases: list[str]) -> dict[str, float | None]:
        headers = {"x-cg-demo-api-key": self.api_key} if self.api_key else {}
        found: dict[str, float | None] = {b: None for b in bases}
        for i in range(0, len(bases), 50):
            chunk = bases[i:i + 50]
            resp = self.s.get(f"{BASE}/coins/markets", headers=headers, timeout=8, params={
                "vs_currency": "usd", "symbols": ",".join(chunk), "per_page": 250, "page": 1})
            resp.raise_for_status()
            for coin in resp.json():
                sym, cap = str(coin.get("symbol", "")).lower(), coin.get("market_cap")
                if sym in found and cap and (found[sym] is None or cap > found[sym]):
                    found[sym] = float(cap)
        return found

    def get(self, symbols: list[str]) -> dict[str, float | None]:
        """{futures symbol: market cap in USD or None}. Never raises."""
        now = self.clock()
        bases = {sym: base_asset(sym) for sym in symbols}
        with self.lock:
            stale = sorted({b for b in bases.values()
                            if b not in self.cache or now - self.cache[b][0] > CACHE_SECONDS})
            if stale and now >= self.down_until:
                try:
                    for b, cap in self._fetch(stale).items():
                        self.cache[b] = (now, cap)
                except Exception as exc:
                    print(f"[marketcap] CoinGecko error: {exc}", flush=True)
                    self.down_until = now + FAIL_BACKOFF
            return {sym: (self.cache.get(b) or (0, None))[1] for sym, b in bases.items()}
